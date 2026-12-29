"""Отложенный выбор из полученных в Telegram реакций. Без сети и реальных часов."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram import Bot, Dispatcher
from test_telegram_feedback import NOW, TOKEN, update

from protogen_delta.core.user_state import ConversationTurn, UserStateStore
from protogen_delta.handlers.telegram_feedback import register_telegram_feedback
from protogen_delta.repositories.delivery_ledger import DeliveryLedgerRepository
from protogen_delta.repositories.initiative import InitiativeRepository
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.repositories.reaction_pool import WINDOW, ReactionPool
from protogen_delta.repositories.reply_revisions import ReplyRevisionsRepository
from protogen_delta.services.deepseek import DeepSeekService
from protogen_delta.services.proactive import ProactiveConfig, ProactiveMessenger
from protogen_delta.services.reaction_recall import parse_choice, recall_context


async def seed(path: Path) -> ReactionPool:
    catalog = ReplyRevisionsRepository(path)
    for mid, q, a in [
        (97, "Нужна идея", "Давай подумаем"),
        (98, "Как назвать корабль?", "Лунная станция?"),
        (99, "Кот украл мой бутерброд", "Пушистый пират!"),
        (100, "Да, и удрал", "Какой ловкач"),
    ]:
        key = str(mid)
        await catalog.begin(
            key,
            7,
            7,
            [{"id": mid - 10, "text": q}],
            original=q,
            source_at=NOW + mid - 120,
        )
        await catalog.sent(key, 7, mid)
        await catalog.finish(key, 7, 0, a, recallable=True)
    return ReactionPool(catalog)


def test_real_dispatcher_queue_restart_withdraw_edit_forget(tmp_path: Path) -> None:
    async def run() -> None:
        pool = await seed(tmp_path)
        dp = Dispatcher()
        states = UserStateStore(wall_clock=lambda: NOW)
        register_telegram_feedback(dp, states, pool)
        async with Bot(TOKEN) as bot:
            for event in [
                update(1, "👍", user=8, chat=8),
                update(2, "🤣", is_bot=True),
                update(3, "👍", mid=12),
                update(4, "👍", chat=-7),
            ]:
                await dp.feed_update(bot, event)
            assert not await pool.marks(7, NOW) and not await pool.marks(8, NOW)
            await dp.feed_update(bot, update(5, "🔥", mid=98))
            await dp.feed_update(bot, update(6, "🤣"))
            assert not await pool.due(NOW + 1)
            catalog = ReplyRevisionsRepository(tmp_path)
            pool = ReactionPool(catalog)
            assert await pool.due(NOW + 3601) == [7]
            assert not await pool.due(NOW + WINDOW)
            marks = await pool.marks(7, NOW)
            assert (
                len(marks) == 2
                and "идея" in marks[0].before
                and "удрал" in marks[-1].after
            )
            await dp.feed_update(bot, update(7, ""))
            await dp.feed_update(bot, update(6, "🤣"))
            assert not await pool.consume(7, NOW + 3601, marks)
            assert [m.mid for m in await pool.marks(7, NOW)] == [98]
            await catalog.edit(7, 7, 88, "Закрыли тему", 15)
            assert not await pool.marks(7, NOW)
            await dp.feed_update(bot, update(9, "❤"))
            assert await pool.marks(7, NOW)
            await DeliveryLedgerRepository(tmp_path).forget(frozenset({7}))
            assert not await pool.marks(7, NOW)

    asyncio.run(run())


def test_rank_and_choice(tmp_path: Path) -> None:
    async def run() -> None:
        pool = await seed(tmp_path)
        await pool.record(7, 99, 1, "🤣", NOW)
        await pool.record(7, 98, 2, "🤔", NOW)
        marks = await pool.marks(7, NOW)
        state = UserStateStore().get(7)
        state.history.append(ConversationTurn("Я за чаем", "Хорошо"))
        state.content_mode = "adult"
        state.emotions.memory.joy = 0.9
        state.emotions.arousal = 0.85
        data, options = recall_context(state, 7, marks)
        assert json.loads(data)["настроение сейчас"]["возбуждение"] == 85
        assert options[0].mid == 99
        state.emotions.memory.curiosity = 1
        assert recall_context(state, 7, marks)[1][0].mid == 98
        for raw in [
            "?",
            "[]",
            '{"choice":true,"text":"Ладно"}',
            '{"choice":2,"text":"Пушистый пират!"}',
            '{"choice":1,"text":"https://example.com"}',
        ]:
            assert not parse_choice(raw, options)[0]
        state.history.append(ConversationTurn("Закрыли тему", "Ок"))
        assert not recall_context(state, 7, marks)[1]

    asyncio.run(run())


@pytest.mark.parametrize(
    "case",
    [
        "reply",
        "removed",
        "changed",
        "silent",
        "failed",
        "off",
        "night",
        "rp",
        "minor",
        "space",
        "new",
    ],
)
def test_delayed_reply_only_once_and_only_if_still_welcome(
    tmp_path: Path, case: str
) -> None:
    async def run() -> None:
        pool = await seed(tmp_path)
        await pool.record(7, 99, 1, "🤣", NOW)
        at = NOW + 3700
        repo = MemoriesRepository(tmp_path)
        await repo.note_user_activity(7, NOW)
        if case == "off":
            await repo.set_proactive(7, False, NOW)
        states = UserStateStore(wall_clock=lambda: at)
        state = states.get(7)
        state.roleplay_active = case == "rp"
        state.age_restricted = case == "minor"
        state.relationship.habits.contact_space = case == "space"
        state.history.append(
            ConversationTurn("Кот украл мой бутерброд", "Пушистый пират!")
        )
        bot = Mock(spec=Bot)
        bot.send_message = AsyncMock()
        if case == "failed":
            bot.send_message.side_effect = TimeoutError()
        model = AsyncMock(spec=DeepSeekService)

        async def draft(prompt: str, data: str, *, metric: str) -> str:
            assert "пират" in data and metric == "reaction_recall"
            if case == "removed":
                await pool.record(7, 99, 3, "", at)
            if case == "changed":
                await ReplyRevisionsRepository(tmp_path).edit(7, 7, 89, "Иное", 4)
            if case == "new":
                await repo.note_user_activity(7, at)
            return json.dumps(
                {
                    "choice": 1,
                    "text": (
                        ""
                        if case == "silent"
                        else "Этому корсару впору выдать флаг с рыбьей костью."
                    ),
                }
            )

        model.draft_supplement.side_effect = draft

        def messenger() -> ProactiveMessenger:
            return ProactiveMessenger(
                bot=bot,
                deepseek=model,
                repository=repo,
                system_prompt="Дельта",
                config=ProactiveConfig(idle_seconds=50000),
                user_states=states,
                clock=lambda: at,
                local_datetime=lambda: datetime(
                    2026, 12, 29, 23 if case == "night" else 14
                ),
                reaction_pool=pool,
                initiative=InitiativeRepository(tmp_path),
            )

        assert await messenger().run_once() == int(case == "reply")
        assert await messenger().run_once() == 0
        assert bot.send_message.await_count == int(case in {"reply", "failed"})
        assert state.history[-1].proactive == (case == "reply")
        if case == "reply":
            params = bot.send_message.await_args.kwargs["reply_parameters"]
            assert params.message_id == 99 and not params.allow_sending_without_reply
        if case in {"reply", "silent", "failed"}:
            assert model.draft_supplement.await_count == 1
            await pool.record(7, 99, 5, "👍", at)
            assert not await pool.marks(7, at)
        if case in {"off", "night", "rp", "minor", "space"}:
            assert not model.draft_supplement.await_count

    asyncio.run(run())


def test_previous_window_cannot_repeat_the_same_punchline(tmp_path: Path) -> None:
    async def run() -> None:
        pool = await seed(tmp_path)
        await pool.record(7, 99, 1, "🤣", NOW)
        assert await pool.consume(7, NOW + 3600, await pool.marks(7, NOW), 99)
        catalog = ReplyRevisionsRepository(tmp_path)
        then = NOW + WINDOW + 3600
        await catalog.begin(
            "101",
            7,
            7,
            [{"id": 91, "text": "Кот опять сбежал"}],
            original="Кот опять сбежал",
            source_at=then,
        )
        await catalog.sent("101", 7, 101)
        await catalog.finish("101", 7, 0, "ПУШИСТЫЙ   пират…", recallable=True)
        pool = ReactionPool(catalog)
        await pool.record(7, 101, 2, "🤣", then)
        await pool.record(7, 98, 3, "🤔", then)
        assert await pool.due(then + 3600) == [7]
        assert [m.mid for m in await pool.marks(7, then + 3600)] == [98]

    asyncio.run(run())
