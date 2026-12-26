"""Фоновые занятия ограничены квотой, отключаются и не выдумывают контакты."""

import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer
from test_miniapp import TOKEN, _signed_init_data

from protogen_delta.core.user_state import UserStateStore
from protogen_delta.miniapp.server import MiniAppServer
from protogen_delta.repositories.companion_activity import (
    ACTIVITY_INTERVAL,
    MSK,
    CompanionActivityRepository,
)
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.services.companion_activity import CompanionActivityService
from protogen_delta.services.deepseek import DeepSeekService
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.source_access import SourceAccess


def build(
    tmp_path: Path,
) -> tuple[
    CompanionActivityService,
    CompanionActivityRepository,
    AsyncMock,
    UserStateStore,
    list[float],
]:
    now = [datetime(2026, 12, 25, tzinfo=MSK).timestamp()]
    repo = CompanionActivityRepository(tmp_path)
    model = AsyncMock(spec=DeepSeekService)
    model.draft_supplement.return_value = json.dumps(
        {
            "summary": "Прочитал фрагмент о нанитном визоре: он является частью лица.",
            "reaction": "interest",
        }
    )
    states = UserStateStore(wall_clock=lambda: now[0])
    service = CompanionActivityService(
        repo, model, states, SourceAccess(frozenset()), clock=lambda: now[0]
    )
    return service, repo, model, states, now


def test_weekly_limit_survives_restart_and_toggles(tmp_path: Path) -> None:
    service, repo, model, states, now = build(tmp_path)

    async def run() -> None:
        await repo.ensure(42, now[0], enabled=True)
        await service.check_once()
        model.draft_supplement.assert_not_awaited()
        assert "Подтверждённых итогов пока нет" in await service.context(42)
        now[0] += 1801
        await service.check_once()
        assert model.draft_supplement.await_count == 1
        assert states.get(42).emotions.memory.curiosity > 0
        assert states.get(42).emotions.memory.creator_contacts == 0
        assert states.get(42).emotions.arousal == 0
        assert await service.context(42)
        first_attempt = now[0]
        now[0] += 3600
        restored = CompanionActivityService(
            CompanionActivityRepository(tmp_path),
            model,
            states,
            service.source,
            clock=lambda: now[0],
        )
        await restored.check_once()
        assert model.draft_supplement.await_count == 1
        await repo.set_enabled(42, False, now[0])
        await repo.set_enabled(42, True, now[0])
        now[0] += 1801
        await restored.check_once()
        assert model.draft_supplement.await_count == 1
        data = await repo.status(42, now[0])
        assert data["daily_limit"] == data["attempts_today"] == 1
        # Наступили новые календарные даты, но полная неделя ещё не прошла.
        now[0] = first_attempt + ACTIVITY_INTERVAL - 900
        await restored.check_once()
        assert model.draft_supplement.await_count == 1
        now[0] = first_attempt + ACTIVITY_INTERVAL + 1
        await restored.check_once()
        assert model.draft_supplement.await_count == 2
        data = await repo.status(42, now[0])
        assert data["attempts_today"] == 1 and len(data["entries"]) == 2
        assert (await repo.status(43, now[0]))["entries"] == []

    asyncio.run(run())


def test_existing_six_hour_schedule_is_migrated_once(tmp_path: Path) -> None:
    attempted_at = datetime(2026, 12, 25, 12, tzinfo=MSK).timestamp()
    with closing(sqlite3.connect(tmp_path / "memories.db")) as db, db:
        db.execute(
            "CREATE TABLE companion_activity_settings (user_id INTEGER PRIMARY KEY, "
            "enabled INTEGER NOT NULL, next_at REAL NOT NULL, generation INTEGER NOT NULL, "
            "day TEXT NOT NULL, attempts INTEGER NOT NULL, claim TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO companion_activity_settings VALUES(42,1,?,0,'2026-12-25',1,'')",
            (attempted_at + 6 * 3600,),
        )
    CompanionActivityRepository(tmp_path)
    repo = CompanionActivityRepository(tmp_path)

    async def run() -> None:
        data = await repo.status(42, attempted_at + 6 * 3600)
        assert data["next_at"] == attempted_at + ACTIVITY_INTERVAL
        assert data["daily_limit"] == data["attempts_today"] == 1
        assert await repo.reserve(42, attempted_at + 6 * 3600 + 1) is None
        assert await repo.reserve(42, attempted_at + ACTIVITY_INTERVAL + 1) is not None

    asyncio.run(run())


