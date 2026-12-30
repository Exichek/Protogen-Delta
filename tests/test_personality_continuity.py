"""История собственных позиций переживает месяц и удаляется вместе с основанием."""

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from protogen_delta.core.delta_notes import notes_scope
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.dialogue_quality import conversation_pace


def test_month_revision_reopen_and_forget_old_basis(tmp_path: Path) -> None:
    async def run() -> None:
        service = DeltaNotesService(DeltaNotesRepository(tmp_path), clock=lambda: 100)
        with notes_scope(42, 0):
            initial = await service.save_tool(
                {
                    "title": "Светящиеся грибы",
                    "text": "Меня зацепила биолюминесценция грибов.",
                    "kind": "interest",
                    "basis": "Обсудили свечение грибов.",
                }
            )
        service = DeltaNotesService(
            DeltaNotesRepository(tmp_path), clock=lambda: 100 + 30 * 86400
        )
        assert "биолюминесценция" in await service.context(42, "Что с грибами?")
        assert await service.context(43, "Что с грибами?") == ""
        assert "биолюминесценция" in await service.context(
            42, "Чем ты сейчас увлекаешься?"
        )
        assert await service.context(43, "Чем ты сейчас увлекаешься?") == ""
        note_id = initial["note"]["id"]
        with notes_scope(42, 0), pytest.raises(ValueError, match="basis"):
            await service.save_tool(
                {
                    "id": note_id,
                    "title": "Грибы",
                    "text": "Теперь хочу понять симбиоз.",
                }
            )
        with notes_scope(42, 0):
            await service.save_tool(
                {
                    "id": note_id,
                    "title": "Грибы",
                    "text": "Теперь интереснее симбиоз грибов.",
                    "basis": "В разговоре разобрали обмен питательными веществами.",
                }
            )
        restored = DeltaNotesRepository(tmp_path)
        note = await restored.get(42, note_id)
        assert len(note.history) == 1
        assert note.history[0]["text"] == initial["note"]["text"]
        assert note.history[0]["basis"] == "Обсудили свечение грибов."
        context = await DeltaNotesService(restored).context(42, "Что с грибами?")
        assert "симбиоз" in context and "биолюминесценция" in context
        await restored.set_hidden(42, note_id, True)
        assert await DeltaNotesService(restored).context(42, "Что с грибами?") == ""
        await restored.set_hidden(42, note_id, False)
        # Основание осталось только в истории. Просьба забыть должна скрыть всю запись.
        await restored.forget_sources(42, ("биолюминесценция",))
        assert not await restored.entries(42)
        await restored.delete(42, note_id)
        assert not await restored.entries(42, include_hidden=True)

    asyncio.run(run())


def test_history_is_bounded_and_metadata_does_not_duplicate_it(tmp_path: Path) -> None:
    async def run() -> None:
        repo = DeltaNotesRepository(tmp_path)
        note = await repo.save(42, "Выбор", "Позиция 0", "conversation", "", 0, 0)
        for i in range(1, 7):
            note = await repo.save(
                42,
                "Выбор",
                f"Позиция {i}",
                "conversation",
                "",
                i,
                0,
                note.id,
                basis=f"Новый довод {i}",
            )
        assert [x["text"] for x in note.history] == [
            "Позиция 3",
            "Позиция 4",
            "Позиция 5",
        ]
        prior = note.history
        note = await repo.save(
            42, "Уточнённый заголовок", note.text, "conversation", "", 8, 0, note.id
        )
        assert note.history == prior
        await repo.delete(43, note.id)
        assert (await repo.get(42, note.id)).history == prior
        with pytest.raises(ValueError):
            await repo.get(43, note.id)
        await repo.delete(42)
        assert not await DeltaNotesRepository(tmp_path).entries(42, include_hidden=True)

    asyncio.run(run())


def test_migrate_existing_notebook_without_losing_text(tmp_path: Path) -> None:
    with closing(sqlite3.connect(tmp_path / "delta_notes.db")) as db, db:
        db.execute(
            "CREATE TABLE notes (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, "
            "title TEXT NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL, "
            "reference TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)"
        )
        db.execute(
            "INSERT INTO notes VALUES('old',42,'Выбор','Люблю джаз',"
            "'conversation','',1,1)"
        )

    async def run() -> None:
        repo = DeltaNotesRepository(tmp_path)
        note = await repo.get(42, "old")
        assert note.text == "Люблю джаз" and note.history == ()
        revised = await repo.save(
            42, "Выбор", "Люблю электронику", "conversation", "", 2, 0, note.id
        )
        assert revised.history[0]["text"] == "Люблю джаз"
        assert (await DeltaNotesRepository(tmp_path).get(42, "old")) == revised

    asyncio.run(run())


@pytest.mark.parametrize(
    "message",
    [
        "За окном дождь, сижу с чаем.",
        "Сегодня видел смешного кота.",
        "Мне нравится этот трек.",
    ],
)
def test_smalltalk_gets_no_unsolicited_plan(message: str) -> None:
    assert "Совет, план действий" in conversation_pace(message, ())


@pytest.mark.parametrize(
    "message",
    [
        "Помоги выбрать чай.",
        "Почему дождь идёт?",
        "Посоветуй трек.",
    ],
)
def test_help_requests_keep_full_answer(message: str) -> None:
    assert conversation_pace(message, ()) == ""
