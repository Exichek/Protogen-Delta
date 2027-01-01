"""SQLite-хранилище эпизодической памяти и проактивного общения."""

import asyncio
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from pathlib import Path
from random import uniform
from typing import Literal

from protogen_delta.core.async_completion import finish_operation
from protogen_delta.core.conversation_threads import PAST
from protogen_delta.core.conversation_threads import TTL as THREAD_TTL
from protogen_delta.core.conversation_threads import ThreadChange, update_threads
from protogen_delta.core.emoticons import STYLE_KEY, TOKENS, decode_emoticons
from protogen_delta.core.episode_significance import GAINS, MEANING, WINDOW
from protogen_delta.core.initiative_limits import (
    QUIET_RESUME_MAX_SECONDS,
    QUIET_RESUME_MIN_SECONDS,
)
from protogen_delta.core.initiative_preferences import InitiativePreferences
from protogen_delta.core.memory_origin import MemoryOrigin, memory_origin
from protogen_delta.core.memory_revisions import (
    retains_revision,
    revision_note,
    revision_priority,
)
from protogen_delta.core.memory_search import (
    SEARCH_VERSION,
    memory_index_text,
    memory_terms,
    recall_terms,
    related_terms,
)
from protogen_delta.core.speech_style import SPEECH_KEY, decode_speech
from protogen_delta.repositories.initiative import (
    DAILY_LIMIT,
    MIN_INTERVAL_SECONDS,
    MSK,
)
from protogen_delta.repositories.memory_origins import (
    bind_origin,
    clear_origins,
    initialize_origins,
    invalidate_origin,
    writable_origin,
)

MemoryKind = Literal["grievance", "funny", "topic"]


@dataclass(frozen=True, slots=True)
class Memory:
    """Один значимый эпизод общения с пользователем."""

    kind: MemoryKind
    text: str
    created_at: float
    importance: int = 1


@dataclass(frozen=True, slots=True)
class ProactiveCandidate:
    """Пользователь, которому можно написать проактивно."""

    user_id: int
    unanswered_count: int
    activity_version: int = 0
    kind: str = "text"
    force_text: bool = False
    games: str = "neutral"