def test_existing_daily_schedule_is_extended_to_week_once(tmp_path: Path) -> None:
    attempted_at = datetime(2026, 12, 25, 12, tzinfo=MSK).timestamp()
    repo = CompanionActivityRepository(tmp_path)

    async def run() -> None:
        await repo.ensure(42, attempted_at - 2000, enabled=True)
        assert await repo.reserve(42, attempted_at) is not None
        with closing(sqlite3.connect(repo.path)) as db, db:
            db.execute(
                "UPDATE companion_activity_settings SET next_at=?",
                (attempted_at + 86400,),
            )
        restored = CompanionActivityRepository(tmp_path)
        data = await restored.status(42, attempted_at + 86401)
        assert data["interval_seconds"] == 604800
        assert data["next_at"] == attempted_at + 604800
        assert await restored.reserve(42, attempted_at + 86401) is None
        again = CompanionActivityRepository(tmp_path)
        assert (await again.status(42, attempted_at))["next_at"] == data["next_at"]

    asyncio.run(run())


@pytest.mark.parametrize("save_note", [False, True])
def test_weekly_reading_may_choose_a_persistent_note(
    tmp_path: Path, save_note: bool
) -> None:
    service, repo, model, _, now = build(tmp_path)
    notes = DeltaNotesService(DeltaNotesRepository(tmp_path))
    service.notes = notes
    model.draft_supplement.return_value = json.dumps(
        {
            "summary": "Полезный вывод после чтения.",
            "reaction": "progress",
            "save_note": save_note,
        }
    )

    async def run() -> None:
        await repo.ensure(42, now[0], enabled=True)
        now[0] += 1801
        await service.check_once()
        entries = await notes.repository.entries(42)
        assert len(entries) == int(save_note)
        if entries:
            assert (
                entries[0].source == "reading"
                and entries[0].text == "Полезный вывод после чтения."
            )
        model.draft_supplement.assert_awaited_once()

    asyncio.run(run())


def test_clearing_notebook_during_weekly_reading_does_not_restore_note(
    tmp_path: Path,
) -> None:
    service, repo, model, _, now = build(tmp_path)
    notes = DeltaNotesService(DeltaNotesRepository(tmp_path))
    service.notes = notes
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args: object, **kwargs: object) -> str:
        started.set()
        await release.wait()
        return json.dumps(
            {
                "summary": "Не вернуть после очистки.",
                "reaction": "interest",
                "save_note": True,
            }
        )

    model.draft_supplement.side_effect = delayed

    async def run() -> None:
        await repo.ensure(42, now[0], enabled=True)
        now[0] += 1801
        task = asyncio.create_task(service.check_once())
        await started.wait()
        await notes.repository.delete(42)
        release.set()
        await task
        assert not await notes.repository.entries(42)
        assert len((await repo.status(42, now[0]))["entries"]) == 1

    asyncio.run(run())


def test_clear_while_model_runs_does_not_restore_journal_or_mood(
    tmp_path: Path,
) -> None:
    service, repo, model, states, now = build(tmp_path)
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args: object, **kwargs: object) -> str:
        started.set()
        await release.wait()
        return json.dumps({"summary": "Не должен сохраниться.", "reaction": "progress"})

    model.draft_supplement.side_effect = delayed

    async def run() -> None:
        await repo.ensure(42, now[0], enabled=True)
        now[0] += 1801
        task = asyncio.create_task(service.check_once())
        await started.wait()
        await repo.clear(42, now[0])
        release.set()
        await task
        assert not (await repo.status(42, now[0]))["entries"]
        assert states.get(42).emotions.memory.confidence == 0
        assert await service.context(42) == ""

    asyncio.run(run())


def test_failure_spends_one_attempt_and_recent_chat_postpones(tmp_path: Path) -> None:
    service, repo, model, states, now = build(tmp_path)
    model.draft_supplement.side_effect = ValueError("failure")

    async def run() -> None:
        await repo.ensure(42, now[0], enabled=True)
        now[0] += 1801
        states.get(42).history_updated_at = now[0]
        await service.check_once()
        model.draft_supplement.assert_not_awaited()
        now[0] += 901
        await service.check_once()
        await service.check_once()
        assert model.draft_supplement.await_count == 1
        data = await repo.status(42, now[0])
        assert data["attempts_today"] == 1 and not data["entries"]
        assert not any(
            event.kind.startswith("activity_")
            for event in states.get(42).emotions.memory.events
        )

    asyncio.run(run())


