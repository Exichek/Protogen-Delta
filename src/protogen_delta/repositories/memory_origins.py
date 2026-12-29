"""Связи записей памяти с Telegram-источником в той же транзакции SQLite."""

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time

from protogen_delta.core.async_completion import finish_operation
from protogen_delta.core.memory_origin import MemoryOrigin, memory_origin

# Имена схемы заданы кодом и не поступают из сообщения или модели.
TABLES = {
    "fact": ("user_facts", ("field", "value_key")),
    "episode": ("memories", ("id",)),
    "decision": ("shared_decisions", ("field",)),
    "note": ("notes", ("id",)),
    "favorite": ("favorite_messages", ("id",)),
    "followup": ("initiative_followups", ("id",)),
}


def initialize_origins(db: sqlite3.Connection, *kinds: str) -> None:
    db.execute(
        "CREATE TABLE IF NOT EXISTS memory_origins "
        "(owner INTEGER NOT NULL,kind TEXT NOT NULL,entity TEXT NOT NULL,"
        "source_key TEXT NOT NULL,version INTEGER NOT NULL,source_at REAL NOT NULL,"
        "PRIMARY KEY(owner,kind,entity))"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS memory_origins_source ON memory_origins(owner,source_key,version)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS memory_invalidations "
        "(owner INTEGER NOT NULL,source_key TEXT NOT NULL,version INTEGER NOT NULL,"
        "PRIMARY KEY(owner,source_key))"
    )
    for kind in kinds:
        table, keys = TABLES[kind]
        expression = "json_array(" + ",".join("old." + k for k in keys) + ")"
        db.execute(
            f"CREATE TRIGGER IF NOT EXISTS origin_delete_{kind} AFTER DELETE ON {table} "
            f"BEGIN DELETE FROM memory_origins WHERE owner=old.user_id AND kind='{kind}' "
            f"AND entity={expression}; END"
        )


def writable_origin(db: sqlite3.Connection, owner: int) -> bool:
    origin = memory_origin()
    if origin is None:
        return True
    row = db.execute(
        "SELECT version FROM memory_invalidations WHERE owner=? AND source_key=?",
        (owner, origin.key),
    ).fetchone()
    return row is None or origin.version >= row[0]


def bind_origin(
    db: sqlite3.Connection,
    owner: int,
    kind: str,
    *identity: str | int,
    independent: bool = False,
) -> None:
    entity = json.dumps(identity, ensure_ascii=False, separators=(",", ":"))
    origin = None if independent else memory_origin()
    origin = origin or MemoryOrigin("", 0, time())
    db.execute(
        "INSERT INTO memory_origins(owner,kind,entity,source_key,version,source_at) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(owner,kind,entity) DO UPDATE SET source_key=excluded.source_key,"
        "version=excluded.version,source_at=excluded.source_at "
        "WHERE excluded.source_at>memory_origins.source_at OR "
        "(excluded.source_at=memory_origins.source_at AND (?=0 OR excluded.source_key=memory_origins.source_key))",
        (
            owner,
            kind,
            entity,
            origin.key,
            origin.version,
            origin.created_at,
            int(origin.correcting),
        ),
    )


def _legacy_links(
    db: sqlite3.Connection, owner: int, origin: MemoryOrigin, sources: tuple[str, ...]
) -> None:
    def normalized(text: str) -> str:
        return " ".join(text.casefold().split())

    needles = tuple(normalized(x) for x in sources if x.strip())
    if not needles:
        return
    present = {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    settings = (
        ("fact", "source", "updated_at", 8),
        ("episode", "text", "created_at", 180),
        ("note", "title||' '||text||' '||basis", "updated_at", 180),
        ("favorite", "text", "created_at", 180),
        ("followup", "source", "updated_at", 180),
    )
    for kind, expression, time_column, grace in settings:
        table, keys = TABLES[kind]
        if table not in present:
            continue
        extra = (
            " AND source='conversation' AND reference NOT LIKE 'preference:%'"
            if kind == "note"
            else ""
        )
        rows = db.execute(
            "SELECT "
            + ",".join(keys)
            + ","
            + expression
            + " FROM "
            + table
            + " WHERE user_id=? AND "
            + time_column
            + " BETWEEN ? AND ?"
            + extra,
            (owner, origin.created_at - 180, origin.created_at + grace),
        ).fetchall()
        for row in rows:
            identity, text = row[:-1], normalized(row[-1])
            entity = json.dumps(identity, ensure_ascii=False, separators=(",", ":"))
            if (
                not text
                or db.execute(
                    "SELECT 1 FROM memory_origins WHERE owner=? AND kind=? AND entity=?",
                    (owner, kind, entity),
                ).fetchone()
            ):
                continue
            if kind in {"fact", "episode", "favorite", "followup"}:
                matches = any(text in source for source in needles)
            else:
                matches = any(len(source) >= 8 and source in text for source in needles)
            if matches:
                db.execute(
                    "INSERT INTO memory_origins VALUES(?,?,?,?,?,?)",
                    (
                        owner,
                        kind,
                        entity,
                        origin.key,
                        origin.version - 1,
                        origin.created_at,
                    ),
                )


async def invalidate_origin(
    path: Path, owner: int, origin: MemoryOrigin, sources: tuple[str, ...] = ()
) -> int:
    def write() -> int:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if origin.legacy:
                _legacy_links(db, owner, origin, sources)
            rows = db.execute(
                "SELECT kind,entity FROM memory_origins "
                "WHERE owner=? AND source_key=? AND version<?",
                (owner, origin.key, origin.version),
            ).fetchall()
            db.execute(
                "INSERT INTO memory_invalidations VALUES(?,?,?) "
                "ON CONFLICT(owner,source_key) DO UPDATE SET version=max(version,excluded.version)",
                (owner, origin.key, origin.version),
            )
            changed = 0
            notes_changed = False
            for kind, raw in rows:
                table, keys = TABLES[kind]
                identity = json.loads(raw)
                where = "user_id=? AND " + " AND ".join(k + "=?" for k in keys)
                if kind == "note":
                    result = db.execute(
                        "UPDATE notes SET hidden=1 WHERE hidden=0 AND " + where,
                        (owner, *identity),
                    )
                    notes_changed |= result.rowcount > 0
                else:
                    result = db.execute(
                        "DELETE FROM " + table + " WHERE " + where, (owner, *identity)
                    )
                changed += result.rowcount
            db.execute(
                "DELETE FROM memory_origins WHERE owner=? AND source_key=? AND version<?",
                (owner, origin.key, origin.version),
            )
            if notes_changed:
                db.execute(
                    "INSERT INTO notes_generation VALUES(?,1) ON CONFLICT(user_id) "
                    "DO UPDATE SET generation=generation+1",
                    (owner,),
                )
            return changed

    return await finish_operation(asyncio.to_thread(write))


def clear_origins(db: sqlite3.Connection, owner: int) -> None:
    db.execute("DELETE FROM memory_origins WHERE owner=?", (owner,))
    db.execute("DELETE FROM memory_invalidations WHERE owner=?", (owner,))
