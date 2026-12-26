"""Отдельная небольшая SQLite-книжка Дельты с изоляцией собеседников."""

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4

from protogen_delta.core.memory_search import memory_terms

MAX_DELTA_NOTES = 100


@dataclass(frozen=True, slots=True)
class DeltaNote:
    id: str
    title: str
    text: str
    source: str
    reference: str
    created_at: float
    updated_at: float
    hidden: bool = False

    def public(self) -> dict:
        return asdict(self)


class DeltaNotesRepository:
    def __init__(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "delta_notes.db"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, "
                "title TEXT NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL, reference TEXT NOT NULL, "
                "created_at REAL NOT NULL, updated_at REAL NOT NULL)"
            )
            if "hidden" not in {
                row[1] for row in db.execute("PRAGMA table_info(notes)")
            }:
                db.execute(
                    "ALTER TABLE notes ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0"
                )
            db.execute(
                "CREATE INDEX IF NOT EXISTS notes_owner ON notes(user_id,updated_at)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS notes_generation "
                "(user_id INTEGER PRIMARY KEY, generation INTEGER NOT NULL)"
            )

    @staticmethod
    def _generation(db: sqlite3.Connection, user_id: int) -> int:
        row = db.execute(
            "SELECT generation FROM notes_generation WHERE user_id=?", (user_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    async def generation(self, user_id: int) -> int:
        def read() -> int:
            with closing(sqlite3.connect(self.path)) as db:
                return self._generation(db, user_id)

        return await asyncio.to_thread(read)

    async def entries(
        self, user_id: int, *, include_hidden: bool = False
    ) -> tuple[DeltaNote, ...]:
        def read() -> tuple[DeltaNote, ...]:
            with closing(sqlite3.connect(self.path)) as db:
                rows = db.execute(
                    "SELECT id,title,text,source,reference,created_at,updated_at,hidden FROM notes "
                    "WHERE user_id=? AND (hidden=0 OR ?) ORDER BY updated_at DESC,id LIMIT ?",
                    (user_id, include_hidden, MAX_DELTA_NOTES),
                ).fetchall()
                return tuple(
                    DeltaNote(
                        row[0],
                        row[1],
                        row[2],
                        row[3],
                        row[4],
                        row[5],
                        row[6],
                        bool(row[7]),
                    )
                    for row in rows
                )

        return await asyncio.to_thread(read)

    async def get(self, user_id: int, note_id: str) -> DeltaNote:
        for note in await self.entries(user_id):
            if note.id == note_id:
                return note
        raise ValueError("Заметка не найдена в этой записной книжке.")

    async def save(
        self,
        user_id: int,
        title: str,
        text: str,
        source: str,
        reference: str,
        at: float,
        generation: int,
        note_id: str = "",
    ) -> DeltaNote:
        if not 1 <= len(title.strip()) <= 120 or not 1 <= len(text.strip()) <= 2000:
            raise ValueError("Название — до 120 символов, заметка — до 2000.")
        if source not in {"conversation", "reading"} or len(reference) > 180:
            raise ValueError("Некорректный источник заметки.")

        def write() -> DeltaNote:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if self._generation(db, user_id) != generation:
                    raise ValueError(
                        "Записная книжка изменилась; старый ответ не может вернуть удалённое."
                    )
                if note_id:
                    row = db.execute(
                        "SELECT created_at FROM notes WHERE user_id=? AND id=? AND hidden=0",
                        (user_id, note_id),
                    ).fetchone()
                    if row is None:
                        raise ValueError("Заметка не найдена в этой записной книжке.")
                    note = DeltaNote(
                        note_id,
                        title.strip(),
                        text.strip(),
                        source,
                        reference,
                        row[0],
                        at,
                    )
                    db.execute(
                        "UPDATE notes SET title=?,text=?,source=?,reference=?,updated_at=? WHERE user_id=? AND id=?",
                        (
                            note.title,
                            note.text,
                            source,
                            reference,
                            at,
                            user_id,
                            note_id,
                        ),
                    )
                else:
                    if db.execute(
                        "SELECT 1 FROM notes WHERE user_id=? AND text=? AND hidden=1",
                        (user_id, text.strip()),
                    ).fetchone():
                        raise ValueError("Эта запись исключена из разговора.")
                    duplicate = db.execute(
                        "SELECT id,title,text,source,reference,created_at,updated_at FROM notes "
                        "WHERE user_id=? AND text=?",
                        (user_id, text.strip()),
                    ).fetchone()
                    if duplicate:
                        return DeltaNote(*duplicate)
                    if (
                        db.execute(
                            "SELECT COUNT(*) FROM notes WHERE user_id=?", (user_id,)
                        ).fetchone()[0]
                        >= MAX_DELTA_NOTES
                    ):
                        raise ValueError(
                            "В книжке уже 100 заметок. Можно уточнить существующую или удалить ненужные."
                        )
                    note = DeltaNote(
                        uuid4().hex,
                        title.strip(),
                        text.strip(),
                        source,
                        reference,
                        at,
                        at,
                    )
                    db.execute(
                        "INSERT INTO notes(id,user_id,title,text,source,reference,created_at,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (
                            note.id,
                            user_id,
                            note.title,
                            note.text,
                            source,
                            reference,
                            at,
                            at,
                        ),
                    )
                return note

        return await asyncio.to_thread(write)

    @staticmethod
    def _invalidate(db: sqlite3.Connection, user_id: int) -> None:
        db.execute(
            "INSERT INTO notes_generation VALUES(?,1) ON CONFLICT(user_id) "
            "DO UPDATE SET generation=generation+1",
            (user_id,),
        )

    async def set_hidden(self, user_id: int, note_id: str, hidden: bool) -> None:
        def update() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                if not db.execute(
                    "UPDATE notes SET hidden=? WHERE user_id=? AND id=? AND hidden!=?",
                    (hidden, user_id, note_id, hidden),
                ).rowcount:
                    return
                self._invalidate(db, user_id)

        await asyncio.to_thread(update)

    async def forget_sources(
        self, user_id: int, sources: tuple[str, ...], *, forget_all: bool = False
    ) -> None:
        """Скрыть возможные производные записи от модели, оставив владельцу оригинал."""
        if not sources and not forget_all:
            return
        terms = [set(memory_terms(s)) for s in sources if s]

        def update() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                rows = db.execute(
                    "SELECT id,title,text FROM notes WHERE user_id=? AND hidden=0 AND source='conversation'",
                    (user_id,),
                ).fetchall()
                for note_id, title, body in rows:
                    text = f"{title} {body}"
                    words = set(memory_terms(text, limit=1100))
                    if (
                        forget_all
                        or any(group and group <= words for group in terms)
                        or any(s and s.casefold() in text.casefold() for s in sources)
                    ):
                        db.execute(
                            "UPDATE notes SET hidden=1 WHERE user_id=? AND id=?",
                            (user_id, note_id),
                        )
                self._invalidate(db, user_id)

        await asyncio.to_thread(update)

    async def delete(self, user_id: int, note_id: str | None = None) -> None:
        def remove() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if note_id is None:
                    db.execute("DELETE FROM notes WHERE user_id=?", (user_id,))
                else:
                    db.execute(
                        "DELETE FROM notes WHERE user_id=? AND id=?", (user_id, note_id)
                    )
                self._invalidate(db, user_id)

        await asyncio.to_thread(remove)
