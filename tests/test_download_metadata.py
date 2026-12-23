"""Длительность, размер кадра и превью доходят до обеих отправок Telegram."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram.types import Message
from PIL import Image
from test_download_video_format import _video

from protogen_delta.handlers.download import create_download_router
from protogen_delta.miniapp.tools import MiniAppTools
from protogen_delta.services.media_download import MediaDownloader, MediaDownloadError
from protogen_delta.services.media_download_worker import prepare_upload


def test_real_metadata_and_thumbnail_reach_command_and_miniapp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = MediaDownloader()
    delivered = []

    async def download(url: str, directory: Path) -> None:
        _video(directory / "video.mp4")
        prepare_upload(directory)
        (directory / "result.json").write_text('{"title":"Synthetic"}', "utf-8")

    async def capture(file: Any, **kwargs: Any) -> None:
        assert kwargs["duration"] == 1
        assert (kwargs["width"], kwargs["height"]) == (64, 48)
        assert kwargs["supports_streaming"] is True
        assert Path(file.path).is_file()
        thumbnail = Path(kwargs["thumbnail"].path)
        assert 0 < thumbnail.stat().st_size < 200_000
        with Image.open(thumbnail) as image:
            assert image.format == "JPEG"
            assert max(image.size) <= 320
        delivered.append((Path(file.path), thumbnail))

    async def send(user_id: int, file: Any, **kwargs: Any) -> None:
        assert user_id == 42
        await capture(file, **kwargs)

    monkeypatch.setattr(service, "_run", download)
    message = Mock(
        spec=Message,
        text="/download https://www.instagram.com/reel/C68VMoiIvQT/",
        from_user=SimpleNamespace(id=42),
        answer_video=AsyncMock(side_effect=capture),
    )
    bot = AsyncMock()
    bot.send_video.side_effect = send

    async def scenario() -> None:
        await create_download_router(service).message.handlers[0].callback(message)
        await MiniAppTools(bot, service).download(
            42, "https://www.instagram.com/reel/C68VMoiIvQT/"
        )

    asyncio.run(scenario())
    assert len(delivered) == 2
    assert all(not path.exists() for pair in delivered for path in pair)


@pytest.mark.parametrize(
    "upload,thumbnail",
    [
        ([], None),
        ({"duration": True}, None),
        ({"duration": 0}, None),
        ({"duration": 1201}, None),
        ({"width": 4097}, None),
        ({"height": -1}, None),
        ({}, "empty"),
        ({}, "large"),
        ({}, "directory"),
    ],
)
def test_invalid_worker_metadata_is_not_sent(
    monkeypatch: pytest.MonkeyPatch, upload: Any, thumbnail: str | None
) -> None:
    service = MediaDownloader()

    async def download(url: str, directory: Path) -> None:
        (directory / "video.mp4").write_bytes(b"video")
        (directory / "result.json").write_text('{"title":"Synthetic"}', "utf-8")
        (directory / "upload.json").write_text(json.dumps(upload), "utf-8")
        path = directory / "thumbnail.jpg"
        if thumbnail == "directory":
            path.mkdir()
        elif thumbnail:
            path.write_bytes(b"x" * (200_000 if thumbnail == "large" else 0))

    monkeypatch.setattr(service, "_run", download)

    async def scenario() -> None:
        with pytest.raises(MediaDownloadError, match="видеоформат"):
            async with service.download("https://instagram.com/reel/Synthetic/"):
                pytest.fail("Invalid metadata reached the caller")

    asyncio.run(scenario())


def test_downloader_reports_busy_and_recovers_after_a_slot_is_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = MediaDownloader()
    url = "https://instagram.com/reel/Synthetic/"

    async def download(url: str, directory: Path) -> None:
        (directory / "video.mp4").write_bytes(b"video")
        (directory / "result.json").write_text('{"title":"Test"}', "utf-8")

    monkeypatch.setattr(service, "_run", download)

    async def scenario() -> None:
        async with service.download(url):
            async with service.download(url):
                with pytest.raises(MediaDownloadError, match="занят"):
                    async with asyncio.timeout(1), service.download(url):
                        pytest.fail("Запущена третья одновременная загрузка")
            async with service.download(url) as media:
                assert media.title == "Test"

    asyncio.run(scenario())
