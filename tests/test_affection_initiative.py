"""Просьба о ласке при росте шкалы в личном флирте."""

import asyncio

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.user_state import ConversationTurn, UserState
from protogen_delta.services.state_context import affection_cue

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
        "steady",
        "maximum",
    ],
)
def test_no_automatic_request(case: str) -> None:
    async def run() -> None:
        engine, _, model, insult, mood, _ = _create_engine()
        chat = -100 if case == "group" else None
        state = engine._user_states.get_conversation(42, chat)
        state.content_mode = "soft" if case == "soft" else "adult"
        state.emotions.arousal = {"steady": 0.41, "maximum": 1.0}.get(case, 0.65)
        if case == "scene":
            state.roleplay_active = True
        insult.classify.return_value = "direct" if case == "conflict" else "none"
        mood.classify.return_value = "neutral" if case == "neutral" else "horny"
        text = {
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
