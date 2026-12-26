"""Развитие характера на вымышленных диалогах с управляемым временем."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.relationship_habits import HABITS, INTERVAL, MONTH, Habits
from protogen_delta.core.reply_capture import ReplySource, current_reply_sources
from protogen_delta.core.user_state import RelationshipState, UserState, UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.relationship import (
    RelationshipChange,
    advance,
    relationship_summary,
)
from protogen_delta.services.state_context import build_state_context


def say(
    before: RelationshipState,
    text: str,
    at: float,
    mood: str = "neutral",
    insult: str = "none",
) -> RelationshipChange:
    return advance(
        before,
        text=text,
        mood=mood,
        at=at,
        insult=insult,
        creator=False,
        ironic=False,
        kinds=["progress"] if text == "Получилось!" else [],
    )


@pytest.mark.parametrize(
    "key,text,mood",
    [
        ("morning", "Доброе утро!", "sweet"),
        ("night", "Я пошёл спать", "neutral"),
        ("gesture", "*тихо обнял*", "neutral"),
        ("opinion", "А ты как думаешь?", "neutral"),
        ("play", "Ахах, ну ты даёшь", "playful"),
        ("quiet", "Просто выслушай", "sweet"),
        ("progress", "Получилось!", "neutral"),
    ],
)
def test_three_distinct_occasions_and_expiry(key: str, text: str, mood: str) -> None:
    state = RelationshipState()
    for at in (0, 1, 2, INTERVAL, INTERVAL + 1):
        turn = say(state, text, at, mood)
        assert not turn.state.habits.formed(at)
        assert "Твоя привычка" not in turn.cue
        state = turn.state
    now = 2 * INTERVAL
    turn = say(state, text, now, mood)
    assert turn.state.habits.formed(now) == [key] and "Твоя привычка" in turn.cue
    assert "Твоя привычка" not in say(turn.state, text, now + 1, mood).cue
    assert "Твоя привычка" not in say(turn.state, "Расскажи о море", now + 4000).cue
    assert HABITS[key] in say(turn.state, "Какие у тебя привычки?", now + 5).cue
    assert not say(turn.state, "Привет", now + MONTH).state.habits.occasions
    if key == "quiet":
        assert not turn.state.affection and not turn.state.trust


def test_conflict_repair_and_trust_have_different_causes() -> None:
    state = RelationshipState()
    for n in range(12):
        state = say(state, "А ты как думаешь?", n * INTERVAL).state
    assert state.trust > 0.25 and not state.affection
    assert "прямо" in relationship_summary(state)
    now = 13 * INTERVAL
    annoyed = say(state, "Сервер опять сломался!", now, "angry", "general").state
    assert annoyed.trust == state.trust and not annoyed.resentment
    hurt = say(state, "Ты идиот", now, "angry", "direct").state
    assert hurt.trust < state.trust and hurt.resentment > 0
    assert say(hurt, "Ты идиот", now + 1, "angry", "direct").state.trust == hurt.trust
    assert say(hurt, "Не извиняюсь", now + 2).state.trust == hurt.trust
    assert say(hurt, "Прости", now + 86401).state.trust == hurt.trust
    repaired = say(hurt, "Извини за резкость", now + 10).state
    assert (
        hurt.trust < repaired.trust < state.trust
        and 0 < repaired.resentment < hurt.resentment
    )
    assert say(repaired, "Прости", now + 15).state.trust == repaired.trust
    guarded = say(hurt, "Идиот", now + 900, "angry", "direct").state
    assert "осторожнее" in relationship_summary(guarded)
    assert "сдержаннее" in say(guarded, "Привет", now + 901).cue


def test_limits_and_preference_are_individual() -> None:
    state = RelationshipState()
    for n in range(50):
        state = say(state, "Привет", n, "sweet").state
    assert state.familiarity == pytest.approx(
        0.06
    ) and state.affection == pytest.approx(0.03)
    for n in range(1, 9):
        state = say(state, "Ха-ха", n * INTERVAL, "playful").state
    assert len(state.habits.occasions["play"]) == 5
    now = 10 * INTERVAL
    assert "Твоя привычка" not in say(state, "Мне плохо", now, "playful").cue
    blocked = say(state, "Давай без подколов!", now, "angry").state
    assert not blocked.habits.teasing and not blocked.habits.formed(now)
    follow = say(blocked, "Ха-ха", now + 10, "playful").state
    assert "без подколов" in str(build_state_context(UserState(relationship=follow)))
    assert not follow.habits.occasions.get("play")
    assert say(blocked, "Можешь снова подкалывать меня", now + 20).state.habits.teasing
    assert state.habits.teasing


@pytest.mark.parametrize(
    "value",
    [
        "",
        "x" * 5000,
        "[]",
        '{"window":true}',
        '{"teasing":42}',
        '{"occasions":{"play":[0,1]}}',
        '{"occasions":{"new":["text"]}}',
        '{"occasions":{"quiet":[NaN]}}',
    ],
)
def test_bad_habits_do_not_become_prompt_data(value: str) -> None:
    assert Habits.decode(value) == Habits()


def test_engine_persists_only_private_delivered_exchanges(tmp_path: Path) -> None:
    async def run() -> None:
        now = 1000

        def store() -> UserStateStore:
            return UserStateStore(
                wall_clock=lambda: now, persistence=UserStateRepository(tmp_path)
            )

        engine, _, api, *_ = _create_engine()
        engine._user_states = store()
        text = "Спокойной ночи"
        for attempt in range(2):
            now += INTERVAL
            await engine.respond(7, text)
            assert "Твоя привычка" not in api.chat.await_args.kwargs["system_prompt"]
        engine._user_states = store()
        now += INTERVAL
        for message in ["«Спокойной ночи»", "Спокойной ночи, пароль 123456"]:
            await engine.respond(7, message)
        token = current_reply_sources.set((ReplySource(text, text, False, False),))
        try:
            await engine.respond(7, text)
        finally:
            current_reply_sources.reset(token)
        before = engine._user_states.get(7).relationship
        assert before.familiarity == pytest.approx(0.02)
        with pytest.raises(OSError):
            await engine.respond_and_deliver(
                7, text, AsyncMock(side_effect=OSError("test"))
            )
        assert engine._user_states.get(7).relationship == before
        await engine.respond(7, text)
        assert "Твоя привычка" in api.chat.await_args.kwargs["system_prompt"]
        await engine.respond(7, "Какие у тебя появились привычки?")
        assert HABITS["night"] in api.chat.await_args.kwargs["system_prompt"]
        await engine.respond(7, "Как ты ко мне относишься?")
        assert "без баллов" in api.chat.await_args.kwargs["system_prompt"]
        fresh = store()
        async with fresh.use(7) as owner:
            assert owner.relationship.habits.formed(now) == ["night"]
            assert text not in owner.relationship.habits.encode()
            owner.relationship.resentment = 0.4
            trust = owner.relationship.trust
        async with fresh.use(8) as other:
            assert other.relationship == RelationshipState()
        now += 3 * 86400
        async with fresh.use(7) as owner:
            assert owner.relationship.resentment == pytest.approx(0.2)
            assert owner.relationship.trust == trust
            owner.reset_all()
        async with store().use(7) as owner:
            assert owner.relationship == RelationshipState()

    asyncio.run(run())


def test_tone_tracks_affection_without_claiming_intimacy() -> None:
    state = RelationshipState(affection=0.3)
    assert "теплом" in relationship_summary(state)
    assert "нежнее" in say(state, "Привет", 1).cue
    state.trust = 0.4
    assert "открыто" in relationship_summary(state)
    assert "ритм" in relationship_summary(RelationshipState(familiarity=0.4))
