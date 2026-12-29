"""Очередь ссылок на обычные ответы. Тексты остаются в каталоге исправлений."""

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import dataclass

from protogen_delta.core.async_completion import finish_operation
from protogen_delta.repositories.reply_revisions import ReplyRevisionsRepository

WINDOW = 12 * 3600
COLLECT = 3600


@dataclass(frozen=True)
class Mark:
    key: str
    mid: int
    update: int
    emoji: str
    at: float
    question: str
    answer: str
    before: str
    after: str


class ReactionPool:
    def __init__(self, revisions: ReplyRevisionsRepository) -> None:
        self.path = revisions.path
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS reaction_pool(
                    owner INTEGER NOT NULL,mid INTEGER NOT NULL,source TEXT NOT NULL,
                    seq INTEGER NOT NULL,symbol TEXT NOT NULL,at REAL NOT NULL,
                    reviewed REAL NOT NULL DEFAULT 0, picked INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(owner,mid));
                CREATE INDEX IF NOT EXISTS pool_source ON reaction_pool(source);
                CREATE INDEX IF NOT EXISTS pool_age ON reaction_pool(reviewed,at);
                CREATE TRIGGER IF NOT EXISTS pool_delete AFTER DELETE ON reply_revisions
                BEGIN DELETE FROM reaction_pool WHERE source=old.key; END;
                CREATE TRIGGER IF NOT EXISTS pool_edit AFTER UPDATE OF version ON reply_revisions
                WHEN old.version!=new.version
                BEGIN DELETE FROM reaction_pool WHERE source=old.key; END;
            """)

    async def record(
        self, owner: int, mid: int, seq: int, symbol: str, at: float
    ) -> None:
        def write() -> None:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "INSERT INTO reaction_pool(owner,mid,source,seq,symbol,at) "
                    "SELECT owner,?,key,?,?,? FROM reply_revisions r WHERE owner=? AND chat=? "
                    "AND recallable AND version=applied AND created_at BETWEEN ? AND ? "
                    "AND EXISTS(SELECT 1 FROM json_each(r.reply_ids) WHERE value=?) "
                    "AND NOT EXISTS(SELECT 1 FROM reaction_pool WHERE source=r.key AND reviewed>0) "
                    "LIMIT 1 ON CONFLICT(owner,mid) DO UPDATE SET seq=excluded.seq,symbol=excluded.symbol,"
                    "at=CASE WHEN symbol='' THEN excluded.at ELSE at END WHERE excluded.seq>seq AND reviewed=0",
                    (mid, seq, symbol, at, owner, owner, at - 6 * 86400, at + 60, mid),
                )

        await finish_operation(asyncio.to_thread(write))

    async def due(self, now: float) -> list[int]:
        def read() -> list[int]:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("DELETE FROM reaction_pool WHERE at<=?", (now - 7 * 86400,))
                return [
                    int(row[0])
                    for row in db.execute(
                        "SELECT owner FROM reaction_pool p WHERE reviewed=0 AND symbol!='' "
                        "AND at>? AND at<=? AND NOT EXISTS(SELECT 1 FROM reaction_pool q "
                        "WHERE q.owner=p.owner AND q.reviewed>0 AND q.reviewed>?) GROUP BY owner ORDER BY min(at)",
                        (now - WINDOW, now - COLLECT, now - WINDOW),
                    )
                ]

        return await asyncio.to_thread(read)

    @staticmethod
    def _marks(db: sqlite3.Connection, owner: int, now: float) -> list[Mark]:
        rows = db.execute(
            "SELECT r.key,p.mid,p.seq,p.symbol,p.at,r.source_text,r.output,r.created_at "
            "FROM reaction_pool p JOIN reply_revisions r ON r.key=p.source AND r.owner=p.owner "
            "WHERE p.owner=? AND p.reviewed=0 AND p.symbol!='' AND p.at>? AND p.at<=? "
            "AND r.recallable AND r.applied=r.version ORDER BY p.at,p.mid",
            (owner, now - WINDOW, now),
        ).fetchall()

        # Отдельные ответы могут дословно повторять одну шутку в соседних
        # окнах. Сверяемся с уже выбранными, не копируя их в новую таблицу.
        def normalized(answer: str) -> str:
            return " ".join(answer.casefold().split()).strip(" .!?…")

        used = {
            normalized(row[0])
            for row in db.execute(
                "SELECT r.output FROM reaction_pool p JOIN reply_revisions r ON r.key=p.source "
                "AND r.owner=p.owner WHERE p.owner=? AND p.picked=1 AND p.reviewed>? "
                "AND r.recallable AND r.applied=r.version",
                (owner, now - 6 * 86400),
            )
        }

        def neighbor(at: float, previous: bool) -> str:
            op, order = ("<", "DESC") if previous else (">", "ASC")
            row = db.execute(
                "SELECT source_text,output,recallable FROM reply_revisions WHERE owner=? AND chat=? "
                f"AND created_at {op} ? AND created_at BETWEEN ? AND ? ORDER BY created_at {order} LIMIT 1",
                (owner, owner, at, at - 1800, at + 1800),
            ).fetchone()
            return (
                ("Собеседник: " + row[0][:240] + " Дельта: " + row[1][:240])
                if row and row[2]
                else ""
            )

        return [
            Mark(
                r[0],
                r[1],
                r[2],
                r[3],
                r[4],
                r[5],
                r[6],
                neighbor(r[-1], True),
                neighbor(r[-1], False),
            )
            for r in rows
            if normalized(r[6]) not in used
        ]

    async def marks(self, owner: int, now: float) -> list[Mark]:
        def read() -> list[Mark]:
            with closing(sqlite3.connect(self.path)) as db:
                return self._marks(db, owner, now)

        return await asyncio.to_thread(read)

    async def consume(
        self, owner: int, now: float, marks: list[Mark], picked: int = 0
    ) -> bool:
        """Списать окно до сетевой отправки. Любая смена реакции отменяет старый выбор."""

        def write() -> bool:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if not marks or marks != self._marks(db, owner, now):
                    return False
                db.execute(
                    "UPDATE reaction_pool SET reviewed=?,picked=(mid=?) WHERE owner=? AND reviewed=0 AND at<=?",
                    (now, picked, owner, now),
                )
                return True

        return await finish_operation(asyncio.to_thread(write))
