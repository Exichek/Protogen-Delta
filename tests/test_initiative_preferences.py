"""Пожелания из личного диалога действуют для текста и стикеров без вызовов API."""

import asyncio
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiogram.types import Chat, Message, MessageEntity, MessageOriginUser, User
from test_lively_initiative import build

from protogen_delta.core.initiative_followup import MSK
from protogen_delta.core.initiative_preferences import preferences
from protogen_delta.core.input_operations import InputOperations
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.handlers.proactive_activity import ProactiveIncomingMiddleware
from protogen_delta.repositories.memories import MemoriesRepository

NOW = datetime(2026, 12, 23, 12, tzinfo=MSK).timestamp()


async def receive(
    repo: MemoriesRepository,
    states: UserStateStore,
    text: str,
    now: float = NOW,
    *,
    forwarded: bool = False,
    quoted: bool = False,
) -> None:
    user = User(id=7, is_bot=False, first_name="Тест")
    date = datetime.fromtimestamp(now, MSK)
    message = Message(
        message_id=1,
        date=date,
        chat=Chat(id=7, type="private"),
        from_user=user,
        text=text,
        forward_origin=(
            MessageOriginUser(date=date, sender_user=user) if forwarded else None
        ),
        entities=(
            [MessageEntity(type="blockquote", offset=0, length=len(text))]
            if quoted
            else None
        ),
    )
    middleware = ProactiveIncomingMiddleware(
        repo, states, InputOperations(), clock=lambda: now
    )
    await middleware(AsyncMock(), message, {})


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("Дельта, не пиши мне до завтра!", 43200),
        ("Не пиши мне до 15:30", 12600),
        ("До завтра не пиши мне", 43200),
        ("Не пиши, пожалуйста, до завтра", 43200),
        ("Не беспокой меня до 09:00", 75600),
        ("Не пиши до утра", 75600),
        ("Пожалуйста, не пиши на два часа", 7200),
        ("не отвлекай на 15 минут", 900),
        ("Не пиши на час", 3600),
    ],
)
def test_pause_duration(text: str, seconds: int) -> None:
    assert preferences(text, NOW).pause_until == NOW + seconds


@pytest.mark.parametrize(
    "text",
    [
        "«Не пиши мне до завтра»",
        "Он просил не писать",
        "> не пиши до завтра",
        "/ask не пиши до завтра",
        "Не пиши мне код",
        "*не пиши до завтра*",
        "Не пиши до 37:00",
        "Как сказать «без игр»?",
    ],
)
def test_ignore_other_meanings(text: str) -> None:
    policy = preferences(text, NOW)
    assert policy.pause_until is None and policy.games == "neutral"


@pytest.mark.parametrize("sticker", [False, True])
def test_real_incoming_pause_survives_restart_and_does_not_override_off(
    tmp_path: Path, sticker: bool
) -> None:
    async def run() -> None:
        now = [NOW + 14400]
        repo, _, _, states, *_ = build(tmp_path, now, stickers=sticker)
        await receive(repo, states, "Не пиши мне до завтра.")
        await receive(repo, states, "Спасибо", NOW + 1)
        repo, _, _, states, bot, model, service = build(tmp_path, now, stickers=sticker)
        assert not await service.run_once()
        model.chat.assert_not_awaited()
        bot.send_message.assert_not_awaited()
        assert not await repo.is_due(
            7, now=now[0], idle_seconds=5400, cooldown_seconds=72000
        )
        now[0] += 86400
        assert await service.run_once() == 1
        assert model.chat.await_count == int(not sticker)
        await repo.set_proactive(7, False, now[0])
        await receive(repo, states, "Можешь снова писать", now[0] + 1)
        assert not await repo.proactive_enabled(7)
        now[0] += 86400
        assert not await service.run_once()

    asyncio.run(run())


def test_settings_are_scoped_and_ignore_forwarded_text(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        states = UserStateStore()
        await receive(repo, states, "Не пиши мне", forwarded=True)
        await receive(repo, states, "Не пиши мне", quoted=True)
        assert not (await repo.initiative_preferences(7)).pause_until
        await receive(repo, states, "Давай без игр, у меня совещание.")
        await repo.note_user_activity(7, NOW + 1)
        prefs = await repo.initiative_preferences(7)
        assert prefs.games == "avoid" and prefs.wait_for_user
        assert not await repo.is_due(
            7, now=NOW + 14400, idle_seconds=5400, cooldown_seconds=72000
        )
        await receive(repo, states, "Я вернулся", NOW + 10)
        prefs = await MemoriesRepository(tmp_path).initiative_preferences(7)
        assert prefs.games == "avoid" and not prefs.wait_for_user
        assert (await repo.initiative_preferences(8)).games == "neutral"
        await receive(repo, states, "Хочу поиграть в слова.", NOW + 20)
        assert (await repo.initiative_preferences(7)).games == "invite"
        await receive(repo, states, "Не пиши мне", NOW + 30)
        assert (await repo.initiative_preferences(7)).pause_until == -1
        await repo.set_proactive(7, True, NOW + 40)
        assert not (await repo.initiative_preferences(7)).pause_until
        await receive(repo, states, "Без игр", NOW + 50)
        await repo.delete_user(7)
        assert (await repo.initiative_preferences(7)).games == "neutral"

    asyncio.run(run())


def test_pause_during_generation_cancels_delivery(tmp_path: Path) -> None:
    async def run() -> None:
        now = [NOW + 14400]
        repo, _, _, states, bot, model, service = build(tmp_path, now)
        await repo.note_user_activity(7, NOW)

        async def generating(**_: object) -> str:
            await receive(repo, states, "Не пиши до завтра", now[0])
            return "Как дела?"

        model.chat.side_effect = generating
        assert await service.run_once() == 0
        model.chat.assert_awaited_once()
        bot.send_message.assert_not_awaited()

    asyncio.run(run())
