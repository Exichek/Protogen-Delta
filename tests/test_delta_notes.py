"""Собственные заметки сохраняются, изолированы и не воскресают после очистки."""

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest
from aiohttp.test_utils import TestClient, TestServer
from test_miniapp import TOKEN, _signed_init_data
from test_response_engine import _create_engine

from protogen_delta.backup_snapshot import create_online_snapshot, restore_snapshot
from protogen_delta.core.delta_notes import notes_owner, notes_scope
from protogen_delta.core.reply_capture import ReplySource, current_reply_sources
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.miniapp.server import MiniAppServer
from protogen_delta.repositories.delta_notes import (
    MAX_DELTA_NOTES,
    DeltaNotesRepository,
)
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.tools import ToolExecutor, default_registry


def test_model_can_save_find_read_and_update_one_note_per_turn(tmp_path: Path) -> None:
    service = DeltaNotesService(DeltaNotesRepository(tmp_path), clock=lambda: 100)
    executor = ToolExecutor(default_registry(delta_notes=service))

    async def run() -> None:
        with pytest.raises(ValueError):
            await service.list_tool({})
        with notes_scope(42, 0):
            result = json.loads(
                await executor.execute(
                    "save_delta_note", json.dumps({"title": "Идея", "text": "я" * 2000})
                )
            )
            assert result["ok"] and result["data"]["saved"]
            note_id = result["data"]["note"]["id"]
            with pytest.raises(ValueError):
                await service.save_tool({"title": "Ещё", "text": "Вторая за ход"})
        assert notes_owner.get() is None
        restored = DeltaNotesService(DeltaNotesRepository(tmp_path), clock=lambda: 200)
        with notes_scope(42):
            assert (await restored.list_tool({"query": "Идея"}))["total"] == 1
            assert (await restored.read_tool({"id": note_id}))["note"][
                "text"
            ] == "я" * 2000
            saved = await restored.save_tool(
                {"id": note_id, "title": "Уточнение", "text": "Новый вывод"}
            )
            assert (
                saved["note"]["created_at"] == 100
                and saved["note"]["updated_at"] == 200
            )
        with notes_scope(43):
            assert not (await restored.list_tool({}))["entries"]
            with pytest.raises(ValueError):
                await restored.read_tool({"id": note_id})
            with pytest.raises(ValueError):
                await restored.save_tool(
                    {"id": note_id, "title": "Чужая", "text": "Нет"}
                )
        assert "Новый вывод" in await restored.context(42)
        assert await restored.context(43) == ""
        with notes_scope(42):
            duplicate = await restored.save_tool(
                {"title": "Повтор", "text": "Новый вывод"}
            )
            assert duplicate["note"]["id"] == note_id
        assert len((await restored.catalog(42))["entries"]) == 1

    asyncio.run(run())
    assert sorted(p.name for p in tmp_path.iterdir()) == ["delta_notes.db"]


def test_capacity_and_generation_are_enforced_by_database(tmp_path: Path) -> None:
    repo = DeltaNotesRepository(tmp_path)

    async def run() -> None:
        for i in range(MAX_DELTA_NOTES):
            await repo.save(42, str(i), f"Вывод {i}", "conversation", "", i, 0)
        with pytest.raises(ValueError, match="100"):
            await repo.save(
                42, "Лишняя", "Не должна сохраниться", "conversation", "", 101, 0
            )
        first = (await repo.entries(42))[0]
        await repo.save(
            42, "Уточнил", "Обновлённый вывод", "conversation", "", 102, 0, first.id
        )
        await repo.delete(43, first.id)
        assert len(await repo.entries(42)) == MAX_DELTA_NOTES
        await repo.delete(42, first.id)
        with pytest.raises(ValueError, match="изменилась"):
            await repo.save(
                42, "Старый ход", "Не возвращать", "conversation", "", 103, 0
            )
        assert len(await repo.entries(42)) == MAX_DELTA_NOTES - 1
        await repo.delete(42)
        assert not await repo.entries(42)
        assert await repo.generation(42) == 2
        with pytest.raises(ValueError):
            await repo.save(42, "", "Текст", "conversation", "", 104, 2)
        with pytest.raises(ValueError):
            await repo.save(42, "Имя", "Текст", "unknown", "", 104, 2)
        with notes_scope(42), pytest.raises(ValueError):
            await DeltaNotesService(repo).list_tool({"offset": "-1"})

    asyncio.run(run())


