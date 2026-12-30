"""Ограниченная связь входящих текстов и частей ответа для их исправления."""

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time

from protogen_delta.core.async_completion import finish_operation


class ReplyRevisionsRepository:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "delivery_ledger.db"
        data_dir.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS reply_revisions "
                "(key TEXT PRIMARY KEY,owner INTEGER NOT NULL,chat INTEGER NOT NULL,"
                "inputs TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 0,"
                "last_update INTEGER NOT NULL DEFAULT 0,reply_ids TEXT NOT NULL DEFAULT '[]',"
                "output TEXT NOT NULL DEFAULT '',applied INTEGER NOT NULL DEFAULT -1,"
                "updated_at REAL NOT NULL)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS reply_revisions_owner ON reply_revisions(owner,chat,updated_at)"
            )
            columns = {r[1] for r in db.execute("PRAGMA table_info(reply_revisions)")}
            for name, declaration in (
                ("source_text", "TEXT NOT NULL DEFAULT ''"),
                ("source_inputs", "TEXT NOT NULL DEFAULT '[]'"),
                ("created_at", "REAL NOT NULL DEFAULT 0"),
                ("linked", "INTEGER NOT NULL DEFAULT 0"),
                ("recallable", "INTEGER NOT NULL DEFAULT 0"),
                ("scene_turn", "INTEGER"),
            ):
                if name not in columns:
                    db.execute(
                        f"ALTER TABLE reply_revisions ADD COLUMN {name} {declaration}"
                    )
            db.execute(
                "UPDATE reply_revisions SET source_inputs=inputs,created_at=updated_at "
                "WHERE created_at=0"
            )
        self.path.chmod(0o600)

    async def begin(
        self,
        key: str,
        owner: int,
        chat: int,
        inputs: list[dict],
        edited: bool = False,
        *,
        original: str = "",
        source_at: float | None = None,
    ) -> None:
        if owner != chat or not 1 <= len(inputs) <= 16:
            raise ValueError("Исправление доступно для личных текстовых сообщений.")
        if any(
            not isinstance(i.get("text"), str) or len(i["text"]) > 8000 for i in inputs
        ):
            raise ValueError("Слишком длинное сообщение.")

        def write() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "DELETE FROM reply_revisions WHERE updated_at<?",
                    (time() - 7 * 86400,),
                )
                db.execute(
                    "INSERT OR IGNORE INTO reply_revisions(key,owner,chat,inputs,version,"
                    "updated_at,source_text,source_inputs,created_at,linked) "
                    "VALUES(?,?,?,?,?,?,?,?,?,1)",
                    (
                        key,
                        owner,
                        chat,
                        json.dumps(inputs, ensure_ascii=False),
                        int(edited),
                        time(),
                        original[:16000],
                        json.dumps(inputs, ensure_ascii=False),
                        source_at if source_at is not None else time(),
                    ),
                )

        await finish_operation(asyncio.to_thread(write))

    async def get(self, key: str, owner: int) -> dict | None:
        def read() -> dict | None:
            with closing(sqlite3.connect(self.path)) as db:
                db.row_factory = sqlite3.Row
                row = db.execute(
                    "SELECT * FROM reply_revisions WHERE key=? AND owner=? AND updated_at>?",
                    (key, owner, time() - 7 * 86400),
                ).fetchone()
                if not row:
                    return None
                out = dict(row)
                for field in ("inputs", "reply_ids", "source_inputs"):
                    out[field] = json.loads(out[field])
                return out

        return await asyncio.to_thread(read)

    async def edit(
        self, owner: int, chat: int, message_id: int, text: str, update_id: int
    ) -> str | None:
        if owner != chat or not text or len(text) > 8000:
            return None

        def write() -> str | None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                rows = db.execute(
                    "SELECT key,inputs,last_update FROM reply_revisions "
                    "WHERE owner=? AND chat=? AND updated_at>? ORDER BY updated_at DESC",
                    (owner, chat, time() - 7 * 86400),
                ).fetchall()
                for key, raw, last_update in rows:
                    inputs = json.loads(raw)
                    selected = next((x for x in inputs if x["id"] == message_id), None)
                    if selected is None:
                        continue
                    if update_id <= selected.get("update_id", 0):
                        return None
                    changed = selected["text"] != text
                    selected["text"] = text
                    selected["update_id"] = update_id
                    db.execute(
                        "UPDATE reply_revisions SET inputs=?,version=version+?,last_update=?,updated_at=? WHERE key=?",
                        (
                            json.dumps(inputs, ensure_ascii=False),
                            int(changed),
                            max(update_id, last_update),
                            time(),
                            key,
                        ),
                    )
                    return str(key) if changed else None
                return None

        return await finish_operation(asyncio.to_thread(write))

    async def sent(self, key: str, owner: int, message_id: int) -> None:
        def write() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT reply_ids FROM reply_revisions WHERE key=? AND owner=?",
                    (key, owner),
                ).fetchone()
                if not row:
                    return
                ids = json.loads(row[0])
                if message_id not in ids:
                    ids.append(message_id)
                db.execute(
                    "UPDATE reply_revisions SET reply_ids=? WHERE key=?",
                    (json.dumps(ids), key),
                )

        await finish_operation(asyncio.to_thread(write))

    async def finish(
        self,
        key: str,
        owner: int,
        version: int,
        reply: str,
        *,
        message: str | None = None,
        inputs: list[dict] | None = None,
        recallable: bool = False,
        scene_turn: bool | None = None,
    ) -> None:
        def write() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "UPDATE reply_revisions SET applied=?,output=?,linked=1,recallable=?,"
                    "scene_turn=coalesce(?,scene_turn),"
                    "source_text=coalesce(?,source_text),"
                    "source_inputs=coalesce(?,source_inputs) WHERE key=? AND owner=?",
                    (
                        version,
                        reply[:16000],
                        int(recallable and version == 0),
                        scene_turn,
                        message,
                        (
                            json.dumps(inputs, ensure_ascii=False)
                            if inputs is not None
                            else None
                        ),
                        key,
                        owner,
                    ),
                )

        await finish_operation(asyncio.to_thread(write))

    async def set_ids(self, key: str, owner: int, ids: list[int]) -> None:
        def write() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "UPDATE reply_revisions SET reply_ids=? WHERE key=? AND owner=?",
                    (json.dumps(ids), key, owner),
                )

        await finish_operation(asyncio.to_thread(write))
