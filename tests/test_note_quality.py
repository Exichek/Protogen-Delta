"""Статус собственных заметок, происхождение и миграция старой книжки."""

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from protogen_delta.core.delta_notes import notes_scope
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.services.delta_notes import DeltaNotesService


def test_close_reopen_and_preserve_reading_reference(tmp_path: Path) -> None:
    async def run() -> None:
        repo = DeltaNotesRepository(tmp_path)
        note = await repo.save(
            42,
            "Разбор рисунка",
            "Думаю, рисунок закончен.",
            "reading",
            "project/docs/source-map.md @12345678",
            1,
            0,
            kind="hypothesis",
            basis="Первое впечатление после чтения.",
        )
        svc = DeltaNotesService(repo, clock=lambda: 2)
        assert "Думаю, рисунок" in await svc.context(42, "рисунок", ordinary=True)
        with notes_scope(42, 0):
            found = await svc.list_tool({"query": "рисунка"})
            assert found["total"] == 1 and found["entries"][0]["kind"] == "hypothesis"
            saved = await svc.save_tool(
                {
                    "id": note.id,
                    "title": note.title,
                    "text": "Рисунок ещё не закончен.",
                    "status": "dismissed",
                    "basis": "Собеседник уточнил, что остался фон.",
                }
            )
        assert saved["note"]["reference"] == note.reference
        assert (
            saved["note"]["source"] == "reading"
            and saved["note"]["kind"] == "hypothesis"
        )
        restored = DeltaNotesService(DeltaNotesRepository(tmp_path))
        assert not await restored.context(42, "рисунок", ordinary=True)
        with notes_scope(42, 0):
            assert (await restored.list_tool({}))["total"] == 0
            assert (await restored.list_tool({"status": "all", "query": "рисунок"}))[
                "total"
            ] == 1
            assert (await restored.read_tool({"id": note.id}))["note"][
                "status"
            ] == "dismissed"
            with pytest.raises(ValueError):
                await restored.save_tool(
                    {
                        "id": note.id,
                        "title": "Возврат",
                        "text": "Новая идея",
                        "status": "unknown",
                    }
                )
            # Неудачная попытка не расходует единственную успешную запись ответа.
            saved = await restored.save_tool(
                {
                    "id": note.id,
                    "title": note.title,
                    "text": "Возвращаюсь к идее, рисунок снова обсуждаем.",
                    "status": "active",
                    "basis": "Собеседник снова обсуждает рисунок.",
                }
            )
            assert saved["note"]["status"] == "active"
        assert await restored.context(42, "рисунок", ordinary=True)
        with notes_scope(43):
            with pytest.raises(ValueError):
                await restored.read_tool({"id": note.id})

    asyncio.run(run())


def test_legacy_migration_and_forgetting_basis(tmp_path: Path) -> None:
    path = tmp_path / "delta_notes.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE notes (id TEXT PRIMARY KEY,user_id INTEGER NOT NULL,title TEXT NOT NULL,"
            "text TEXT NOT NULL,source TEXT NOT NULL,reference TEXT NOT NULL,"
            "created_at REAL NOT NULL,updated_at REAL NOT NULL)"
        )
        db.execute(
            "INSERT INTO notes VALUES('old',42,'Старая','Прежняя мысль','conversation','',1,1)"
        )

    async def run() -> None:
        repo = DeltaNotesRepository(tmp_path)
        old = await repo.get(42, "old")
        assert old.kind == "reflection" and old.status == "active" and not old.basis
        note = await repo.save(
            42,
            "Идея",
            "Нейтральное описание.",
            "conversation",
            "",
            2,
            0,
            kind="idea",
            basis="Секретное название Одуванчик.",
        )
        reading = await repo.save(
            42,
            "Чтение",
            "Итог чтения кода.",
            "reading",
            "project/docs/source-map.md",
            2,
            0,
            basis="Позже собеседник назвал проект Одуванчик.",
        )
        await repo.forget_sources(42, ("Одуванчик",))
        assert not any(n.id in {note.id, reading.id} for n in await repo.entries(42))
        generation = await repo.generation(42)
        await repo.delete(42)
        with pytest.raises(ValueError):
            await repo.save(
                42, "Идея", "Нейтральное описание.", "conversation", "", 3, generation
            )
        with closing(sqlite3.connect(path)) as db, db:
            assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)

    asyncio.run(run())


def test_resolved_note_is_not_a_semantic_candidate(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock

    async def run() -> None:
        repo = DeltaNotesRepository(tmp_path)
        await repo.save(
            42,
            "Поход",
            "Вопрос о походе закрыт.",
            "conversation",
            "",
            1,
            0,
            kind="open_question",
            status="resolved",
            basis="Собеседник ответил.",
        )
        semantic = AsyncMock()
        semantic.best.return_value = 0
        service = DeltaNotesService(repo, semantic=semantic)
        assert not await service.context(42, "поход", ordinary=True)
        # Пустой список кандидатов не должен уходить в смысловой поиск.
        semantic.best.assert_not_awaited()

    asyncio.run(run())


def test_tool_accepts_full_basis_and_preserves_metadata_on_edit(tmp_path: Path) -> None:
    import json

    from protogen_delta.services.tools import ToolExecutor, default_registry

    async def run() -> None:
        repo = DeltaNotesRepository(tmp_path)
        service = DeltaNotesService(repo)
        executor = ToolExecutor(default_registry(delta_notes=service))
        with notes_scope(42, 0):
            result = json.loads(
                await executor.execute(
                    "save_delta_note",
                    json.dumps(
                        {
                            "title": "Интерес",
                            "text": "Мне любопытна музыка.",
                            "kind": "interest",
                            "basis": "а" * 400,
                        },
                        ensure_ascii=False,
                    ),
                )
            )
            assert result["ok"] and result["data"]["note"]["basis"] == "а" * 400
            note = result["data"]["note"]
        with notes_scope(42, 0):
            updated = await service.save_tool(
                {
                    "id": note["id"],
                    "title": "Интерес",
                    "text": "Изменённый интерес.",
                    "basis": "а" * 400,
                }
            )
            assert (
                updated["note"]["kind"] == "interest"
                and updated["note"]["basis"] == "а" * 400
            )
        await repo.set_hidden(42, note["id"], True)
        with notes_scope(42):
            with pytest.raises(ValueError):
                await service.save_tool(
                    {
                        "id": note["id"],
                        "title": "Интерес",
                        "text": "Не вернуть автоматически.",
                    }
                )
        assert not await repo.entries(42)

    asyncio.run(run())
