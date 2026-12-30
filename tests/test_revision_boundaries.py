"""История сцены и обычная память при паузах и повторных правках."""

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from test_reply_revisions import message
from test_response_engine import _create_engine
from test_revision_memory_origins import fact_json

from protogen_delta.core.reply_revision import current_revision
from protogen_delta.core.user_state import ConversationTurn, UserStateStore
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.repositories.reply_revisions import ReplyRevisionsRepository
from protogen_delta.repositories.user_facts import UserFactsRepository
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.reply_revisions import ReplyRevisions
from protogen_delta.services.scene_positions import USER, prior_scene
from protogen_delta.services.user_facts import UserFactsService


def test_existing_revision_catalog_keeps_ordinary_edits(tmp_path: Path) -> None:
    async def run() -> None:
        repo = ReplyRevisionsRepository(tmp_path)
        await repo.begin(
            "plain", 42, 42, [{"id": 5, "text": "Как дела?"}], original="Как дела?"
        )
        await repo.sent("plain", 42, 99)
        await repo.finish("plain", 42, 0, "Хорошо.")
        with closing(sqlite3.connect(repo.path)) as db, db:
            db.execute("ALTER TABLE reply_revisions DROP COLUMN scene_turn")
        restored = ReplyRevisionsRepository(tmp_path)
        old = await restored.get("plain", 42)
        assert old and old["scene_turn"] is None and old["reply_ids"] == [99]
        engine, _, model, *_ = _create_engine()
        model.chat.return_value = "Всё отлично."
        await ReplyRevisions(restored, engine, AsyncMock(spec=Bot)).edited(
            message("Как ты?"), 100
        )
        model.chat.assert_awaited_once()
        row = await restored.get("plain", 42)
        assert row and row["output"] == "Всё отлично."

    asyncio.run(run())


def test_no_expiration_of_fresh_or_unstarted_scene(tmp_path: Path) -> None:
    async def run() -> None:
        now = [1000.0]
        store = UserStateStore(
            history_ttl_seconds=100,
            wall_clock=lambda: now[0],
            persistence=UserStateRepository(tmp_path),
        )
        async with store.use(42) as state:
            state.roleplay_active = True
        now[0] += 101
        async with store.use(43) as state:
            state.history.append(ConversationTurn("Привет", "Привет"))
            state.roleplay_active = True
        async with store.use(42) as state:
            assert state.roleplay_active
        async with store.use(43) as state:
            assert state.roleplay_active and state.history

    asyncio.run(run())


def test_edited_restart_discards_old_scene_but_replays_later_turns() -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_active = True
        model.chat.return_value = "Слушаю."
        await engine.respond(42, "*Я сижу у окна МАРКЕР_ПРОШЛОГО*")
        await engine.respond(42, "Жду")
        state.history[-1] = replace(state.history[-1], source_key="boundary")
        await engine.respond(42, "Я держу карту левой рукой")
        text = "Начнём заново, новая сцена. *Я вхожу в дом*"
        result = await engine.revise_reply(
            42, text, "Жду", "МАРКЕР_ПРОШЛОГО", source_key="boundary"
        )
        assert "МАРКЕР_ПРОШЛОГО" not in repr(model.chat.await_args.kwargs)
        assert "держу карту" not in repr(model.chat.await_args.kwargs)
        await engine.replace_revision_history(42, "boundary", text, result)
        assert state.roleplay_active and state.history[0].context_closed
        assert "у окна" not in state.history[1].scene_before
        assert (
            prior_scene(tuple(state.history)).actors[USER]["левая рука"]
            == "держит карту"
        )
        await engine.respond(42, "Дальше?")
        assert "МАРКЕР_ПРОШЛОГО" not in repr(model.chat.await_args.kwargs)

    asyncio.run(run())


