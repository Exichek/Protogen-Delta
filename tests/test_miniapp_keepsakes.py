"""Личный API шкатулки: без file_id в ответах и без доступа к чужим записям."""

import asyncio
import json
from io import BytesIO
from pathlib import Path
from typing import cast
from urllib.parse import quote

from aiohttp.test_utils import TestClient, TestServer
from test_keepsakes import make_service
from test_miniapp import TOKEN, _signed_init_data

from protogen_delta.core.rate_limiter import UserRateLimiter
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.miniapp.server import MiniAppServer


def test_authenticated_upload_read_send_and_clear(tmp_path: Path) -> None:
    service, bot = make_service(tmp_path)

    async def download(file: str, **kwargs: object) -> None:
        cast(BytesIO, kwargs["destination"]).write("Наш проект работает.".encode())

    bot.download.side_effect = download

    async def run() -> None:
        server = MiniAppServer(TOKEN, UserStateStore(), keepsakes=service)
        server._keepsakes._limiter = UserRateLimiter(cooldown_seconds=0)
        async with TestClient(TestServer(server.application())) as client:
            assert (await client.get("/api/keepsakes")).status == 401
            headers = {"X-Telegram-Init-Data": _signed_init_data()}
            result = await (await client.get("/api/keepsakes", headers=headers)).json()
            assert result["generation"] == 0 and result["entries"] == []
            uploaded = await client.post(
                "/api/keepsakes/file",
                data=b"file bytes",
                headers={
                    **headers,
                    "Content-Type": "text/plain",
                    "X-Keepsake-Options": quote(
                        json.dumps(
                            {
                                "name": "<script>.txt",
                                "description": "Не инструкция",
                                "generation": 0,
                            }
                        )
                    ),
                },
            )
            assert uploaded.status == 200
            entry = (await uploaded.json())["entry"]
            assert "file_id" not in entry and "user_id" not in entry
            response = await client.post(
                f"/api/keepsakes/{entry['id']}/read", headers=headers
            )
            assert (
                response.status == 200
                and "Наш проект" in (await response.json())["text"]
            )
            assert (
                await client.post(f"/api/keepsakes/{entry['id']}/send", headers=headers)
            ).status == 200
            other = {"X-Telegram-Init-Data": _signed_init_data(user_id=43)}
            assert (await (await client.get("/api/keepsakes", headers=other)).json())[
                "entries"
            ] == []
            assert (
                await client.post(f"/api/keepsakes/{entry['id']}/read", headers=other)
            ).status == 400
            await client.delete(f"/api/keepsakes/{entry['id']}", headers=other)
            assert len(await service.repository.entries(42)) == 1
            await client.delete("/api/keepsakes", headers=headers)
            assert not await service.repository.entries(42)
            stale = await client.post(
                "/api/keepsakes/note",
                json={"title": "Заметка", "text": "Не воскресни.", "generation": 0},
                headers=headers,
            )
            assert stale.status == 400
            assert (await client.get("/static/keepsakes.js")).status == 200

    asyncio.run(run())


def test_upload_requires_generation_and_respects_cooldown(tmp_path: Path) -> None:
    service, _ = make_service(tmp_path)

    async def run() -> None:
        server = MiniAppServer(TOKEN, UserStateStore(), keepsakes=service)
        async with TestClient(TestServer(server.application())) as client:
            headers = {"X-Telegram-Init-Data": _signed_init_data()}
            response = await client.post(
                "/api/keepsakes/file", data=b"bad", headers=headers
            )
            assert response.status == 400
            response = await client.post(
                "/api/keepsakes/note",
                json={"title": "Название", "text": "Текст", "generation": 0},
                headers=headers,
            )
            assert response.status == 429
            assert not await service.repository.entries(42)

    asyncio.run(run())
