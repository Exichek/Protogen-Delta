"""Отдельная небольшая SQLite-книжка Дельты с изоляцией собеседников."""

import asyncio
import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from protogen_delta.core.async_completion import finish_operation
from protogen_delta.core.memory_origin import MemoryOrigin
from protogen_delta.core.memory_search import memory_terms
from protogen_delta.repositories.memory_origins import (
    bind_origin,
    clear_origins,
    initialize_origins,
    invalidate_origin,
    writable_origin,
)

MAX_DELTA_NOTES = 100
NOTE_KINDS = frozenset(
    {"reflection", "hypothesis", "interest", "idea", "open_question", "preference"}
)
NOTE_STATUSES = frozenset({"active", "resolved", "dismissed"})
NOTE_COLUMNS = "id,title,text,source,reference,created_at,updated_at,hidden,kind,status,basis,history"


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
    kind: str = "reflection"
    status: str = "active"
    basis: str = ""
    history: tuple[dict, ...] = ()

    def public(self) -> dict:
        return asdict(self)

    @classmethod
    def from_row(cls, row: Sequence[Any]) -> "DeltaNote":
        return cls(
            row[0],
            row[1],
            row[2],
            row[3],
            row[4],
            row[5],
            row[6],
            bool(row[7]),
            row[8],
            row[9],
            row[10],
            tuple(json.loads(row[11])),
        )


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
            columns = {r[1] for r in db.execute("PRAGMA table_info(notes)")}
            for name, default in (
                ("kind", "reflection"),
                ("status", "active"),
                ("basis", ""),
            ):
                if name not in columns:
                    db.execute(
                        f"ALTER TABLE notes ADD COLUMN {name} TEXT NOT NULL DEFAULT '{default}'"
                    )
            if "history" not in columns:
                db.execute(
                    "ALTER TABLE notes ADD COLUMN history TEXT NOT NULL DEFAULT '[]'"
                )
            db.execute(
                "CREATE INDEX IF NOT EXISTS notes_owner ON notes(user_id,updated_at)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS notes_generation "
                "(user_id INTEGER PRIMARY KEY, generation INTEGER NOT NULL)"
            )
            initialize_origins(db, "note")

    async def invalidate_source(
        self, user_id: int, origin: MemoryOrigin, sources: tuple[str, ...] = ()
    ) -> int:
        return await invalidate_origin(self.path, user_id, origin, sources)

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
        self, user_id: int, *, include_hidden: bool = False, active_only: bool = False
    ) -> tuple[DeltaNote, ...]:
        def read() -> tuple[DeltaNote, ...]:
            with closing(sqlite3.connect(self.path)) as db:
                rows = db.execute(
                    "SELECT " + NOTE_COLUMNS + " FROM notes "
                    "WHERE user_id=? AND (hidden=0 OR ?) AND (?=0 OR status='active') "
                    "ORDER BY updated_at DESC,id LIMIT ?",
                    (user_id, include_hidden, active_only, MAX_DELTA_NOTES),
                ).fetchall()
                return tuple(DeltaNote.from_row(row) for row in rows)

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
        *,
        kind: str | None = None,
        status: str | None = None,
        basis: str | None = None,
    ) -> DeltaNote:
        if not 1 <= len(title.strip()) <= 120 or not 1 <= len(text.strip()) <= 2000:
            raise ValueError("Название — до 120 символов, заметка — до 2000.")
        if source not in {"conversation", "reading"} or len(reference) > 180:
            raise ValueError("Некорректный источник заметки.")
        if kind is not None and kind not in NOTE_KINDS:
            raise ValueError("Неизвестный тип заметки.")
        if status is not None and status not in NOTE_STATUSES:
            raise ValueError("Неизвестное состояние заметки.")
        if basis is not None and len(basis) > 400:
            raise ValueError("Основание заметки — до 400 символов.")

        def write() -> DeltaNote:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if not writable_origin(db, user_id):
                    raise ValueError("Источник заметки уже исправлен.")
                if self._generation(db, user_id) != generation:
                    raise ValueError(
                        "Записная книжка изменилась; старый ответ не может вернуть удалённое."
                    )
                prior = None
                if note_id:
                    row = db.execute(
                        "SELECT "
                        + NOTE_COLUMNS
                        + " FROM notes WHERE user_id=? AND id=? AND hidden=0",
                        (user_id, note_id),
                    ).fetchone()
                    if row is None:
                        raise ValueError("Заметка не найдена в этой записной книжке.")
                    prior = DeltaNote.from_row(row)
                else:
                    if db.execute(
                        "SELECT 1 FROM notes WHERE user_id=? AND text=? AND hidden=1",
                        (user_id, text.strip()),
                    ).fetchone():
                        raise ValueError("Эта запись исключена из разговора.")
                    row = db.execute(
                        "SELECT "
                        + NOTE_COLUMNS
                        + " FROM notes WHERE user_id=? AND text=?",
                        (user_id, text.strip()),
                    ).fetchone()
                    if row:
                        existing = DeltaNote.from_row(row)
                        bind_origin(
                            db,
                            user_id,
                            "note",
                            existing.id,
                            independent=source != "conversation"
                            or existing.reference.startswith("preference:"),
                        )
                        return existing
                    if (
                        db.execute(
                            "SELECT COUNT(*) FROM notes WHERE user_id=?", (user_id,)
                        ).fetchone()[0]
                        >= MAX_DELTA_NOTES
                    ):
                        raise ValueError(
                            "В книжке уже 100 заметок. Можно уточнить существующую или удалить ненужные."
                        )
                history = prior.history if prior else ()
                if prior and (
                    prior.text != text.strip()
                    or (status is not None and prior.status != status)
                ):
                    history = (
                        *history,
                        {
                            "text": prior.text,
                            "status": prior.status,
                            "basis": prior.basis,
                            "updated_at": prior.updated_at,
                        },
                    )[-3:]
                note = DeltaNote(
                    prior.id if prior else uuid4().hex,
                    title.strip(),
                    text.strip(),
                    source,
                    reference,
                    prior.created_at if prior else at,
                    at,
                    False,
                    kind if kind is not None else prior.kind if prior else "reflection",
                    (
                        status
                        if status is not None
                        else prior.status if prior else "active"
                    ),
                    (
                        basis.strip()
                        if basis is not None
                        else prior.basis if prior else ""
                    ),
                    history,
                )
                if note.status != "active" and not note.basis:
                    raise ValueError(
                        "Для закрытой или опровергнутой заметки укажи короткое основание."
                    )
                if prior:
                    db.execute(
                        "UPDATE notes SET title=?,text=?,source=?,reference=?,updated_at=?,"
                        "kind=?,status=?,basis=?,history=? WHERE user_id=? AND id=?",
                        (
                            note.title,
                            note.text,
                            note.source,
                            note.reference,
                            at,
                            note.kind,
                            note.status,
                            note.basis,
                            json.dumps(note.history, ensure_ascii=False),
                            user_id,
                            note.id,
                        ),
                    )
                else:
                    db.execute(
                        "INSERT INTO notes(id,user_id,title,text,source,reference,created_at,updated_at,"
                        "hidden,kind,status,basis) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            note.id,
                            user_id,
                            note.title,
                            note.text,
                            source,
                            reference,
                            at,
                            at,
                            0,
                            note.kind,
                            note.status,
                            note.basis,
                        ),
                    )
                bind_origin(
                    db,
                    user_id,
                    "note",
                    note.id,
                    independent=source != "conversation"
                    or note.reference.startswith("preference:"),
                )
                return note

        return await finish_operation(asyncio.to_thread(write))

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

        await finish_operation(asyncio.to_thread(update))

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
                    "SELECT id,title,text,basis,source,history FROM notes WHERE user_id=? AND hidden=0",
                    (user_id,),
                ).fetchall()
                for note_id, title, body, basis, source, history in rows:
                    text = f"{title} {body} {basis} {history}"
                    words = set(memory_terms(text, limit=1100))
                    if (
                        (forget_all and source == "conversation")
                        or any(group and group <= words for group in terms)
                        or any(s and s.casefold() in text.casefold() for s in sources)
                    ):
                        db.execute(
                            "UPDATE notes SET hidden=1 WHERE user_id=? AND id=?",
                            (user_id, note_id),
                        )
                self._invalidate(db, user_id)

        await finish_operation(asyncio.to_thread(update))

    async def delete(self, user_id: int, note_id: str | None = None) -> None:
        def remove() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if note_id is None:
                    db.execute("DELETE FROM notes WHERE user_id=?", (user_id,))
                    clear_origins(db, user_id)
                else:
                    db.execute(
                        "DELETE FROM notes WHERE user_id=? AND id=?", (user_id, note_id)
                    )
                self._invalidate(db, user_id)

        await finish_operation(asyncio.to_thread(remove))
