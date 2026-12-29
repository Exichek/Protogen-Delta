"""Явный род обращения сохраняется отдельно для собеседника и его персонажа."""

import asyncio
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
from test_miniapp import TOKEN, _signed_init_data

from protogen_delta.core.user_state import UserStateStore
from protogen_delta.miniapp.server import MiniAppServer
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.conversation_precision import (
    addressing_context,
    precision_context,
)


def test_gender_api_persistence_and_separate_rp_character(tmp_path: Path) -> None:
    async def run() -> None:
        states = UserStateStore(persistence=UserStateRepository(tmp_path))
        server = MiniAppServer(TOKEN, states)
        headers = {"X-Telegram-Init-Data": _signed_init_data()}
        async with TestClient(TestServer(server.application())) as client:
            response = await client.patch(
                "/api/profile",
                headers=headers,
                json={"user_gender": "male"},
            )
            assert response.status == 200
            assert (await response.json())["user_gender"] == "male"
            response = await client.patch(
                "/api/profile", headers=headers, json={"roleplay_user_gender": "female"}
            )
            assert response.status == 200
            assert (await response.json())["user_gender"] == "male"
            response = await client.patch(
                "/api/profile", headers=headers, json={"user_gender": None}
            )
            assert response.status == 400
        restored = UserStateStore(persistence=UserStateRepository(tmp_path))
        async with restored.use(42) as state:
            assert (
                state.user_gender == "male" and state.roleplay_user_gender == "female"
            )
            assert "в мужском роде" in addressing_context(state)
            state.roleplay_active = True
            assert "в женском роде" in addressing_context(state)
            assert "Дельта говорит о себе в мужском" in addressing_context(state)
        async with restored.use(43) as other:
            assert other.user_gender == ""

    asyncio.run(run())


def test_precision_preserves_custom_body_and_acknowledges_correction() -> None:
    default = precision_context("Поправка, мы стоим.", ())
    assert "коротко признай" in default and "Не называй их нанитными" in default
    assert "Сохраняй живую манеру" in default
    assert "Визор встроен в лицо" in default
    assert "Визор встроен" not in precision_context("Привет", (), custom=True)
    assert "У стандартного Дельты" not in precision_context("Привет", (), custom=True)
