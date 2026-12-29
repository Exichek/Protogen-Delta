"""Исправление за пределами истории, повторные правки и более свежие основания."""

import asyncio
import json
from pathlib import Path
from time import time
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from test_reply_revisions import message
from test_response_engine import _create_engine

from protogen_delta.core.memory_origin import MemoryOrigin, origin_scope
from protogen_delta.core.user_state import ConversationTurn, UserStateStore
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.repositories.reply_revisions import ReplyRevisionsRepository
from protogen_delta.repositories.user_facts import FactChange, UserFactsRepository
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.reply_revisions import ReplyRevisions
from protogen_delta.services.user_facts import UserFactsService


def fact_json(city: str) -> str:
    return json.dumps(
        {
            "changes": [
                {
                    "field": "city",
                    "action": "replace",
                    "value": city,
                    "quote": "Я живу в " + city,
                }
            ]
        },
        ensure_ascii=False,
    )


def test_old_edit_survives_history_eviction_and_restart(tmp_path: Path) -> None:
    async def run() -> None:
        at = time() - 3600
        key = "telegram:1:42:5"
        initial = "Я живу в Омске"
        catalog = ReplyRevisionsRepository(tmp_path)
        await catalog.begin(
            key, 42, 42, [{"id": 5, "text": initial}], original=initial, source_at=at
        )
        facts = UserFactsRepository(tmp_path)
        episodes = MemoriesRepository(tmp_path)
        notes = DeltaNotesRepository(tmp_path)
        with origin_scope(MemoryOrigin(key, 0, at)):
            await facts.apply(42, [FactChange("city", "replace", "Омске", initial)], at)
            await episodes.remember(42, "topic", initial, at, ordinary=True)
            derived = await notes.save(
                42,
                "Город собеседника",
                "Он живёт в Омске.",
                "conversation",
                "conversation",
                at,
                0,
            )
            favorite = await notes.save(
                42,
                "Любимая музыка",
                "Мне нравится синтвейв.",
                "conversation",
                "preference:music",
                at,
                0,
                kind="preference",
            )
        await catalog.sent(key, 42, 99)
        await catalog.finish(key, 42, 0, "Омск, понял.")
        states = UserStateStore(
            history_limit=2, persistence=UserStateRepository(tmp_path)
        )
        async with states.use(42) as state:
            state.history.append(ConversationTurn(initial, "Омск", source_key=key))
            state.history.append(
                ConversationTurn("Первый другой вопрос", "Первый ответ")
            )
            state.history.append(
                ConversationTurn("Второй другой вопрос", "Второй ответ")
            )
        engine, _, model, *_ = _create_engine()
        engine._user_states = UserStateStore(
            history_limit=2, persistence=UserStateRepository(tmp_path)
        )
        engine._memory = MemoryService(
            MemoriesRepository(tmp_path),
            facts=UserFactsService(UserFactsRepository(tmp_path), model),
            notebook=notes,
        )
        engine._delta_notes = DeltaNotesService(notes)
        model.chat.return_value = "Томск, понял."
        model.extract_user_facts.return_value = fact_json("Томске")
        service = ReplyRevisions(
            ReplyRevisionsRepository(tmp_path), engine, AsyncMock(spec=Bot)
        )
        await service.edited(message("Я живу в Томске"), 100)
        assert [f.value for f in await facts.all(42)] == ["Томске"]
        assert not any("Омск" in m.text for m in await episodes.recent(42))
        assert any("Томск" in m.text for m in await episodes.recent(42))
        entries = await notes.entries(42)
        assert derived.id not in {n.id for n in entries}
        assert favorite.id in {n.id for n in entries}
        assert any(
            n.id == derived.id and n.hidden
            for n in await notes.entries(42, include_hidden=True)
        )
        assert len(engine._user_states.get(42).history) == 2
        assert all(t.source_key != key for t in engine._user_states.get(42).history)
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert initial in prompt
        row = await catalog.get(key, 42)
        assert row is not None and row["source_text"] == "Я живу в Томске"
        model.extract_user_facts.return_value = fact_json("Тюмени")
        await service.edited(message("Я живу в Тюмени"), 101)
        assert [f.value for f in await facts.all(42)] == ["Тюмени"]

    asyncio.run(run())


