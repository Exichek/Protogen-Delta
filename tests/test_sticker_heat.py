"""При росте шкалы чаще выбирается подходящая пара из набора."""

import asyncio
import json
from importlib.resources import files
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot

from protogen_delta.core.face_gifs import face_heat
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.stickers import (
    StickersRepository,
    parse_sticker_entries,
)
from protogen_delta.services.stickers import (
    ContextualStickerService,
    sticker_context_tags,
)


@pytest.mark.parametrize(
    ("text", "heat", "expected"),
    [
        ("*прижимаюсь к тебе*", (60, 80), "ur_my_pet"),
        ("*чмокаю тебя*", (60, 80), "kiss"),
        ("Хороший мальчик", (60, 80), "good_boy"),
        ("Продолжим", (60, 80), "want_you"),
        ("Продолжим", (15, 20), ""),
        ("Продолжим", (90, 90), ""),
        ("Продолжим", (90, 80), ""),
        ("Без стикеров, поцелуй", (60, 80), ""),
    ],
)
def test_rising_private_heat(
    tmp_path: Path, text: str, heat: tuple[int, int], expected: str
) -> None:
    raw = json.loads(
        files("protogen_delta.config")
        .joinpath("data/delta_stickers.json")
        .read_text("utf8")
    )
    repository = StickersRepository(tmp_path)
    entries = parse_sticker_entries(raw)
    repository.import_entries(entries)
    states = UserStateStore()
    state = states.get(42)
    state.content_mode = "adult"
    state.mood = "horny"
    state.roleplay_active = True
    bot = AsyncMock(spec=Bot)
    service = ContextualStickerService(
        bot,
        repository,
        states,
        random_value=lambda: 0.6,
        choose=lambda options: options[-1],
        clock=lambda: 1000,
    )

    async def send() -> bool:
        return await service.maybe_send(chat_id=42, user_id=42, context_text=text)

    async def run() -> None:
        token = face_heat.set(heat)
        try:
            assert not await send()
            assert await send() == bool(expected)
            if expected:
                assert not await send() and not await send() and not await send()
                selected = next(e for e in entries if e.name == expected)
                bot.send_sticker.assert_awaited_once_with(
                    chat_id=42, sticker=selected.file_id
                )
        finally:
            face_heat.reset(token)

    asyncio.run(run())


def test_heat_never_bypasses_rating_or_topic(tmp_path: Path) -> None:
    raw = json.loads(
        files("protogen_delta.config")
        .joinpath("data/delta_stickers.json")
        .read_text("utf8")
    )
    repo = StickersRepository(tmp_path)
    repo.import_entries(
        [e for e in parse_sticker_entries(raw) if e.name in {"suck1", "suck2"}]
    )
    states = UserStateStore()
    state = states.get(42)
    service = ContextualStickerService(
        AsyncMock(spec=Bot), repo, states, min_replies=1, chance=1
    )
    token = face_heat.set((80, 95))
    try:
        state.content_mode = "soft"
        assert not asyncio.run(
            service.maybe_send(chat_id=42, user_id=42, context_text="oral")
        )
        state.content_mode = "adult"
        assert not asyncio.run(
            service.maybe_send(chat_id=42, user_id=42, context_text="Сосед заходил")
        )
        assert "oral" not in sticker_context_tags("Соседка в сосновом лесу")
        assert asyncio.run(
            service.maybe_send(chat_id=42, user_id=42, context_text="oral")
        )
    finally:
        face_heat.reset(token)
