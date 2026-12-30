"""Параллельные темы, поправки и ритм живой переписки без внешней модели."""

import asyncio
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.character_preferences import preference_choice
from protogen_delta.core.conversation_focus import conversation_focus
from protogen_delta.core.memory_revisions import (
    Revision,
    revision_note,
    revision_priority,
)
from protogen_delta.core.recall_evidence import RecallEvidence
from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.dialogue_quality import dialogue_cues
from protogen_delta.services.initiative_planner import repeats_initiative


def test_number_changes_match_the_actual_value() -> None:
    source = "Поход длился 3 часа."
    wrong = "Не 4 часа, а 5 часов."
    assert not revision_priority(wrong, source)
    assert not revision_note("поход", source, [(wrong, 2)])
    correction = "Не 3, а 4."
    assert revision_priority(correction, source)
    rev = Revision()
    revision_note("поход", source, [(correction, 2), ("Не 4, а 6.", 3)], result=rev)
    assert rev.at == 3
    r = RecallEvidence(42, "Помнишь поход?")
    r.add(42, "архив", "собеседник", source, 1, rev)
    assert "6 часов" in r.check("Поход длился 6 часов.")
    assert "3 часа" not in r.check(source)


def test_separate_subjects_keep_numbers_and_corrections() -> None:
    r = RecallEvidence(42, "Помнишь поход и отпуск?")
    r.add(42, "архив", "собеседник", "Поход длился 2 дня.", 1)
    r.add(42, "архив", "собеседник", "Отпуск длился 9 дней.", 2)
    good = "Поход длился 2 дня. Отпуск длился 9 дней."
    assert r.check(good) == good
    r.add(42, "эпизод", "собеседник", "Отпуск длился 9 дней.", 2, Revision("7 дней", 5))
    assert "2 дня" in r.check(good) and "9 дней" not in r.check(good)
    assert "7 дней" not in r.check("Поход длился 7 дней.")
    assert "7 дней" in r.check("Отпуск длился 7 дней.")


def test_short_correction_only_changes_one_of_two_facts() -> None:
    source = "Поход длился 3 часа. Отпуск длился 2 дня."
    r = RecallEvidence(42, "Помнишь поход и отпуск?")
    r.add_recent(
        [
            ConversationTurn(source, "Понял.", user_at=1),
            ConversationTurn("Не 3, а 4.", "Ага.", user_at=2),
        ]
    )
    valid = "Поход длился 4 часа. Отпуск длился 2 дня."
    assert r.check(valid) == valid
    assert "3 часа" not in r.check(source)
    assert "4 часа" not in r.check("Ты говорил про поход дословно «4 часа».")
    assert not revision_note("отпуск", source, [("Не 3, а 4.", 2)])
    ambiguous = "Поход длился 3 часа. Отпуск длился 3 дня."
    assert not revision_note("поход", ambiguous, [("Не 3, а 4.", 2)])


def test_material_and_promise_cannot_move_between_topics() -> None:
    r = RecallEvidence(42, "Помнишь шарф и куртку?")
    r.add(42, "архив", "собеседник", "Шарф из шерсти. Куртка из кожи.", 1)
    assert "кожи" not in r.check("Шарф из кожи.")
    assert "шерсти" in r.check("Шарф из шерсти.")
    r.add(42, "архив", "Дельта", "Завтра покажу куртку.", 2)
    assert "показать шарф" not in r.check("Я обещал показать шарф.")
    assert "Я обещал показать куртку." == r.check("Я обещал показать куртку.")


def test_newest_correction_wins_regardless_of_channel_order() -> None:
    r = RecallEvidence(42, "Помнишь поход?")
    for at, text in [(3, "5 дней"), (4, "6 дней"), (2, "4 дня")]:
        r.add(42, "архив", "собеседник", "Поход длился 2 дня.", 1, Revision(text, at))
    assert r.relevant()[0].text == "6 дней"


def test_recall_in_short_history_keeps_author_and_immediate_correction() -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.history.extend(
            [
                ConversationTurn("Поход длился 3 часа.", "Ладно."),
                ConversationTurn("Нет, не 3 часа, а 4 часа.", "Услышал."),
            ]
        )
        model.chat.return_value = "Поход длился 3 часа."
        reply = await engine.respond(42, "Помнишь поход?")
        assert "3 часа" not in reply
        assert '"статус": "исправлено"' in model.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


