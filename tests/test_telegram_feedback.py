"""Входящие события Telegram проходят через настоящий диспетчер без сети."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from aiogram import Bot, Dispatcher
from aiogram.types import Message, Update
from test_original_habits import create, response
from test_response_engine import _create_engine

from protogen_delta.core.habit_feedback import REPLY_WINDOW, Feedback, Review
from protogen_delta.core.relationship_habits import Habits
from protogen_delta.core.telegram_feedback import TelegramFeedback
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.handlers.delivery import create_reply_delivery
from protogen_delta.handlers.telegram_feedback import register_telegram_feedback
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.interaction_classification import InteractionClassifier

NOW = 65000
TEXT = "Сегодня твой кофе — Ночной экспресс!"
TOKEN = "123456:fake"


def update(
    seq: int,
    symbol: str,
    *,
    user: int = 7,
    chat: int = 7,
    mid: int = 99,
    is_bot: bool = False,
) -> Update:
    reactions = [{"type": "emoji", "emoji": symbol}] if symbol else []
    return Update.model_validate(
        {
            "update_id": seq,
            "message_reaction": {
                "chat": {"id": chat, "type": "private" if chat > 0 else "supergroup"},
                "message_id": mid,
                "user": {"id": user, "first_name": "Тест", "is_bot": is_bot},
                "date": NOW,
                "new_reaction": reactions,
                "old_reaction": [],
            },
        }
    )


def test_reaction_changes_before_next_answer_and_can_be_removed() -> None:
    t = TelegramFeedback.track((99,), TEXT, NOW)
    assert "пока" in t.status(NOW)
    t.update(99, 1, ["❤️"], NOW)
    assert t.vote(TEXT, NOW) == "like" and "❤" in t.status(NOW)
    assert not t.hint("Не это", NOW)
    t.update(99, 2, ["👎"], NOW)
    t.update(99, 2, ["👍"], NOW)
    t.update(99, 1, ["👍"], NOW)
    assert t.vote(TEXT, NOW) == "miss"
    t.update(99, 3, [], NOW)
    assert not t.hint(TEXT, NOW) and "снята" in t.status(NOW)
    t.update(99, 4, ["👍", "👎"], NOW)
    assert "неоднозначную" in t.status(NOW)
    assert not t.vote(TEXT, NOW) and not t.hint(TEXT, NOW)
    t.update(99, 5, ["🤔"], NOW)
    assert not t.vote(TEXT, NOW) and "🤔" in t.hint(TEXT, NOW)
    assert not t.status(NOW + REPLY_WINDOW + 1)
    t.update(99, 6, ["👍"], NOW + REPLY_WINDOW + 1)
    assert t.symbol(NOW) == "🤔"
    s = Habits(telegram=t)
    s.prune(NOW + REPLY_WINDOW + 1)
    assert not s.telegram.parts
    t = TelegramFeedback.track((99, 100), TEXT, NOW)
    t.update(100, 5, ["🔥"], NOW)
    assert not t.vote(TEXT, NOW) and "🔥" in t.hint(TEXT, NOW)
    t.update(99, 6, ["👎"], NOW)
    assert not t.hint(TEXT, NOW)


def test_update_reaches_delivered_habit_once_after_restart(tmp_path: Path) -> None:
    async def run() -> None:
        def store() -> UserStateStore:
            return UserStateStore(
                wall_clock=lambda: NOW, persistence=UserStateRepository(tmp_path)
            )

        engine, _, api, *_ = _create_engine()
        engine._interaction_classifier = InteractionClassifier(api, "mood", "insult")
        engine._user_states = store()
        async with engine._user_states.use(7) as owner:
            key = create(owner.relationship.habits.originals)
        api.classify_interaction.return_value = response()
        api.chat.return_value = TEXT
        message = Mock(spec=Message)
        message.chat = Mock(id=7)
        message.answer = AsyncMock(
            return_value=Message.model_validate(
                {
                    "message_id": 99,
                    "date": NOW,
                    "chat": {"type": "private", "id": 7},
                    "text": TEXT,
                }
            )
        )
        await engine.respond_and_deliver(
            7, "Снова кофе", create_reply_delivery(message, None, user_id=7)
        )
        engine._user_states = store()
        dp = Dispatcher()
        register_telegram_feedback(dp, engine._user_states)
        assert dp.resolve_used_update_types() == ["message_reaction"]
        async with Bot(TOKEN) as bot:
            for event in [
                update(1, "👍", user=8),
                update(2, "👍", mid=12),
                update(3, "👍", is_bot=True),
            ]:
                await dp.feed_update(bot, event)
            h = engine._user_states.get(7).relationship.habits
            assert not h.telegram.symbol(NOW)
            await dp.feed_update(bot, update(4, "👎"))
            assert h.telegram.symbol(NOW) == "👎"
            await dp.feed_update(bot, update(5, ""))
            assert not h.telegram.symbol(NOW)
            await dp.feed_update(bot, update(6, "👍"))
            assert h.telegram.symbol(NOW) == "👍"
        assert api.classify_interaction.await_count == 1 and api.chat.await_count == 1
        engine._user_states = store()
        api.classify_interaction.return_value = response(
            feedback={
                "quote": "Ночной экспресс",
                "reaction": "like",
                "evidence": "telegram",
            }
        )
        api.chat.return_value = "Привет!"
        await engine.respond(7, "Как день?")
        review = json.loads(api.classify_interaction.await_args.args[1])["review"]
        assert review["telegram_vote"] == "like" and review["answer"] == TEXT
        assert "реакцию Telegram 👍" in api.chat.await_args.kwargs["system_prompt"]
        h = engine._user_states.get(7).relationship.habits
        assert h.preferences[key].score == 1 and not h.telegram.parts
        api.classify_interaction.return_value = response()
        await engine.respond(7, "Привет")
        assert "реакцию Telegram" not in api.chat.await_args.kwargs["system_prompt"]
        assert (
            engine._user_states.get(7).relationship.habits.preferences[key].score == 1
        )

    asyncio.run(run())


def test_group_reaction_only_reaches_same_dialogue() -> None:
    async def run() -> None:
        states = UserStateStore(wall_clock=lambda: NOW)
        dp = Dispatcher()
        register_telegram_feedback(dp, states)
        async with Bot(TOKEN) as bot:
            await dp.feed_update(bot, update(1, "👍", chat=-20, user=8))
            assert not states.tracked_users_count
            async with states.use_conversation(7, -20) as group:
                group.relationship.habits.telegram = TelegramFeedback.track(
                    (99,), TEXT, NOW
                )
            await dp.feed_update(bot, update(2, "👍", chat=-20))
            assert not states.get(7).relationship.habits.telegram.parts
            assert group.relationship.habits.telegram.symbol(NOW) == "👍"
            group.roleplay_active = True
            await dp.feed_update(bot, update(3, "👎", chat=-20))
            assert group.relationship.habits.telegram.symbol(NOW) == "👍"

    asyncio.run(run())


def test_emoji_cannot_stop_a_habit_or_forge_feedback() -> None:
    h = Habits()
    key = create(h.originals)
    review = Review(key, "Описание", TEXT, "кофе", "miss")

    def parse(reaction: str, source: Review = review) -> Feedback | None:
        return Feedback.parse(
            {"quote": "Ночной экспресс", "evidence": "telegram", "reaction": reaction},
            source,
            "А что дальше?",
        )

    assert parse("stop") is None and parse("like") is None
    assert parse("miss", Review(key, "Описание", TEXT)) is None
    vote = parse("miss")
    assert vote and vote.from_telegram
    for at in [NOW, NOW + 86400]:
        h.react(review, vote, at)
        assert h.preferences[key].muted(at) and h.originals.items
    valid = {"digest": "a" * 24, "sent": 100, "parts": {"5": [6, "👍"]}}
    for raw in [
        None,
        {},
        dict(valid, sent=True),
        dict(valid, parts={"5": [1, "raw"]}),
        dict(valid, parts={"0": [9, "👍"]}),
    ]:
        assert not TelegramFeedback.decode(raw).parts