def test_notebook_api_is_private_and_can_clear_without_touching_other_owners(
    tmp_path: Path,
) -> None:
    service = DeltaNotesService(DeltaNotesRepository(tmp_path))

    async def run() -> None:
        note = await service.repository.save(
            42, "<script>", "Текст", "reading", "project/docs/source-map.md", 1, 0
        )
        server = MiniAppServer(TOKEN, UserStateStore(), delta_notes=service)
        async with TestClient(TestServer(server.application())) as client:
            assert (await client.get("/api/delta-notes")).status == 401
            headers = {"X-Telegram-Init-Data": _signed_init_data()}
            other = {"X-Telegram-Init-Data": _signed_init_data(user_id=43)}
            response = await client.get("/api/delta-notes", headers=headers)
            assert response.headers["Cache-Control"] == "no-store"
            data = await response.json()
            assert len(data["entries"]) == 1 and "user_id" not in data["entries"][0]
            assert not (
                await (await client.get("/api/delta-notes", headers=other)).json()
            )["entries"]
            url = "/api/delta-notes/" + note.id
            assert (await client.put(url + "/hide")).status == 401
            await client.put(url + "/hide", headers=other)
            assert await service.repository.get(42, note.id)
            data = await (await client.put(url + "/hide", headers=headers)).json()
            assert data["entries"][0][
                "hidden"
            ] and not await service.repository.entries(42)
            await client.put(url + "/show", headers=headers)
            await client.delete("/api/delta-notes/" + note.id, headers=other)
            assert await service.repository.get(42, note.id)
            assert (
                await client.delete("/api/delta-notes/" + note.id, headers=headers)
            ).status == 200
            assert not await service.repository.entries(42)
            assert (
                await client.delete("/api/delta-notes", headers=headers)
            ).status == 200
            asset = await client.get("/static/delta-notes.js")
            assert (
                asset.status == 200
                and asset.headers["X-Content-Type-Options"] == "nosniff"
            )
        unavailable = MiniAppServer(TOKEN, UserStateStore())
        async with TestClient(TestServer(unavailable.application())) as client:
            assert (await client.get("/api/delta-notes", headers=headers)).status == 503

    asyncio.run(run())


@pytest.mark.parametrize(
    "scope", ["private", "other", "group", "forwarded", "no_facts", "rp"]
)
def test_engine_keeps_notes_in_own_private_context(tmp_path: Path, scope: str) -> None:
    engine, _, model, *_ = _create_engine()
    notes = DeltaNotesService(DeltaNotesRepository(tmp_path))
    engine._delta_notes = notes
    user = 43 if scope == "other" else 42
    text = "Что ты себе записал?"
    token = current_reply_sources.set(
        (ReplySource(text, text, False, False),) if scope == "forwarded" else None
    )

    async def chat(**kwargs: object) -> str:
        permitted = scope in {"private", "other"}
        assert notes_owner.get() == (user if permitted else None)
        assert ("PRIVATE_NOTE_42" in str(kwargs["system_prompt"])) is (
            scope == "private"
        )
        return "Ответ"

    model.chat.side_effect = chat

    async def run() -> None:
        await notes.repository.save(
            42, "Идея", "PRIVATE_NOTE_42", "conversation", "", 1, 0
        )
        if scope == "rp":
            engine._user_states.get(user).roleplay_active = True
        await engine.respond(
            user,
            text,
            chat_id=-100 if scope == "group" else None,
            use_personal_facts=scope != "no_facts",
        )
        model.chat.assert_awaited_once()
        assert notes_owner.get() is None

    try:
        asyncio.run(run())
    finally:
        current_reply_sources.reset(token)


@pytest.mark.parametrize("clear_during", ["model", "context"])
def test_notebook_clear_fences_an_inflight_model_save(
    tmp_path: Path, clear_during: str
) -> None:
    engine, _, model, *_ = _create_engine()
    notes = DeltaNotesService(DeltaNotesRepository(tmp_path))
    engine._delta_notes = notes
    executor = ToolExecutor(default_registry(delta_notes=notes))
    started, release = asyncio.Event(), asyncio.Event()

    async def chat(**kwargs: object) -> str:
        if clear_during == "model":
            started.set()
            await release.wait()
        result = json.loads(
            await executor.execute(
                "save_delta_note",
                json.dumps({"title": "Старый вывод", "text": "Не восстанавливать"}),
            )
        )
        assert not result["ok"]
        return "Ответ"

    model.chat.side_effect = chat

    original_context = notes.context

    async def delayed_context(
        user_id: int,
        query: str | None = None,
        *,
        ordinary: bool = False,
        recent_replies: tuple[str, ...] = (),
    ) -> str:
        text = await original_context(
            user_id, query, ordinary=ordinary, recent_replies=recent_replies
        )
        if clear_during == "context":
            started.set()
            await release.wait()
        return text

    async def run() -> None:
        task = asyncio.create_task(engine.respond(42, "Сохрани полезный вывод"))
        await asyncio.wait_for(started.wait(), timeout=10)
        await notes.repository.delete(42)
        release.set()
        await task
        assert not await notes.repository.entries(42)

    with patch.object(notes, "context", side_effect=delayed_context):
        asyncio.run(run())


