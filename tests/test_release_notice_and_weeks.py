"""Обновление обсуждается после подходящего ответа. Реакции изучаются раздельно."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from test_original_habits import create
from test_response_engine import _create_engine
from test_telegram_feedback import TOKEN, update

from protogen_delta.core.habit_feedback import Feedback
from protogen_delta.core.telegram_feedback import TelegramFeedback
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.handlers.telegram_feedback import register_telegram_feedback
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.relationship import RelationshipChange, with_feedback
from protogen_delta.services.release_journal import ReleaseJournal

_MARK = "Установленная версия ещё не была предложена"


def test_release_notice_waits_for_suitable_delivered_reply(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        journal = ReleaseJournal(tmp_path, frozenset({7}))
        engine._release_journal = journal
        for message in ["Покажи код на Python", "Мне плохо, просто выслушай"]:
            await engine.respond(7, message)
            assert _MARK not in api.chat.await_args.kwargs["system_prompt"]
            assert not journal._seen(7)
        with pytest.raises(OSError):
            await engine.respond(
                7, "Привет", deliver=AsyncMock(side_effect=OSError("test"))
            )
        assert _MARK in api.chat.await_args.kwargs["system_prompt"]
        assert not journal._seen(7)
        api.chat.return_value = "В этой версии " + journal._data["changes"][0]
        await engine.respond(7, "Как дела?")
        assert _MARK in api.chat.await_args.kwargs["system_prompt"]
        assert journal._seen(7)
        engine._release_journal = ReleaseJournal(tmp_path, frozenset({7}))
        await engine.respond(7, "Привет ещё раз")
        assert _MARK not in api.chat.await_args.kwargs["system_prompt"]
        assert not await journal.notice(8)
        await engine.respond(7, "Что изменилось в обновлении?")
        assert "Это твои патчноуты" in api.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


def test_three_weeks_of_reactions_keep_personality_and_owner_scope(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        now = 65000.0

        def store() -> UserStateStore:
            return UserStateStore(
                wall_clock=lambda: now, persistence=UserStateRepository(tmp_path)
            )

        states = store()
        async with states.use(7) as owner:
            key = create(owner.relationship.habits.originals)
        seq = 0
        reply = "Сегодня твой кофе — Ночной экспресс!"
        async with Bot(TOKEN) as bot:
            for day in range(21):
                now = 65000.0 + day * 86400
                states = store()
                async with states.use(7) as owner:
                    habits = owner.relationship.habits
                    habits.prune(now)
                    habits.suggest(key, now)
                    habits.delivered(reply)
                    habits.telegram = TelegramFeedback.track((99,), reply, now)
                states = store()
                dp = Dispatcher()
                register_telegram_feedback(dp, states)
                # Меняем и снимаем реакцию до следующего ответа.
                symbols = [["👍"], ["👎"], ["👍", ""], ["👍", "👎"], ["🤔"], []][
                    day % 6
                ]
                for symbol in symbols:
                    seq += 1
                    await dp.feed_update(bot, update(seq, symbol))
                async with states.use(7) as owner:
                    h = owner.relationship.habits
                    review = h.review(reply, now)
                    assert review is not None
                    expected = (
                        "like"
                        if symbols == ["👍"]
                        else "miss" if symbols and symbols[-1] == "👎" else ""
                    )
                    assert review.telegram_vote == expected
                    if expected:
                        feedback = Feedback.parse(
                            {
                                "quote": "Ночной экспресс",
                                "evidence": "telegram",
                                "reaction": expected,
                            },
                            review,
                            "Как дела?",
                        )
                        assert feedback
                        owner.relationship = with_feedback(
                            RelationshipChange(owner.relationship),
                            review,
                            feedback,
                            now,
                        ).state
                        assert owner.relationship.habits.review(reply, now) is None
                    assert (
                        owner.relationship.trust == 0
                        and owner.relationship.resentment == 0
                    )
                    assert len(owner.relationship.habits.originals.items) == 1
                async with states.use(8) as stranger:
                    assert not stranger.relationship.habits.originals.items
                    assert not stranger.relationship.habits.telegram.parts
            states = store()
            async with states.use(7) as owner:
                h = owner.relationship.habits
                h.suggest(key, now)
                h.delivered(reply)
                review = h.review(reply, now)
                assert review
                owner.relationship = with_feedback(
                    RelationshipChange(owner.relationship),
                    review,
                    Feedback("stop"),
                    now,
                ).state
                assert not owner.relationship.habits.originals.items

    asyncio.run(run())


def test_new_version_offers_notice_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import protogen_delta.services.release_journal as module

    release = {
        "release_id": "first",
        "date": "2026-12-27",
        "changes": ["Новая функция"],
    }
    monkeypatch.setattr(
        module,
        "load_json",
        lambda name: (
            dict(release) if name == "release_journal.json" else {"releases": []}
        ),
    )

    async def run() -> None:
        journal = ReleaseJournal(tmp_path, frozenset({7}))
        assert await journal.notice(7)
        await journal.acknowledge(7)
        assert not await ReleaseJournal(tmp_path, frozenset({7})).notice(7)
        release["release_id"] = "second"
        assert await ReleaseJournal(tmp_path, frozenset({7})).notice(7)

    asyncio.run(run())


def test_notice_read_failure_does_not_consume_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        journal = ReleaseJournal(tmp_path, frozenset({7}))
        engine._release_journal = journal
        original = journal.notice
        monkeypatch.setattr(journal, "notice", AsyncMock(side_effect=OSError("test")))
        await engine.respond(7, "Привет")
        assert not journal._seen(7)
        monkeypatch.setattr(journal, "notice", original)
        api.chat.return_value = "В этой версии " + journal._data["changes"][0]
        await engine.respond(7, "Привет")
        assert _MARK in api.chat.await_args.kwargs["system_prompt"]
        assert journal._seen(7)

    asyncio.run(run())
