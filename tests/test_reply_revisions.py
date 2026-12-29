"""Последняя редакция побеждает без повторных эмоций, стикеров и отправки дублей."""

import asyncio
import sqlite3
import threading
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.types import Chat, Message, User
from test_response_engine import _create_engine

from protogen_delta.core.reply_revision import current_revision
from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.repositories.delivery_ledger import DeliveryLedgerRepository
from protogen_delta.repositories.reply_revisions import ReplyRevisionsRepository
from protogen_delta.services.reply_revisions import ReplyRevisions


def message(text: str, owner: int = 42, mid: int = 5) -> Message:
    return Message(
        message_id=mid,
        date=datetime.now(timezone.utc),
        chat=Chat(id=owner, type="private"),
        from_user=User(id=owner, is_bot=False, first_name="Тест"),
        text=text,
    )


def test_edit_while_generating_uses_latest_and_commits_one_turn(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        engine._user_states.get(42).user_gender = "male"
        repo = ReplyRevisionsRepository(tmp_path)
        service = ReplyRevisions(repo, engine, AsyncMock(spec=Bot))
        ctx = await service.begin(
            "telegram:1:42:5",
            42,
            42,
            [{"id": 5, "text": "Назови синий цвет"}],
            "Назови синий цвет",
        )
        ready = asyncio.Event()
        resume = asyncio.Event()
        calls = 0

        async def chat(**kwargs: Any) -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                ready.set()
                await resume.wait()
                return "Синий"
            assert kwargs["user_message"] == "Назови зелёный цвет"
            assert not kwargs["tool_names"]
            return "Зелёный"

        api.chat.side_effect = chat
        delivered = []

        async def deliver(reply: str) -> None:
            delivered.append(reply)
            await repo.sent(ctx.key, 42, 99)

        async def original() -> None:
            token = current_revision.set(ctx)
            try:
                await engine.respond(
                    42, ctx.original, deliver=service.delivery(42, ctx, deliver)
                )
            finally:
                current_revision.reset(token)

        task = asyncio.create_task(original())
        await ready.wait()
        await service.edited(message("Назови зелёный цвет"), 100)
        resume.set()
        await task
        assert delivered == ["Зелёный"]
        state = engine._user_states.get(42)
        assert len(state.history) == 1
        assert state.history[0].user_message == "Назови зелёный цвет"
        assert state.history[0].assistant_message == "Зелёный"
        assert state.history[0].source_key == ctx.key
        assert calls == 2
        assert current_revision.get() is None

    asyncio.run(run())


def test_completed_edit_survives_repository_restart_and_deduplicates(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        state = engine._user_states.get(42)
        key = "telegram:1:42:5"
        state.history.append(ConversationTurn("Первый", "Старый ответ", source_key=key))
        before = deepcopy(state.emotions)
        repo = ReplyRevisionsRepository(tmp_path)
        await repo.begin(key, 42, 42, [{"id": 5, "text": "Первый"}])
        await repo.sent(key, 42, 99)
        await repo.finish(key, 42, 0, "Старый ответ")
        bot = AsyncMock(spec=Bot)
        service = ReplyRevisions(ReplyRevisionsRepository(tmp_path), engine, bot)
        api.chat.return_value = "Новый ответ"
        await service.edited(message("Исправленный"), 100)
        await service.edited(message("Исправленный"), 100)
        await service.edited(message("Устаревший"), 99)
        assert api.chat.await_count == 1
        bot.edit_message_text.assert_awaited_once_with(
            chat_id=42, message_id=99, text="Новый ответ", parse_mode=None
        )
        bot.send_message.assert_not_awaited()
        assert state.emotions == before
        assert state.history[0].user_message == "Исправленный"
        assert state.history[0].assistant_message == "Новый ответ"
        await service.edited(message("Чужой", owner=43), 101)
        assert api.chat.await_count == 1
        ledger = DeliveryLedgerRepository(tmp_path)
        await ledger.forget(frozenset({42}))
        assert await repo.get(key, 42) is None

    asyncio.run(run())


def test_fast_edits_drop_stale_model_result(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        repo = ReplyRevisionsRepository(tmp_path)
        key = "telegram:1:42:5"
        await repo.begin(key, 42, 42, [{"id": 5, "text": "Исходный"}])
        await repo.sent(key, 42, 99)
        await repo.finish(key, 42, 0, "Старый")
        started = asyncio.Event()
        resume = asyncio.Event()
        calls = 0

        async def chat(**kwargs: Any) -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                started.set()
                await resume.wait()
                return "Устаревший"
            return "Последний"

        api.chat.side_effect = chat
        bot = AsyncMock(spec=Bot)
        service = ReplyRevisions(repo, engine, bot)
        first = asyncio.create_task(service.edited(message("Первая правка"), 100))
        await started.wait()
        second = asyncio.create_task(service.edited(message("Последняя правка"), 101))
        for _ in range(100):
            await asyncio.sleep(0.01)
            row = await repo.get(key, 42)
            if row is not None and row["version"] == 2:
                break
        resume.set()
        await asyncio.gather(first, second)
        assert calls == 2
        bot.edit_message_text.assert_awaited_once_with(
            chat_id=42, message_id=99, text="Последний", parse_mode=None
        )

    asyncio.run(run())


def test_multipart_answer_expands_shrinks_and_forgetting_fences_delivery(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        repo = ReplyRevisionsRepository(tmp_path)
        key = "telegram:1:42:5"
        await repo.begin(
            key, 42, 42, [{"id": 5, "text": "Первый"}, {"id": 6, "text": "Второй"}]
        )
        await repo.sent(key, 42, 99)
        await repo.finish(key, 42, 0, "Старый")
        bot = AsyncMock(spec=Bot)
        bot.send_message.return_value = message("Дополнение", mid=100)
        service = ReplyRevisions(repo, engine, bot)
        api.chat.return_value = "а" * 5000
        await service.edited(message("Правка первого"), 100)
        assert (
            bot.edit_message_text.await_count == 1 and bot.send_message.await_count == 1
        )
        row = await repo.get(key, 42)
        assert row is not None and row["reply_ids"] == [99, 100]
        api.chat.return_value = "Коротко"
        await service.edited(message("Правка второго", mid=6), 101)
        bot.delete_message.assert_awaited_once_with(42, 100)
        row = await repo.get(key, 42)
        assert row is not None and row["reply_ids"] == [99]
        assert row["inputs"][0]["text"] == "Правка первого"
        assert row["inputs"][1]["text"] == "Правка второго"
        ledger = DeliveryLedgerRepository(tmp_path)
        await ledger.forget(frozenset({42}))
        count = api.chat.await_count
        await service.edited(message("Не возвращать забытое"), 102)
        assert api.chat.await_count == count

    asyncio.run(run())


def test_edited_stop_closes_scene_and_preserves_teasing_boundary(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_active = True
        state.content_mode = "adult"
        state.emotions.arousal = 0.8
        api.chat.return_value = "Хорошо, остановились."
        await engine.revise_reply(
            42, "Стоп", "Продолжим", "Черновик", source_key="scene"
        )
        assert not state.roleplay_active and state.emotions.arousal == 0
        await engine.revise_reply(
            42, "Больше не подкалывай меня", "Привет", "Черновик", source_key="scene"
        )
        assert not state.relationship.habits.teasing
        state.roleplay_active = True
        await engine.revise_reply(42, "Мне 16 лет", "", "", source_key="scene")
        assert state.age_restricted and not state.roleplay_active
        assert state.content_mode == "soft"

    asyncio.run(run())


def test_update_order_is_per_source_and_pending_edit_retains_watermark(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        engine, _, _, *_ = _create_engine()
        repo = ReplyRevisionsRepository(tmp_path)
        service = ReplyRevisions(repo, engine, AsyncMock(spec=Bot))
        await service.edited(message("Новая первая"), 100)
        ctx = await service.begin(
            "batch",
            42,
            42,
            [{"id": 5, "text": "Первая"}, {"id": 6, "text": "Вторая"}],
            "Пачка",
        )
        assert await repo.edit(42, 42, 5, "Устаревшая первая", 99) is None
        assert await repo.edit(42, 42, 6, "Новая вторая", 102) == ctx.key
        assert await repo.edit(42, 42, 5, "Ещё новее первая", 101) == ctx.key
        assert await repo.edit(42, 42, 5, "Ещё новее первая", 104) is None
        assert await repo.edit(42, 42, 5, "Запоздалая первая", 103) is None
        row = await repo.get(ctx.key, 42)
        assert row is not None
        assert row["inputs"][0]["text"] == "Ещё новее первая"
        assert row["inputs"][1]["text"] == "Новая вторая"
        assert row["version"] == 3

    asyncio.run(run())


def test_inflight_revision_discards_scene_started_by_cancelled_text(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        service = ReplyRevisions(
            ReplyRevisionsRepository(tmp_path), engine, AsyncMock(spec=Bot)
        )
        ctx = await service.begin(
            "cancelled-scene",
            42,
            42,
            [{"id": 5, "text": "*Обнимаю тебя*"}],
            "*Обнимаю тебя*",
        )
        ctx.roleplay_before = False
        state = engine._user_states.get(42)
        state.roleplay_active = True
        api.chat.return_value = "Зелёный."
        token = current_revision.set(ctx)
        try:
            reply = await engine.revise_reply(
                42, "Назови зелёный цвет", ctx.original, "", source_key=ctx.key
            )
        finally:
            current_revision.reset(token)
        assert reply == "Зелёный." and not state.roleplay_active
        assert api.chat.await_args is not None
        assert (
            "Стоп-слово текущей сцены"
            not in api.chat.await_args.kwargs["system_prompt"]
        )

    asyncio.run(run())


def test_reset_waits_for_cancelled_catalog_write_before_forgetting(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        repo = ReplyRevisionsRepository(tmp_path)
        connect = sqlite3.connect
        entered, release = threading.Event(), threading.Event()

        def held_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            entered.set()
            if not release.wait(5):
                raise TimeoutError("Не отпущена тестовая запись")
            return cast(sqlite3.Connection, connect(*args, **kwargs))

        with patch(
            "protogen_delta.repositories.reply_revisions.sqlite3.connect",
            side_effect=held_connect,
        ):
            task = asyncio.create_task(
                repo.begin("reset-race", 42, 42, [{"id": 5, "text": "Временный"}])
            )
            try:
                assert await asyncio.to_thread(entered.wait, 3)
                task.cancel()
                await asyncio.sleep(0)
                assert not task.done()
            finally:
                release.set()
            try:
                await task
            except asyncio.CancelledError:
                pass
            else:
                raise AssertionError("Отмена записи была потеряна")
        await DeliveryLedgerRepository(tmp_path).forget(frozenset({42}))
        assert await repo.get("reset-race", 42) is None

    asyncio.run(run())
