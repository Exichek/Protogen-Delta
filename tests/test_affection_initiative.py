"""Просьба о ласке при росте шкалы в личном флирте."""

import asyncio

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.user_state import ConversationTurn, UserState
from protogen_delta.services.state_context import affection_cue, intensity_context

_MARK = "сам коротко попроси"
_TEXT = "Мне так нравится с тобой флиртовать :3"


def test_affection_in_flirt_stays_outside_scene() -> None:
    async def run() -> None:
        engine, _, model, _, mood, _ = _create_engine()
        mood.classify.return_value = "horny"
        state = engine._user_states.get(42)
        state.content_mode = "adult"
        state.emotions.arousal = 0.17
        model.chat.return_value = "Почешешь меня за ухом? :3"
        await engine.respond(42, _TEXT)
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert _MARK in prompt and "за ухом" in prompt
        assert "В уже установленной интимной сцене" not in prompt
        assert not state.roleplay_active and state.emotions.arousal == pytest.approx(
            0.27
        )
        state.emotions.arousal = 0.67
        await engine.respond(42, _TEXT)
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert _MARK not in prompt and "Интенсивность флирта" in prompt
        assert "В уже установленной интимной сцене" not in prompt
        assert not state.roleplay_active
        assert model.chat.await_count == 2

    asyncio.run(run())


@pytest.mark.parametrize(
    "case",
    [
        "soft",
        "group",
        "decline",
        "serious",
        "neutral",
        "conflict",
        "scene",
        "quote",
        "technical",
        "no_signal",
        "maximum",
    ],
)
def test_no_automatic_request(case: str) -> None:
    async def run() -> None:
        engine, _, model, insult, mood, _ = _create_engine()
        chat = -100 if case == "group" else None
        state = engine._user_states.get_conversation(42, chat)
        state.content_mode = "soft" if case == "soft" else "adult"
        state.emotions.arousal = 1.0 if case == "maximum" else 0.65
        if case == "scene":
            state.roleplay_active = True
        insult.classify.return_value = "direct" if case == "conflict" else "none"
        mood.classify.return_value = "neutral" if case == "neutral" else "horny"
        text = {
            "no_signal": "Хочу ещё кофе",
            "decline": "Не хочу, хватит",
            "serious": "Мне плохо",
            "quote": "«Хочу флирта»",
            "technical": "Объясни код на Python",
            "scene": "*достал меч*",
        }.get(case, _TEXT)
        await engine.respond(42, text, chat_id=chat)
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert _MARK not in prompt
        if case == "scene":
            assert "В уже установленной интимной сцене" in prompt

    asyncio.run(run())


def test_pause_after_refusal_and_custom_appearance() -> None:
    state = UserState()
    state.emotions.arousal = 0.6999
    assert affection_cue(state, _TEXT, 0.5999)
    assert not affection_cue(state, _TEXT, 0.6998)
    state.history.append(ConversationTurn("Не надо", "Понял"))
    assert not affection_cue(state, _TEXT, 0.6)
    state.history.extend([ConversationTurn("Ага", "Угу")] * 8)
    state.delta_appearance = "Робот без ушей"
    cue = affection_cue(state, _TEXT, 0.6)
    assert "нынешнему облику" in cue and "ухом" not in cue
    state.emotions.irritation = 0.5
    assert not affection_cue(state, _TEXT, 0.6)


