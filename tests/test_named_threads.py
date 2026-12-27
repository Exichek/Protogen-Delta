"""Явно названные рисунки сохраняют независимые незавершённые темы."""

import asyncio
from pathlib import Path

from protogen_delta.core.conversation_threads import TTL
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.services.memory import MemoryService


def test_named_threads_survive_pause_and_close_individually(tmp_path: Path) -> None:
    async def run() -> None:
        now = 1700000000.0

        def memory() -> MemoryService:
            return MemoryService(MemoriesRepository(tmp_path), clock=lambda: now)

        m = memory()
        await m.thread_context(7, "Завтра покажу рисунок Маяк")
        await m.thread_context(7, "Завтра покажу рисунок Орбита")
        now += 86400
        m = memory()
        values = await MemoriesRepository(tmp_path).conversation_threads(7, now, None)
        assert len(values) == 2
        assert "Маяк" not in str(values) and "Орбита" not in str(values)
        await m.thread_context(7, "Рисунок уже прислал")
        assert (
            len(await MemoriesRepository(tmp_path).conversation_threads(7, now, None))
            == 2
        )
        await m.thread_context(7, "Рисунок Маяк уже прислал.")
        assert "рисунок" in await m.thread_context(7, "На чём мы остановились?")
        assert not await m.thread_context(8, "На чём мы остановились?")
        assert not await m.thread_context(7, "Что там с рисунком Маяк?")
        assert "рисунок" in await m.thread_context(7, "Что там с рисунком Орбита?")
        await m.thread_context(7, "Завтра покажу рисунок Маяк")
        assert not await m.thread_context(7, "На чём мы остановились?")
        now += TTL + 1
        assert not await memory().thread_context(7, "На чём мы остановились?")

    asyncio.run(run())
