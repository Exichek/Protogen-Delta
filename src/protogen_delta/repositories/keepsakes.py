"""Небольшой каталог Telegram-файлов: без содержимого и локальных путей."""

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

MAX_KEEPSAKES = 200


@dataclass(frozen=True, slots=True)
class Keepsake:
    id: str
    user_id: int
    file_id: str
    name: str
    mime: str
    size: int
    description: str
    source: str
    kind: str
    created_at: float

    def public(self) -> dict[str, str | int | float]:
        return {
            key: getattr(self, key)
            for key in (
                "id",
                "name",
                "mime",
                "size",
                "description",
                "source",
                "kind",
                "created_at",
            )
        }


class KeepsakesRepository:
    def __init__(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        self._path = data_dir / "memories.db"
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS keepsakes (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, "
                "file_id TEXT NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, "
                "description TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL, created_at REAL NOT NULL)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS keepsakes_owner ON keepsakes(user_id,created_at)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS keepsake_generation "
                "(user_id INTEGER PRIMARY KEY, generation INTEGER NOT NULL DEFAULT 0)"
            )

    def _generation(self, db: sqlite3.Connection, user_id: int) -> int:
        row = db.execute(
            "SELECT generation FROM keepsake_generation WHERE user_id=?", (user_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    async def generation(self, user_id: int) -> int:
        def read() -> int:
            with closing(sqlite3.connect(self._path)) as db:
                return self._generation(db, user_id)

        return await asyncio.to_thread(read)

    async def entries(self, user_id: int) -> tuple[Keepsake, ...]:
        def read() -> tuple[Keepsake, ...]:
            with closing(sqlite3.connect(self._path)) as db:
                rows = db.execute(
                    "SELECT id,user_id,file_id,name,mime,size,description,source,kind,created_at "
                    "FROM keepsakes WHERE user_id=? ORDER BY created_at DESC,id LIMIT ?",
                    (user_id, MAX_KEEPSAKES),
                ).fetchall()
                return tuple(Keepsake(*row) for row in rows)

        return await asyncio.to_thread(read)

    async def get(self, user_id: int, entry_id: str) -> Keepsake:
        for entry in await self.entries(user_id):
            if entry.id == entry_id:
                return entry
        raise ValueError("Файл не найден в твоей шкатулке.")

    async def add(
        self,
        user_id: int,
        file_id: str,
        name: str,
        mime: str,
        size: int,
        description: str,
        source: str,
        kind: str,
        at: float,
        generation: int,
    ) -> Keepsake:
        entry = Keepsake(
            uuid4().hex,
            user_id,
            file_id,
            name,
            mime,
            size,
            description,
            source,
            kind,
            at,
        )

        def write() -> None:
            with closing(sqlite3.connect(self._path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if self._generation(db, user_id) != generation:
                    raise ValueError("Шкатулка была очищена; добавь файл заново.")
                if (
                    db.execute(
                        "SELECT COUNT(*) FROM keepsakes WHERE user_id=?", (user_id,)
                    ).fetchone()[0]
                    >= MAX_KEEPSAKES
                ):
                    raise ValueError("В шкатулке уже 200 записей. Удали ненужные.")
                db.execute(
                    "INSERT INTO keepsakes VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        entry.id,
                        user_id,
                        file_id,
                        name,
                        mime,
                        size,
                        description,
                        source,
                        kind,
                        at,
                    ),
                )

        await asyncio.to_thread(write)
        return entry

    async def delete(self, user_id: int, entry_id: str | None = None) -> None:
        def remove() -> None:
            with closing(sqlite3.connect(self._path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if entry_id is None:
                    db.execute("DELETE FROM keepsakes WHERE user_id=?", (user_id,))
                else:
                    db.execute(
                        "DELETE FROM keepsakes WHERE user_id=? AND id=?",
                        (user_id, entry_id),
                    )
                db.execute(
                    "INSERT INTO keepsake_generation VALUES(?,1) ON CONFLICT(user_id) "
                    "DO UPDATE SET generation=generation+1",
                    (user_id,),
                )

        await asyncio.to_thread(remove)
