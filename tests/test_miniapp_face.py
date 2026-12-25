"""Публичные ресурсы головы не открывают остальные файлы пакета."""

import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from protogen_delta.core.user_state import UserStateStore
from protogen_delta.miniapp.server import MiniAppServer


@pytest.mark.parametrize(
    ("name", "content_type"),
    [
        ("delta-face.js", "application/javascript"),
        ("delta-face.css", "text/css"),
        ("delta-face-head.webp", "image/webp"),
        ("delta-face-paws.webp", "image/webp"),
    ],
)
def test_face_assets_are_served_without_profile_access(
    name: str, content_type: str
) -> None:
    """Мимика загружается до авторизации, пользовательские данные — нет."""

    async def scenario() -> None:
        app = MiniAppServer("synthetic", UserStateStore()).application()
        async with TestClient(TestServer(app)) as client:
            asset = await client.get(f"/static/{name}")
            assert asset.status == 200
            assert asset.content_type == content_type
            assert asset.headers["X-Content-Type-Options"] == "nosniff"
            assert len(await asset.read()) > 100
            assert (await client.get("/api/profile")).status == 401
            assert (await client.get("/static/delta-face.py")).status == 404
            assert (await client.get("/static/server.py")).status == 404

    asyncio.run(scenario())
