"""Ритм, поддержка и задача в длинных разговорах двух людей без внешней модели."""

import asyncio
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.conversation_focus import conversation_focus
from protogen_delta.core.user_state import ConversationTurn, UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.dialogue_quality import dialogue_cues
from protogen_delta.services.prompt_composer import PromptComposer


@pytest.mark.parametrize(
    "text",
    [
        "Просто выслушай, начальник весь день критикует мой отчёт.",
        "Начальник сегодня меня вымотал. "
        + "Я переделываю отчёт уже третий раз. " * 8
        + "Без советов, просто послушай.",
    ],
)
def test_long_request_and_continuation(text: str) -> None:
    history = [ConversationTurn(text, "Хреновый день, понимаю.")]
    assert conversation_focus(text) == "listen"
    for message in ["Начальник снова недоволен отчётом.", "И он опять повысил голос."]:
        assert conversation_focus(message, history) == "listen"
    for message in [
        "Что ты посоветуешь насчёт отчёта?",
        "Помоги выбрать фильм.",
        "А теперь давай о музыке.",
        "Мне нравится эта игра.",
        "Это хорошая музыка.",
    ]:
        assert conversation_focus(message, history) != "listen"


def test_no_advice_until_explicit_change() -> None:
    for text, expected in [
        ("Просто выслушай. Потом решим, как поступить.", "listen"),
        ("Просто выслушай. Хотя нет, посоветуй, как поступить.", "task"),
        ("Помоги с отчётом. Нет, просто выслушай.", "listen"),
    ]:
        assert conversation_focus(text) == expected
    assert "пока не просит решения" in " ".join(
        dialogue_cues("Просто выслушай", [], 42)
    )
    for turn in [
        ConversationTurn(
            "Без советов, начальник разозлил.", "Ответ", context_closed=True
        ),
        ConversationTurn("Без советов, начальник разозлил.", "Ответ", sender_id=43),
        ConversationTurn("Без советов, начальник разозлил.", "Ответ", proactive=True),
    ]:
        assert not conversation_focus("Начальник меня разозлил.", [turn], 42)


def test_openings_use_current_delivered_conversation() -> None:
    turns = [ConversationTurn("Я здесь", f"Ну вот опять этот {n}.") for n in range(5)]
    style = PromptComposer.recent_reply_style(turns, is_roleplay=False)
    assert "минимум трижды" in style
    turns.append(ConversationTurn("Закрыли", "Ладно", context_closed=True))
    turns.append(ConversationTurn("Привет", "Привет)"))
    assert "минимум трижды" not in PromptComposer.recent_reply_style(
        turns, is_roleplay=False
    )
    assert "Ну вот опять" not in PromptComposer.recent_reply_style(
        turns, is_roleplay=False
    )


@pytest.mark.parametrize("short_style", [False, True])
def test_hundred_turns_and_restart(tmp_path: Path, short_style: bool) -> None:
    async def run() -> None:
        engine, _, api, _, mood, *_ = _create_engine()
        now = 1_800_000_000.0

        def store() -> UserStateStore:
            return UserStateStore(
                persistence=UserStateRepository(tmp_path), wall_clock=lambda: now
            )

        engine._user_states = store()
        for i in range(100):
            message = (
                "ага)"
                if short_style
                else "Я прочитал ещё одну главу книги. Интересный выбор героя."
            )
            api.chat.return_value = (
                "Понимаю)" if short_style else "Понимаю, вот это интересно."
            )
            await engine.respond(42, message)
            await engine.respond(43, "Добрый день. Можно один вопрос?")
            now += 60
        api.chat.return_value = "Слушаю."
        await engine.respond(
            42, "Просто выслушай, начальник вымотал меня из-за отчёта."
        )
        now += 3600
        engine._user_states = store()
        mood.classify.return_value = "horny"
        await engine.respond(42, "И он опять вернул отчёт.")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert "пока не просит решения" in prompt
        assert (
            "Интенсивность флирта" not in prompt and "попроси погладить" not in prompt
        )
        await engine.respond(43, "А он опять вернул отчёт.")
        assert (
            "пока не просит решения" not in api.chat.await_args.kwargs["system_prompt"]
        )
        await engine.respond(42, "Что ты посоветуешь насчёт отчёта?")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert "Перейди к задаче" in prompt and "пока не просит решения" not in prompt
        await engine.respond(42, "Кстати, какую музыку ты любишь?")
        assert (
            "пока не просит решения" not in api.chat.await_args.kwargs["system_prompt"]
        )

    asyncio.run(run())