def test_source_reading_continues_after_restart(tmp_path: Path) -> None:
    service, repo, model, states, now = build(tmp_path)
    release = tmp_path / "release"
    (release / "docs").mkdir(parents=True)
    (release / "docs/source-map.md").write_text("а" * 9000 + "конец", "utf-8")
    source = SourceAccess(frozenset({42}), tmp_path / "package", release_root=release)
    service.source = source

    async def run() -> None:
        await repo.ensure(42, now[0], enabled=True)
        now[0] += 1801
        await service.check_once()
        assert await repo.cursor(42) == (0, 7000, "unknown")
        first = json.loads(model.draft_supplement.call_args.args[1])
        assert first["source"] == "project/docs/source-map.md"
        assert "конец" not in first["fragment"]
        now[0] += ACTIVITY_INTERVAL + 1
        restored = CompanionActivityService(
            CompanionActivityRepository(tmp_path),
            model,
            states,
            source,
            clock=lambda: now[0],
        )
        await restored.check_once()
        last = json.loads(model.draft_supplement.call_args.args[1])
        assert last["fragment"].endswith("конец")
        assert await repo.cursor(42) == (1, 0, "unknown")

    asyncio.run(run())


def test_new_revision_restarts_current_file_without_restarting_queue(
    tmp_path: Path,
) -> None:
    service, repo, model, _, now = build(tmp_path)
    release = tmp_path / "release"
    (release / "docs").mkdir(parents=True)
    body = release / "src/protogen_delta/config/prompts/personality/body.txt"
    body.parent.mkdir(parents=True)
    body.write_text("BODY_FROM_START", "utf-8")
    (release / "docs/source-map.md").write_text("MAP", "utf-8")
    (release / "VERSION.json").write_text(json.dumps({"revision": "b" * 40}), "utf-8")
    service.source = SourceAccess(
        frozenset({42}), tmp_path / "package", release_root=release
    )

    async def run() -> None:
        await repo.ensure(42, now[0], enabled=True)
        now[0] += 1801
        ticket = await repo.reserve(42, now[0])
        assert ticket is not None
        assert await repo.complete(
            42, ticket, now[0], "old", "old", "interest", (1, 5, "a" * 40)
        )
        now[0] += ACTIVITY_INTERVAL + 1
        await service.check_once()
        content = json.loads(model.draft_supplement.call_args.args[1])
        assert content["source"].endswith("personality/body.txt")
        assert content["fragment"].startswith("1: BODY_FROM_START")
        assert content["revision"] == "b" * 40

    asyncio.run(run())


def test_settings_api_is_private_and_reset_is_persistent(tmp_path: Path) -> None:
    service, repo, _, states, now = build(tmp_path)

    async def run() -> None:
        await repo.ensure(42, now[0], enabled=True)
        server = MiniAppServer(TOKEN, states, companion_activity=service)
        async with TestClient(TestServer(server.application())) as client:
            assert (await client.get("/api/activity")).status == 401
            headers = {"X-Telegram-Init-Data": _signed_init_data()}
            assert (await (await client.get("/api/activity", headers=headers)).json())[
                "enabled"
            ]
            other = {"X-Telegram-Init-Data": _signed_init_data(user_id=43)}
            assert not (
                await (await client.get("/api/activity", headers=other)).json()
            )["enabled"]
            assert (
                await client.put(
                    "/api/activity", json={"enabled": "true"}, headers=headers
                )
            ).status == 400
            assert (await client.delete("/api/activity", headers=headers)).status == 200
            await repo.ensure(42, now[0], enabled=True)
            assert not (await repo.status(42, now[0]))["enabled"]

    asyncio.run(run())


@pytest.mark.parametrize("changed", [True, False])
def test_weekly_resume_follows_path_and_contents(tmp_path: Path, changed: bool) -> None:
    service, repo, model, _, now = build(tmp_path)
    release = tmp_path / "release"
    docs = release / "docs"
    docs.mkdir(parents=True)
    file = docs / "topic.md"
    file.write_text("начало" + "я" * 8000 + "конец", "utf-8")

    def revision(letter: str) -> None:
        (release / "VERSION.json").write_text(
            json.dumps({"revision": letter * 40}), "utf-8"
        )
        service.source = SourceAccess(
            frozenset({42}), tmp_path / "package", release_root=release
        )

    async def run() -> None:
        revision("a")
        await repo.ensure(42, now[0], enabled=True)
        now[0] += 1801
        await service.check_once()
        (docs / "ahead.md").write_text("Другой файл", "utf-8")
        if changed:
            file.write_text("Новая версия", "utf-8")
        revision("b")
        now[0] += ACTIVITY_INTERVAL + 1
        await service.check_once()
        content = json.loads(model.draft_supplement.call_args.args[1])
        assert (
            content["source"] == "project/docs/topic.md"
            and content["revision"] == "b" * 40
        )
        assert "начало" not in content["fragment"]
        assert content["fragment"].endswith("Новая версия" if changed else "конец")
        assert not await service.context(42, "Привет")
        assert "topic.md" in await service.context(42, "Что читал?")

    asyncio.run(run())
