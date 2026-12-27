"""Завершённые темы и однократное возвращение к подтверждённому плану."""

import asyncio
from pathlib import Path

import pytest

from protogen_delta.core.initiative_followup import extract_followup_plan
from protogen_delta.repositories.initiative_followups import (
    InitiativeFollowupsRepository,
)
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.services.memory import MemoryService

NOW = 1700000000.0


@pytest.mark.parametrize(
    "done", ["Уже прислал рисунок", "Дорисовал рисунок", "Доделал рисунок", "Готово"]
)
def test_finished_art_is_not_an_open_thread(tmp_path: Path, done: str) -> None:
    async def run() -> None:
        m = MemoryService(MemoriesRepository(tmp_path), clock=lambda: NOW)
        await m.thread_context(42, "Завтра покажу рисунок")
        assert await m.thread_context(42, "На чём мы остановились?")
        await m.thread_context(42, done)
        m = MemoryService(MemoriesRepository(tmp_path), clock=lambda: NOW)
        assert not await m.thread_context(42, "Ну как?")
        await m.thread_context(42, "Завтра покажу рисунок")
        assert await m.thread_context(42, "Ну как?")

    asyncio.run(run())


def test_ambiguous_cancel_does_not_guess_topic(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        m = MemoryService(repo, clock=lambda: NOW)
        await m.thread_context(42, "Завтра покажу рисунок")
        await m.thread_context(42, "Вечером покажу анимацию")
        await m.thread_context(42, "Передумал")
        assert len(await repo.conversation_threads(42, NOW, None)) == 2
        assert not await m.thread_context(42, "Ну как?")
        await m.thread_context(42, "Анимацию отменил")
        assert "рисунок" in await m.thread_context(42, "Ну как?")
        for uncertain in [
            "Не дорисовал рисунок",
            "Дорисовал рисунок?",
            "«Уже прислал рисунок»",
        ]:
            await m.thread_context(42, uncertain)
            assert "рисунок" in await m.thread_context(42, "Ну как?")
        await m.thread_context(42, "Передумал")
        assert not await m.thread_context(42, "Ну как?")

    asyncio.run(run())


@pytest.mark.parametrize(
    ("closure", "remains"),
    [
        ("Мы уже обсудили музыку", True),
        ("Мы уже обсудили бюджет", True),
        ("Мы уже обсудили книгу", False),
        ("Тему закрыли", False),
        ("Мы уже обсудили книгу?", True),
        ("«Мы уже обсудили книгу»", True),
    ],
)
def test_discussion_closes_only_its_topic(
    tmp_path: Path, closure: str, remains: bool
) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        f = InitiativeFollowupsRepository(tmp_path)
        m = MemoryService(repo, clock=lambda: NOW)
        m.followups = f
        source = "Давай завтра вернёмся к книге"
        plan = extract_followup_plan(source, NOW)
        assert plan
        await m.observe_followups(42, [source])
        await m.observe_followups(42, [closure])
        restored = InitiativeFollowupsRepository(tmp_path)
        candidate = await restored.due(42, plan.due_at)
        assert bool(candidate) is remains
        assert not await restored.due(43, plan.due_at)
        if candidate:
            assert await restored.select(42, candidate.id, plan.due_at)
            assert not await InitiativeFollowupsRepository(tmp_path).due(
                42, plan.due_at + 86400
            )
            await m.observe_followups(42, [source])
            assert not await restored.due(42, plan.due_at + 86400)

    asyncio.run(run())


def test_closure_invalidates_already_chosen_candidate(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        f = InitiativeFollowupsRepository(tmp_path)
        await repo.note_user_activity(42, NOW)
        source = "Давай завтра вернёмся к книге"
        plan = extract_followup_plan(source, NOW)
        assert plan
        await f.observe(42, [source], NOW)
        candidate = await f.due(42, plan.due_at)
        assert candidate
        await f.observe(42, ["Мы уже обсудили книгу"], plan.due_at)
        assert not await f.select(42, candidate.id, plan.due_at)
        assert not await f.due(42, plan.expires_at + 1)

    asyncio.run(run())