def test_legacy_scene_marker_survives_two_plain_edits(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        repo = ReplyRevisionsRepository(tmp_path)
        source = "*Я сажусь у стены*"
        await repo.begin("legacy", 42, 42, [{"id": 5, "text": source}], original=source)
        await repo.sent("legacy", 42, 99)
        await repo.finish("legacy", 42, 0, "Слушаю.")
        service = ReplyRevisions(repo, engine, AsyncMock(spec=Bot))
        for i, text in enumerate(("Я сижу", "Я стою"), 100):
            await service.edited(message(text), i)
        model.chat.assert_not_awaited()

    asyncio.run(run())


def test_repeated_edits_of_evicted_scene_do_not_create_personal_facts(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        engine._user_states = UserStateStore(
            history_limit=2, persistence=UserStateRepository(tmp_path)
        )
        async with engine._user_states.use(42) as state:
            state.roleplay_active = True
        repo = ReplyRevisionsRepository(tmp_path)
        bot = AsyncMock(spec=Bot)
        service = ReplyRevisions(repo, engine, bot)
        source = "Я живу в Омске"
        ctx = await service.begin("scene", 42, 42, [{"id": 5, "text": source}], source)
        model.chat.return_value = "А я в другом городе."

        async def deliver(reply: str) -> None:
            await repo.sent(ctx.key, 42, 99)

        token = current_revision.set(ctx)
        try:
            await engine.respond(42, source, deliver=service.delivery(42, ctx, deliver))
        finally:
            current_revision.reset(token)
        await engine.respond(42, "Стоп РП")
        await engine.respond(42, "Который час?")
        await engine.respond(42, "Как прошёл день?")
        engine._user_states = UserStateStore(
            history_limit=2, persistence=UserStateRepository(tmp_path)
        )
        async with engine._user_states.use(42) as state:
            assert all(t.source_key != ctx.key for t in state.history)
            state.roleplay_active = True
        service = ReplyRevisions(ReplyRevisionsRepository(tmp_path), engine, bot)
        model.reset_mock()
        facts = UserFactsRepository(tmp_path)
        episodes = MemoriesRepository(tmp_path)
        engine._memory = MemoryService(episodes, facts=UserFactsService(facts, model))
        for index, city in enumerate(("Томске", "Тюмени"), 100):
            model.extract_user_facts.return_value = fact_json(city)
            await service.edited(message("Я живу в " + city), index)
            assert not await facts.all(42)
            assert not await episodes.recent(42)
        model.chat.assert_not_awaited()
        model.extract_user_facts.assert_not_awaited()
        assert engine._user_states.get(42).roleplay_active
        row = await repo.get(ctx.key, 42)
        assert row and row["applied"] == 2
        bot.send_message.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("unloaded", [True, False])
@pytest.mark.parametrize("chat", [None, -10])
def test_expired_history_ends_only_ephemeral_scene(
    tmp_path: Path, unloaded: bool, chat: int | None
) -> None:
    async def run() -> None:
        now = [1000.0]

        def store() -> UserStateStore:
            return UserStateStore(
                history_ttl_seconds=100,
                wall_clock=lambda: now[0],
                persistence=UserStateRepository(tmp_path),
            )

        states = store()
        async with states.use_conversation(42, chat) as state:
            state.history.append(ConversationTurn("Я у окна", "Слушаю."))
            state.roleplay_active = True
            state.roleplay_character = "Капитан"
            state.roleplay_boundaries = "Не трогай карту"
            state.roleplay_fetishes = ("dirtytalk",)
            state.relationship.habits.scene_no_teasing = True
            state.relationship.habits.teasing = False
            state.emotions.arousal = 0.8
        now[0] += 99
        async with states.use_conversation(42, chat) as state:
            assert state.roleplay_active and state.history
        now[0] += 1
        if unloaded:
            states = store()
            async with states.use(999):
                pass
        async with states.use_conversation(42, chat) as state:
            assert not state.history
            assert not state.roleplay_active
            assert not state.roleplay_fetishes and not state.emotions.arousal
            assert not state.relationship.habits.scene_no_teasing
            assert not state.relationship.habits.teasing
            assert state.roleplay_character == "Капитан"
            assert state.roleplay_boundaries == "Не трогай карту"

    asyncio.run(run())


def test_revision_rechecks_motion_and_replays_the_corrected_turn() -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_active = True
        model.chat.return_value = "Хорошо."
        await engine.respond(42, "Я сижу")
        state.history[-1] = replace(state.history[-1], source_key="first")
        await engine.respond(42, "МАРКЕР_ПОЗЖЕ")
        model.reset_mock()
        model.chat.side_effect = ["*Ты встаёшь*", "Я поняла."]
        text = "Я лежу на спине и не двигаюсь"
        result = await engine.revise_reply(42, text, "", "", source_key="first")
        assert result == "Я понял."
        assert model.chat.await_count == 2
        for call in model.chat.await_args_list:
            assert not call.kwargs["tool_names"]
            assert "МАРКЕР_ПОЗЖЕ" not in repr(call.kwargs)
        await engine.replace_revision_history(42, "first", text, result)
        assert prior_scene(tuple(state.history)).actors[USER]["поза"] == "лежит"

    asyncio.run(run())
