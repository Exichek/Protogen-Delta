"""Проверки выбора повода, фильтра ответа и смены темы после инициативы."""

import asyncio
from pathlib import Path

import pytest
from test_initiative_preferences import NOW, receive
from test_lively_initiative import build
from test_response_engine import _create_engine

from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.services.initiative_planner import (
    choose_initiative,
    complete_message,
    repeats_initiative,
)


@pytest.mark.parametrize("last", ["", "thought", "mood", "play"])
def test_game_weight_is_bounded_even_at_peak_playfulness(last: str) -> None:
    def choice(i: int, games: str) -> str:
        return choose_initiative(
            joy=0,
            warmth=0,
            playfulness=1,
            last_kind=last,
            memories=[],
            history=[],
            value=(i + 0.5) / 1000,
            games=games,
        ).kind

    assert sum(choice(i, "neutral") == "play" for i in range(1000)) <= 100
    assert all(choice(i, "avoid") != "play" for i in range(1000))
    assert (choice(0, "invite") == "play") == (last != "play")


@pytest.mark.parametrize(
    ("message", "allowed"),
    [("Давай без игр.", False), ("Хочу поиграть в слова!", True)],
)
def test_opposite_requests_change_the_model_input_and_delivery(
    tmp_path: Path, message: str, allowed: bool
) -> None:
    async def run() -> None:
        now = [NOW + 14400]
        repo, _, _, states, bot, model, service = build(
            tmp_path, now, "Давай в слова?", value=0.63
        )
        states.get(7).history.append(ConversationTurn(message, "Хорошо."))
        await receive(repo, states, message)
        await repo.note_user_activity(7, NOW + 1)
        assert await service.run_once() == int(allowed)
        model.chat.assert_awaited_once()
        prompt = model.chat.await_args.kwargs["user_message"]
        assert ("короткую игру" in prompt) == allowed
        assert ("отказался от игр" in prompt) != allowed
        assert bot.send_message.await_count == int(allowed)

    asyncio.run(run())


@pytest.mark.parametrize(
    "response",
    [
        "Я всё ещё жду твоего ответа.",
        "Ты куда пропал?",
        "Я заждался, ответишь?",
        "Мне стало одиноко без тебя.",
        "Сыграем в слова?",
        "слово " * 55,
    ],
)
def test_unwanted_text_is_deferred_without_retry(tmp_path: Path, response: str) -> None:
    async def run() -> None:
        now = [NOW + 14400]
        repo, _, _, states, bot, model, service = build(tmp_path, now, response)
        states.get(7).history.extend(
            [
                ConversationTurn("", "Давай в слова?", proactive=True),
                ConversationTurn("Я болею", "Болезнь, пример ЗАКРЫТО-81."),
            ]
        )
        await repo.note_user_activity(7, NOW)
        assert await service.run_once() == 0
        now[0] += 60
        assert await service.run_once() == 0
        model.chat.assert_awaited_once()
        assert "ЗАКРЫТО-81" not in str(model.chat.await_args.kwargs)
        bot.send_message.assert_not_awaited()

    asyncio.run(run())


def test_complete_sentence_and_distinct_game_topics() -> None:
    assert complete_message("Первая мысль! " + "слово " * 53) == "Первая мысль!"
    assert complete_message("а" * 240) == "а" * 240
    history = (ConversationTurn("", "Давай в слова?", proactive=True),)
    assert not repeats_initiative("Сыграем в города?", history)
    assert not repeats_initiative(
        "Сыграем в слова?",
        (ConversationTurn("", "Давай в слова?", proactive=True, context_closed=True),),
    )
    assert repeats_initiative(
        "Хочешь придумать дракону имя?",
        (ConversationTurn("", "Давай придумаем имя дракону!", proactive=True),),
    )


@pytest.mark.parametrize(
    "message",
    [
        "Составь подробное меню на неделю с семью рецептами.",
        "Чего хотел? И переведи мне письмо.",
        "Помоги сварить рис, сколько воды?",
        "Расскажи о полёте на Луну.",
    ],
)
def test_new_request_has_no_limit_from_old_invitation(message: str) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        engine._user_states.get(7).history.append(
            ConversationTurn("", "Сыграем в слова?", proactive=True)
        )
        await engine.respond(7, message)
        data = model.chat.await_args.kwargs
        assert "Один-два коротких естественных предложения" not in data["system_prompt"]
        assert "Продолжение живого разговора" not in data["system_prompt"]
        assert any(t.proactive for t in data["history"])

    asyncio.run(run())


@pytest.mark.parametrize(
    "reply",
    [
        "Выбери два случайных цвета, я придумаю эмблему.",
        "Назови число от пяти до десяти!",
        "Скажи любое слово про космос.",
        "Выбери предмет на полке.",
    ],
)
def test_no_arbitrary_assignments_disguised_as_thought(
    tmp_path: Path, reply: str
) -> None:
    async def run() -> None:
        repo, _, _, _, bot, model, service = build(tmp_path, [NOW + 14400], reply)
        await repo.note_user_activity(7, NOW)
        assert not await service.run_once()
        model.chat.assert_awaited_once()
        bot.send_message.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize(
    "last",
    [
        None,
        ConversationTurn("", "Продолжим поход?", proactive=True),
        ConversationTurn("Проверяю звук", "Слышно."),
        ConversationTurn("Какой прогноз?", "*Поднимаю голову*"),
        ConversationTurn("*Поднимаю карту*", "Хорошо", context_closed=True),
    ],
)
def test_active_mode_alone_does_not_restart_scene(
    tmp_path: Path, last: ConversationTurn | None
) -> None:
    async def run() -> None:
        repo, _, _, states, bot, model, service = build(
            tmp_path, [NOW + 14400], "Пора вернуться в поход?"
        )
        state = states.get(7)
        state.roleplay_active = True
        if last:
            state.history.extend(
                [ConversationTurn("*Беру рюкзак*", "На улице светло."), last]
            )
        await repo.note_user_activity(7, NOW)
        assert not await service.run_once()
        model.chat.assert_not_awaited()
        bot.send_message.assert_not_awaited()
        assert state.roleplay_active

    asyncio.run(run())