@pytest.mark.parametrize("delay", [0, 300])
def test_older_revision_preserves_newer_independent_confirmation(
    tmp_path: Path, delay: int
) -> None:
    async def run() -> None:
        at = time() - 3600
        facts = UserFactsRepository(tmp_path)
        episodes = MemoriesRepository(tmp_path)
        notes = DeltaNotesRepository(tmp_path)
        old = MemoryOrigin("old", 0, at)
        newer = MemoryOrigin("new", 0, at + delay)
        with origin_scope(old):
            await facts.apply(
                42, [FactChange("city", "replace", "Омск", "Я живу в Омске")], at
            )
            await episodes.remember(42, "topic", "Я люблю звёзды", at, ordinary=True)
        with origin_scope(newer):
            await facts.apply(
                42,
                [FactChange("city", "replace", "Омск", "Я живу в Омске")],
                at + delay,
            )
            await episodes.remember(
                42, "topic", "Я люблю звёзды", at + delay, ordinary=True
            )
            kept = await notes.save(
                42,
                "Другой разговор",
                "Мы обсуждали звёзды",
                "conversation",
                "conversation",
                at + delay,
                0,
            )
        revision = MemoryOrigin("old", 1, at, correcting=True)
        with origin_scope(revision):
            await facts.invalidate_source(42, revision)
            await episodes.invalidate_source(42, revision)
            await notes.invalidate_source(42, revision)
            await facts.apply(
                42, [FactChange("city", "replace", "Томск", "Я живу в Томске")], time()
            )
        assert [f.value for f in await facts.all(42)] == ["Омск"]
        assert [m.text for m in await episodes.recent(42)] == ["Я люблю звёзды"]
        assert (await notes.get(42, kept.id)).text == kept.text
        with origin_scope(MemoryOrigin("old", 0, at)):
            assert not (
                await facts.apply(
                    42, [FactChange("city", "replace", "Старый", "Я живу в Старом")], at
                )
            ).changed
        assert [f.value for f in await facts.all(42)] == ["Омск"]

    asyncio.run(run())


