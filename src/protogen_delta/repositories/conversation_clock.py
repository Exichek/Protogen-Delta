"""Хранить последние часы диалога без полного архива переписки."""

import asyncio
import math
import sqlite3
from contextlib import closing
from pathlib import Path

from protogen_delta.core.async_completion import finish_operation
from protogen_delta.core.conversation_clock import ConversationTiming


class ConversationClockRepository:
    def __init__(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "user_states.db"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS conversation_clocks "
                "(owner INTEGER NOT NULL,chat INTEGER NOT NULL,user_at REAL NOT NULL DEFAULT 0,"
                "reply_at REAL NOT NULL DEFAULT 0,PRIMARY KEY(owner,chat))"
            )

    @staticmethod
    def _validate(at: float) -> None:
        if not math.isfinite(at) or not 0 < at < 253402290000:
            raise ValueError("Некорректная метка сообщения.")

    async def receive(
        self, owner: int, chat: int | None, at: float
    ) -> ConversationTiming:
        self._validate(at)
        scope = chat or 0

        def write() -> ConversationTiming:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT user_at,reply_at FROM conversation_clocks WHERE owner=? AND chat=?",
                    (owner, scope),
                ).fetchone()
                previous = float(row[0]) if row else 0
                reply = float(row[1]) if row else 0
                db.execute(
                    "INSERT INTO conversation_clocks(owner,chat,user_at) VALUES(?,?,?) "
                    "ON CONFLICT(owner,chat) DO UPDATE SET user_at=max(user_at,excluded.user_at)",
                    (owner, scope, at),
                )
                return ConversationTiming(at, previous, reply)

        return await finish_operation(asyncio.to_thread(write))

    async def replied(self, owner: int, chat: int | None, at: float) -> None:
        self._validate(at)

        def write() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "INSERT INTO conversation_clocks(owner,chat,reply_at) VALUES(?,?,?) "
                    "ON CONFLICT(owner,chat) DO UPDATE SET reply_at=max(reply_at,excluded.reply_at)",
                    (owner, chat or 0, at),
                )

        await finish_operation(asyncio.to_thread(write))
