"""Личный текстовый журнал сцен. Отдельный TXT на каждую сцену и индекс в SQLite."""

import asyncio
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from protogen_delta.core.memory_search import memory_terms
from protogen_delta.repositories.dialogue_archive import DialogueMessage


@dataclass(frozen=True)
class Line:
    key: str
    role: str
    text: str
    at: float
    description: str
    origin: str


def quoted(text: str) -> bool:
    return bool(
        re.search(
            r"(?im)^\s*(?:\[Пересланное сообщение: цитата\]|"
            r"\[\d{1,2}\.\d{1,2}\.\d{4} \d{1,2}:\d\d\]|Переслано от |>\s)",
            text,
        )
    )


class SceneEpisodes:
    """Записывать исходники только после доставки ответа в том же личном чате."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder / "rp_scenes"
        self.path = folder / "scene_episodes.db"
        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS episode_messages(
                    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, source_key TEXT NOT NULL,
                    turn_key TEXT NOT NULL, episode TEXT NOT NULL, role TEXT NOT NULL,
                    text TEXT NOT NULL, created_at REAL NOT NULL, origin TEXT NOT NULL,
                    search_text TEXT NOT NULL, UNIQUE(user_id,source_key));
                CREATE TABLE IF NOT EXISTS episode_index(
                    user_id INTEGER NOT NULL,episode TEXT NOT NULL,description TEXT NOT NULL,
                    PRIMARY KEY(user_id,episode));
                CREATE VIRTUAL TABLE IF NOT EXISTS episode_fts USING fts5(search_text,
                    content='episode_messages',content_rowid='id');
                CREATE TRIGGER IF NOT EXISTS episode_insert AFTER INSERT ON episode_messages
                BEGIN INSERT INTO episode_fts(rowid,search_text) VALUES(new.id,new.search_text); END;
                CREATE TRIGGER IF NOT EXISTS episode_delete AFTER DELETE ON episode_messages
                BEGIN INSERT INTO episode_fts(episode_fts,rowid,search_text)
                    VALUES('delete',old.id,old.search_text); END;
                CREATE TRIGGER IF NOT EXISTS episode_update AFTER UPDATE OF search_text ON episode_messages
                BEGIN
                    INSERT INTO episode_fts(episode_fts,rowid,search_text) VALUES('delete',old.id,old.search_text);
                    INSERT INTO episode_fts(rowid,search_text) VALUES(new.id,new.search_text);
                END;
                CREATE INDEX IF NOT EXISTS episode_time ON episode_messages(user_id,created_at,id);
                CREATE INDEX IF NOT EXISTS episode_turn ON episode_messages(user_id,turn_key);
                CREATE INDEX IF NOT EXISTS episode_key ON episode_messages(user_id,episode);
            """)
            for owner, scene in db.execute(
                "SELECT user_id,episode FROM episode_index"
            ).fetchall():
                if not self._file(owner, scene).is_file():
                    self._refresh(db, owner, scene)
        self.path.chmod(0o600)

    def _file(self, owner: int, scene: str) -> Path:
        if (
            type(owner) is not int
            or owner <= 0
            or not re.fullmatch("[a-f0-9]{32}", scene)
        ):
            raise ValueError("Недопустимый идентификатор сцены")
        return self.folder / str(owner) / (scene + ".txt")

    def _refresh(self, db: sqlite3.Connection, owner: int, scene: str) -> None:
        target = self._file(owner, scene)
        rows = db.execute(
            """SELECT role,text,created_at,origin FROM episode_messages
            WHERE user_id=? AND episode=? AND origin!='устарело' ORDER BY created_at,id""",
            (owner, scene),
        ).fetchall()
        if not rows:
            db.execute(
                "DELETE FROM episode_index WHERE user_id=? AND episode=?",
                (owner, scene),
            )
            target.unlink(missing_ok=True)
            return
        dated = [
            datetime.fromtimestamp(row[2]).strftime("%d.%m.%Y %H:%M") for row in rows
        ]
        own = [
            " ".join(text.split())[:130]
            for role, text, _, origin in rows
            if role == "user"
            and origin in ("диалог", "правка")
            and not re.fullmatch(r"(?i)(?:хочу|давай|начнем) (?:рп|rp)[!. ]*", text)
        ]
        description = (
            " → ".join(dict.fromkeys([own[0], own[len(own) // 2], own[-1]]))
            if own
            else "Начало игры"
        )
        db.execute(
            "INSERT OR REPLACE INTO episode_index VALUES(?,?,?)",
            (owner, scene, description),
        )
        self.folder.mkdir(mode=0o700, exist_ok=True)
        target.parent.mkdir(mode=0o700, exist_ok=True)
        with NamedTemporaryFile(
            mode="w", dir=target.parent, encoding="utf-8", delete=False
        ) as out:
            tmp = Path(out.name)
            try:
                out.write(
                    f"RP · {dated[0]} — {dated[-1]}\nОписание по репликам собеседника\n{description}\n"
                )
                for stamp, (role, text, _, origin) in zip(dated, rows, strict=True):
                    author = "Собеседник" if role == "user" else "Дельта"
                    out.write(f"\n[{stamp}] {author} ({origin})\n{text}\n")
                out.flush()
                os.fsync(out.fileno())
                out.close()
                tmp.replace(target)
            finally:
                out.close()
                tmp.unlink(missing_ok=True)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=3)

    async def record(
        self,
        owner: int,
        message: DialogueMessage,
        inputs: tuple[DialogueMessage, ...] = (),
        scene_id: str = "",
    ) -> None:
        await asyncio.to_thread(self._write, owner, message, inputs, scene_id)

    def _write(
        self,
        owner: int,
        message: DialogueMessage,
        inputs: tuple[DialogueMessage, ...],
        scene_id: str,
    ) -> None:
        with closing(self._connect()) as db, db:
            old = db.execute(
                "SELECT text,turn_key,episode FROM episode_messages WHERE user_id=? AND source_key=?",
                (owner, message.source_key),
            ).fetchone()
            if old and old[0] != message.text:
                # После правки входящей реплики прежний ответ не доказывает её новую версию.
                if message.role == "user":
                    db.execute(
                        "UPDATE episode_messages SET origin='устарело' "
                        "WHERE user_id=? AND turn_key=? AND role='assistant'",
                        (owner, old[1]),
                    )
                db.execute(
                    "UPDATE episode_messages SET text=?,search_text=?,origin=? WHERE user_id=? AND source_key=?",
                    (
                        message.text,
                        " " + " ".join(memory_terms(message.text)) + " ",
                        "цитата" if quoted(message.text) else "правка",
                        owner,
                        message.source_key,
                    ),
                )
                self._refresh(db, owner, old[2])
            if (
                not inputs
                or message.role != "assistant"
                or message.kind != "text"
                or not scene_id
            ):
                return
            primary = inputs[-1]
            episode = scene_id
            cited = any(quoted(m.text) for m in inputs)
            for m in (*inputs, message):
                origin = (
                    "цитата"
                    if quoted(m.text)
                    else (
                        "ответ на цитату"
                        if cited and m.role == "assistant"
                        else "диалог"
                    )
                )
                db.execute(
                    """INSERT OR IGNORE INTO episode_messages
                    (user_id,source_key,turn_key,episode,role,text,created_at,origin,search_text)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                    (
                        owner,
                        m.source_key,
                        primary.source_key,
                        episode,
                        m.role,
                        m.text,
                        m.created_at,
                        origin,
                        " " + " ".join(memory_terms(m.text)) + " ",
                    ),
                )

            self._refresh(db, owner, episode)

    async def forget(self, owner: int, sources: tuple[str, ...] | None = None) -> None:
        def remove() -> None:
            with closing(self._connect()) as db, db:
                scenes = {
                    s
                    for (s,) in db.execute(
                        "SELECT episode FROM episode_index WHERE user_id=?", (owner,)
                    )
                }
                if sources is None:
                    db.execute("DELETE FROM episode_messages WHERE user_id=?", (owner,))
                else:
                    db.executemany(
                        """DELETE FROM episode_messages WHERE user_id=? AND turn_key IN
                        (SELECT turn_key FROM episode_messages WHERE user_id=? AND source_key=?)""",
                        [(owner, owner, key) for key in sources],
                    )

                for scene in scenes:
                    self._refresh(db, owner, scene)

        await asyncio.to_thread(remove)

    async def find(
        self,
        owner: int,
        query: str,
        start: float,
        end: float,
        scene_id: str,
        exclude: str,
    ) -> list[Line]:
        """Выбрать одно событие, затем соседние реплики того же эпизода."""
        general = set(
            memory_terms(
                "помнишь напомни вспомни мы наша нашу вчера вчерашняя позавчера "
                "прошлая предыдущая последняя раньше тогда про раз сцена сцены рп rp было было ли как что где"
            )
        )
        terms = set(memory_terms(query, limit=16)) - general

        def read() -> list[Line]:
            with closing(self._connect()) as db:
                conditions = """user_id=? AND created_at>=? AND created_at<? AND turn_key<>?
                    AND origin NOT IN ('устарело','цитата','ответ на цитату') AND episode<>?"""
                args = (owner, start, end, exclude, scene_id)
                target = None
                select = (
                    "SELECT id,episode,created_at FROM episode_messages WHERE "
                    + conditions
                )
                if terms:
                    match = " OR ".join('"' + term + '"' for term in sorted(terms))
                    target = db.execute(
                        "SELECT m.id,m.episode,m.created_at FROM episode_messages m "
                        "JOIN episode_fts ON episode_fts.rowid=m.id WHERE "
                        + conditions
                        + " AND episode_fts MATCH ? ORDER BY rank,created_at DESC,m.id DESC LIMIT 1",
                        (*args, match),
                    ).fetchone()
                if not target and not (
                    terms and re.search(r"\b(?:про|с|со)\s+\w+", query)
                ):
                    target = db.execute(
                        select + " ORDER BY created_at DESC,id DESC LIMIT 1", args
                    ).fetchone()
                if not target:
                    return []
                row_id, episode, at = target
                sql = (
                    "SELECT source_key,role,text,created_at,origin FROM episode_messages WHERE "
                    + conditions
                    + " AND episode=? AND (created_at,id)"
                )
                window = (*args, episode, at, row_id)
                before = db.execute(
                    sql + " <= (?,?) ORDER BY created_at DESC,id DESC LIMIT 3", window
                ).fetchall()
                after = db.execute(
                    sql + " > (?,?) ORDER BY created_at,id LIMIT 1", window
                ).fetchall()
                summary = db.execute(
                    "SELECT description FROM episode_index WHERE user_id=? AND episode=?",
                    (owner, episode),
                ).fetchone()
                return [
                    Line(
                        row[0],
                        row[1],
                        row[2],
                        row[3],
                        summary[0] if summary else "",
                        row[4],
                    )
                    for row in [*reversed(before), *after]
                ]

        return await asyncio.to_thread(read)