class MemoriesRepository:
    """Хранить эпизоды, активность и настройки проактивных сообщений."""

    def __init__(
        self,
        data_dir: Path,
        *,
        max_memories_per_user: int = 50,
        random_delay: Callable[[float, float], float] = uniform,
    ) -> None:
        if max_memories_per_user <= 0:
            raise ValueError("max_memories_per_user должен быть больше нуля")
        self._path = data_dir / "memories.db"
        self._max_memories = max_memories_per_user
        self._random_delay = random_delay
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    async def invalidate_source(
        self, user_id: int, origin: MemoryOrigin, sources: tuple[str, ...] = ()
    ) -> int:
        return await invalidate_origin(self._path, user_id, origin, sources)

    async def shared_values(
        self, user_id: int, update: tuple[str, str] | None = None
    ) -> dict[str, str]:
        """Атомарно заменить одно решение и получить текущие значения владельца."""
        return await finish_operation(
            asyncio.to_thread(self._shared_values_sync, user_id, update)
        )

    def _shared_values_sync(
        self, user_id: int, update: tuple[str, str] | None
    ) -> dict[str, str]:
        with closing(self._connect()) as db, db:
            if update is not None:
                db.execute("BEGIN IMMEDIATE")
            if update is not None and writable_origin(db, user_id):
                key, value = update
                db.execute(
                    "INSERT INTO shared_decisions(user_id,field,value) VALUES(?,?,?) "
                    "ON CONFLICT(user_id,field) DO UPDATE SET value=excluded.value",
                    (user_id, key, value),
                )
                bind_origin(db, user_id, "decision", key)
                if key.startswith("moment:"):
                    db.execute(
                        "DELETE FROM shared_decisions WHERE rowid IN (SELECT rowid FROM shared_decisions "
                        "WHERE user_id=? AND field LIKE 'moment:%' ORDER BY rowid DESC LIMIT -1 OFFSET 12)",
                        (user_id,),
                    )
            return dict(
                db.execute(
                    "SELECT field,value FROM shared_decisions WHERE user_id=? ORDER BY rowid",
                    (user_id,),
                )
            )

    async def conversation_threads(
        self,
        user_id: int,
        now: float,
        change: ThreadChange | None,
        *,
        details: bool = False,
    ) -> dict[str, str]:
        """Наружу отдавать только ключи и время. Для ответа доступны также короткие названия."""

        def update() -> dict[str, str]:
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "DELETE FROM shared_decisions WHERE user_id=? AND field LIKE 'thread:%' AND "
                    "CAST(value AS REAL) <= ?",
                    (user_id, now - THREAD_TTL),
                )
                values = dict(
                    db.execute(
                        "SELECT field,value FROM shared_decisions WHERE user_id=? AND field LIKE 'thread:%'",
                        (user_id,),
                    )
                )
                if change:
                    before = values.copy()
                    update_threads(values, change, now)
                    db.executemany(
                        "DELETE FROM shared_decisions WHERE user_id=? AND field=?",
                        [(user_id, key) for key in before.keys() - values.keys()],
                    )
                    db.executemany(
                        "INSERT OR REPLACE INTO shared_decisions(user_id,field,value) VALUES(?,?,?)",
                        [
                            (user_id, key, value)
                            for key, value in values.items()
                            if before.get(key) != value
                        ],
                    )
                return (
                    values
                    if details
                    else {
                        k: v.partition("|")[0]
                        for k, v in values.items()
                        if not k.startswith(PAST)
                    }
                )

        return await asyncio.to_thread(update)

    async def emoticon_style(
        self,
        user_id: int,
        tokens: tuple[str, ...],
        preference: str | None = None,
        *,
        speech: tuple[int, ...] = (),
        profanity: str | None = None,
    ) -> dict[str, str]:
        """Обновить окно привычек атомарно, не записывая исходные сообщения."""

        def update() -> dict[str, str]:
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                values = dict(
                    db.execute(
                        "SELECT field,value FROM shared_decisions WHERE user_id=? "
                        "AND field IN (?, ?, 'emoji', 'style', 'profanity')",
                        (user_id, STYLE_KEY, SPEECH_KEY),
                    )
                )
                recent = decode_emoticons(values.get(STYLE_KEY, "[]"))
                changes = []
                if tokens:
                    recent = (*recent, *(token for token in tokens if token in TOKENS))[
                        -96:
                    ]
                    changes.append((STYLE_KEY, json.dumps(recent, ensure_ascii=False)))
                if preference is not None:
                    changes.append(("emoji", preference))
                if profanity is not None:
                    changes.append(("profanity", profanity))
                if speech:
                    samples = (
                        *decode_speech(values.get(SPEECH_KEY, "[]")),
                        *(n for n in speech if type(n) is int and 0 <= n <= 15),
                    )[-64:]
                    changes.append((SPEECH_KEY, json.dumps(samples)))
                for key, value in changes:
                    db.execute(
                        "INSERT INTO shared_decisions(user_id,field,value) VALUES(?,?,?) "
                        "ON CONFLICT(user_id,field) DO UPDATE SET value=excluded.value",
                        (user_id, key, value),
                    )
                    values[key] = value
                return values

        return await asyncio.to_thread(update)

    async def clear_decisions(self, user_id: int) -> None:
        def clear() -> None:
            with closing(self._connect()) as db, db:
                db.execute("DELETE FROM shared_decisions WHERE user_id=?", (user_id,))

        await asyncio.to_thread(clear)

    async def remember(
        self,
        user_id: int,
        kind: MemoryKind,
        text: str,
        created_at: float,
        *,
        importance: int = 1,
        ordinary: bool = False,
    ) -> None:
        """Сохранить эпизод; при переполнении сначала удалять менее важные."""
        if type(importance) is not int or not 1 <= importance <= 3:
            raise ValueError("importance должен быть целым числом от 1 до 3")
        await finish_operation(
            asyncio.to_thread(
                self._remember_sync,
                user_id,
                kind,
                text,
                created_at,
                importance,
                ordinary,
            )
        )

    async def record_impact(self, user_id: int, item: Memory, key: str) -> bool:
        """Привязать значимость только к доставленному и всё ещё существующему эпизоду."""
        if key not in MEANING:
            return False

        def mark() -> bool:
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT id,ordinary,impact FROM memories WHERE user_id=? AND kind=? AND text=? AND created_at=?",
                    (user_id, item.kind, item.text, item.created_at),
                ).fetchone()
                if (
                    not row
                    or (row[2] and key in GAINS)
                    or (not row[1] and not (key == "hurt" and item.kind == "grievance"))
                ):
                    return False
                if key in GAINS:
                    # Подтверждение и чтение разделены. Даже два параллельных
                    # обработчика не усиливают отношения одним и тем же поводом.
                    previous = db.execute(
                        "SELECT impact,impact_at,text FROM memories WHERE user_id=? AND impact!='' AND impact_at>=?",
                        (user_id, item.created_at - WINDOW),
                    )
                    signature = memory_terms(item.text, limit=32)
                    for kind, at, text in previous:
                        if kind in GAINS and (
                            item.created_at - at < (43200 if kind == key else 10800)
                            or memory_terms(text, limit=32) == signature
                        ):
                            return False
                db.execute(
                    "UPDATE memories SET impact=?,impact_at=? WHERE user_id=? AND id=?",
                    (key, item.created_at, user_id, row[0]),
                )
                db.execute(
                    "UPDATE memories SET impact='',impact_at=0 WHERE user_id=? AND impact!='' AND "
                    "(impact_at<? OR id NOT IN (SELECT id FROM memories WHERE user_id=? AND impact!='' "
                    "ORDER BY impact_at DESC,id DESC LIMIT 8))",
                    (user_id, item.created_at - WINDOW, user_id),
                )
                return True

        return await asyncio.to_thread(mark)

    async def meaningful(self, user_id: int, now: float) -> list[tuple[str, Memory]]:
        def load() -> list[tuple[str, Memory]]:
            with closing(self._connect()) as db:
                rows = db.execute(
                    "SELECT impact,kind,text,created_at,importance FROM memories WHERE user_id=? "
                    "AND ordinary=1 AND kind IN ('topic','funny') AND impact!='' "
                    "AND impact_at BETWEEN ? AND ? ORDER BY impact_at DESC,id DESC LIMIT 8",
                    (user_id, now - WINDOW, now),
                )
                return [(key, Memory(*fields)) for key, *fields in rows if key in GAINS]

        return await asyncio.to_thread(load)

    async def impacts(self, user_id: int, now: float) -> list[tuple[str, float]]:
        def load() -> list[tuple[str, float]]:
            with closing(self._connect()) as db:
                return db.execute(
                    "SELECT impact,impact_at FROM memories WHERE user_id=? AND impact!='' "
                    "AND impact_at BETWEEN ? AND ? ORDER BY impact_at DESC,id DESC LIMIT 8",
                    (user_id, now - WINDOW, now),
                ).fetchall()

        return await asyncio.to_thread(load)

    async def ordinary(self, user_id: int) -> list[Memory]:
        """Только подтверждённые собственные реплики из обычного личного чата."""

        def load() -> list[Memory]:
            with closing(self._connect()) as db:
                rows = db.execute(
                    "SELECT kind,text,created_at,importance FROM memories WHERE user_id=? "
                    "AND ordinary=1 AND kind IN ('topic','funny') ORDER BY created_at DESC,id DESC LIMIT 100",
                    (user_id,),
                )
                return [Memory(*row) for row in rows]

        return await asyncio.to_thread(load)

    async def following_episodes(
        self, user_id: int, sources: list[Memory]
    ) -> dict[Memory, list[tuple[str, float]]]:
        """Лишь соседние обычные реплики владельца. Другие режимы прерывают цепочку."""

        def load() -> dict[Memory, list[tuple[str, float]]]:
            result: dict[Memory, list[tuple[str, float]]] = {}
            with closing(self._connect()) as db:
                for source in sources[:3]:
                    rows = db.execute(
                        "SELECT m.ordinary,m.kind,m.text,m.created_at "
                        "FROM memories s JOIN memories m ON m.user_id=s.user_id "
                        "WHERE s.user_id=? AND s.kind=? AND s.text=? AND s.created_at=? AND s.ordinary=1 "
                        "AND s.kind IN ('topic','funny') AND (m.created_at,m.id)>=(s.created_at,s.id) "
                        "AND m.created_at<=s.created_at+600 ORDER BY m.created_at,m.id LIMIT 8",
                        (user_id, source.kind, source.text, source.created_at),
                    )
                    if rows.fetchone() is None:
                        continue
                    result[source] = []
                    for ordinary, kind, text, at in rows:
                        if not ordinary or kind not in {"topic", "funny"}:
                            break
                        result[source].append((text, at))
            return result

        return await asyncio.to_thread(load)

    async def recent(self, user_id: int, limit: int = 8) -> list[Memory]:
        """Вернуть последние эпизоды от новых к старым."""
        return await asyncio.to_thread(self._recent_sync, user_id, limit)

    async def search(
        self, user_id: int, query: str, limit: int = 3, *, ordinary: bool = False
    ) -> list[Memory]:
        """Искать во всех эпизодах этого пользователя, учитывая важность."""
        terms = recall_terms(query) if ordinary else memory_terms(query, limit=16)
        if limit <= 0 or not terms:
            return []
        matches = await asyncio.to_thread(self._search_sync, user_id, terms, limit)
        if not matches and (extra := related_terms(terms)):
            matches = await asyncio.to_thread(self._search_sync, user_id, extra, limit)
        return matches

    def _search_sync(
        self, user_id: int, terms: tuple[str, ...], limit: int
    ) -> list[Memory]:
        # Только нормализованные слова; операторы пользователя не становятся MATCH.
        expression = " OR ".join(f'"{term}"' for term in terms)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT m.kind, m.text, m.created_at, m.importance
                FROM memories_fts JOIN memories m ON m.id = memories_fts.rowid
                WHERE memories_fts MATCH ? AND m.user_id = ?
                ORDER BY bm25(memories_fts) * (1 + 0.15 * (m.importance - 1)),
                         m.created_at DESC, m.id DESC
                LIMIT ?
                """,
                (expression, user_id, limit),
            ).fetchall()
        return [Memory(*row) for row in rows]

    async def note_user_activity(
        self,
        user_id: int,
        at: float,
        *,
        wishes: InitiativePreferences | None = None,
    ) -> None:
        """Зафиксировать сообщение пользователя и сбросить счётчик молчания."""
        await finish_operation(
            asyncio.to_thread(self._note_user_activity_sync, user_id, at, wishes)
        )

    async def note_dialogue_activity(self, user_id: int, at: float) -> None:
        """Учесть доставленный обычный ответ, не считая его ответом пользователя."""
        await finish_operation(
            asyncio.to_thread(self._note_dialogue_activity_sync, user_id, at)
        )

    def _note_dialogue_activity_sync(self, user_id: int, at: float) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE engagement SET "
                "last_dialogue_activity_at=MAX(last_dialogue_activity_at,?), "
                "next_proactive_at=CASE WHEN engagement.unanswered_count=0 THEN NULL "
                "ELSE engagement.next_proactive_at END, "
                "next_sticker_at=CASE WHEN engagement.unanswered_count=0 THEN NULL "
                "ELSE engagement.next_sticker_at END, "
                "proactive_kind=CASE WHEN engagement.unanswered_count=0 THEN 'text' "
                "ELSE engagement.proactive_kind END, "
                "activity_version=engagement.activity_version+1 WHERE user_id=?",
                (at, user_id),
            )

    async def set_proactive(self, user_id: int, enabled: bool, at: float) -> None:
        """Изменить согласие пользователя на проактивные сообщения."""
        await asyncio.to_thread(self._set_proactive_sync, user_id, enabled, at)

    async def proactive_enabled(self, user_id: int) -> bool:
        """Вернуть текущую настройку; для нового пользователя она включена."""
        return await asyncio.to_thread(self._proactive_enabled_sync, user_id)

    async def suspend_proactive_delivery(self, user_id: int) -> None:
        """Приостановить недоступный чат до новой активности, сохранив настройку."""
        await asyncio.to_thread(self._suspend_proactive_delivery_sync, user_id)

    def _suspend_proactive_delivery_sync(self, user_id: int) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE engagement SET delivery_suspended = 1 WHERE user_id = ?",
                (user_id,),
            )

    async def enable_proactive_for_all(self) -> None:
        """Включить фоновые сообщения всем известным пользователям."""
        await asyncio.to_thread(self._enable_proactive_for_all_sync)

    async def due_candidates(
        self,
        *,
        now: float,
        idle_seconds: float,
        cooldown_seconds: float,
        limit: int,
        idle_max_seconds: float | None = None,
        sticker_delay: tuple[float, float] | None = None,
        initiative_limits: bool = False,
        quiet_end_at: float | None = None,
    ) -> list[ProactiveCandidate]:
        """Сохранить срок первого приглашения и найти готовые отправления."""
        maximum = idle_seconds if idle_max_seconds is None else idle_max_seconds
        if (
            not all(
                isfinite(value) and value > 0
                for value in (idle_seconds, maximum, cooldown_seconds)
            )
            or maximum < idle_seconds
        ):
            raise ValueError("Некорректные сроки фонового сообщения")
        if sticker_delay is not None and (
            not all(isfinite(value) and value > 0 for value in sticker_delay)
            or sticker_delay[1] < sticker_delay[0]
        ):
            raise ValueError("Некорректные сроки фонового стикера")
        return await asyncio.to_thread(
            self._due_candidates_sync,
            now,
            idle_seconds,
            cooldown_seconds,
            limit,
            None,
            maximum,
            sticker_delay,
            initiative_limits,
            quiet_end_at,
        )

    async def reaction_version(
        self, owner: int, now: float, *, limits: bool
    ) -> int | None:
        """Пауза, запреты и дневной лимит общие для всех поводов инициативы."""

        def read() -> int | None:
            with closing(self._connect()) as db:
                row = db.execute(
                    "SELECT activity_version FROM engagement WHERE user_id=? AND proactive_enabled=1 "
                    "AND delivery_suspended=0 AND unanswered_count=0 AND initiative_wait=0 "
                    "AND initiative_pause BETWEEN 0 AND ? AND last_user_message_at>0 "
                    "AND max(last_user_message_at,last_dialogue_activity_at)<=? "
                    "AND (last_proactive_at IS NULL OR last_proactive_at<=?)",
                    (owner, now, now - 900, now - MIN_INTERVAL_SECONDS),
                ).fetchone()
                if not row:
                    return None
                if (
                    limits
                    and db.execute(
                        "SELECT 1 FROM initiative_state WHERE user_id=? AND (deferred_until>? OR "
                        "(last_sent_at>0 AND last_sent_at>?) OR (sent_day=? AND sent_today>=?))",
                        (
                            owner,
                            now,
                            now - MIN_INTERVAL_SECONDS,
                            datetime.fromtimestamp(now, MSK).date().isoformat(),
                            DAILY_LIMIT,
                        ),
                    ).fetchone()
                ):
                    return None
                return int(row[0])

        return await asyncio.to_thread(read)

    async def note_proactive_sent(
        self,
        user_id: int,
        at: float,
        *,
        cooldown_seconds: float = 72000,
        activity_version: int | None = None,
        had_sticker: bool = False,
    ) -> None:
        """Зафиксировать доставленное проактивное сообщение."""
        await finish_operation(
            asyncio.to_thread(
                self._note_proactive_sent_sync,
                user_id,
                at,
                cooldown_seconds,
                activity_version,
                had_sticker,
            )
        )

    async def is_due(
        self,
        user_id: int,
        *,
        now: float,
        idle_seconds: float,
        cooldown_seconds: float,
        idle_max_seconds: float | None = None,
        activity_version: int | None = None,
        sticker_delay: tuple[float, float] | None = None,
        quiet_end_at: float | None = None,
    ) -> bool:
        """Проверить активность и настройку ещё раз после генерации сообщения."""
        candidates = await asyncio.to_thread(
            self._due_candidates_sync,
            now,
            idle_seconds,
            cooldown_seconds,
            1,
            user_id,
            idle_seconds if idle_max_seconds is None else idle_max_seconds,
            sticker_delay,
            quiet_end_at=quiet_end_at,
        )

        return bool(candidates) and (
            activity_version is None
            or candidates[0].activity_version == activity_version
        )

    async def choose_proactive_kind(
        self, user_id: int, kind: str, activity_version: int
    ) -> None:
        """Сохранить выбор один раз; повтор без ответа всегда остаётся текстом."""
        if kind not in {"text", "sticker", "both"}:
            raise ValueError("Неизвестная форма инициативы")
        await finish_operation(
            asyncio.to_thread(
                self._choose_proactive_kind_sync, user_id, kind, activity_version
            )
        )

    def _choose_proactive_kind_sync(
        self, user_id: int, kind: str, activity_version: int
    ) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE engagement SET proactive_kind=? WHERE user_id=? AND activity_version=? "
                "AND unanswered_count=0 AND (proactive_kind='undecided' OR ?='text') "
                "AND (force_proactive_text=0 OR ?='text')",
                (kind, user_id, activity_version, kind, kind),
            )

    async def note_proactive_sticker(self, user_id: int) -> None:
        """Успешный стикер после текста запрещает следующую инициативу стикером."""
        await finish_operation(
            asyncio.to_thread(self._note_proactive_sticker_sync, user_id)
        )

    def _note_proactive_sticker_sync(self, user_id: int) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE engagement SET force_proactive_text=1 WHERE user_id=?",
                (user_id,),
            )

    async def delete_user(self, user_id: int) -> None:
        """Удалить всю дополнительную память пользователя."""
        await asyncio.to_thread(self._delete_user_sync, user_id)

    async def forget_sources(self, user_id: int, sources: tuple[str, ...]) -> None:
        """Не возвращать удалённые/устаревшие факты через эпизодическую память."""
        await asyncio.to_thread(self._forget_sources_sync, user_id, sources)

    def _forget_sources_sync(self, user_id: int, sources: tuple[str, ...]) -> None:
        with closing(self._connect()) as connection, connection:
            needles = tuple(source.casefold() for source in sources if source)
            term_sets = tuple(set(memory_terms(source)) for source in sources if source)
            for field, value in connection.execute(
                "SELECT field,value FROM shared_decisions WHERE user_id=?", (user_id,)
            ).fetchall():
                if field.startswith("thread:"):
                    info = value.partition("|")[2]
                    name = json.loads(info).get("name", "").casefold() if info else ""
                    if not name or not any(
                        name in source or source in name for source in needles
                    ):
                        continue
                    connection.execute(
                        "DELETE FROM shared_decisions WHERE user_id=? AND field=?",
                        (user_id, field),
                    )
                    continue
                if any(
                    source in value.casefold() or value.casefold() in source
                    for source in needles
                ):
                    connection.execute(
                        "DELETE FROM shared_decisions WHERE user_id=? AND field=?",
                        (user_id, field),
                    )
            rows = connection.execute(
                "SELECT id,text FROM memories WHERE user_id=?", (user_id,)
            ).fetchall()
            for row_id, text in rows:
                words = set(memory_terms(text))
                if not any(source in text.casefold() for source in needles) and not any(
                    terms and terms <= words for terms in term_sets
                ):
                    continue
                connection.execute(
                    "DELETE FROM memories WHERE user_id=? AND id=?",
                    (user_id, row_id),
                )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _remember_sync(
        self,
        user_id: int,
        kind: MemoryKind,
        text: str,
        created_at: float,
        importance: int,
        ordinary: bool,
    ) -> None:
        clean = " ".join(text.split())[:500]
        if not clean:
            return
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if not writable_origin(connection, user_id):
                return
            origin = memory_origin()
            if origin is not None and origin.correcting:
                created_at = origin.created_at
            retained = (
                ordinary and kind in {"topic", "funny"} and retains_revision(clean)
            )
            if retained:
                importance = max(importance, 2)
            if retained or (
                ordinary and kind in {"topic", "funny"} and "не " in clean.casefold()
            ):
                previous = connection.execute(
                    "SELECT id,text,ordinary,kind,impact FROM memories WHERE user_id=? "
                    "AND created_at BETWEEN ? AND ? ORDER BY created_at DESC,id DESC LIMIT 1",
                    (user_id, created_at - 600, created_at),
                ).fetchone()
                if previous and previous[2] and previous[3] in {"topic", "funny"}:
                    if previous[4] in GAINS and revision_note(
                        previous[1], previous[1], [(clean, created_at)]
                    ):
                        connection.execute(
                            "UPDATE memories SET impact='',impact_at=0 WHERE user_id=? AND id=?",
                            (user_id, previous[0]),
                        )
                    if revision_priority(clean, previous[1]):
                        importance = max(importance, 2)
                        connection.execute(
                            "UPDATE memories SET importance=max(importance,2) WHERE user_id=? AND id=?",
                            (user_id, previous[0]),
                        )
            connection.execute(
                """
                INSERT INTO memories(user_id, kind, text, created_at, search_text, importance, ordinary)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, kind, text) DO UPDATE SET
                    created_at = excluded.created_at,
                    importance = MAX(memories.importance, excluded.importance),
                    impact = CASE WHEN excluded.ordinary = memories.ordinary THEN memories.impact ELSE '' END,
                    impact_at = CASE WHEN excluded.ordinary = memories.ordinary THEN memories.impact_at ELSE 0 END,
                    ordinary = excluded.ordinary
                WHERE ?=0 OR excluded.created_at >= memories.created_at
                """,
                (
                    user_id,
                    kind,
                    clean,
                    created_at,
                    memory_index_text(clean),
                    importance,
                    ordinary,
                    int(origin is not None and origin.correcting),
                ),
            )
            row = connection.execute(
                "SELECT id FROM memories WHERE user_id=? AND kind=? AND text=?",
                (user_id, kind, clean),
            ).fetchone()
            if row:
                bind_origin(connection, user_id, "episode", row[0])
            connection.execute(
                """
                DELETE FROM memories
                WHERE user_id = ? AND kind = ? AND id NOT IN (
                    SELECT id FROM memories WHERE user_id = ? AND kind = ?
                    ORDER BY importance DESC, (id IN (
                        SELECT id FROM memories WHERE user_id=? AND kind=? AND impact!='' AND impact_at>=?
                        ORDER BY impact_at DESC,id DESC LIMIT ?
                    )) DESC, created_at DESC, id DESC LIMIT ?
                )
                """,
                (
                    user_id,
                    kind,
                    user_id,
                    kind,
                    user_id,
                    kind,
                    created_at - WINDOW,
                    min(8, self._max_memories // 4),
                    self._max_memories,
                ),
            )

    def _recent_sync(self, user_id: int, limit: int) -> list[Memory]:
        if limit <= 0:
            return []
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT kind, text, created_at, importance FROM memories
                WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [Memory(*row) for row in rows]

    def _note_user_activity_sync(
        self, user_id: int, at: float, wishes: InitiativePreferences | None
    ) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO engagement(user_id, last_user_message_at,last_dialogue_activity_at,activity_version)
                VALUES (?, ?, ?, 1)
                ON CONFLICT(user_id) DO UPDATE SET
                    last_user_message_at = MAX(engagement.last_user_message_at,excluded.last_user_message_at),
                    last_dialogue_activity_at = MAX(
                        engagement.last_dialogue_activity_at,excluded.last_dialogue_activity_at),
                    unanswered_count = 0,
                    delivery_suspended = 0,
                    next_proactive_at = NULL,
                    next_sticker_at = NULL,
                    proactive_kind = 'text',
                    activity_version = engagement.activity_version+1
                """,
                (user_id, at, at),
            )
            # Сервис памяти повторно отмечает тот же ход без новых пожеланий.
            if wishes is not None:
                connection.execute(
                    """
                    UPDATE engagement SET
                        initiative_pause = COALESCE(?, initiative_pause),
                        initiative_games = CASE WHEN initiative_games='avoid' AND ?='neutral'
                            THEN 'avoid' ELSE ? END,
                        initiative_wait = ?
                    WHERE user_id=? AND last_user_message_at=?
                    """,
                    (
                        wishes.pause_until,
                        wishes.games,
                        wishes.games,
                        int(wishes.wait_for_user),
                        user_id,
                        at,
                    ),
                )

    async def initiative_preferences(self, user_id: int) -> InitiativePreferences:
        def read() -> InitiativePreferences:
            with closing(self._connect()) as db:
                row = db.execute(
                    "SELECT initiative_pause,initiative_games,initiative_wait FROM engagement WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                return (
                    InitiativePreferences(row[0], row[1], bool(row[2]))
                    if row
                    else InitiativePreferences()
                )

        return await asyncio.to_thread(read)

    def _set_proactive_sync(self, user_id: int, enabled: bool, at: float) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO engagement(user_id, proactive_enabled, last_user_message_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    proactive_enabled = excluded.proactive_enabled,
                    initiative_pause = CASE WHEN excluded.proactive_enabled=1 THEN 0 ELSE initiative_pause END,
                    activity_version = activity_version+1,
                    delivery_suspended = CASE WHEN excluded.proactive_enabled = 1
                        THEN 0 ELSE engagement.delivery_suspended END
                """,
                (user_id, int(enabled), at),
            )

    def _proactive_enabled_sync(self, user_id: int) -> bool:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT proactive_enabled FROM engagement WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return True if row is None else bool(row[0])

    def _enable_proactive_for_all_sync(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute("UPDATE engagement SET proactive_enabled = 1")

    def _due_candidates_sync(
        self,
        now: float,
        idle_seconds: float,
        cooldown_seconds: float,
        limit: int,
        user_id: int | None = None,
        idle_max_seconds: float | None = None,
        sticker_delay: tuple[float, float] | None = None,
        initiative_limits: bool = False,
        quiet_end_at: float | None = None,
    ) -> list[ProactiveCandidate]:
        maximum = idle_seconds if idle_max_seconds is None else idle_max_seconds
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            unscheduled = connection.execute(
                "SELECT user_id,last_user_message_at,last_dialogue_activity_at,last_proactive_at,"
                "unanswered_count,force_proactive_text "
                "FROM engagement WHERE proactive_enabled=1 AND delivery_suspended=0 "
                "AND last_user_message_at>0 AND unanswered_count<2 AND next_proactive_at IS NULL "
                "AND (? IS NULL OR user_id=?)",
                (user_id, user_id),
            ).fetchall()
            for (
                owner,
                last_user,
                last_dialogue,
                last_proactive,
                unanswered,
                force_text,
            ) in unscheduled:
                if unanswered == 0:
                    delay = (
                        idle_seconds
                        if maximum == idle_seconds
                        else self._random_delay(idle_seconds, maximum)
                    )
                    if not isfinite(delay) or not idle_seconds <= delay <= maximum:
                        raise ValueError("Случайный срок вне допустимого промежутка")
                    deadline = max(last_user, last_dialogue) + delay
                else:
                    deadline = (
                        last_proactive or max(last_user, last_dialogue)
                    ) + cooldown_seconds
                connection.execute(
                    "UPDATE engagement SET next_proactive_at=? WHERE user_id=?",
                    (deadline, owner),
                )
                if unanswered == 0 and sticker_delay is not None and not force_text:
                    minimum, sticker_maximum = sticker_delay
                    delay = self._random_delay(minimum, sticker_maximum)
                    if not isfinite(delay) or not minimum <= delay <= sticker_maximum:
                        raise ValueError(
                            "Случайный срок стикера вне допустимого промежутка"
                        )
                    connection.execute(
                        "UPDATE engagement SET next_sticker_at=?,proactive_kind='undecided' WHERE user_id=?",
                        (max(last_user, last_dialogue) + delay, owner),
                    )
            if (
                quiet_end_at is not None
                and 0 <= now - quiet_end_at < QUIET_RESUME_MAX_SECONDS
            ):
                overnight = connection.execute(
                    "SELECT user_id FROM engagement WHERE proactive_enabled=1 "
                    "AND delivery_suspended=0 AND unanswered_count<2 "
                    "AND (? IS NULL OR user_id=?) "
                    "AND (next_proactive_at<=? OR next_sticker_at<=?)",
                    (user_id, user_id, quiet_end_at, quiet_end_at),
                ).fetchall()
                for (owner,) in overnight:
                    delay = self._random_delay(
                        QUIET_RESUME_MIN_SECONDS, QUIET_RESUME_MAX_SECONDS
                    )
                    if (
                        not isfinite(delay)
                        or not QUIET_RESUME_MIN_SECONDS
                        <= delay
                        <= QUIET_RESUME_MAX_SECONDS
                    ):
                        raise ValueError(
                            "Срок после тихих часов вне допустимого промежутка"
                        )
                    resume = quiet_end_at + delay
                    connection.execute(
                        "UPDATE engagement SET "
                        "next_proactive_at=CASE WHEN next_proactive_at<=? THEN ? ELSE next_proactive_at END,"
                        "next_sticker_at=CASE WHEN next_sticker_at<=? THEN ? ELSE next_sticker_at END "
                        "WHERE user_id=?",
                        (quiet_end_at, resume, quiet_end_at, resume, owner),
                    )
            gate = ""
            gate_args: tuple[object, ...] = ()
            if initiative_limits:
                gate = (
                    "AND unanswered_count=0 AND NOT EXISTS (SELECT 1 FROM initiative_state i "
                    "WHERE i.user_id=engagement.user_id AND (i.deferred_until>? OR "
                    "(i.last_sent_at>0 AND i.last_sent_at>?) OR "
                    "(i.sent_day=? AND i.sent_today>=?)))"
                )
                gate_args = (
                    now,
                    now - MIN_INTERVAL_SECONDS,
                    datetime.fromtimestamp(now, MSK).date().isoformat(),
                    DAILY_LIMIT,
                )
            rows = connection.execute(
                f"""
                SELECT user_id, unanswered_count, activity_version, proactive_kind,
                       force_proactive_text, initiative_games FROM engagement
                WHERE proactive_enabled = 1
                  AND delivery_suspended = 0
                  AND initiative_pause >= 0 AND initiative_pause <= ? AND initiative_wait = 0
                  AND (? IS NULL OR user_id = ?)
                  AND last_user_message_at > 0
                  AND unanswered_count < 2
                  {gate}
                  AND CASE
                      WHEN ? AND proactive_kind='sticker' THEN next_sticker_at
                      WHEN ? AND proactive_kind='undecided'
                          THEN MIN(next_proactive_at,COALESCE(next_sticker_at,next_proactive_at))
                      ELSE next_proactive_at END <= ?
                ORDER BY CASE
                      WHEN ? AND proactive_kind='sticker' THEN next_sticker_at
                      WHEN ? AND proactive_kind='undecided'
                          THEN MIN(next_proactive_at,COALESCE(next_sticker_at,next_proactive_at))
                      ELSE next_proactive_at END, last_user_message_at
                LIMIT ?
                """,
                (
                    now,
                    user_id,
                    user_id,
                    *gate_args,
                    sticker_delay is not None,
                    sticker_delay is not None,
                    now,
                    sticker_delay is not None,
                    sticker_delay is not None,
                    limit,
                ),
            ).fetchall()
        return [
            ProactiveCandidate(
                user_id=row[0],
                unanswered_count=row[1],
                activity_version=row[2],
                kind=row[3],
                force_text=bool(row[4]),
                games=row[5],
            )
            for row in rows
        ]

    def _note_proactive_sent_sync(
        self,
        user_id: int,
        at: float,
        cooldown_seconds: float,
        activity_version: int | None,
        had_sticker: bool = False,
    ) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                UPDATE engagement SET last_proactive_at = ?,
                    next_proactive_at = CASE WHEN unanswered_count=0 THEN ? ELSE NULL END,
                    next_sticker_at = NULL, proactive_kind='text', force_proactive_text=?,
                    unanswered_count = unanswered_count + 1
                WHERE user_id = ? AND (? IS NULL OR activity_version=?)
                """,
                (
                    at,
                    at + cooldown_seconds,
                    int(had_sticker),
                    user_id,
                    activity_version,
                    activity_version,
                ),
            )

    def _delete_user_sync(self, user_id: int) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute("DELETE FROM engagement WHERE user_id = ?", (user_id,))
            clear_origins(connection, user_id)
            connection.execute("DELETE FROM memories WHERE user_id = ?", (user_id,))
            connection.execute(
                "DELETE FROM shared_decisions WHERE user_id = ?", (user_id,)
            )

    def _initialize(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS shared_decisions ("
                "user_id INTEGER NOT NULL,field TEXT NOT NULL,value TEXT NOT NULL,PRIMARY KEY(user_id,field))"
            )
            connection.execute("""
                CREATE TABLE IF NOT EXISTS engagement (
                    user_id INTEGER PRIMARY KEY,
                    proactive_enabled INTEGER NOT NULL DEFAULT 1,
                    last_user_message_at REAL NOT NULL DEFAULT 0,
                    last_proactive_at REAL,
                    unanswered_count INTEGER NOT NULL DEFAULT 0,
                    delivery_suspended INTEGER NOT NULL DEFAULT 0
                )
                """)
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(engagement)")
            }
            if "delivery_suspended" not in columns:
                connection.execute(
                    "ALTER TABLE engagement ADD COLUMN delivery_suspended INTEGER NOT NULL DEFAULT 0"
                )
            for name, declaration in (
                ("last_dialogue_activity_at", "REAL NOT NULL DEFAULT 0"),
                ("next_proactive_at", "REAL"),
                ("activity_version", "INTEGER NOT NULL DEFAULT 0"),
                ("next_sticker_at", "REAL"),
                ("proactive_kind", "TEXT NOT NULL DEFAULT 'text'"),
                ("force_proactive_text", "INTEGER NOT NULL DEFAULT 0"),
                ("initiative_pause", "REAL NOT NULL DEFAULT 0"),
                ("initiative_wait", "INTEGER NOT NULL DEFAULT 0"),
                ("initiative_games", "TEXT NOT NULL DEFAULT 'neutral'"),
            ):
                if name not in columns:
                    connection.execute(
                        f"ALTER TABLE engagement ADD COLUMN {name} {declaration}"
                    )
            connection.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('grievance', 'funny', 'topic')),
                    text TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    UNIQUE(user_id, kind, text)
                )
                """)
            connection.execute(
                "CREATE INDEX IF NOT EXISTS memories_user_time ON memories(user_id, created_at DESC)"
            )
            initialize_origins(connection, "episode", "decision")
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(memories)")
            }
            if "search_text" not in columns:
                connection.execute(
                    "ALTER TABLE memories ADD COLUMN search_text TEXT NOT NULL DEFAULT ''"
                )
            if "ordinary" not in columns:
                connection.execute(
                    "ALTER TABLE memories ADD COLUMN ordinary INTEGER NOT NULL DEFAULT 0"
                )
            if "impact" not in columns:
                connection.execute(
                    "ALTER TABLE memories ADD COLUMN impact TEXT NOT NULL DEFAULT ''"
                )
            if "impact_at" not in columns:
                connection.execute(
                    "ALTER TABLE memories ADD COLUMN impact_at REAL NOT NULL DEFAULT 0"
                )
            if "importance" not in columns:
                connection.execute(
                    "ALTER TABLE memories ADD COLUMN importance INTEGER NOT NULL DEFAULT 1"
                )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS memory_search_version "
                "(id INTEGER PRIMARY KEY CHECK(id = 1), version INTEGER NOT NULL)"
            )
            version = connection.execute(
                "SELECT version FROM memory_search_version WHERE id = 1"
            ).fetchone()
            indexed = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'memories_fts'"
            ).fetchone()
            connection.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5("
                "search_text, content='memories', content_rowid='id', tokenize='unicode61')"
            )
            if not indexed or version != (SEARCH_VERSION,):
                for trigger in (
                    "memories_search_insert",
                    "memories_search_delete",
                    "memories_search_update",
                ):
                    connection.execute(f"DROP TRIGGER IF EXISTS {trigger}")
                rows = connection.execute("SELECT id, text FROM memories").fetchall()
                connection.executemany(
                    "UPDATE memories SET search_text = ? WHERE id = ?",
                    [(memory_index_text(text), row_id) for row_id, text in rows],
                )
                connection.execute(
                    "INSERT INTO memories_fts(memories_fts) VALUES('rebuild')"
                )
                connection.execute(
                    "INSERT INTO memory_search_version VALUES(1, ?) "
                    "ON CONFLICT(id) DO UPDATE SET version=excluded.version",
                    (SEARCH_VERSION,),
                )
            connection.execute("""
                CREATE TRIGGER IF NOT EXISTS memories_search_insert AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, search_text) VALUES(new.id, new.search_text);
                END
                """)
            connection.execute("""
                CREATE TRIGGER IF NOT EXISTS memories_search_delete AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, search_text)
                    VALUES('delete', old.id, old.search_text);
                END
                """)
            connection.execute("""
                CREATE TRIGGER IF NOT EXISTS memories_search_update AFTER UPDATE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, search_text)
                    VALUES('delete', old.id, old.search_text);
                    INSERT INTO memories_fts(rowid, search_text) VALUES(new.id, new.search_text);
                END
                """)
            # После временного отката старый код мог добавить записи без нормализации.
            rows = connection.execute(
                "SELECT id, text FROM memories WHERE search_text = ''"
            ).fetchall()
            connection.executemany(
                "UPDATE memories SET search_text = ? WHERE id = ?",
                [
                    (normalized, row_id)
                    for row_id, text in rows
                    if (normalized := memory_index_text(text))
                ],
            )
