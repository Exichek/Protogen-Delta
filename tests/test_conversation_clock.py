"""Время сообщений Telegram остаётся доступным после перезапуска."""

import asyncio
from datetime import datetime
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.reply_capture import ReplySource, current_reply_sources
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.conversation_clock import ConversationClockRepository
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.conversation_timing import conversation_timing_context

AT = datetime.fromisoformat("2026-12-29T14:08:00+03:00").timestamp()
ASK = "Ты как там? Сколько меня не было? :D"


def test_real_telegram_time_in_model_context(tmp_path: Path) -> None:
    async def run() -> None:
        db = UserStateRepository(tmp_path)
        for text, at in [("Я отдыхать", AT), (ASK, AT + 18120)]:
            engine, _, api, *_ = _create_engine()
            engine._user_states = UserStateStore(
                persistence=db, wall_clock=lambda: at + 27
            )
            engine._conversation_clock = ConversationClockRepository(tmp_path)
            token = current_reply_sources.set(
                (ReplySource(text, text, True, True, received_at=at),)
            )
            try:
                await engine.respond(7, text)
            finally:
                current_reply_sources.reset(token)
            prompt = api.chat.await_args.kwargs["system_prompt"]
            if text == ASK:
                assert "14:08:00" in prompt and "19:10:00" in prompt
                assert '"часов": 5, "минут": 2' in prompt
            else:
                assert "пауза, секунд" not in prompt
        loaded = await db.load(7)
        assert loaded and loaded.history and loaded.history[-1].user_at == AT + 18120
        assert loaded.history[-1].reply_at == AT + 18147

    asyncio.run(run())


def test_overnight_and_isolation_and_reset(tmp_path: Path) -> None:
    async def run() -> None:
        clock = ConversationClockRepository(tmp_path)
        first = await clock.receive(7, None, AT)
        assert "Не угадывай" in conversation_timing_context([ASK], first)
        assert not (await clock.receive(8, None, AT)).previous_user_at
        assert not (await clock.receive(7, -100, AT)).previous_user_at
        timing = await clock.receive(7, None, AT + 90060)
        assert '"суток": 1, "часов": 1, "минут": 1' in conversation_timing_context(
            ["скок меня не было?"], timing
        )
        older = await clock.receive(7, None, AT - 10)
        assert "Не угадывай" in conversation_timing_context([ASK], older)
        assert (await clock.receive(7, None, AT + 90061)).previous_user_at == AT + 90060
        assert not conversation_timing_context(
            ["сколько времени готовить суп?"], timing
        )
        with pytest.raises(ValueError):
            await clock.receive(7, None, float("inf"))
        db = UserStateRepository(tmp_path)
        await db.delete((-100, 7))
        assert not (await clock.receive(7, -100, AT)).previous_user_at
        await db.delete(7)
        assert not (await clock.receive(7, None, AT)).previous_user_at

    asyncio.run(run())
