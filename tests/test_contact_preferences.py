"""Дистанция сохраняется после доставки, паузы и повторного открытия SQLite."""

import asyncio
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.contact_preferences import contact_change
from protogen_delta.core.initiative_preferences import preferences
from protogen_delta.core.relationship_habits import Habits
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.relationship import advance
from protogen_delta.services.state_context import affection_cue, build_state_context


@pytest.mark.parametrize(
    "text",
    [
        "Хочу побыть один.",
        "Мне нужно побыть одной.",
        "Дай мне немного пространства, пожалуйста.",
    ],
)
def test_space_sets_wait(text: str) -> None:
    assert contact_change(text).space is True
    assert preferences(text, 1_800_000_000).wait_for_user


def test_quotes_hypotheses_and_other_people_do_not_change_contact() -> None:
    for text in [
        "Он сказал «Хочу побыть один».",
        "Если я скажу хочу побыть один?",
        "Я не хочу побыть один.",
        'Переведи: "Давай без флирта".',
        "Друг хочет побыть один.",
        "*хочу побыть один*",
    ]:
        change = contact_change(text)
        assert change.space is None and change.affection is None
        assert not preferences(text, 1_800_000_000).wait_for_user


def test_restored_contact_does_not_remove_character(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, insults, mood, *_ = _create_engine()
        now = 1_800_000_000.0

        def store() -> UserStateStore:
            return UserStateStore(
                persistence=UserStateRepository(tmp_path), wall_clock=lambda: now
            )

        engine._user_states = store()
        async with engine._user_states.use(42) as state:
            state.relationship.trust = 0.7
            state.relationship.affection = 0.6
            state.emotions.arousal = 0.99
        await engine.respond(42, "Давай без флирта.")
        async with engine._user_states.use(42) as state:
            assert state.relationship.habits.affection_paused
            assert (
                state.relationship.trust == 0.7 and state.relationship.resentment == 0
            )
        for day in (1, 8, 30):
            now += day * 86400
            engine._user_states = store()
            mood.classify.return_value = "horny"
            await engine.respond(42, "Помоги выбрать фильм.")
            prompt = api.chat.await_args.kwargs["system_prompt"]
            assert "без ласковых обращений" in prompt
            assert (
                "попроси погладить" not in prompt
                and "Интенсивность флирта" not in prompt
            )
            mood.classify.return_value = "neutral"
        await engine.respond(43, "Привет.")
        assert (
            "без ласковых обращений" not in api.chat.await_args.kwargs["system_prompt"]
        )
        await engine.respond(42, "Хочу побыть один.")
        assert "без обиды" in api.chat.await_args.kwargs["system_prompt"]
        insults.classify.return_value = "direct"
        await engine.respond(42, "Ты идиот.")
        async with engine._user_states.use(42) as state:
            assert state.relationship.resentment > 0
        insults.classify.return_value = "none"
        await engine.respond(42, "Я вернулся.")
        async with engine._user_states.use(42) as state:
            assert not state.relationship.habits.contact_space
            assert state.relationship.habits.affection_paused
        await engine.respond(42, "Можно снова флиртовать.")
        async with engine._user_states.use(42) as state:
            assert not state.relationship.habits.affection_paused

    asyncio.run(run())


def test_legacy_habits_and_invalid_flags() -> None:
    assert not Habits.decode("{}").contact_space
    assert not Habits.decode('{"contact_space":"true"}').contact_space
    h = Habits(contact_space=True, affection_paused=True)
    assert Habits.decode(h.encode()).contact_space
    state = UserStateStore().get(42)
    state.relationship.habits = h
    state.emotions.arousal = 0.8
    assert not affection_cue(state, "Погладь меня", 0.1)
    assert "без ласковых обращений" in " ".join(
        build_state_context(state, include_intimate=True)
    )


def test_failed_delivery_does_not_commit_boundary() -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()

        async def fail(text: str) -> None:
            raise OSError("delivery failed")

        with pytest.raises(OSError):
            await engine.respond(42, "Давай без флирта.", deliver=fail)
        assert not engine._user_states.get(42).relationship.habits.affection_paused

    asyncio.run(run())


def test_nonromantic_contact_can_still_build_trust() -> None:
    from protogen_delta.core.user_state import RelationshipState

    state = RelationshipState(trust=0.3, affection=0.3)
    state.habits.affection_paused = True
    change = advance(
        state,
        text="А ты как думаешь?",
        mood="neutral",
        insult="none",
        kinds=[],
        creator=False,
        at=1_800_000_000,
        ironic=False,
    )
    assert change.state.trust > state.trust
    assert change.state.habits.affection_paused
    assert change.state.habits.permits("Дельта придумывает названия чашкам.")
    assert not change.state.habits.permits("Дельта ласково обнимает собеседника.")


@pytest.mark.parametrize("sticker", [False, True])
def test_space_blocks_background_even_after_another_message(
    tmp_path: Path, sticker: bool
) -> None:
    from test_initiative_preferences import NOW, receive
    from test_lively_initiative import build

    async def run() -> None:
        now = [NOW + 14400]
        repo, _, _, states, bot, model, service = build(tmp_path, now, stickers=sticker)
        await receive(repo, states, "Помоги с задачей.")
        async with states.use(7) as state:
            state.relationship.habits.contact_space = True
        assert not await service.run_once()
        model.chat.assert_not_awaited()
        bot.send_message.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("order", ["подколов и флирта", "флирта и подколов"])
def test_joint_pause_beats_wrong_flirt_classification(order: str) -> None:
    async def run() -> None:
        engine, _, model, _, mood, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.content_mode = "adult"
        state.emotions.arousal = 0.85
        mood.classify.return_value = "horny"
        await engine.respond(
            42, f"Ой, только без {order} дальше, ладно? Сегодня вымотался."
        )
        await engine.respond(42, "Мне так нравится с тобой флиртовать :3")
        habits = state.relationship.habits
        assert habits.affection_paused and habits.teasing_duration()
        assert state.emotions.arousal == pytest.approx(0.85, abs=0.001)
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert "Интенсивность флирта" not in prompt
        assert "без ласковых обращений" in prompt
        await engine.respond(42, "Давай снова флиртовать")
        assert not state.relationship.habits.affection_paused
        assert state.relationship.habits.teasing_duration()

    asyncio.run(run())
