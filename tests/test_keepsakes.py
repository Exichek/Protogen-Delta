"""Шкатулка: Telegram-оригиналы, изоляция, квоты и очистка во время загрузки."""

import asyncio
import json
from collections.abc import Collection
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.types import Chat, Document, Message
from test_response_engine import _create_engine

from protogen_delta.core.keepsakes import (
    KeepsakeAttachment,
    keepsake_attachment,
    keepsake_owner,
    keepsake_scope,
)
from protogen_delta.core.reply_capture import ReplySource, current_reply_sources
from protogen_delta.repositories.keepsakes import MAX_KEEPSAKES, KeepsakesRepository
from protogen_delta.services.blocking_work import BlockingWorkPool
from protogen_delta.services.keepsakes import MAX_KEEPSAKE_BYTES, KeepsakeService
from protogen_delta.services.tools import ToolExecutor, default_registry


def make_service(tmp_path: Path) -> tuple[KeepsakeService, AsyncMock]:
    bot = AsyncMock(spec=Bot)
    bot.send_document.return_value = Message(
        message_id=7,
        date=datetime.now(),
        chat=Chat(id=42, type="private"),
        document=Document(
            file_id="private-telegram-file-id",
            file_unique_id="unique",
            file_name="note.txt",
            file_size=20,
        ),
    )
    return (
        KeepsakeService(
            cast(Bot, bot), KeepsakesRepository(tmp_path), BlockingWorkPool()
        ),
        bot,
    )


@pytest.mark.parametrize("scope", ["private", "group", "no_facts", "forwarded"])
def test_engine_grants_tools_only_in_personal_controlled_reply(
    tmp_path: Path, scope: str
) -> None:
    engine, _, model, *_ = _create_engine()
    service, _ = make_service(tmp_path)
    engine._keepsakes = service
    message = "Посмотри, что есть в шкатулке"
    token = current_reply_sources.set(
        (ReplySource(message, message, False, False),) if scope == "forwarded" else None
    )

    async def chat(**kwargs: object) -> str:
        assert keepsake_owner.get() == (42 if scope == "private" else None)
        assert ("list_keepsakes" in cast(Collection[str], kwargs["tool_names"])) is (
            scope == "private"
        )
        return "Ответ"

    model.chat.side_effect = chat
    try:
        asyncio.run(
            engine.respond(
                42,
                message,
                chat_id=-100 if scope == "group" else None,
                use_personal_facts=scope != "no_facts",
            )
        )
        model.chat.assert_awaited_once()
        assert keepsake_owner.get() is None
    finally:
        current_reply_sources.reset(token)


def test_upload_stores_only_metadata_and_restart_keeps_catalog(tmp_path: Path) -> None:
    service, bot = make_service(tmp_path)

    async def run() -> None:
        entry = await service.upload(
            42,
            b"ORIGINAL_CONTENT_NOT_IN_DATABASE",
            "../../name.exe",
            "application/octet-stream",
            "Описание",
            0,
        )
        assert entry.name == "name.exe"
        assert bot.send_document.await_count == 1
        restored, _ = make_service(tmp_path)
        data = await restored.catalog(42)
        assert len(data["entries"]) == 1 and not (await restored.catalog(43))["entries"]
        assert (
            "file_id" not in data["entries"][0] and "user_id" not in data["entries"][0]
        )
        with pytest.raises(ValueError):
            await restored.repository.get(43, entry.id)
        await restored.send(42, entry.id)

    asyncio.run(run())
    assert sorted(p.name for p in tmp_path.iterdir()) == ["memories.db"]
    assert (
        b"ORIGINAL_CONTENT_NOT_IN_DATABASE"
        not in (tmp_path / "memories.db").read_bytes()
    )


def test_clear_cannot_be_undone_by_an_inflight_upload(tmp_path: Path) -> None:
    service, bot = make_service(tmp_path)
    started, release = asyncio.Event(), asyncio.Event()
    result = cast(Message, bot.send_document.return_value)

    async def delayed(*args: object, **kwargs: object) -> Message:
        started.set()
        await release.wait()
        return result

    bot.send_document.side_effect = delayed

    async def run() -> None:
        task = asyncio.create_task(
            service.upload(42, b"payload", "note.txt", "text/plain", "", 0)
        )
        await started.wait()
        await service.clear(42)
        release.set()
        with pytest.raises(ValueError, match="очищена"):
            await task
        assert not await service.repository.entries(42)
        assert await service.repository.generation(42) == 1
        bot.delete_message.assert_awaited_once_with(42, 7)

    asyncio.run(run())


