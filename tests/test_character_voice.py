"""Плеер получает настоящий MP3, включая запросы диапазонов Telegram WebView."""

import asyncio
from importlib.resources import files

from aiohttp.test_utils import TestClient, TestServer

from protogen_delta.core.user_state import UserStateStore
from protogen_delta.miniapp.server import MiniAppServer


def test_greeting_supports_mobile_playback() -> None:
    async def run() -> None:
        asset = (
            files("protogen_delta.miniapp.static")
            .joinpath("delta-hello.mp3")
            .read_bytes()
        )
        async with TestClient(
            TestServer(MiniAppServer("test", UserStateStore()).application())
        ) as client:
            response = await client.get(
                "/static/delta-hello.mp3", headers={"Range": "bytes=0-63"}
            )
            assert response.status == 206 and response.content_type == "audio/mpeg"
            assert response.headers["Content-Range"] == f"bytes 0-63/{len(asset)}"
            assert await response.read() == asset[:64]
            full = await client.get("/static/delta-hello.mp3")
            assert await full.read() == asset and len(asset) > 1024

    asyncio.run(run())
