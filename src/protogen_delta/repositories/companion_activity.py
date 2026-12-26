"""Ограниченный журнал занятий и сохраняемые квоты фоновой модели."""

import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

ACTIVITY_INTERVAL = 7 * 24 * 3600
ACTIVITY_DAILY_LIMIT = 1
MSK = timezone(timedelta(hours=3))


class CompanionActivityRepository:
    def __init__(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "memories.db"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS companion_activity_settings "
                "(user_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, next_at REAL NOT NULL, "
                'generation INTEGER NOT NULL DEFAULT 0, day TEXT NOT NULL DEFAULT "", '
                'attempts INTEGER NOT NULL DEFAULT 0, claim TEXT NOT NULL DEFAULT "")'
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS companion_activity_log "
                "(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, at REAL NOT NULL, "
                "source TEXT NOT NULL, summary TEXT NOT NULL, reaction TEXT NOT NULL)"
            )

            db.execute(
                "CREATE TABLE IF NOT EXISTS companion_activity_cursor "
                "(user_id INTEGER PRIMARY KEY, source_index INTEGER NOT NULL, "
                "position INTEGER NOT NULL, revision TEXT NOT NULL)"
            )
            cursor_columns = {
                row[1]
                for row in db.execute("PRAGMA table_info(companion_activity_cursor)")
            }
            if "path" not in cursor_columns:
                db.execute(
                    "ALTER TABLE companion_activity_cursor ADD COLUMN path TEXT NOT NULL DEFAULT ''"
                )
                db.execute(
                    "ALTER TABLE companion_activity_cursor ADD COLUMN digest TEXT NOT NULL DEFAULT ''"
                )
            columns = {
                row[1]
                for row in db.execute("PRAGMA table_info(companion_activity_settings)")
            }
            if "last_attempt_at" not in columns:
                db.execute(
                    "ALTER TABLE companion_activity_settings "
                    "ADD COLUMN last_attempt_at REAL NOT NULL DEFAULT 0"
                )
                # Прежняя версия назначала next_at через шесть часов после попытки.
                # Перенос или переключение могли только отдалить это время.
                db.execute(
                    "UPDATE companion_activity_settings SET last_attempt_at=MAX(0,next_at-?) "
                    "WHERE attempts>0",
                    (6 * 3600,),
                )
            db.execute(
                "UPDATE companion_activity_settings SET next_at=MAX(next_at,last_attempt_at+?) "
                "WHERE last_attempt_at>0",
                (ACTIVITY_INTERVAL,),
            )

    async def cursor(self, user_id: int) -> tuple[int, int, str]:
        index, position, revision, _, _ = await self.bookmark(user_id)
        return index, position, revision

    async def bookmark(self, user_id: int) -> tuple[int, int, str, str, str]:
        def read() -> tuple[int, int, str, str, str]:
            with closing(sqlite3.connect(self.path)) as db:
                row = db.execute(
                    "SELECT source_index,position,revision,path,digest FROM companion_activity_cursor WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                return (
                    (int(row[0]), int(row[1]), str(row[2]), str(row[3]), str(row[4]))
                    if row
                    else (0, 0, "", "", "")
                )

        return await asyncio.to_thread(read)

    async def ensure(self, user_id: int, now: float, *, enabled: bool = False) -> None:
        def write() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "INSERT OR IGNORE INTO companion_activity_settings(user_id,enabled,next_at) VALUES(?,?,?)",
                    (user_id, int(enabled), now + 1800),
                )

        await asyncio.to_thread(write)

    async def status(self, user_id: int, now: float) -> dict:
        await self.ensure(user_id, now)

        def read() -> dict:
            with closing(sqlite3.connect(self.path)) as db:
                enabled, next_at, day, attempts = db.execute(
                    "SELECT enabled,next_at,day,attempts FROM companion_activity_settings WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                rows = db.execute(
                    "SELECT at,source,summary,reaction FROM companion_activity_log "
                    "WHERE user_id=? ORDER BY id DESC LIMIT 8",
                    (user_id,),
                ).fetchall()
                current_day = datetime.fromtimestamp(now, MSK).date().isoformat()
                return {
                    "enabled": bool(enabled),
                    "next_at": next_at,
                    "attempts_today": attempts if day == current_day else 0,
                    "daily_limit": ACTIVITY_DAILY_LIMIT,
                    "interval_seconds": ACTIVITY_INTERVAL,
                    "entries": [
                        dict(zip(("at", "source", "summary", "reaction"), row))
                        for row in rows
                    ],
                }

        return await asyncio.to_thread(read)

    async def set_enabled(self, user_id: int, enabled: bool, now: float) -> None:
        await self.ensure(user_id, now)

        def write() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "UPDATE companion_activity_settings SET enabled=?,generation=generation+1,"
                    'claim="",next_at=MAX(next_at,?) WHERE user_id=?',
                    (int(enabled), now + 1800, user_id),
                )

        await asyncio.to_thread(write)

    async def due(self, now: float) -> tuple[int, ...]:
        def read() -> tuple[int, ...]:
            with closing(sqlite3.connect(self.path)) as db:
                return tuple(
                    row[0]
                    for row in db.execute(
                        "SELECT user_id FROM companion_activity_settings "
                        "WHERE enabled=1 AND next_at<=? ORDER BY next_at LIMIT 20",
                        (now,),
                    )
                )

        return await asyncio.to_thread(read)

    async def postpone(self, user_id: int, now: float) -> None:
        def write() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "UPDATE companion_activity_settings SET next_at=MAX(next_at,?) WHERE user_id=?",
                    (now + 900, user_id),
                )

        await asyncio.to_thread(write)

    async def reserve(self, user_id: int, now: float) -> tuple[int, str] | None:
        day = datetime.fromtimestamp(now, MSK).date().isoformat()

        def write() -> tuple[int, str] | None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT enabled,next_at,generation,day,attempts,last_attempt_at "
                    "FROM companion_activity_settings WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                if row is None or not row[0] or row[1] > now:
                    return None
                if row[5] > 0 and now < row[5] + ACTIVITY_INTERVAL:
                    db.execute(
                        "UPDATE companion_activity_settings SET next_at=? WHERE user_id=?",
                        (row[5] + ACTIVITY_INTERVAL, user_id),
                    )
                    return None
                attempts = row[4] if row[3] == day else 0
                db.execute(
                    "UPDATE companion_activity_settings SET next_at=? WHERE user_id=?",
                    (now + ACTIVITY_INTERVAL, user_id),
                )
                if attempts >= ACTIVITY_DAILY_LIMIT:
                    return None
                claim = uuid4().hex
                db.execute(
                    "UPDATE companion_activity_settings SET day=?,attempts=?,claim=?,last_attempt_at=? "
                    "WHERE user_id=?",
                    (day, attempts + 1, claim, now, user_id),
                )
                return row[2], claim

        return await asyncio.to_thread(write)

    async def complete(
        self,
        user_id: int,
        ticket: tuple[int, str],
        now: float,
        source: str,
        summary: str,
        reaction: str,
        cursor: tuple[int, int, str] | None = None,
        bookmark: tuple[str, str] = ("", ""),
    ) -> bool:
        def write() -> bool:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT enabled,generation,claim FROM companion_activity_settings WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                if row is None or not row[0] or (row[1], row[2]) != ticket:
                    return False
                db.execute(
                    'UPDATE companion_activity_settings SET claim="" WHERE user_id=?',
                    (user_id,),
                )
                db.execute(
                    "INSERT INTO companion_activity_log(user_id,at,source,summary,reaction) VALUES(?,?,?,?,?)",
                    (user_id, now, source[:180], summary[:600], reaction),
                )
                if cursor is not None:
                    db.execute(
                        "INSERT INTO companion_activity_cursor(user_id,source_index,position,revision,path,"
                        "digest) VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) "
                        "DO UPDATE SET source_index=excluded.source_index,position=excluded.position,"
                        "revision=excluded.revision,path=excluded.path,digest=excluded.digest",
                        (user_id, *cursor, *bookmark),
                    )
                db.execute(
                    "DELETE FROM companion_activity_log WHERE user_id=? AND id NOT IN "
                    "(SELECT id FROM companion_activity_log WHERE user_id=? ORDER BY id DESC LIMIT 8)",
                    (user_id, user_id),
                )
                return True

        return await asyncio.to_thread(write)

    async def clear(self, user_id: int, now: float) -> None:
        await self.set_enabled(user_id, False, now)

        def remove() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "DELETE FROM companion_activity_log WHERE user_id=?", (user_id,)
                )
                db.execute(
                    "DELETE FROM companion_activity_cursor WHERE user_id=?", (user_id,)
                )

        await asyncio.to_thread(remove)
