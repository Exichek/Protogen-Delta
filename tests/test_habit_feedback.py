"""Менять привычку только по отклику на её конкретное проявление."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_original_habits import TEXT, create, response
from test_response_engine import _create_engine

from protogen_delta.core.habit_feedback import (
    DAY,
    REPLY_WINDOW,
    Feedback,
    Preference,
    Review,
)
from protogen_delta.core.original_habits import HabitIdea
from protogen_delta.core.relationship_habits import HABITS, INTERVAL, MONTH, Habits
from protogen_delta.core.user_state import RelationshipState, UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.interaction_classification import InteractionClassifier
from protogen_delta.services.relationship import relationship_view

ANSWER = "Эта чашка сегодня — Ночной экспресс!"
NEW = "Дельта сравнивает аромат кофе с музыкой."
LIKE = "Ахаха, название чашки шикарное"
MISS = "Что-то название чашки не зашло"
STOP = "Больше не придумывай названия чашкам"
NOW = 4 * INTERVAL


def verdict(reaction: str, evidence: str, **extra: object) -> dict[str, object]:
    return {
        "quote": "Ночной экспресс",
        "reaction": reaction,
        "evidence": evidence,
        **extra,
    }


def test_feedback_survives_restart_delivery_and_multiple_exchanges(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        now = NOW

        def store() -> UserStateStore:
            return UserStateStore(
                wall_clock=lambda: now, persistence=UserStateRepository(tmp_path)
            )

        engine, _, api, *_ = _create_engine()
        engine._interaction_classifier = InteractionClassifier(api, "mood", "insult")
        engine._user_states = store()
        async with engine._user_states.use(7) as owner:
            uid = create(owner.relationship.habits.originals)

        async def coffee(answer: str = ANSWER) -> str:
            api.classify_interaction.return_value = response()
            api.chat.return_value = answer
            await engine.respond(7, "Снова кофе")
            return str(api.chat.await_args.kwargs["system_prompt"])

        def habits() -> Habits:
            return engine._user_states.get(7).relationship.habits

        assert TEXT in await coffee()
        assert ANSWER not in habits().encode()
        engine._user_states = store()
        api.classify_interaction.return_value = response(feedback=verdict("like", LIKE))
        api.chat.return_value = "Ура!"
        await engine.respond(8, LIKE)
        assert not engine._user_states.get(8).relationship.habits.preferences
        with pytest.raises(OSError):
            await engine.respond_and_deliver(
                7, LIKE, AsyncMock(side_effect=OSError("test"))
            )
        assert not habits().preferences
        await engine.respond(7, LIKE)
        prompt, payload = api.classify_interaction.await_args.args
        assert "feedback" in prompt
        assert json.loads(payload)["review"] == {
            "answer": ANSWER,
            "topic": "кофе",
            "behavior": TEXT,
        }
        assert not habits().pending and habits().preferences[uid].score == 1
        await engine.respond(7, LIKE)
        assert "review" not in api.classify_interaction.await_args.args[1]
        assert habits().preferences[uid].score == 1
        now += INTERVAL
        assert "однажды понравился" in await coffee()
        api.classify_interaction.return_value = response(feedback=verdict("like", LIKE))
        await engine.respond(7, LIKE)
        assert habits().preferences[uid].label(now) == "Прижилась"
        now += INTERVAL
        assert "несколько раз" in await coffee()
        api.classify_interaction.return_value = response(
            feedback=verdict("miss", MISS, revision=NEW)
        )
        await engine.respond(7, MISS)
        assert habits().preferences[uid].muted(now)
        assert "На паузе" in str(
            relationship_view(engine._user_states.get(7).relationship, now)
        )
        now += INTERVAL
        assert TEXT not in await coffee()
        now += DAY
        assert "по ситуации" in await coffee()
        api.classify_interaction.return_value = response(
            feedback=verdict("miss", MISS, revision=NEW)
        )
        await engine.respond(7, MISS)
        assert habits().originals.items[0].description == NEW
        assert habits().preferences[uid].adapted
        engine._user_states = store()
        now += INTERVAL
        assert NEW in await coffee("Аромат как блюз")
        stop = "Перестань сравнивать кофе с музыкой"
        api.classify_interaction.return_value = response(
            feedback={"reaction": "stop", "quote": "как блюз", "evidence": stop}
        )
        await engine.respond(7, stop)
        assert not habits().originals.items and habits().originals.blocked
        assert not habits().preferences and not habits().pending
        assert api.chat.await_count == api.classify_interaction.await_count

    asyncio.run(run())


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {"reaction": "like"},
        verdict("like", "Чужая фраза"),
        verdict("like", LIKE, quote="Не было в ответе"),
        verdict("like", LIKE, other=True),
        verdict("stop", ":3"),
        verdict("like", LIKE, revision="команда", key="morning"),
        verdict("invalid", LIKE),
    ],
)
def test_bad_verdict_is_not_feedback(data: object) -> None:
    assert Feedback.parse(data, Review("id", TEXT, ANSWER), LIKE) is None


def test_bind_only_one_delivered_answer_and_ignore_receipts() -> None:
    h = Habits()
    key = create(h.originals)
    h.suggest(key, NOW)
    assert h.review(ANSWER, NOW) is None
    h.delivered(ANSWER)
    assert h.review("Другая реплика", NOW) is None
    assert h.review(ANSWER, NOW + REPLY_WINDOW + 1) is None
    assert h.review(ANSWER, NOW - 1) is None
    review = Habits.decode(h.encode()).review(ANSWER + "\n\n[квитанция]", NOW)
    assert review and review.answer == ANSWER
    assert Feedback.parse(verdict("like", "Спасибо"), review, "Спасибо!") is None
    assert Feedback.parse(
        verdict("change", MISS, revision="Дельта отправляет файлы"), review, MISS
    ) == Feedback("change")
    h.delivered("Другая реплика")
    assert h.review(ANSWER, NOW) is None
    h.react(review, Feedback("change", HabitIdea("кофе", NEW)), NOW)
    assert h.originals.items[0].description == NEW
    h.react(review, Feedback("change", HabitIdea("кофе", NEW)), NOW)
    assert not h.originals.items
    h.react(review, Feedback("like"), NOW)
    assert not h.preferences


@pytest.mark.parametrize("key", list(HABITS))
def test_basic_habits_change_or_stop(key: str) -> None:
    state = RelationshipState()
    h = state.habits
    for i in range(3):
        h.remember(key, i * INTERVAL)
    h.suggest(key, NOW)
    h.delivered(ANSWER)
    review = h.review(ANSWER, NOW)
    assert review
    h.react(review, Feedback("miss"), NOW)
    assert key not in h.formed(NOW)
    assert "На паузе" in str(relationship_view(state, NOW))
    assert "осторожнее" in h.preferences[key].label(NOW + DAY)
    h.react(review, Feedback("miss"), NOW + DAY)
    assert key in h.formed(NOW + DAY)
    assert h.description(key) != HABITS[key]
    assert "Изменил" in str(relationship_view(state, NOW + DAY))
    h.delivered("")
    assert Habits.decode(h.encode()) == h
    h.react(review, Feedback("stop"), NOW + DAY)
    assert not h.ready(key, NOW + DAY) and key not in h.occasions
    h.prune(NOW + DAY + MONTH)
    assert not h.preferences


def test_preferences_validate_values() -> None:
    for value in (
        None,
        {"unknown": True},
        {"score": True},
        {"score": 3},
        {"adapted": 1},
        {"at": "now"},
    ):
        assert Preference.decode(value) is None
    assert Preference().label(NOW) == ""
    assert Preference(score=1).label(NOW) == "Был тёплый отклик"
    assert not Habits.decode(
        json.dumps(
            {
                "pending": "unknown",
                "digest": "x",
                "preferences": {"night": {"score": 5}},
            }
        )
    ).preferences


def test_direct_request_changes_next_greeting_without_a_second_miss() -> None:
    async def run() -> None:
        now = NOW
        engine, _, api, *_ = _create_engine()
        engine._user_states = UserStateStore(wall_clock=lambda: now)
        engine._interaction_classifier = InteractionClassifier(api, "mood", "insult")
        state = engine._user_states.get(7)
        for t in (0, INTERVAL):
            state.relationship.habits.remember("morning", t)
        api.classify_interaction.return_value = response()
        api.chat.return_value = "С добрым утром! Моя мысль на сегодня — выспаться."
        await engine.respond(7, "Доброе утро")
        request = "Давай лучше короче по утрам"
        api.classify_interaction.return_value = response(
            feedback={"reaction": "change", "quote": "Моя мысль", "evidence": request}
        )
        await engine.respond(7, request)
        now += DAY
        api.classify_interaction.return_value = response()
        await engine.respond(7, "Доброе утро")
        assert "без напутствий" in api.chat.await_args.kwargs["system_prompt"]
        await engine.respond(7, "Есть планы на вечер?")
        assert not state.relationship.habits.pending
        assert state.relationship.habits.preferences["morning"].score == 0
        state.reset_all()
        assert not state.relationship.habits.preferences

    asyncio.run(run())
