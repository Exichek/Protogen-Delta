"""Синтетические проверки разговоров и допуска к самостоятельной отправке."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from time import time
from unittest.mock import AsyncMock

import pytest
from test_lively_initiative import build
from test_response_engine import TEST_USER_ID, _create_engine

from protogen_delta.core.user_state import ConversationTurn, UserState
from protogen_delta.repositories.dialogue_archive import (
    DialogueArchiveRepository,
    DialogueMessage,
)
from protogen_delta.repositories.user_facts import FactChange, UserFactsRepository
from protogen_delta.services.dialogue_quality import (
    dialogue_cues,
    possible_irony,
    promise_evidence,
)
from protogen_delta.services.interaction_state import apply_interaction_effects
from protogen_delta.services.user_facts import UserFactsService, fact_candidate

OK = '{"clear":true,"grounded":true,"relevant":true,"respectful":true}'


@pytest.mark.parametrize(
    "verdict",
    [
        OK,
        "",
        "null",
        "[]",
        "true",
        OK.replace("true", "false", 1),
        OK.replace("true", "1"),
        OK.replace("true", '"true"'),
        OK[:-1] + ',"clear":true}',
        OK[:-1] + ',"comment":"ok"}',
        "!" * 602,
        TimeoutError(),
    ],
)
def test_critic_gates_delivery(tmp_path: Path, verdict: str | TimeoutError) -> None:
    async def run() -> None:
        draft = "У тебя есть любимый звук города?"
        memories, _, _, states, bot, model, service = build(tmp_path, [20000.0], draft)
        await memories.note_user_activity(7, 100)
        states.get(7).history.append(ConversationTurn("личная деталь", "Понял"))
        service._config = replace(service._config, review_enabled=True)
        if isinstance(verdict, str):
            model.classify_initiative.return_value = verdict
        else:
            model.classify_initiative.side_effect = verdict
        assert await service.run_once() == int(verdict == OK)
        assert bot.send_message.await_count == int(verdict == OK)
        model.chat.assert_awaited_once()
        model.classify_initiative.assert_awaited_once()
        args = model.classify_initiative.await_args
        assert "clear" in args.args[0]
        assert json.loads(args.args[1])["draft"] == draft
        assert "личная деталь" not in args.args[1]
        assert await service.run_once() == 0
        model.classify_initiative.assert_awaited_once()

    asyncio.run(run())


def test_no_review_after_local_rejection(tmp_path: Path) -> None:
    async def run() -> None:
        memories, _, _, _, bot, model, service = build(
            tmp_path, [20000.0], "Я вчера гулял по парку."
        )
        await memories.note_user_activity(7, 100)
        service._config = replace(service._config, review_enabled=True)
        assert await service.run_once() == 0
        model.classify_initiative.assert_not_awaited()
        bot.send_message.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize(
    "text",
    [
        "Ну да, конечно",
        "Класс, опять всё сломалось",
        "Спасибо, теперь только хуже",
        "Супер, снова ничего не работает",
        "Это был сарказм",
    ],
)
def test_sarcasm_is_not_a_reward(text: str) -> None:
    state = UserState()
    apply_interaction_effects(state, mood="sweet", text=text, insult_type="none", at=10)
    assert not state.emotions.memory.joy and not state.relationship.affection
    assert "ирония" in " ".join(dialogue_cues(text, [], 7))
    assert not possible_irony("Переведи «" + text + "»")


def test_genuine_praise_and_roleplay_keep_joy_but_only_dialogue_changes_affection() -> (
    None
):
    for text, rp in [
        ("Спасибо, теперь работает!", False),
        ("Класс, опять всё сломалось", True),
    ]:
        state = UserState()
        apply_interaction_effects(
            state, mood="sweet", text=text, insult_type="none", at=10, is_rp=rp
        )
        assert state.emotions.memory.joy
        assert bool(state.relationship.affection) is not rp


def test_promise_and_position_respect_boundaries() -> None:
    prior = ConversationTurn(
        "А что потом?", "Завтра покажу пример. Я бы выбрал сосну.", sender_id=7
    )
    query = "Ты обещал, но передумал?"
    cues = " ".join(dialogue_cues(query, [prior], 7))
    assert "пример" in cues and "Прежняя позиция" in cues
    for end in [
        replace(prior, context_closed=True),
        replace(prior, sender_id=8),
        replace(prior, technical_topic_closed=True),
        replace(prior, outside_roleplay=True),
    ]:
        assert "сосну" not in str(dialogue_cues(query, [prior, end], 7))
    for turn in [
        replace(prior, proactive=True),
        replace(prior, outgoing_id=42),
        replace(prior, assistant_message="«Завтра покажу пример»"),
    ]:
        assert "пример" not in str(dialogue_cues(query, [turn], 7))


def test_position_follows_topic_after_interruption() -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        for question, answer in [
            ("Ты за какую концовку в игре?", "Я бы выбрал спасение экипажа."),
            ("Ну ты и герой, ахаха", "А то. И плащ не помял."),
            ("Серьёзно, просто выслушай, мне плохо", "Я рядом."),
            ("Что больше любишь к чаю?", "Я предпочитаю пирог с вишней."),
            ("Ты всё ещё считаешь, что экипаж стоит спасать?", "Да."),
        ]:
            model.chat.return_value = answer
            await engine.respond(7, question)
            prompt = model.chat.await_args.kwargs["system_prompt"]
            if "просто выслушай" in question:
                assert "без списка советов" in prompt
        cue = next(line for line in prompt.splitlines() if "Прежняя позиция" in line)
        assert "спасение экипажа" in cue and "пирог" not in cue

    asyncio.run(run())


def test_position_does_not_guess_an_unrelated_opinion() -> None:
    turns = [
        ConversationTurn("А какой пирог?", "Я бы выбрал пирог с вишней."),
        ConversationTurn("А теперь?", "Я бы выбрал пирог с яблоками."),
    ]
    assert "Прежняя позиция" not in str(
        dialogue_cues("Ты передумал насчёт экипажа?", turns, 7)
    )
    cues = str(dialogue_cues("Как считаешь, какой пирог?", turns, 7))
    assert "яблоками" in cues and "вишней" not in cues
    assert "яблоками" in str(dialogue_cues("Ты передумал?", turns, 7))
    assert "Прежняя позиция" not in str(
        dialogue_cues(
            "Ты передумал?", [*turns, ConversationTurn("Привет", "Привет")], 7
        )
    )


def test_listening_and_repeated_questions() -> None:
    turns = [ConversationTurn("Да", "Что ещё?"), ConversationTurn("Нет", "Почему?")]
    cues = " ".join(dialogue_cues("Просто выслушай", turns, 7))
    assert "без расспросов" in cues and "без списка советов" in cues


def test_stale_facts_are_labelled_and_corrections_replace_them(tmp_path: Path) -> None:
    async def run() -> None:
        repo = UserFactsRepository(tmp_path)
        service = UserFactsService(repo, AsyncMock())
        await repo.apply(
            7,
            [
                FactChange("city", "replace", "Казань", "Я живу в Казани"),
                FactChange("name", "add", "Иван", "Меня зовут Иван"),
            ],
            1,
        )
        assert "Город (раньше)" in (await service.context(7))[1]
        assert "Имя (раньше)" not in (await service.context(7))[1]
        await repo.apply(
            7, [FactChange("city", "replace", "Тула", "Я теперь живу в Туле")], time()
        )
        profile = (await service.context(7))[1]
        assert "Тула" in profile and "Казань" not in profile and "раньше" not in profile

    asyncio.run(run())


def test_promises_are_grounded_in_owner_archive(tmp_path: Path) -> None:
    async def run() -> None:
        repo = DialogueArchiveRepository(tmp_path)
        await repo.save(
            7,
            DialogueMessage("a", "assistant", "Завтра покажу пример. Другая фраза.", 1),
        )
        await repo.save(7, DialogueMessage("b", "user", "Завтра пришлю рисунок", 2))
        await repo.save(8, DialogueMessage("c", "assistant", "Завтра пришлю письмо", 3))
        await repo.save(7, DialogueMessage("d", "assistant", "Пришлю пароль", 4))
        restored = DialogueArchiveRepository(tmp_path)
        assert not await promise_evidence(restored, 7, "Привет")
        evidence = await promise_evidence(restored, 7, "Что ты обещал?")
        assert "покажу пример" in evidence
        assert all(w not in evidence for w in ("письмо", "пароль", "рисунок", "Другая"))
        await restored.delete_user(7)
        assert not await promise_evidence(restored, 7, "Что ты обещал?")

    asyncio.run(run())


def test_ironical_preferences_do_not_become_profile_facts() -> None:
    assert not fact_candidate("Ну да, конечно, я люблю сломанные обновления")
    assert fact_candidate("Я люблю шахматы")
    assert fact_candidate("Ну да, конечно, забудь мой город")


@pytest.mark.parametrize(
    "text,signal",
    [
        ("Помнишь, как мы назвали наш проект?", "согласованного решения"),
        ("Ты перепутал, я больше не учусь", "свежую поправку"),
        ("Спасибо, снова ничего не работает", "Возможна ирония"),
        ("Просто выслушай", "без списка советов"),
    ],
)
def test_direct_reply_gets_cues_without_an_extra_call(text: str, signal: str) -> None:
    engine, _, model, *_ = _create_engine()
    model.chat.return_value = "Ответ"
    asyncio.run(engine.respond(TEST_USER_ID, text))
    model.chat.assert_awaited_once()
    assert signal in model.chat.await_args.kwargs["system_prompt"]
    model.classify_initiative.assert_not_awaited()


def test_activity_during_review_prevents_delivery(tmp_path: Path) -> None:
    async def run() -> None:
        memories, _, _, _, bot, model, service = build(
            tmp_path, [20000.0], "Какая музыка помогает сосредоточиться?"
        )
        await memories.note_user_activity(7, 100)
        service._config = replace(service._config, review_enabled=True)

        async def review(*args: object) -> str:
            await memories.note_user_activity(7, 20000)
            return OK

        model.classify_initiative.side_effect = review
        assert await service.run_once() == 0
        model.classify_initiative.assert_awaited_once()
        bot.send_message.assert_not_awaited()

    asyncio.run(run())
