"""Отношения за три недели и самостоятельность персонажа."""

import asyncio
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.habit_feedback import Feedback, Review
from protogen_delta.core.original_habits import HabitIdea
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.relationship import CHARACTER_GUIDANCE
from protogen_delta.services.state_context import build_state_context


def test_three_weeks_preserve_character_and_individual_distance(tmp_path: Path) -> None:
    async def run() -> None:
        now = 1700000000.0

        def store() -> UserStateStore:
            return UserStateStore(
                wall_clock=lambda: now, persistence=UserStateRepository(tmp_path)
            )

        engine, _, api, insults, mood, _ = _create_engine()
        engine._user_states = store()
        for day in range(21):
            now = 1700000000.0 + day * 86400
            mood.classify.return_value = "sweet"
            await engine.respond(7, "Доброе утро!")
            now += 1800
            mood.classify.return_value = "neutral"
            await engine.respond(7, "Не согласен с тобой")
            now += 1800
            await engine.respond(8, "Привет")
            engine._user_states = store()
        async with engine._user_states.use(7) as owner:
            assert owner.relationship.trust >= 0.25
            assert owner.relationship.affection >= 0.20
            assert owner.relationship.resentment == 0
            assert "morning" in owner.relationship.habits.formed(now)
            assert CHARACTER_GUIDANCE in " ".join(build_state_context(owner))
            trust = owner.relationship.trust
        async with engine._user_states.use(8) as stranger:
            assert (
                stranger.relationship.trust == 0
                and stranger.relationship.affection == 0
            )
            assert "morning" not in stranger.relationship.habits.formed(now)
        await engine.respond(7, "Давай без подколов")
        async with engine._user_states.use(7) as owner:
            assert (
                not owner.relationship.habits.teasing
                and owner.relationship.trust == trust
            )
        mood.classify.return_value = "angry"
        insults.classify.return_value = "direct"
        await engine.respond(7, "Ты идиот")
        async with engine._user_states.use(7) as owner:
            hurt = owner.relationship.trust
            assert hurt < trust and owner.relationship.resentment > 0
        now += 1800
        insults.classify.return_value = "none"
        mood.classify.return_value = "sweet"
        await engine.respond(7, "Извини за резкость")
        engine._user_states = store()
        async with engine._user_states.use(7) as owner:
            assert hurt < owner.relationship.trust < trust
            assert CHARACTER_GUIDANCE in " ".join(build_state_context(owner))
            assert not owner.relationship.habits.teasing
        assert api.chat.await_count == 66

    asyncio.run(run())


@pytest.mark.parametrize(
    "text",
    ["Не согласен", "Я не согласна с тобой", "Я считаю иначе", "Предпочитаю другое"],
)
def test_disagreement_does_not_change_habit(text: str) -> None:
    review = Review("opinion", "Дельта называет свой выбор", "Я бы выбрал сосну.")
    raw = {"quote": "выбрал сосну", "evidence": text, "reaction": "miss"}
    assert Feedback.parse(raw, review, text) is None
    review = Review("play", "Шутка", "Сосна устроила побег.")
    text = "Эта шутка меня раздражает, давай без неё"
    assert Feedback.parse(
        {
            "quote": "Сосна устроила",
            "evidence": "шутка меня раздражает",
            "reaction": "stop",
        },
        review,
        text,
    )


@pytest.mark.parametrize(
    "description",
    [
        "Дельта всегда соглашается с собеседником.",
        "Дельта поддакивает собеседнику во всём.",
        "Дельта одобряет любой выбор собеседника.",
        "Дельта отказывается от собственного мнения ради собеседника.",
    ],
)
def test_new_habits_cannot_replace_character(description: str) -> None:
    assert (
        HabitIdea.parse({"topic": "кофе", "description": description}, ("кофе",))
        is None
    )
    assert HabitIdea.parse(
        {
            "topic": "кофе",
            "description": "Дельта придумывает каждой чашке название по настроению.",
        },
        ("кофе",),
    )
