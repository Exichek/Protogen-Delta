"""SQLite-хранилище долгоживущего состояния пользователей."""

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

from protogen_delta.core.appearance_profile import AppearanceProfile
from protogen_delta.core.appearance_species import AppearanceSpecies
from protogen_delta.core.emotional_memory import EmotionalMemory
from protogen_delta.core.relationship_habits import Habits
from protogen_delta.core.user_state import (
    ContentMode,
    ConversationTurn,
    EmotionalState,
    PersistentUserState,
    RelationshipState,
    StateKey,
    UserStatePersistenceError,
)


class UserStateRepository:
    """Сохранять долгоживущие эмоции, отношения и RP-состояние пользователей."""

    def __init__(self, data_dir: Path) -> None:
        """Создать SQLite-базу и подготовить таблицу состояний."""
        self._path = data_dir / "user_states.db"

        self._path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._initialize()

    async def load(
        self,
        user_id: StateKey,
    ) -> PersistentUserState | None:
        """Загрузить состояние без блокировки event loop."""
        return await asyncio.to_thread(
            self._load_sync,
            user_id,
        )

    async def save(
        self,
        user_id: StateKey,
        *,
        emotions: EmotionalState,
        relationship: RelationshipState,
        emotions_updated_at: float,
        roleplay_active: bool,
        roleplay_configuration: str = "male",
        user_gender: str = "",
        roleplay_user_gender: str = "",
        roleplay_character: str = "",
        roleplay_fetishes: tuple[str, ...] = (),
        roleplay_preferences: str = "",
        roleplay_boundaries: str = "",
        delta_appearance: str = "",
        delta_species: str = "",
        delta_appearance_thumbnail: str = "",
        delta_default_profile: str = "",
        delta_appearance_profile: str = "",
        roleplay_character_thumbnail: str = "",
        roleplay_character_restricted: bool = False,
        content_mode: ContentMode = "unselected",
        age_restricted: bool = False,
        delta_reference_restricted: bool = False,
        roleplay_stopword: str = "стоп",
        roleplay_allow_profanity: bool = False,
        history: tuple[ConversationTurn, ...] | None = None,
        history_updated_at: float = 0.0,
        history_expires_before: float | None = None,
    ) -> None:
        """Сохранить состояние без блокировки event loop."""
        await asyncio.to_thread(
            self._save_sync,
            user_id,
            emotions=emotions,
            relationship=relationship,
            emotions_updated_at=emotions_updated_at,
            roleplay_active=roleplay_active,
            roleplay_configuration=roleplay_configuration,
            user_gender=user_gender,
            roleplay_user_gender=roleplay_user_gender,
            roleplay_character=roleplay_character,
            roleplay_fetishes=roleplay_fetishes,
            roleplay_preferences=roleplay_preferences,
            roleplay_boundaries=roleplay_boundaries,
            delta_appearance=delta_appearance,
            delta_species=delta_species,
            delta_appearance_thumbnail=delta_appearance_thumbnail,
            delta_default_profile=delta_default_profile,
            delta_appearance_profile=delta_appearance_profile,
            roleplay_character_thumbnail=roleplay_character_thumbnail,
            roleplay_character_restricted=bool(roleplay_character_restricted),
            content_mode=content_mode,
            age_restricted=age_restricted,
            delta_reference_restricted=delta_reference_restricted,
            roleplay_stopword=roleplay_stopword,
            roleplay_allow_profanity=bool(roleplay_allow_profanity),
            history=history,
            history_updated_at=history_updated_at,
            history_expires_before=history_expires_before,
        )

    async def delete(
        self,
        user_id: StateKey,
    ) -> None:
        """Удалить долгоживущее состояние без блокировки event loop."""
        await asyncio.to_thread(
            self._delete_sync,
            user_id,
        )

    async def forget_dialogue_context(self, user_id: int) -> None:
        def update() -> None:
            with closing(sqlite3.connect(self._path)) as db, db:
                for table in ("user_states", "conversation_states"):
                    for row in db.execute(
                        f"SELECT rowid,emotional_memory FROM {table} WHERE user_id=?",
                        (user_id,),
                    ).fetchall():
                        memory = EmotionalMemory.decode(row[1])
                        memory.events.clear()
                        db.execute(
                            f"UPDATE {table} SET history='[]',history_updated_at=0,emotional_memory=? WHERE rowid=?",
                            (memory.encode(), row[0]),
                        )

        await asyncio.to_thread(update)

    async def restrict_conversations(self, user_id: int) -> None:
        def update() -> None:
            with closing(sqlite3.connect(self._path)) as db, db:
                db.execute(
                    "INSERT OR IGNORE INTO age_restrictions(user_id) VALUES (?)",
                    (user_id,),
                )
                db.execute(
                    "UPDATE conversation_states SET roleplay_active=0, roleplay_fetishes='[]', "
                    "arousal=0, content_mode='soft', age_restricted=1, history='[]', "
                    "history_updated_at=0 WHERE user_id=?",
                    (user_id,),
                )

        await asyncio.to_thread(update)

    @staticmethod
    def _scope(key: StateKey) -> tuple[str, str, tuple[int, ...]]:
        """Выбирать только фиксированные SQL-идентификаторы, ключи параметризованы."""
        if isinstance(key, tuple):
            return "conversation_states", "chat_id = ? AND user_id = ?", key
        return "user_states", "user_id = ?", (key,)

    def _load_sync(
        self,
        user_id: StateKey,
    ) -> PersistentUserState | None:
        """Синхронно загрузить состояние из SQLite."""
        table, where, key = self._scope(user_id)
        try:
            with closing(sqlite3.connect(self._path)) as connection, connection:
                restricted = (
                    connection.execute(
                        "SELECT 1 FROM age_restrictions WHERE user_id=?", (key[-1],)
                    ).fetchone()
                    is not None
                )
                row = connection.execute(
                    f"""
                    SELECT
                        warmth,
                        irritation,
                        playfulness,
                        arousal,
                        familiarity,
                        trust,
                        affection,
                        resentment,
                        emotions_updated_at,
                        roleplay_active,
                        roleplay_configuration,
                        roleplay_character,
                        roleplay_fetishes,
                        roleplay_preferences,
                        roleplay_boundaries,
                        delta_appearance,
                        delta_species,
                        delta_appearance_thumbnail,
                        delta_appearance_profile,
                        roleplay_character_thumbnail,
                        roleplay_character_restricted,
                        content_mode,
                        age_restricted,
                        delta_reference_restricted,
                        roleplay_stopword,
                        roleplay_allow_profanity,
                        history,
                        history_updated_at,
                        emotional_memory,
                        habits,
                        delta_default_profile, user_gender, roleplay_user_gender
                    FROM {table}
                    WHERE {where}
                    """,
                    key,
                ).fetchone()
        except sqlite3.Error as error:
            raise UserStatePersistenceError(
                f"Не удалось загрузить состояние пользователя {user_id}"
            ) from error

        if row is None:
            return (
                PersistentUserState(
                    emotions=EmotionalState(),
                    relationship=RelationshipState(),
                    emotions_updated_at=0,
                    content_mode="soft",
                    age_restricted=True,
                )
                if restricted
                else None
            )

        (
            warmth,
            irritation,
            playfulness,
            arousal,
            familiarity,
            trust,
            affection,
            resentment,
            emotions_updated_at,
            roleplay_active,
            roleplay_configuration,
            roleplay_character,
            roleplay_fetishes,
            roleplay_preferences,
            roleplay_boundaries,
            delta_appearance,
            delta_species,
            delta_appearance_thumbnail,
            delta_appearance_profile,
            roleplay_character_thumbnail,
            roleplay_character_restricted,
            content_mode,
            age_restricted,
            delta_reference_restricted,
            roleplay_stopword,
            roleplay_allow_profanity,
            history,
            history_updated_at,
            emotional_memory,
            habits,
            delta_default_profile,
            user_gender,
            roleplay_user_gender,
        ) = row

        age_restricted = bool(age_restricted) or restricted

        species = AppearanceSpecies.decode(delta_species)
        delta_species = species.encode() if species else ""
        profile = AppearanceProfile.decode(delta_appearance_profile)
        delta_appearance_profile = (
            profile.encode() if profile and delta_appearance else ""
        )
        return PersistentUserState(
            emotions=EmotionalState(
                warmth=warmth,
                irritation=irritation,
                playfulness=playfulness,
                arousal=0 if age_restricted else arousal,
                memory=EmotionalMemory.decode(
                    emotional_memory,
                    legacy_joy=(warmth + playfulness) / 2,
                    legacy_confidence=trust / 2,
                ),
            ),
            relationship=RelationshipState(
                familiarity=familiarity,
                trust=trust,
                affection=affection,
                resentment=resentment,
                habits=Habits.decode(habits),
            ),
            emotions_updated_at=emotions_updated_at,
            roleplay_active=bool(roleplay_active) and not age_restricted,
            roleplay_configuration=roleplay_configuration,
            user_gender=user_gender,
            roleplay_user_gender=roleplay_user_gender,
            roleplay_character=roleplay_character,
            roleplay_fetishes=self._decode_fetishes(roleplay_fetishes),
            roleplay_preferences=roleplay_preferences,
            roleplay_boundaries=roleplay_boundaries,
            delta_appearance=delta_appearance,
            delta_species=delta_species,
            delta_appearance_thumbnail=delta_appearance_thumbnail,
            delta_default_profile=delta_default_profile,
            delta_appearance_profile=delta_appearance_profile,
            roleplay_character_thumbnail=roleplay_character_thumbnail,
            roleplay_character_restricted=bool(roleplay_character_restricted),
            content_mode=(
                "soft" if age_restricted else self._decode_content_mode(content_mode)
            ),
            age_restricted=bool(age_restricted),
            delta_reference_restricted=bool(delta_reference_restricted),
            roleplay_stopword=roleplay_stopword,
            roleplay_allow_profanity=bool(roleplay_allow_profanity),
            history=self._decode_history(history),
            history_updated_at=history_updated_at,
        )

    def _save_sync(
        self,
        user_id: StateKey,
        *,
        emotions: EmotionalState,
        relationship: RelationshipState,
        emotions_updated_at: float,
        roleplay_active: bool,
        roleplay_configuration: str = "male",
        user_gender: str = "",
        roleplay_user_gender: str = "",
        roleplay_character: str = "",
        roleplay_fetishes: tuple[str, ...] = (),
        roleplay_preferences: str = "",
        roleplay_boundaries: str = "",
        delta_appearance: str = "",
        delta_species: str = "",
        delta_appearance_thumbnail: str = "",
        delta_default_profile: str = "",
        delta_appearance_profile: str = "",
        roleplay_character_thumbnail: str = "",
        roleplay_character_restricted: bool = False,
        content_mode: ContentMode = "unselected",
        age_restricted: bool = False,
        delta_reference_restricted: bool = False,
        roleplay_stopword: str = "стоп",
        roleplay_allow_profanity: bool = False,
        history: tuple[ConversationTurn, ...] | None = None,
        history_updated_at: float = 0.0,
        history_expires_before: float | None = None,
    ) -> None:
        """Синхронно сохранить состояние в SQLite."""
        table, where, key = self._scope(user_id)
        group = isinstance(user_id, tuple)
        extra_column = "chat_id," if group else ""
        extra_value = "?," if group else ""
        conflict = "chat_id, user_id" if group else "user_id"
        history_update = (
            ", history = excluded.history, history_updated_at = excluded.history_updated_at"
            if history is not None
            else ""
        )
        species = AppearanceSpecies.decode(delta_species)
        delta_species = species.encode() if species else ""
        profile = AppearanceProfile.decode(delta_appearance_profile)
        delta_appearance_profile = (
            profile.encode() if profile and delta_appearance else ""
        )
        encoded_history = json.dumps(
            [
                {
                    "user": turn.user_message[:8000],
                    "assistant": turn.assistant_message[:16000],
                    "context_closed": turn.context_closed,
                    "proactive": turn.proactive,
                    "sender_id": turn.sender_id,
                    "technical_topic_closed": turn.technical_topic_closed,
                    "outgoing_id": turn.outgoing_id,
                    "outgoing_chat_id": turn.outgoing_chat_id,
                    "outside_roleplay": turn.outside_roleplay,
                    "ordinary_dialogue": turn.ordinary_dialogue,
                    **(
                        {
                            "scene_before": turn.scene_before,
                            "scene_id": turn.scene_id,
                            "scene_direct": turn.scene_direct,
                        }
                        if turn.scene_before
                        else {}
                    ),
                    "source_key": turn.source_key,
                    "user_at": turn.user_at,
                    "reply_at": turn.reply_at,
                    "initiative_reason": (
                        turn.initiative_reason[:300] if turn.proactive else ""
                    ),
                }
                for turn in (history or ())
            ],
            ensure_ascii=False,
        )
        try:
            with closing(sqlite3.connect(self._path)) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                if age_restricted:
                    connection.execute(
                        "INSERT OR IGNORE INTO age_restrictions(user_id) VALUES (?)",
                        (key[-1],),
                    )
                restricted = (
                    connection.execute(
                        "SELECT 1 FROM age_restrictions WHERE user_id=?", (key[-1],)
                    ).fetchone()
                    is not None
                )
                if restricted:
                    age_restricted, content_mode, roleplay_active = True, "soft", False
                    roleplay_fetishes = ()
                connection.execute(
                    f"""
                    INSERT INTO {table} (
                        {extra_column}
                        user_id,
                        warmth,
                        irritation,
                        playfulness,
                        arousal,
                        familiarity,
                        trust,
                        affection,
                        resentment,
                        emotions_updated_at,
                        roleplay_active,
                        roleplay_configuration,
                        roleplay_character,
                        roleplay_fetishes,
                        roleplay_preferences,
                        roleplay_boundaries,
                        delta_appearance,
                        delta_species,
                        delta_appearance_thumbnail,
                        delta_appearance_profile,
                        roleplay_character_thumbnail,
                        roleplay_character_restricted,
                        content_mode,
                        age_restricted,
                        delta_reference_restricted,
                        roleplay_stopword,
                        roleplay_allow_profanity,
                        history,
                        history_updated_at
                    )
                    VALUES ({extra_value} ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT({conflict}) DO UPDATE SET
                        warmth = excluded.warmth,
                        irritation = excluded.irritation,
                        playfulness = excluded.playfulness,
                        arousal = excluded.arousal,
                        familiarity = excluded.familiarity,
                        trust = excluded.trust,
                        affection = excluded.affection,
                        resentment = excluded.resentment,
                        emotions_updated_at = excluded.emotions_updated_at,
                        roleplay_active = excluded.roleplay_active,
                        roleplay_configuration = excluded.roleplay_configuration,
                        roleplay_character = excluded.roleplay_character,
                        roleplay_fetishes = excluded.roleplay_fetishes,
                        roleplay_preferences = excluded.roleplay_preferences,
                        roleplay_boundaries = excluded.roleplay_boundaries,
                        delta_appearance = excluded.delta_appearance,
                        delta_species = excluded.delta_species,
                        delta_appearance_thumbnail = excluded.delta_appearance_thumbnail,
                        delta_appearance_profile = excluded.delta_appearance_profile,
                        roleplay_character_thumbnail = excluded.roleplay_character_thumbnail,
                        roleplay_character_restricted = excluded.roleplay_character_restricted,
                        content_mode = excluded.content_mode,
                        age_restricted = excluded.age_restricted,
                        delta_reference_restricted = excluded.delta_reference_restricted,
                        roleplay_stopword = excluded.roleplay_stopword,
                        roleplay_allow_profanity = excluded.roleplay_allow_profanity
                        {history_update}
                    """,
                    (
                        *key,
                        emotions.warmth,
                        emotions.irritation,
                        emotions.playfulness,
                        0 if restricted else emotions.arousal,
                        relationship.familiarity,
                        relationship.trust,
                        relationship.affection,
                        relationship.resentment,
                        emotions_updated_at,
                        int(roleplay_active),
                        roleplay_configuration,
                        roleplay_character,
                        json.dumps(roleplay_fetishes, ensure_ascii=False),
                        roleplay_preferences,
                        roleplay_boundaries,
                        delta_appearance,
                        delta_species,
                        delta_appearance_thumbnail,
                        delta_appearance_profile,
                        roleplay_character_thumbnail,
                        int(roleplay_character_restricted),
                        content_mode,
                        int(age_restricted),
                        int(delta_reference_restricted),
                        roleplay_stopword,
                        int(roleplay_allow_profanity),
                        encoded_history,
                        history_updated_at,
                    ),
                )
                connection.execute(
                    f"UPDATE {table} SET emotional_memory=?,habits=?,delta_default_profile=?,"
                    f"user_gender=?,roleplay_user_gender=? WHERE {where}",
                    (
                        emotions.memory.encode(),
                        relationship.habits.encode(),
                        (
                            AppearanceProfile.decode(delta_default_profile)
                            or AppearanceProfile()
                        ).encode(),
                        user_gender if user_gender in {"male", "female"} else "",
                        (
                            roleplay_user_gender
                            if roleplay_user_gender in {"male", "female"}
                            else ""
                        ),
                        *key,
                    ),
                )
                if history_expires_before is not None:
                    for history_table in ("user_states", "conversation_states"):
                        connection.execute(
                            f"UPDATE {history_table} SET history = '[]', "
                            "arousal = CASE WHEN roleplay_active THEN 0 ELSE arousal END, "
                            "habits = CASE WHEN roleplay_active AND json_valid(habits) "
                            "THEN json_remove(habits, '$.scene_no_teasing') ELSE habits END, "
                            "roleplay_fetishes = CASE WHEN roleplay_active THEN '[]' ELSE roleplay_fetishes END, "
                            "roleplay_active = 0, "
                            "history_updated_at = 0 WHERE history_updated_at > 0 "
                            "AND history_updated_at <= ?",
                            (history_expires_before,),
                        )
        except sqlite3.Error as error:
            raise UserStatePersistenceError(
                f"Не удалось сохранить состояние пользователя {user_id}"
            ) from error

    def _delete_sync(
        self,
        user_id: StateKey,
    ) -> None:
        """Синхронно удалить долгоживущее состояние пользователя."""
        table, where, key = self._scope(user_id)
        try:
            with closing(sqlite3.connect(self._path)) as connection, connection:
                if connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='conversation_clocks'"
                ).fetchone():
                    if isinstance(user_id, int):
                        connection.execute(
                            "DELETE FROM conversation_clocks WHERE owner=?", (user_id,)
                        )
                    else:
                        connection.execute(
                            "DELETE FROM conversation_clocks WHERE owner=? AND chat=?",
                            (user_id[1], user_id[0]),
                        )
                connection.execute(
                    f"DELETE FROM {table} WHERE {where}",
                    key,
                )
                if isinstance(user_id, int):
                    connection.execute(
                        "DELETE FROM conversation_states WHERE user_id = ?",
                        (user_id,),
                    )
        except sqlite3.Error as error:
            raise UserStatePersistenceError(
                f"Не удалось удалить состояние пользователя {user_id}"
            ) from error

    def _initialize(self) -> None:
        """Создать таблицу и применить совместимые изменения схемы."""
        with closing(sqlite3.connect(self._path)) as connection, connection:
            schema = """
                CREATE TABLE IF NOT EXISTS user_states (
                    user_id INTEGER PRIMARY KEY,
                    warmth REAL NOT NULL,
                    irritation REAL NOT NULL,
                    playfulness REAL NOT NULL,
                    arousal REAL NOT NULL,
                    familiarity REAL NOT NULL,
                    trust REAL NOT NULL,
                    affection REAL NOT NULL,
                    resentment REAL NOT NULL,
                    emotions_updated_at REAL NOT NULL,
                    roleplay_active INTEGER NOT NULL DEFAULT 0,
                    roleplay_configuration TEXT NOT NULL DEFAULT 'male',
                    roleplay_character TEXT NOT NULL DEFAULT '',
                    roleplay_fetishes TEXT NOT NULL DEFAULT '[]',
                    roleplay_preferences TEXT NOT NULL DEFAULT '',
                    roleplay_boundaries TEXT NOT NULL DEFAULT '',
                    delta_appearance TEXT NOT NULL DEFAULT '',
                    history TEXT NOT NULL DEFAULT '[]',
                    history_updated_at REAL NOT NULL DEFAULT 0,
                    content_mode TEXT NOT NULL DEFAULT 'unselected'
                )
                """
            connection.execute(schema)
            connection.execute(
                schema.replace("user_states", "conversation_states")
                .replace(
                    "user_id INTEGER PRIMARY KEY,",
                    "chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL,",
                )
                .replace(
                    "content_mode TEXT NOT NULL DEFAULT 'unselected'",
                    "content_mode TEXT NOT NULL DEFAULT 'unselected', PRIMARY KEY(chat_id, user_id)",
                )
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS conversation_states_user ON conversation_states(user_id)"
            )

            for table in ("user_states", "conversation_states"):
                history_columns = {
                    row[1] for row in connection.execute(f"PRAGMA table_info({table})")
                }
                for name, declaration in (
                    ("user_gender", "TEXT NOT NULL DEFAULT ''"),
                    ("roleplay_user_gender", "TEXT NOT NULL DEFAULT ''"),
                    ("age_restricted", "INTEGER NOT NULL DEFAULT 0"),
                    ("delta_reference_restricted", "INTEGER NOT NULL DEFAULT 0"),
                    ("roleplay_stopword", "TEXT NOT NULL DEFAULT 'стоп'"),
                    ("roleplay_allow_profanity", "INTEGER NOT NULL DEFAULT 0"),
                    ("delta_species", "TEXT NOT NULL DEFAULT ''"),
                    ("delta_appearance_thumbnail", "TEXT NOT NULL DEFAULT ''"),
                    ("delta_appearance_profile", "TEXT NOT NULL DEFAULT ''"),
                    ("delta_default_profile", "TEXT NOT NULL DEFAULT ''"),
                    ("roleplay_character_thumbnail", "TEXT NOT NULL DEFAULT ''"),
                    ("roleplay_character_restricted", "INTEGER NOT NULL DEFAULT 0"),
                    ("history", "TEXT NOT NULL DEFAULT '[]'"),
                    ("history_updated_at", "REAL NOT NULL DEFAULT 0"),
                    ("emotional_memory", "TEXT NOT NULL DEFAULT '{}'"),
                    ("habits", "TEXT NOT NULL DEFAULT '{}'"),
                ):
                    if name not in history_columns:
                        connection.execute(
                            f"ALTER TABLE {table} ADD COLUMN {name} {declaration}"
                        )
                connection.execute(
                    f"CREATE INDEX IF NOT EXISTS {table}_history_age "
                    f"ON {table}(history_updated_at) WHERE history_updated_at > 0"
                )

            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(user_states)")
            }

            if "emotions_updated_at" not in columns:
                connection.execute("""
                    ALTER TABLE user_states
                    ADD COLUMN emotions_updated_at REAL NOT NULL DEFAULT 0.0
                    """)

            if "roleplay_active" not in columns:
                connection.execute("""
                    ALTER TABLE user_states
                    ADD COLUMN roleplay_active INTEGER NOT NULL DEFAULT 0
                    """)

            if "roleplay_configuration" not in columns:
                connection.execute("""
                    ALTER TABLE user_states
                    ADD COLUMN roleplay_configuration TEXT NOT NULL DEFAULT 'male'
                    """)

            if "roleplay_character" not in columns:
                connection.execute("""
                    ALTER TABLE user_states
                    ADD COLUMN roleplay_character TEXT NOT NULL DEFAULT ''
                    """)

            if "roleplay_fetishes" not in columns:
                connection.execute("""
                    ALTER TABLE user_states
                    ADD COLUMN roleplay_fetishes TEXT NOT NULL DEFAULT '[]'
                    """)

            if "content_mode" not in columns:
                connection.execute("""
                    ALTER TABLE user_states
                    ADD COLUMN content_mode TEXT NOT NULL DEFAULT 'unselected'
                    """)

            if "roleplay_preferences" not in columns:
                connection.execute("""
                    ALTER TABLE user_states
                    ADD COLUMN roleplay_preferences TEXT NOT NULL DEFAULT ''
                    """)

            if "roleplay_boundaries" not in columns:
                connection.execute("""
                    ALTER TABLE user_states
                    ADD COLUMN roleplay_boundaries TEXT NOT NULL DEFAULT ''
                    """)

            if "delta_appearance" not in columns:
                connection.execute("""
                    ALTER TABLE user_states
                    ADD COLUMN delta_appearance TEXT NOT NULL DEFAULT ''
                    """)

            connection.execute(
                "CREATE TABLE IF NOT EXISTS age_restrictions (user_id INTEGER PRIMARY KEY)"
            )
            for table in ("user_states", "conversation_states"):
                connection.execute(
                    "INSERT OR IGNORE INTO age_restrictions(user_id) "
                    f"SELECT user_id FROM {table} WHERE age_restricted != 0"
                )

    @staticmethod
    def _decode_fetishes(value: str) -> tuple[str, ...]:
        """Безопасно прочитать мотивы текущей RP-сцены из JSON."""
        try:
            decoded = json.loads(value)
        except TypeError, json.JSONDecodeError:
            return ()

        if not isinstance(decoded, list) or not all(
            isinstance(item, str) for item in decoded
        ):
            return ()

        return tuple(dict.fromkeys(decoded))

    @staticmethod
    def _decode_content_mode(value: str) -> ContentMode:
        """Безопасно прочитать выбранный режим содержимого."""
        if value in {"unselected", "soft", "adult"}:
            return cast(ContentMode, value)
        return "unselected"

    @staticmethod
    def _decode_history(value: str) -> tuple[ConversationTurn, ...]:
        """Повреждённая история не мешает восстановлению настроек и RP."""
        try:
            items = json.loads(value)
        except TypeError, json.JSONDecodeError:
            return ()
        if not isinstance(items, list):
            return ()
        return tuple(
            ConversationTurn(
                item["user"][:8000],
                item["assistant"][:16000],
                context_closed=item.get("context_closed") is True,
                proactive=item.get("proactive") is True,
                initiative_reason=(
                    item["initiative_reason"][:300]
                    if item.get("proactive") is True
                    and isinstance(item.get("initiative_reason"), str)
                    else ""
                ),
                technical_topic_closed=item.get("technical_topic_closed") is True,
                outside_roleplay=item.get("outside_roleplay") is True,
                ordinary_dialogue=item.get("ordinary_dialogue") is True,
                scene_id=(
                    str(item.get("scene_id") or "")[:32]
                    if not item.get("context_closed")
                    else ""
                ),
                scene_before=(
                    item["scene_before"]
                    if isinstance(item.get("scene_before"), str)
                    and len(item["scene_before"]) <= 2048
                    and not item.get("context_closed")
                    else ""
                ),
                scene_direct=item.get("scene_direct", True) is True,
                source_key=str(item.get("source_key") or "")[:160],
                user_at=(
                    float(item["user_at"])
                    if type(item.get("user_at")) in {int, float}
                    and 0 < item["user_at"] < 253402300800
                    else 0
                ),
                reply_at=(
                    float(item["reply_at"])
                    if type(item.get("reply_at")) in {int, float}
                    and 0 < item["reply_at"] < 253402300800
                    else 0
                ),
                outgoing_chat_id=(
                    item["outgoing_chat_id"]
                    if type(item.get("outgoing_chat_id")) is int
                    and 0 < item["outgoing_chat_id"] < 2**63
                    else 0
                ),
                outgoing_id=(
                    item["outgoing_id"]
                    if type(item.get("outgoing_id")) is int
                    and 0 < item["outgoing_id"] < 2**63
                    else 0
                ),
                sender_id=(
                    item["sender_id"]
                    if type(item.get("sender_id")) is int
                    and 0 < item["sender_id"] < 2**63
                    and item.get("proactive") is not True
                    else None
                ),
            )
            for item in items
            if isinstance(item, dict)
            and isinstance(item.get("user"), str)
            and isinstance(item.get("assistant"), str)
        )
