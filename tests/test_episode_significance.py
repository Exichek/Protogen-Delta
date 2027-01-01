"""Значимость принадлежит конкретной паре собеседников и действующему источнику."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.episode_significance import (
    DAY,
    WINDOW,
    perspective,
    significance,
)
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.memories import MemoriesRepository, Memory
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.interaction_classification import InteractionClassification
from protogen_delta.services.memory import MemoryService

SUCCESS = "У нас наконец-то получилось восстановить полярный маяк!"
RESPECT = "Я ценю твоё мнение, даже когда мы спорим."
CARE = "Я в тебя верю, не сдавайся!"
ASK = "Какой наш момент тебе особенно запомнился?"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (SUCCESS, "success"),
        (RESPECT, "respect"),
        ("Я в тебя верю", "support"),
        (CARE, "support"),
        ("Ты помог моему другу", ""),
        ("Спасибо, что выслушал меня", "gratitude"),
        ("Спасибо", ""),
        ("Ты мне помог?", ""),
        ("Если бы ты мне помог", ""),
        ("Он сказал «Я в тебя верю»", ""),
        ("Я не ценю твоё мнение", ""),
        ("У нас так и не получилось", ""),
        ("У нас наконец получилось, но я ошибся", ""),
        ("Снова у нас получилось?", ""),
        ("Вместе с друзьями мы сделали проект", ""),
    ],
)
def test_local_evidence(text: str, expected: str) -> None:
    assert significance(text, favorite=None, mood="neutral") == expected


def test_model_signal_needs_compatible_context() -> None:
    assert (
        significance("Ахах, наша легендарная шутка", favorite="humor", mood="playful")
        == "humor"
    )
    assert not significance("Наш сервер упал", favorite="humor", mood="neutral")
    assert not significance("Это просто анекдот", favorite="humor", mood="playful")
    assert not significance(
        "Наконец-то я починил лампу", favorite="shared_success", mood="neutral"
    )
    assert (
        significance(
            "У нас получилось починить свет", favorite="shared_success", mood="neutral"
        )
        == "success"
    )


def test_weeks_with_restart_and_two_people(tmp_path: Path) -> None:
    async def run() -> None:
        now = 1700000000.0
        engine, _, api, *_ = _create_engine()

        def start() -> MemoryService:
            engine._user_states = UserStateStore(
                persistence=UserStateRepository(tmp_path), wall_clock=lambda: now
            )
            engine._memory = MemoryService(
                MemoriesRepository(tmp_path), clock=lambda: now
            )
            return engine._memory

        start()
        await engine.respond(7, RESPECT)
        async with engine._user_states.use(7) as owner:
            assert owner.relationship.trust >= 0.015
        now += DAY
        await engine.respond(7, SUCCESS)
        now += DAY
        await engine.respond(7, CARE)
        now += 7 * DAY
        memory = start()
        await engine.respond(7, "А ты как думаешь?")
        assert (
            "ценили твою самостоятельность"
            in api.chat.await_args.kwargs["system_prompt"]
        )
        await engine.respond(7, "Как ты ко мне относишься?")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert "получилось что-то вместе" in prompt and "поддержал тебя" in prompt
        await engine.respond(7, ASK)
        assert SUCCESS in api.chat.await_args.kwargs["system_prompt"]
        await engine.respond(8, ASK)
        assert SUCCESS not in api.chat.await_args.kwargs["system_prompt"]
        assert not await memory.relationship_context(8, "relationship")
        now += WINDOW
        assert not await memory.relationship_context(7, "relationship")
        assert not await memory.relationship_context(7, "moment")

    asyncio.run(run())


def test_no_duplicate_gain_and_no_trigger_on_read(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        now = 1700000000.0
        engine, _, api, *_ = _create_engine()
        engine._user_states = UserStateStore(wall_clock=lambda: now)
        memory = engine._memory = MemoryService(repo, clock=lambda: now)
        await engine.respond(7, "Я в тебя верю")
        state = engine._user_states.get(7)
        assert state.relationship.affection == pytest.approx(0.012)
        for msg in (
            "Я в тебя верю",
            "Я рядом с тобой",
            "Как ты ко мне относишься?",
            ASK,
        ):
            await engine.respond(7, msg)
            assert state.relationship.affection == pytest.approx(0.012)
        now += DAY
        await engine.respond(7, "Я в тебя верю!!!")
        assert len(await repo.impacts(7, now)) == 1
        await engine.respond(7, "Я всегда рядом с тобой")
        assert "в разные дни" in await memory.relationship_context(7, "relationship")
        await engine.respond(7, "Просто выслушай, мне сейчас тяжело")
        assert "Из вашего общения" not in api.chat.await_args.kwargs["system_prompt"]
        await memory.delete_user(7)
        assert not await repo.impacts(7, now)

    asyncio.run(run())


def test_hurt_repair_and_new_hurt_dont_stack_penalties(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        now = 1700000000.0
        engine, _, _, insult, *_ = _create_engine()
        engine._user_states = UserStateStore(wall_clock=lambda: now)
        memory = engine._memory = MemoryService(repo, clock=lambda: now)
        for iteration in range(2):
            insult.classify.return_value = "direct"
            await engine.respond(7, "Ты идиот" if iteration == 0 else "Ты совсем идиот")
            if iteration == 0:
                assert engine._user_states.get(
                    7
                ).relationship.resentment == pytest.approx(0.08)
            assert "задела" in await memory.relationship_context(7, "relationship")
            now += 30
            insult.classify.return_value = "none"
            await engine.respond(7, "Извини")
            summary = await memory.relationship_context(7, "relationship")
            assert "извинился" in summary and "задела" not in summary
            assert not await memory.relationship_context(7, "moment")
            now += DAY

    asyncio.run(run())


def test_failed_delivery_group_and_rp_do_not_leave_marks(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, _, *_ = _create_engine()
        repo = MemoriesRepository(tmp_path)
        engine._memory = MemoryService(repo, clock=lambda: 1000)

        async def fail(text: str) -> None:
            raise OSError("ошибка доставки")

        with pytest.raises(OSError):
            await engine.respond(1, SUCCESS, deliver=fail)
        assert engine._user_states.get(1).relationship.trust == 0
        await engine.respond(1, SUCCESS, chat_id=-1)
        await engine.respond(1, SUCCESS, use_personal_facts=False)
        engine._user_states.get(1).roleplay_active = True
        await engine.respond(1, SUCCESS)
        assert not await repo.impacts(1, 1000)

    asyncio.run(run())


def test_humor_respects_paused_teasing(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, _, *_ = _create_engine()
        repo = MemoriesRepository(tmp_path)
        engine._memory = MemoryService(repo, clock=lambda: 1000)
        classifier = AsyncMock()
        classifier.classify.return_value = InteractionClassification(
            mood="playful", favorite="humor"
        )
        engine._interaction_classifier = classifier
        engine._user_states.get(1).relationship.habits.teasing = False
        for uid in (1, 2):
            await engine.respond(uid, "Ахаха, наша шутка про лунный чайник")
        assert not await repo.impacts(1, 1000)
        assert await repo.impacts(2, 1000) == [("humor", 1000)]

    asyncio.run(run())


def test_one_confirmed_source_survives_chatter_until_deleted(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path, max_memories_per_user=4)
        await repo.remember(1, "topic", SUCCESS, 100, ordinary=True)
        item = Memory("topic", SUCCESS, 100)
        assert not await repo.record_impact(2, item, "success")
        assert (
            sum(
                await asyncio.gather(
                    *(repo.record_impact(1, item, "success") for _ in range(2))
                )
            )
            == 1
        )
        for i in range(20):
            await repo.remember(
                1, "topic", f"случайная тема {i}", 200 + i, ordinary=True
            )
        assert item in await repo.ordinary(1)
        assert len(await repo.ordinary(1)) == 4
        await repo.forget_sources(1, (SUCCESS,))
        assert not await repo.impacts(1, 300)
        assert not await repo.record_impact(1, item, "success")

    asyncio.run(run())


def test_past_hurt_cannot_govern_the_conversation_indefinitely() -> None:
    assert not perspective("relationship", [("hurt", 1)], DAY + 2)
    assert not perspective("opinion", [("hurt", 100), ("respect", 1)], 101)
    assert not perspective("opinion", [("unknown", 1)], 101)
    assert "самостоятельность" in perspective(
        "opinion", [("repair", 101), ("hurt", 100), ("respect", 1)], 102
    )


def test_bounded_history_and_no_revival_of_corrected_story(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        now = 1000.0
        service = MemoryService(repo, clock=lambda: now)
        await repo.remember(1, "topic", SUCCESS, now, ordinary=True)
        assert await repo.record_impact(1, Memory("topic", SUCCESS, now), "success")
        await repo.remember(1, "topic", "Отмена", now + 1, ordinary=True)
        assert not await service.relationship_context(1, "moment")
        assert not await service.relationship_context(1, "relationship")
        for day in (
            "встречи",
            "переезда",
            "концерта",
            "экзамена",
            "поездки",
            "выступления",
            "созвона",
            "смены",
            "тренировки",
        ):
            now += DAY
            text = f"Спасибо, что выслушал меня после {day}"
            await repo.remember(1, "topic", text, now, ordinary=True)
            assert await repo.record_impact(1, Memory("topic", text, now), "gratitude")
        assert len(await repo.impacts(1, now)) == 8
        assert SUCCESS not in await service.relationship_context(1, "moment")
        assert not await repo.record_impact(
            1, Memory("topic", SUCCESS, 1000), "incorrect"
        )

    asyncio.run(run())
