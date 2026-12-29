"""Одноразовые поводы спросить о собственном плане пользователя."""

import asyncio
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from protogen_delta.core.async_completion import finish_operation
from protogen_delta.core.conversation_threads import CLARIFY, TTL
from protogen_delta.core.initiative_followup import (
    FollowupPlan,
    PlanEdit,
    extract_followup_plan,
    followup_preference,
    moved_plan,
    plan_edit,
    plan_key,
    plan_label,
    split_exams,
    visible_plan_text,
)
from protogen_delta.core.memory_origin import MemoryOrigin
from protogen_delta.repositories.memory_origins import (
    bind_origin,
    initialize_origins,
    invalidate_origin,
    writable_origin,
)


@dataclass(frozen=True, slots=True)
class DueFollowup:
    id: int
    source: str
    event_day: str


class InitiativeFollowupsRepository:
    def __init__(self, data_dir: Path) -> None:
        self._path = data_dir / "memories.db"
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS initiative_followups ("
                "id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES engagement(user_id) ON DELETE CASCADE,"
                "topic TEXT NOT NULL,source TEXT NOT NULL,event_day TEXT NOT NULL,"
                "due_at REAL NOT NULL,expires_at REAL NOT NULL,selected_at REAL NOT NULL DEFAULT 0,"
                "closed_at REAL NOT NULL DEFAULT 0,UNIQUE(user_id,topic,event_day))"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS followups_owner_due ON initiative_followups(user_id,due_at)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS followups_expiry ON initiative_followups(expires_at)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS initiative_followup_preferences ("
                "user_id INTEGER PRIMARY KEY REFERENCES engagement(user_id) ON DELETE CASCADE,"
                "enabled INTEGER NOT NULL)"
            )

            columns = {
                r[1] for r in db.execute("PRAGMA table_info(initiative_followups)")
            }
            if "outcome" not in columns:
                db.execute(
                    "ALTER TABLE initiative_followups ADD COLUMN outcome TEXT NOT NULL DEFAULT ''"
                )
            if "muted" not in columns:
                db.execute(
                    "ALTER TABLE initiative_followups ADD COLUMN muted INTEGER NOT NULL DEFAULT 0"
                )
                db.execute(
                    "ALTER TABLE initiative_followups ADD COLUMN updated_at REAL NOT NULL DEFAULT 0"
                )
                # Прежнее ограничение уникальности исключает коллизии в старой базе.
                for row_id, topic, source in db.execute(
                    "SELECT id,topic,source FROM initiative_followups WHERE topic IN ('exam','discussion')"
                ).fetchall():
                    db.execute(
                        "UPDATE initiative_followups SET topic=? WHERE id=?",
                        (plan_key(topic, source), row_id),
                    )
            initialize_origins(db, "followup")

    async def invalidate_source(
        self, user_id: int, origin: MemoryOrigin, sources: tuple[str, ...] = ()
    ) -> int:
        return await invalidate_origin(self._path, user_id, origin, sources)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    async def observe(
        self,
        user_id: int,
        messages: Sequence[str],
        now: float,
        *,
        target: str | None = None,
    ) -> str:
        return await finish_operation(
            asyncio.to_thread(self._observe, user_id, tuple(messages), now, target)
        )

    def _observe(
        self, user_id: int, messages: tuple[str, ...], now: float, target: str | None
    ) -> str:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not writable_origin(db, user_id):
                return ""
            db.execute("DELETE FROM initiative_followups WHERE expires_at<=?", (now,))
            context = ""
            for message in messages[:8]:
                visible = visible_plan_text(message)
                preference = (
                    followup_preference(visible)
                    if visible == message.strip() and "?" not in visible
                    else None
                )
                if preference is not None:
                    db.execute(
                        "INSERT INTO initiative_followup_preferences VALUES (?,?) "
                        "ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled",
                        (user_id, int(preference)),
                    )
                    if not preference:
                        db.execute(
                            "UPDATE initiative_followups SET closed_at=?,updated_at=? WHERE user_id=? AND closed_at=0",
                            (now, now, user_id),
                        )
                    continue
                edit = plan_edit(message, now, target)
                if edit:
                    context = self._edit(db, user_id, edit, now)
                    continue
                enabled = db.execute(
                    "SELECT enabled FROM initiative_followup_preferences WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                if enabled and not enabled[0]:
                    continue
                for part in split_exams(message):
                    plan = extract_followup_plan(part, now)
                    if plan:
                        self._put(db, user_id, plan, now)
            return context

    @staticmethod
    def _put(
        db: sqlite3.Connection,
        user_id: int,
        plan: FollowupPlan,
        now: float,
        restore_id: int = 0,
    ) -> None:
        key = plan_key(plan.topic, plan.source)
        # Одно дело на предмет. Смена даты не занимает второго места.
        previous = db.execute(
            "SELECT id,muted FROM initiative_followups WHERE user_id=? AND topic=? AND closed_at=0 AND selected_at=0",
            (user_id, key),
        ).fetchone()
        if (
            not previous
            and db.execute(
                "SELECT count(*) FROM initiative_followups WHERE user_id=? AND selected_at=0 AND closed_at=0",
                (user_id,),
            ).fetchone()[0]
            >= 5
        ):
            return
        existing = db.execute(
            "SELECT id,selected_at FROM initiative_followups WHERE user_id=? AND topic=? AND event_day=?",
            (user_id, key, plan.event_day),
        ).fetchone()
        if existing and existing[1]:
            return
        if not previous:
            previous = db.execute(
                "SELECT id,muted FROM initiative_followups WHERE user_id=? AND topic=? AND selected_at=0 "
                "AND (id=? OR outcome='postponed') ORDER BY updated_at DESC LIMIT 1",
                (user_id, key, restore_id),
            ).fetchone()
        if previous and not existing:
            db.execute(
                "UPDATE initiative_followups SET source=?,event_day=?,due_at=?,expires_at=?,"
                "updated_at=?,closed_at=0,outcome='moved' "
                "WHERE id=? AND user_id=?",
                (
                    plan.source,
                    plan.event_day,
                    plan.due_at,
                    plan.expires_at,
                    now,
                    previous[0],
                    user_id,
                ),
            )
            bind_origin(db, user_id, "followup", previous[0])
            return
        if previous and existing and previous[0] != existing[0]:
            db.execute(
                "UPDATE initiative_followups SET closed_at=?,updated_at=?,outcome='' WHERE id=? AND user_id=?",
                (now, now, previous[0], user_id),
            )
        db.execute(
            "INSERT INTO initiative_followups(user_id,topic,source,event_day,due_at,expires_at,updated_at,muted) "
            "VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id,topic,event_day) DO UPDATE SET "
            "source=excluded.source,due_at=excluded.due_at,expires_at=excluded.expires_at,closed_at=0,"
            "outcome='',updated_at=excluded.updated_at,muted=max(initiative_followups.muted,excluded.muted) "
            "WHERE initiative_followups.selected_at=0",
            (
                user_id,
                key,
                plan.source,
                plan.event_day,
                plan.due_at,
                plan.expires_at,
                now,
                previous[1] if previous else 0,
            ),
        )
        row = db.execute(
            "SELECT id FROM initiative_followups WHERE user_id=? AND topic=? AND event_day=?",
            (user_id, key, plan.event_day),
        ).fetchone()
        if row:
            bind_origin(db, user_id, "followup", row[0])

    def _edit(
        self, db: sqlite3.Connection, user_id: int, edit: PlanEdit, now: float
    ) -> str:
        if edit.key == "*":
            db.execute("DELETE FROM initiative_followups WHERE user_id=?", (user_id,))
            return ""
        rows = [
            (row_id, source, day, muted, outcome, closed)
            for row_id, topic, source, day, muted, closed, used, outcome in db.execute(
                "SELECT id,topic,source,event_day,muted,closed_at,selected_at,outcome "
                "FROM initiative_followups WHERE user_id=? ORDER BY updated_at DESC,id DESC",
                (user_id,),
            )
            if (not edit.key or topic == edit.key or topic.startswith(edit.key + "@"))
            and (
                not closed
                or edit.action == "forget"
                or (
                    edit.action in {"reopen", "read"}
                    and outcome
                    in {"cancelled", "finished", "failed", "postponed", "closed"}
                )
                or (edit.action == "move" and outcome == "postponed")
            )
            and (not used or edit.action in {"read", "forget", "close"})
            and (edit.days is None or day in edit.days)
        ]
        if not rows:
            return ""
        if (
            edit.key == "discussion"
            and db.execute(
                "SELECT 1 FROM shared_decisions WHERE user_id=? AND field LIKE 'thread:%' "
                "AND field NOT LIKE 'thread:past/%' AND CAST(value AS REAL)>? LIMIT 1",
                (user_id, now - TTL),
            ).fetchone()
        ):
            return CLARIFY
        if len(rows) > 1 and edit.action not in {"mute", "read", "forget"}:
            return CLARIFY
        if edit.action == "read":
            facts = []
            for _, source, day, muted, outcome, closed in rows[:5]:
                status = {
                    "finished": "завершено, не приписывай результат",
                    "failed": "собеседник сообщил, что не сдал экзамен",
                    "cancelled": "отменено",
                    "postponed": "перенесено, новая дата неизвестна",
                    "closed": "тема закрыта, результат неизвестен",
                    "moved": "перенесено, результат неизвестен",
                }.get(outcome, "результат неизвестен")
                date_info = "" if outcome == "postponed" else f" (дата плана {day})"
                facts.append(
                    f"{plan_label(source)!r}{date_info} — {status}."
                    + (" Сам не спрашивай об этом." if muted or closed else "")
                )
            header = (
                "Закрытые поводы из слов собеседника. "
                if all(r[5] for r in rows)
                else "Планы из слов собеседника. "
            )
            return header + "Даты по Москве. " + " ".join(facts)
        for row_id, source, day, muted, outcome, closed in rows:
            if edit.action == "forget":
                db.execute(
                    "DELETE FROM initiative_followups WHERE user_id=? AND id=?",
                    (user_id, row_id),
                )
            elif edit.action in {"mute", "allow"}:
                db.execute(
                    "UPDATE initiative_followups SET muted=?,updated_at=? WHERE user_id=? AND id=?",
                    (int(edit.action == "mute"), now, user_id, row_id),
                )
            elif edit.action == "reopen" and not edit.destination:
                if outcome == "postponed":
                    return "Новый срок неясен. Уточни дату одним вопросом."
                if closed:
                    db.execute(
                        "UPDATE initiative_followups SET closed_at=0,updated_at=?,outcome='' "
                        "WHERE user_id=? AND id=? AND selected_at=0 AND "
                        "(SELECT count(*) FROM initiative_followups WHERE user_id=? "
                        "AND closed_at=0 AND selected_at=0)<5",
                        (now, user_id, row_id, user_id),
                    )
            elif edit.action in {"move", "reopen"} and edit.destination:
                moved = moved_plan(source, edit.destination, now)
                if moved is None:
                    db.execute(
                        "UPDATE initiative_followups SET closed_at=?,updated_at=?,outcome='postponed' "
                        "WHERE user_id=? AND id=?",
                        (now, now, user_id, row_id),
                    )
                    return "Новый срок неясен. Уточни дату одним вопросом."
                self._put(db, user_id, moved, now, restore_id=row_id)
            else:
                db.execute(
                    "UPDATE initiative_followups SET closed_at=?,updated_at=?,outcome=? WHERE user_id=? AND id=?",
                    (
                        now,
                        now,
                        "postponed" if edit.action == "move" else edit.outcome,
                        user_id,
                        row_id,
                    ),
                )
        return ""

    async def due(self, user_id: int, now: float) -> DueFollowup | None:
        return await asyncio.to_thread(self._due, user_id, now)

    def _due(self, user_id: int, now: float) -> DueFollowup | None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM initiative_followups WHERE expires_at<?", (now,))
            row = db.execute(
                "SELECT id,source,event_day FROM initiative_followups "
                "WHERE user_id=? AND selected_at=0 AND closed_at=0 AND muted=0 AND due_at<=? AND expires_at>? "
                "AND COALESCE((SELECT enabled FROM initiative_followup_preferences WHERE user_id=?),1)=1 "
                "ORDER BY due_at,id LIMIT 1",
                (user_id, now, now, user_id),
            ).fetchone()
        return DueFollowup(*row) if row else None

    async def select(self, user_id: int, row_id: int, now: float) -> bool:
        """Одноразовый повод: после выбора не повторять даже при молчании/ошибке модели."""
        return await finish_operation(
            asyncio.to_thread(self._select, user_id, row_id, now)
        )

    def _select(self, user_id: int, row_id: int, now: float) -> bool:
        with closing(self._connect()) as db, db:
            return (
                db.execute(
                    "UPDATE initiative_followups SET selected_at=? WHERE id=? AND user_id=? "
                    "AND selected_at=0 AND closed_at=0 AND muted=0 AND due_at<=? AND expires_at>?",
                    (now, row_id, user_id, now, now),
                ).rowcount
                == 1
            )

    async def forget_sources(self, user_id: int, sources: tuple[str, ...]) -> None:
        await finish_operation(
            asyncio.to_thread(self._forget_sources, user_id, sources)
        )

    async def close_matching(
        self, user_id: int, now: float, predicate: Callable[[str], bool]
    ) -> None:
        """Сохранить закрытие темы, даже когда её флаг уйдёт из короткой истории."""
        await finish_operation(
            asyncio.to_thread(self._close_matching, user_id, now, predicate)
        )

    def _close_matching(
        self, user_id: int, now: float, predicate: Callable[[str], bool]
    ) -> None:
        with closing(self._connect()) as db, db:
            rows = db.execute(
                "SELECT id,source FROM initiative_followups WHERE user_id=? AND closed_at=0",
                (user_id,),
            ).fetchall()
            for row_id, source in rows:
                if predicate(source):
                    db.execute(
                        "UPDATE initiative_followups SET closed_at=? WHERE id=? AND user_id=?",
                        (now, row_id, user_id),
                    )

    def _forget_sources(self, user_id: int, sources: tuple[str, ...]) -> None:
        with closing(self._connect()) as db, db:
            if not sources:
                db.execute(
                    "DELETE FROM initiative_followups WHERE user_id=?", (user_id,)
                )
                return
            rows = db.execute(
                "SELECT id,source FROM initiative_followups WHERE user_id=?", (user_id,)
            ).fetchall()
            for row_id, text in rows:
                if any(
                    source.strip() and source.casefold() in text.casefold()
                    for source in sources
                ):
                    db.execute(
                        "DELETE FROM initiative_followups WHERE id=? AND user_id=?",
                        (row_id, user_id),
                    )