def test_source_invalidation_isolated_by_owner_and_reset_clears_metadata(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        facts = UserFactsRepository(tmp_path)
        origin = MemoryOrigin("same-key", 0, time())
        with origin_scope(origin):
            for owner in (42, 43):
                await facts.apply(
                    owner,
                    [FactChange("city", "replace", "Омск", "Я живу в Омске")],
                    origin.created_at,
                )
        await facts.invalidate_source(
            42, MemoryOrigin(origin.key, 1, origin.created_at, correcting=True)
        )
        assert not await facts.all(42) and await facts.all(43)
        await facts.clear(42)
        import sqlite3
        from contextlib import closing

        with closing(sqlite3.connect(tmp_path / "user_facts.db")) as db:
            assert not db.execute(
                "SELECT 1 FROM memory_origins WHERE owner=42"
            ).fetchone()
            assert not db.execute(
                "SELECT 1 FROM memory_invalidations WHERE owner=42"
            ).fetchone()

    asyncio.run(run())


def test_old_schema_only_adopts_nearby_exact_source(tmp_path: Path) -> None:
    import sqlite3
    from contextlib import closing

    async def run() -> None:
        now = time()
        repo = UserFactsRepository(tmp_path)
        await repo.apply(
            42, [FactChange("city", "replace", "Омск", "Я живу в Омске")], now
        )
        await repo.apply(
            42, [FactChange("name", "replace", "Лев", "Меня зовут Лев")], now - 86400
        )
        with closing(sqlite3.connect(tmp_path / "user_facts.db")) as db, db:
            db.execute("DELETE FROM memory_origins")
        origin = MemoryOrigin("legacy", 1, now, correcting=True, legacy=True)
        assert (
            await repo.invalidate_source(
                42, origin, ("Меня зовут Лев. Я живу в Омске",)
            )
            == 1
        )
        assert [f.value for f in await repo.all(42)] == ["Лев"]

    asyncio.run(run())


def test_pending_fact_extraction_and_related_memories(tmp_path: Path) -> None:
    from protogen_delta.repositories.favorites import FavoritesRepository
    from protogen_delta.repositories.initiative_followups import (
        InitiativeFollowupsRepository,
    )

    async def run() -> None:
        at = time()
        memories = MemoriesRepository(tmp_path)
        await memories.note_user_activity(42, at)
        plans = InitiativeFollowupsRepository(tmp_path)
        favorites = FavoritesRepository(tmp_path)
        facts = UserFactsRepository(tmp_path)
        with origin_scope(MemoryOrigin("old", 0, at)):
            await plans.observe(42, ["Я завтра на экзамене"], at)
            await memories.shared_values(42, ("color", "синий"))
            assert await favorites.add(42, "Мой цвет синий", "humor", at)
        model = AsyncMock()
        model.extract_user_facts.return_value = fact_json("Томске")
        revised = MemoryOrigin(
            "old", 1, at, correcting=True, current=AsyncMock(return_value=False)
        )
        with origin_scope(revised):
            assert await memories.invalidate_source(42, revised) == 2
            assert not await memories.shared_values(42)
            assert await favorites.invalidate_source(42, revised) == 1
            assert not await favorites.recent(42)
            update = await UserFactsService(facts, model).observe(42, "Я живу в Томске")
            assert update.attempted and not update.failed and not await facts.all(42)

    asyncio.run(run())


def test_replacing_current_fact_does_not_cancel_its_own_answer(tmp_path: Path) -> None:
    from protogen_delta.core.reply_revision import current_revision
    from protogen_delta.repositories.delivery_ledger import DeliveryLedgerRepository
    from protogen_delta.repositories.reaction_pool import ReactionPool

    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        catalog = ReplyRevisionsRepository(tmp_path)
        pool = ReactionPool(catalog)
        facts = UserFactsRepository(tmp_path)
        engine._memory = MemoryService(
            MemoriesRepository(tmp_path),
            facts=UserFactsService(facts, api),
            delivery_ledger=DeliveryLedgerRepository(tmp_path),
        )
        service = ReplyRevisions(catalog, engine, AsyncMock(spec=Bot))
        for i, city in enumerate(["Омске", "Томске", ""]):
            text = "Я живу в " + city if city else "Забудь мой город"
            api.extract_user_facts.return_value = (
                fact_json(city)
                if city
                else json.dumps(
                    {
                        "changes": [
                            {
                                "field": "city",
                                "action": "forget",
                                "value": "",
                                "quote": text,
                            }
                        ]
                    }
                )
            )
            ctx = await service.begin(
                "turn" + str(i), 42, 42, [{"id": i + 1, "text": text}], text
            )

            async def delivered(reply: str) -> None:
                assert ctx.record is not None
                await ctx.record(90 + i)

            send = AsyncMock(side_effect=delivered)
            token = current_revision.set(ctx)
            try:
                await engine.respond_and_deliver(
                    42, text, service.delivery(42, ctx, send)
                )
            finally:
                current_revision.reset(token)
            assert send.await_count == 1
            if city:
                assert [f.value for f in await facts.all(42)] == [city]
                assert await catalog.get(ctx.key, 42)
                await pool.record(42, 90 + i, i + 1, "👍", time())
                assert [m.mid for m in await pool.marks(42, time())] == [90 + i]
            else:
                assert not await catalog.get(ctx.key, 42)
                assert not await facts.all(42)
                assert not await pool.marks(42, time())

    asyncio.run(run())
