"""Проверки реакции на разговор без обращения к модели."""

import pytest

from protogen_delta.core.emotional_memory import EmotionalMemory
from protogen_delta.core.user_state import UserState
from protogen_delta.services.interaction_state import apply_interaction_effects
from protogen_delta.services.proactive import _ConversationSnapshot
from protogen_delta.services.state_context import build_state_context


def test_frustration_is_not_a_personal_attack() -> None:
    state = UserState(mood="angry")
    apply_interaction_effects(
        state,
        mood="angry",
        insult_type="general",
        text="Опять сломался этот сервер!",
        at=100,
    )
    assert state.mood == "neutral"
    assert state.emotions.irritation == state.relationship.resentment == 0
    assert state.emotions.memory.events[-1].kind == "frustration"
    assert state.emotions.memory.curiosity > 0
    assert "терпеливым" in " ".join(build_state_context(state, dialogue_at=101))


def test_apology_only_softens_a_recent_conflict_once() -> None:
    state = UserState()

    def say(text: str, at: float) -> None:
        apply_interaction_effects(
            state, mood="neutral", insult_type="none", text=text, at=at
        )

    say("Прости", 1)
    assert not state.emotions.memory.events
    apply_interaction_effects(state, mood="angry", insult_type="direct", at=2)
    say("«Прости»", 3)
    say("Не извини", 4)
    assert state.emotions.irritation == pytest.approx(0.18)
    say("Извини за резкость!", 5)
    say("Прости", 6)
    assert state.emotions.irritation == pytest.approx(0.10)
    assert state.relationship.resentment == pytest.approx(0.05)
    memory = EmotionalMemory.decode(state.emotions.memory.encode())
    assert [item.kind for item in memory.events] == ["conflict", "repair"]
    assert memory.anxiety == pytest.approx(0.02)


@pytest.mark.parametrize(
    "text,tone",
    [
        ("Мне грустно", "мягко"),
        ("Спасибо!", "тепла"),
        ("Получилось!", "порадоваться"),
        ("Мне страшно", "спокойно"),
    ],
)
def test_recent_tone_is_shared_and_expires(text: str, tone: str) -> None:
    state = UserState(emotions_updated_at=120)
    apply_interaction_effects(
        state, mood="neutral", insult_type="none", text=text, at=100
    )
    assert tone in " ".join(build_state_context(state, dialogue_at=120))
    assert tone in " ".join(_ConversationSnapshot.from_state(state).emotion_context)
    state.emotions_updated_at = 7301
    assert "Недавний разговор" not in " ".join(
        _ConversationSnapshot.from_state(state).emotion_context
    )
    assert "Недавний разговор" not in " ".join(
        build_state_context(state, dialogue_at=120, include_intimate=True)
    )
    state.roleplay_active = True
    assert "Недавний разговор" not in " ".join(
        _ConversationSnapshot.from_state(state).emotion_context
    )


def test_roleplay_keeps_existing_reaction() -> None:
    state = UserState(mood="angry")
    apply_interaction_effects(state, mood="angry", insult_type="none", at=1, is_rp=True)
    assert state.mood == "angry"
    assert state.emotions.irritation == pytest.approx(0.08)
    apply_interaction_effects(
        state, mood="horny", insult_type="none", text="Прости", at=2
    )
    assert state.emotions.arousal == pytest.approx(0.10)
    assert state.emotions.memory.events[-1].kind == "conflict"