def test_owner_scope_limits_auto_notes_and_large_tool_arguments(tmp_path: Path) -> None:
    service, bot = make_service(tmp_path)
    executor = ToolExecutor(default_registry(keepsakes=service))

    async def run() -> None:
        result = json.loads(await executor.execute("list_keepsakes", "{}"))
        assert not result["ok"]
        with keepsake_scope(42, generation=0, requested=True):
            result = json.loads(
                await executor.execute(
                    "save_keepsake_note",
                    json.dumps(
                        {"title": "Наш проект", "text": "Полезная заметка. " * 200}
                    ),
                )
            )
            assert result["ok"] and result["data"]["saved"]
            with pytest.raises(ValueError):
                await service.note_tool(
                    {"title": "Вторая", "text": "Не нужно сохранять всё подряд."}
                )
        assert keepsake_owner.get() is None
        with keepsake_scope(43):
            assert (await service.list_tool({}))["total"] == 0
        with keepsake_scope(42):
            entry = (await service.list_tool({}))["entries"][0]
            with pytest.raises(ValueError):
                await service.send_tool({"id": entry["id"]})
        with keepsake_scope(42, delivery=True):
            await service.send_tool({"id": entry["id"]})
            with pytest.raises(ValueError):
                await service.send_tool({"id": entry["id"]})

    asyncio.run(run())


def test_current_file_is_scoped_and_not_downloaded_when_saved(tmp_path: Path) -> None:
    service, bot = make_service(tmp_path)
    token = keepsake_attachment.set(
        KeepsakeAttachment(
            42, "document-id", "unique", "archive.zip", "application/zip", 100
        )
    )

    async def run() -> None:
        with keepsake_scope(43, requested=True):
            with pytest.raises(ValueError):
                await service.attachment_tool({})
        with keepsake_scope(42, requested=True, generation=0):
            result = await service.attachment_tool({"description": "Файлы проекта"})
            assert result["saved"]
        with keepsake_scope(42, single_source=False):
            with pytest.raises(ValueError):
                await service.attachment_tool({})
        assert len(await service.repository.entries(42)) == 1
        bot.download.assert_not_awaited()
        bot.send_document.assert_not_awaited()

    try:
        asyncio.run(run())
    finally:
        keepsake_attachment.reset(token)


def test_read_downloads_on_demand_and_marks_unsupported_data(tmp_path: Path) -> None:
    service, bot = make_service(tmp_path)

    async def download(file: str, **kwargs: object) -> None:
        cast(BytesIO, kwargs["destination"]).write(
            b"\n".join(str(i).encode() for i in range(150))
        )

    bot.download.side_effect = download

    async def run() -> None:
        text = await service.repository.add(
            42, "text", "text.txt", "text/plain", 100, "", "user", "document", 1, 0
        )
        binary = await service.repository.add(
            42,
            "binary",
            "data.exe",
            "application/octet-stream",
            100,
            "",
            "user",
            "document",
            2,
            0,
        )
        with keepsake_scope(42):
            result = await service.read_tool({"id": text.id, "start": "81"})
            assert result["readable"] and result["text"].startswith("81: 80")
            result = await service.read_tool({"id": binary.id})
            assert not result["readable"] and "не прочитано" in result["notice"]
        await service.clear(42)
        with keepsake_scope(42, generation=0, requested=True):
            with pytest.raises(ValueError):
                await service.note_tool(
                    {"title": "Старый ход", "text": "Не должен воскресить каталог."}
                )

    asyncio.run(run())


def test_catalog_capacity_is_enforced_by_database(tmp_path: Path) -> None:
    repo = KeepsakesRepository(tmp_path)

    async def add(index: int) -> bool:
        try:
            await repo.add(
                42,
                str(index),
                str(index),
                "text/plain",
                1,
                "",
                "user",
                "document",
                index,
                0,
            )
            return True
        except ValueError:
            return False

    async def run() -> None:
        for i in range(MAX_KEEPSAKES):
            assert await add(i)
        assert not await add(MAX_KEEPSAKES)
        assert len(await repo.entries(42)) == MAX_KEEPSAKES
        await repo.delete(43)
        assert len(await repo.entries(42)) == MAX_KEEPSAKES

    asyncio.run(run())


def test_read_continues_inside_a_long_line(tmp_path: Path) -> None:
    service, bot = make_service(tmp_path)
    original = "т" * 9000 + "конец"

    async def download(file: str, **kwargs: object) -> None:
        cast(BytesIO, kwargs["destination"]).write(original.encode("utf-8"))

    bot.download.side_effect = download

    async def run() -> None:
        entry = await service.repository.add(
            42, "long", "long.txt", "text/plain", 18010, "", "user", "document", 1, 0
        )
        with keepsake_scope(42):
            first = await service.read_tool({"id": entry.id})
            assert first["next_offset"] == 6500 and not first["complete"]
            last = await service.read_tool(
                {"id": entry.id, "offset": str(first["next_offset"])}
            )
            assert last["complete"] and last["next_offset"] is None
            assert first["text"][3:] + last["text"][3:] == original

    asyncio.run(run())


def test_oversize_upload_is_rejected_before_telegram(tmp_path: Path) -> None:
    service, bot = make_service(tmp_path)

    async def run() -> None:
        with pytest.raises(ValueError):
            await service.upload(
                42, b"x" * (MAX_KEEPSAKE_BYTES + 1), "big.bin", "", "", 0
            )

    asyncio.run(run())
    bot.send_document.assert_not_awaited()
