"""Проверки переходов между настроениями без платных вызовов."""

import asyncio
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.conversation_tone import restrained_turn
from protogen_delta.core.emotional_memory import EmotionalMemory
from protogen_delta.core.user_state import ConversationTurn, UserState, UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.interaction_state import apply_interaction_effects
from protogen_delta.services.mood import MoodType
from protogen_delta.services.proactive import _ConversationSnapshot
from protogen_delta.services.relationship import CHARACTER_GUIDANCE
from protogen_delta.services.state_context import build_state_context


def _say(s: UserState, text: str, at: float, mood: MoodType | None = "neutral") -> None:
    apply_interaction_effects(s, mood=mood, insult_type="none", text=text, at=at)


def _conflict() -> UserState:
    state = UserState(mood="angry")
    state.emotions.memory.joy = 0.9
    state.emotions.playfulness = 0.7
    state.relationship.trust = 0.6
    apply_interaction_effects(
        state, mood="angry", insult_type="direct", text="Ты идиот!", at=10
    )
    return state


@pytest.mark.parametrize(
    "line",
    [
        "Прости, я погорячился.",
        "Извини, я была не права!",
        "Дельта, прости меня :3",
        "Я сорвался, извини.",
        "Извини за резкость",
        "Прости, пожалуйста 🙏",
    ],
)
def test_repair_once_without_rewriting_opinion(line: str) -> None:
    s = _conflict()
    before = " ".join(build_state_context(s, dialogue_at=10))
    assert "сдержанно" in before and "лёгкая шутка" not in before
    assert "игривый настрой" not in before
    assert restrained_turn(line)
    _say(s, line, 11, "sweet")
    trust = s.relationship.trust
    after = " ".join(build_state_context(s, dialogue_at=11))
    assert "примирение" in after and "остаться при своём мнении" in after
    assert "ты идиот" not in after and "лёгкая шутка" not in after
    assert CHARACTER_GUIDANCE in after
    assert 0.55 < trust < 0.6
    assert s.relationship.resentment == pytest.approx(0.05)
    assert s.emotions.irritation == pytest.approx(0.1)
    _say(s, line, 12, "sweet")
    assert s.relationship.trust == trust
    assert s.emotions.irritation == pytest.approx(0.1)
    assert [e.kind for e in s.emotions.memory.events] == ["conflict", "repair"]


@pytest.mark.parametrize(
    "text",
    [
        "«Прости, я погорячился»",
        "> Извини",
        "Извини, но ты всё равно дурак",
        "Не извини",
        "Он сказал мне прости",
        "Я был неправ",
        "Не согласен с тобой.",
    ],
)
def test_not_an_apology(text: str) -> None:
    s = _conflict()
    _say(s, text, 11)
    assert s.relationship.habits.conflict == 10
    assert not any(e.kind == "repair" for e in s.emotions.memory.events)


def test_switch_separates_tone_from_long_term_relationship() -> None:
    s = _conflict()
    _say(s, "Мне страшно. Давай о другом. Какие игры любишь?", 10, None)
    s.emotions.memory = EmotionalMemory.decode(s.emotions.memory.encode())
    s.emotions_updated_at = 11
    assert s.mood == "neutral"
    assert s.relationship.resentment == pytest.approx(0.08)
    assert s.emotions.memory.joy > 0.8
    assert "ты идиот" in " ".join(
        build_state_context(s, show_system=True, dialogue_at=11)
    )
    for prompt in [
        build_state_context(s, dialogue_at=11),
        _ConversationSnapshot.from_state(s).emotion_context,
    ]:
        context = " ".join(prompt)
        assert "Недавний разговор" not in context and "резкая реплика" not in context
    _say(s, "Мне страшно", 12)
    assert "без нагнетания" in " ".join(build_state_context(s, dialogue_at=12))


@pytest.mark.parametrize(
    "text",
    [
        "Кстати, я нервно смеюсь",
        "«Давай о другом»",
        "Теперь об этом подробнее",
        "Если сменим тему, легче не станет",
        "Не сменим тему.",
    ],
)
def test_continuing_a_hard_topic_preserves_support(text: str) -> None:
    s = UserState()
    _say(s, "Мне грустно", 1)
    _say(s, text, 2, "playful")
    assert "говори мягко" in " ".join(build_state_context(s, dialogue_at=2))


def test_result_after_switch_does_not_resolve_old_problem() -> None:
    s = UserState()
    _say(s, "Я переживаю за кота", 1)
    _say(s, "А теперь про сборку. Всё заработало!", 2)
    prompt = " ".join(build_state_context(s, dialogue_at=2))
    assert "порадоваться" in prompt
    assert "раздели облегчение" not in prompt and "кота" not in prompt


def test_repair_after_eight_events_and_reopening_database(tmp_path: Path) -> None:
    async def run() -> None:
        now = 1700000000.0
        engine, _, model, insult, mood, _ = _create_engine()

        def reopen() -> UserStateStore:
            return UserStateStore(
                persistence=UserStateRepository(tmp_path), wall_clock=lambda: now
            )

        engine._user_states = reopen()
        mood.classify.return_value = "angry"
        insult.classify.return_value = "direct"
        await engine.respond(7, "Ты идиот!")
        now += 60
        insult.classify.return_value = "none"
        mood.classify.return_value = "neutral"
        for i in range(9):
            await engine.respond(7, f"Что в главе номер {i}?")
        engine._user_states = reopen()
        mood.classify.return_value = "playful"
        await engine.respond(7, "Прости, я погорячился.")
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert "примирение" in prompt and "остаться при своём мнении" in prompt
        async with engine._user_states.use(7) as owner:
            assert 0 < owner.emotions.irritation < 0.11
            assert owner.emotions.memory.anxiety < 0.03
            assert owner.relationship.habits.conflict == -1
        await engine.respond(8, "Прости, я погорячился.")
        assert "примирение" not in model.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


def test_absence_weakens_tension_without_costing_trust() -> None:
    async def run() -> None:
        now = 100.0
        store = UserStateStore(wall_clock=lambda: now)
        async with store.use(7) as state:
            state.mood = "angry"
            state.relationship.trust = 0.65
            state.relationship.affection = 0.44
            apply_interaction_effects(
                state, mood="angry", insult_type="direct", text="Ты идиот!", at=now
            )
            state.history.append(ConversationTurn("Ты идиот!", "Мне это неприятно."))
        for hour in (1, 2, 3, 72):
            now = 100 + 3600 * hour
            async with store.use(7) as s:
                if hour == 1:
                    assert s.mood == "angry"
                if hour >= 3:
                    assert s.mood == "neutral"
                    assert "ты идиот" not in " ".join(
                        build_state_context(s, dialogue_at=now)
                    )
        assert s.relationship.trust == pytest.approx(0.6)
        assert s.relationship.affection == pytest.approx(0.41)
        assert s.relationship.resentment == pytest.approx(0.04)
        assert (
            s.emotions.irritation
            == s.emotions.memory.anxiety
            == s.emotions.memory.sadness
            == 0
        )
        _say(s, "Прости", now)
        assert "примирение" not in " ".join(build_state_context(s, dialogue_at=now))

    asyncio.run(run())