@pytest.mark.parametrize(
    "level,signal",
    [
        (24, "Едва заметная теплота"),
        (25, "Лёгкое волнение"),
        (49, "Лёгкое волнение"),
        (50, "больше уверенности"),
        (74, "больше уверенности"),
        (75, "Волнение сильнее"),
        (84, "Волнение сильнее"),
        (85, "уже распалён"),
        (99, "уже распалён"),
        (100, "Максимальный эмоциональный отклик"),
    ],
)
def test_same_tone_survives_first_scene_turn_without_extra_message(
    level: int, signal: str
) -> None:
    from dataclasses import replace
    from unittest.mock import AsyncMock

    async def run() -> None:
        engine, _, api, _, mood, _ = _create_engine()
        engine._config = replace(engine._config, dynamic_state_chars=1)
        state = engine._user_states.get(42)
        state.content_mode = "adult"
        state.emotions.arousal = (level - 10) / 100
        mood.classify.return_value = "horny"
        send = AsyncMock()
        await engine.respond_and_deliver(42, "Ты сегодня особенно милый", send)
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert signal in prompt and f"Дельты: {level}%" in prompt
        assert "без сценических ремарок" in prompt
        assert _MARK not in prompt and not state.roleplay_active
        mood.classify.return_value = "neutral"
        for text in ("*подхожу к окну*", "Что теперь?"):
            await engine.respond_and_deliver(42, text, send)
            prompt = api.chat.await_args.kwargs["system_prompt"]
            assert state.roleplay_active and state.emotions.arousal == pytest.approx(
                level / 100
            )
            assert signal in prompt and f"Дельты: {level}%" in prompt
            assert "Уже с первого хода сцены" in prompt
            assert "без сценических ремарок" not in prompt and _MARK not in prompt
        assert send.await_count == 3
        assert api.chat.await_count == 3
        await engine.respond(42, "стоп")
        assert not state.roleplay_active and state.emotions.arousal == 0

    asyncio.run(run())


def test_no_threshold_script_or_ambiguous_request() -> None:
    state = UserState()
    state.content_mode = "adult"
    state.emotions.arousal = 0.43
    assert affection_cue(state, _TEXT, 0.33)
    assert not affection_cue(state, _TEXT, 0.43)
    state.history.append(ConversationTurn(_TEXT, "И мне :3"))
    assert not affection_cue(state, _TEXT, 0.33)
    state.history.clear()
    state.emotions.arousal = 0.75
    state.emotions_updated_at = 1300
    state.history.append(ConversationTurn("Да", "Ок", user_at=1200))
    for text in (
        "Да",
        "Хочу ещё кофе",
        "Хочу тебя спросить",
        "Мне не очень нравится",
        "Переведи «обними меня»",
    ):
        assert not affection_cue(state, text, 0.65)
    state.history.append(
        ConversationTurn("Мне нравится флиртовать", "Ладно", user_at=1200)
    )
    assert not affection_cue(state, "Продолжай", 0.65)
    state.history.append(ConversationTurn("Закрыли тему", "Ок", context_closed=True))
    assert not affection_cue(state, "Продолжай", 0.65)


@pytest.mark.parametrize("in_scene", [True, False])
def test_peak_respects_boundaries_without_treating_every_negation_as_refusal(
    in_scene: bool,
) -> None:
    state = UserState()
    state.content_mode = "adult"
    state.emotions.arousal = 1.0
    state.roleplay_stopword = "маяк"
    assert intensity_context(
        state, in_scene=in_scene, message="Не могу отвести от тебя глаз"
    )
    for message in ("Мне не нравится", "Не надо", "Мне больно", "маяк!", "Без флирта"):
        assert not intensity_context(state, in_scene=in_scene, message=message)


def test_tone_respects_fatigue_and_does_not_repeat_recent_request() -> None:
    from protogen_delta.services.interaction_state import apply_interaction_effects

    rested, tired = UserState(), UserState()
    tired.emotions.memory.tiredness = 0.8
    for state in (rested, tired):
        state.content_mode = "adult"
        state.emotions.arousal = 0.75
        apply_interaction_effects(state, mood="horny", insult_type="none")
        assert state.emotions.arousal == pytest.approx(0.85)
        state.history.append(ConversationTurn("Обними меня", "Ты мне тоже нравишься"))
        assert not affection_cue(state, _TEXT, 0.75)
    assert tired.emotions.playfulness < rested.emotions.playfulness
    assert "тихо" in intensity_context(tired, in_scene=False)[0]
    assert "тихо" not in intensity_context(rested, in_scene=False)[0]
