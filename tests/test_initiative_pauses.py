"""Паузы, молчание и повторы инициативы. Только временные SQLite и имитация Telegram."""

import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest
from test_initiative_followups import DUE, NOW, TEXT
from test_lively_initiative import build

from protogen_delta.core.initiative_followup import MSK
from protogen_delta.core.initiative_signature import MAX_SENT
from protogen_delta.repositories.initiative import InitiativeRepository
from protogen_delta.repositories.initiative_followups import (
    InitiativeFollowupsRepository,
)

PAUSES = [3600, 86400, 3 * 86400, 7 * 86400, 14 * 86400]
BASE = datetime(2026, 10, 17, 12, tzinfo=MSK).timestamp()
MESSAGE = "Какой звук города тебе больше всего нравится?"


@pytest.mark.parametrize("pause", PAUSES)
@pytest.mark.parametrize("condition", ["ordinary", "unanswered", "off", "space"])
def test_pause_decision_survives_restart(
    tmp_path: Path, pause: int, condition: str
) -> None:
    async def run() -> None:
        now = [BASE]
        repo, initiative, _, states, _, _, service = build(tmp_path, now, MESSAGE)
        await repo.note_user_activity(7, BASE)
        if condition == "off":
            await repo.set_proactive(7, False, BASE)
        if condition == "space":
            async with states.use(7) as state:
                state.relationship.habits.contact_space = True
        if condition == "unanswered":
            await initiative.assess(7, BASE + 10800, 1)
            await repo.note_proactive_sent(7, BASE + 10800)
            await initiative.note_sent(7, BASE + 10800, "thought", MESSAGE)
        now[0] = BASE + pause
        repo, _, _, states, bot, model, service = build(tmp_path, now, MESSAGE)
        service._local_datetime = lambda: datetime.fromtimestamp(now[0], MSK)
        expected = int(condition == "ordinary" and pause >= 86400)
        assert await service.run_once() == expected
        assert bot.send_message.await_count == expected
        assert model.chat.await_count == expected
        # После подтверждённой инициативы без нового ответа продолжения нет.
        if expected:
            now[0] += 86400
            assert not await service.run_once()
            assert model.chat.await_count == 1

    asyncio.run(run())


@pytest.mark.parametrize("pause", PAUSES)
@pytest.mark.parametrize("correction", ["Экзамен отменили", "Не спрашивай об этом"])
def test_closed_plan_does_not_return_after_pause(
    tmp_path: Path, pause: int, correction: str
) -> None:
    async def run() -> None:
        now = [DUE + pause]
        memories, _, _, _, _, model, service = build(
            tmp_path, now, MESSAGE, value=0.999
        )
        await memories.note_user_activity(7, DUE - 10000)
        plans = InitiativeFollowupsRepository(tmp_path)
        await plans.observe(7, (TEXT,), NOW)
        await plans.observe(7, (correction,), NOW + 100)
        service._followups = InitiativeFollowupsRepository(tmp_path)
        await service.run_once()
        if model.chat.await_count:
            assert TEXT not in model.chat.await_args.kwargs["user_message"]
        assert await plans.due(7, now[0]) is None

    asyncio.run(run())


def test_sent_fingerprints_survive_lost_history_and_are_scoped(tmp_path: Path) -> None:
    async def run() -> None:
        now = [BASE + 10800]
        memories, repo, _, states, bot, model, service = build(tmp_path, now, MESSAGE)
        await memories.note_user_activity(7, BASE)
        assert await service.run_once() == 1
        await memories.note_user_activity(8, BASE)
        repo = InitiativeRepository(tmp_path)
        assert await repo.repeats_sent(7, MESSAGE, now[0] + 14 * 86400)
        assert await repo.repeats_sent(
            7, "Какой тебе нравится звук города больше всего?", now[0] + 14 * 86400
        )
        assert not await repo.repeats_sent(8, MESSAGE, now[0] + 14 * 86400)
        await memories.set_proactive(8, False, now[0])
        assert not await repo.repeats_sent(7, MESSAGE, now[0] + 31 * 86400)
        now[0] += 14 * 86400
        # Новый ответ разрешает инициативу, но не повтор прежнего приглашения.
        await memories.note_user_activity(7, now[0] - 10800)
        async with states.use(7) as state:
            state.history.clear()
        _, _, _, _, bot, model, service = build(tmp_path, now, MESSAGE)
        assert not await service.run_once()
        model.chat.assert_awaited_once()
        bot.send_message.assert_not_awaited()
        assert service.snapshot()["repeat"] == 1
        with closing(sqlite3.connect(tmp_path / "memories.db")) as db:
            assert (
                db.execute(
                    "SELECT COUNT(*) FROM initiative_recent WHERE user_id=7"
                ).fetchone()[0]
                == 1
            )
        for i in range(10):
            await repo.note_sent(
                7, now[0] + i + 1, "thought", f"Новая мысль номер {i} о музыке."
            )
        with closing(sqlite3.connect(tmp_path / "memories.db")) as db:
            rows = db.execute(
                "SELECT fingerprint,tokens FROM initiative_recent WHERE user_id=7"
            ).fetchall()
            assert len(rows) == MAX_SENT and MESSAGE not in str(rows)
        await memories.delete_user(7)
        assert not await repo.repeats_sent(
            7, "Новая мысль номер 9 о музыке.", now[0] + 20
        )

    asyncio.run(run())


@pytest.mark.parametrize("ordinary", [False, True])
def test_callback_uses_only_ordinary_episode(tmp_path: Path, ordinary: bool) -> None:
    async def run() -> None:
        now = [BASE + 10800]
        repo, _, _, _, _, model, service = build(tmp_path, now, MESSAGE, value=0.999)
        await repo.note_user_activity(7, BASE)
        await repo.remember(
            7, "funny", "Смешная история про кота и ноутбук", BASE, ordinary=ordinary
        )
        await service.run_once()
        prompt = model.chat.await_args.kwargs["user_message"]
        assert ("Смешная история про кота и ноутбук" in prompt) is ordinary

    asyncio.run(run())


def test_failed_delivery_does_not_remember_signature(tmp_path: Path) -> None:
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import SendMessage

    async def run() -> None:
        now = [BASE + 10800]
        memories, repo, _, _, bot, _, service = build(tmp_path, now, MESSAGE)
        await memories.note_user_activity(7, BASE)
        bot.send_message.side_effect = TelegramBadRequest(
            method=SendMessage(chat_id=7, text="x"), message="failed"
        )
        assert not await service.run_once()
        assert service.snapshot()["delivery_error"] == 1
        assert not await repo.repeats_sent(7, MESSAGE, now[0])

    asyncio.run(run())