def test_prior_opinion_and_promises_use_only_relevant_sentences() -> None:
    h = [
        ConversationTurn("Привет", "Я предпочитаю пирог. А где твоя карта?"),
        ConversationTurn("Расскажи", "Покажу карту, если успею. Завтра пришлю книгу."),
    ]
    assert "Прежняя позиция" not in str(
        dialogue_cues("Ты передумал насчёт карты?", h, 42)
    )
    cue = " ".join(dialogue_cues("Что ты обещал про книгу?", h, 42))
    assert "пришлю книгу" in cue and "Покажу карту" not in cue
    assert "Покажу карту" not in str(dialogue_cues("Что ты обещал про карту?", h, 42))
    assert "карта" not in str(dialogue_cues("Ты передумал насчёт пирога?", h, 42))


def test_preferences_are_the_bots_and_not_from_another_topic() -> None:
    assert not preference_choice(
        "Какая музыка тебе нравится?", "Я предпочитаю пиццу, потому что она с сыром."
    )
    assert not preference_choice(
        "Ты помнишь, какую музыку я люблю?",
        "Я предпочитаю джаз, потому что люблю ритм.",
    )
    assert preference_choice(
        "Что тебе ближе из музыки?", "Я предпочитаю джаз, потому что люблю ритм."
    )


def test_saved_opinion_after_pause_does_not_compete_with_default(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        notes = DeltaNotesService(DeltaNotesRepository(tmp_path))
        engine._delta_notes = notes
        choice = "Я предпочитаю джаз, потому что люблю импровизацию."
        model.chat.return_value = choice
        await engine.respond(42, "Какая музыка тебе нравится?")
        model.chat.return_value = "Да."
        for i in range(12):
            await engine.respond(42, f"Глава номер {i} закончилась.")
        engine, _, model, *_ = _create_engine()
        engine._delta_notes = DeltaNotesService(DeltaNotesRepository(tmp_path))
        await engine.respond(42, "Какую музыку ты любишь?")
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert (
            choice in prompt
            and "В музыке тебе близка атмосферная электроника" not in prompt
        )
        await engine.respond(43, "Какую музыку ты любишь?")
        assert choice not in model.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


@pytest.mark.parametrize(
    "line",
    [
        "Просто выслушай, не объясняй мне, что делать.",
        "Не надо советов, я просто хочу выговориться.",
        "Мне плохо. Не говори мне, что делать.",
        "Не говори, что мне делать.",
    ],
)
def test_negative_request_is_not_an_invitation_to_advise(line: str) -> None:
    assert conversation_focus(line) == "listen"
    assert conversation_focus(line + " Хотя теперь помоги с отчётом.") == "task"


def test_curiosity_does_not_override_request_to_listen() -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.emotions.memory.curiosity = 0.95
        state.emotions.memory.joy = 0.9
        await engine.respond(42, "Просто выслушай, не объясняй мне, что делать.")
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert "можно предложить конкретную идею" not in prompt
        assert "без списка советов" in prompt

    asyncio.run(run())


def test_joke_followup_depends_on_request_and_boundary() -> None:
    joke = "Я завёл будильник, теперь он заводит меня."
    h = [ConversationTurn("Пошути", joke)]
    assert repeats_initiative(joke, h)
    assert "смени образ" in str(dialogue_cues("Ещё одну!", h, 42))
    assert "смени образ" not in str(dialogue_cues("Повтори ту же шутку", h, 42))
    h.append(ConversationTurn("Давай про книги", "Хорошо.", context_closed=True))
    assert "смени образ" not in str(dialogue_cues("Пошути", h, 42))


def test_repeated_questions_ignore_receipts_and_smiles() -> None:
    h = [
        ConversationTurn("Ага", "Устал? :3"),
        ConversationTurn(
            "Угу",
            "Как прошёл день? 😊\n\n[Подтверждённое действие Дельты: поставил реакцию]",
        ),
    ]
    assert "Два ответа" in str(dialogue_cues("Нормально", h, 42))
    assert repeats_initiative("Как прошёл день?", h)
    assert not repeats_initiative("Как прошёл экзамен?", h)
    assert not repeats_initiative(
        "Как прошёл день?",
        [ConversationTurn("Ага", "Как прошёл день?", context_closed=True)],
    )


@pytest.mark.parametrize(
    "message,keep", [("Сегодня даже выспался.", False), ("Повтори свой вопрос", True)]
)
def test_ordinary_reply_drops_only_repeated_optional_question(
    message: str, keep: bool
) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        model.chat.return_value = "Ну вот) Как прошёл день? :3"
        await engine.respond(42, "Я дома.")
        model.chat.return_value = "С возвращением! Как прошёл день?"
        actual = await engine.respond(42, message)
        assert actual == (
            "С возвращением! Как прошёл день?" if keep else "С возвращением!"
        )
        assert engine._user_states.get(42).history[-1].assistant_message == actual

    asyncio.run(run())
