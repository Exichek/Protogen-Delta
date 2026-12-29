"""Отдельная шкала возбуждения не меняет основное настроение пользователя."""

import asyncio
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp.test_utils import TestClient, TestServer
from test_miniapp import TOKEN, _signed_init_data

from protogen_delta.core.user_state import ContentMode, UserStateStore
from protogen_delta.miniapp.server import MiniAppServer
from protogen_delta.services.memory import MemoryService


@pytest.mark.parametrize(
    ("mode", "restricted", "expected"),
    [
        ("adult", False, 62),
        ("soft", False, None),
        ("unselected", False, None),
        ("adult", True, None),
    ],
)
def test_arousal_is_separate_and_gated(
    mode: ContentMode, restricted: bool, expected: int | None
) -> None:
    async def scenario() -> None:
        states = UserStateStore(wall_clock=lambda: 10000)
        state = states.get(42)
        state.content_mode = mode
        state.age_restricted = restricted
        state.emotions.arousal = 0.624
        state.emotions.memory.curiosity = 0.35
        memory = Mock(spec=MemoryService)
        memory.decisions = AsyncMock(return_value={})
        app = MiniAppServer(
            TOKEN, states, memory=cast(MemoryService, memory)
        ).application()
        headers = {"X-Telegram-Init-Data": _signed_init_data()}
        async with TestClient(TestServer(app)) as client:
            profile = await (await client.get("/api/profile", headers=headers)).json()
            payload = await (await client.get("/api/memory", headers=headers)).json()
            assert profile["arousal"] == payload["arousal"] == expected
            assert profile["dominant_emotion"] == "интерес"
            assert not profile["flushed_face"] and not payload["flushed_face"]
            state.emotions.arousal = 1.0
            state.mood = "horny"
            updated = await (await client.get("/api/profile", headers=headers)).json()
            assert updated["flushed_face"] == (expected is not None)
            state.mood = "neutral"
            plain = await (await client.get("/api/memory", headers=headers)).json()
            assert not plain["flushed_face"]
            assert payload["levels"]["интерес"] == 35
            assert "возбуждение" not in payload["levels"]
            other = await (
                await client.get(
                    "/api/memory",
                    headers={"X-Telegram-Init-Data": _signed_init_data(user_id=99)},
                )
            ).json()
            assert other["arousal"] is None
            assert (await client.get("/api/memory")).status == 401

    asyncio.run(scenario())