def test_own_notes_are_included_in_online_backup(tmp_path: Path) -> None:
    data = tmp_path / "data"
    repo = DeltaNotesRepository(data)
    with closing(sqlite3.connect(data / "user_states.db")) as db, db:
        db.execute("CREATE TABLE test (id INTEGER)")
    asyncio.run(
        repo.save(42, "Вывод", "Сохранить при переносе", "conversation", "", 1, 0)
    )
    snapshot = tmp_path / "snapshot"
    result = create_online_snapshot(data, snapshot)
    assert result["databases"] == 2
    restored = tmp_path / "restored"
    restore_snapshot(snapshot, restored)
    entries = asyncio.run(DeltaNotesRepository(restored).entries(42))
    assert entries[0].text == "Сохранить при переносе"


def test_notes_lifecycle_invalidates_only_own_vectors(tmp_path: Path) -> None:
    from test_semantic_memory import PHOTO, QUERY, fake_model

    from protogen_delta.repositories.memories import MemoriesRepository
    from protogen_delta.services.memory import MemoryService

    async def run() -> None:
        semantic = fake_model(tmp_path)
        repo = DeltaNotesRepository(tmp_path)
        notes = DeltaNotesService(repo, semantic=semantic, clock=lambda: 123)
        memory = MemoryService(
            MemoriesRepository(tmp_path), notebook=repo, semantic=semantic
        )
        assert await semantic.best(43, QUERY, [PHOTO]) == 0
        note = await repo.save(42, "Плёнка", PHOTO, "conversation", "", 12, 0)
        assert PHOTO in await notes.context(42, QUERY, ordinary=True)
        assert {k[0] for k in semantic._cache} == {42, 43}
        with notes_scope(42, await repo.generation(42)):
            await notes.save_tool(
                {
                    "id": note.id,
                    "title": "Плёнка",
                    "text": PHOTO + " в среду",
                    "kind": "open_question",
                }
            )
        assert {k[0] for k in semantic._cache} == {43}
        assert "в среду" in await notes.context(42, QUERY, ordinary=True)
        with notes_scope(42, await repo.generation(42)):
            await notes.save_tool(
                {
                    "id": note.id,
                    "title": "Плёнка",
                    "text": "Снимки восстановлены",
                    "status": "resolved",
                    "basis": PHOTO,
                }
            )
        assert not await notes.context(42, QUERY, ordinary=True)
        assert {k[0] for k in semantic._cache} == {43}
        assert (
            await DeltaNotesRepository(tmp_path).get(42, note.id)
        ).status == "resolved"
        await memory._forget_related(42, (PHOTO,))
        assert not await repo.entries(42)
        note = await repo.save(
            42,
            "Фото",
            PHOTO + " вчера",
            "conversation",
            "",
            150,
            await repo.generation(42),
        )
        app = MiniAppServer(TOKEN, UserStateStore(), delta_notes=notes).application()
        headers = {"X-Telegram-Init-Data": _signed_init_data()}
        async with TestClient(TestServer(app)) as client:
            url = "/api/delta-notes/" + note.id
            for action in ("/hide", "/show"):
                if action == "/hide":
                    assert PHOTO in await notes.context(42, QUERY, ordinary=True)
                assert (await client.put(url + action, headers=headers)).status == 200
                assert {k[0] for k in semantic._cache} == {43}
                if action == "/hide":
                    assert not await notes.context(42, QUERY, ordinary=True)
            assert PHOTO in await notes.context(42, QUERY, ordinary=True)
            assert (
                await client.delete("/api/delta-notes", headers=headers)
            ).status == 200
        assert {k[0] for k in semantic._cache} == {43}
        assert not await DeltaNotesRepository(tmp_path).entries(42, include_hidden=True)
        assert not await notes.context(42, QUERY, ordinary=True)

    asyncio.run(run())
