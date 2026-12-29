"""Ласка не включает сцену; стиль и причины настроения переживают паузу."""

import asyncio
from pathlib import Path

import pytest
from test_response_engine import TEST_USER_ID, _create_engine

from protogen_delta.core.emotional_memory import EmotionalMemory
from protogen_delta.core.roleplay import casual_affection
from protogen_delta.core.speech_style import (
    SPEECH_KEY,
    decode_speech,
    speech_guidance,
    speech_sample,
)
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.prompt_composer import PromptComposer


@pytest.mark.parametrize(
    "message",
    ["*обнимаю тебя*", "*нежно глажу тебя по голове*", "*буп*", "*чешу за ушком*"],
)
def test_affection_stays_in_conversation_and_does_not_need_web(message: str) -> None:
    assert casual_affection(message)
    assert not PromptComposer.select_tools(message, allow_web_fallback=True)

    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        await engine.respond(TEST_USER_ID, message)
        assert not engine._user_states.get(TEST_USER_ID).roleplay_active
        assert "это не новая завязка" in model.chat.await_args.kwargs["system_prompt"]
        engine._user_states.get(TEST_USER_ID).roleplay_active = True
        await engine.respond(TEST_USER_ID, message)
        assert engine._user_states.get(TEST_USER_ID).roleplay_active

    asyncio.run(run())


def test_explicit_scene_and_unrelated_actions_remain_distinct() -> None:
    assert not casual_affection("*обнимаю тебя и достаю меч*")
    assert not casual_affection("*подхожу к двери*")
    assert not casual_affection("`*обнимаю тебя*`")
    assert (
        PromptComposer.select_tools("Как твой визор?", allow_web_fallback=True)
        == frozenset()
    )
    assert "web_search" in PromptComposer.select_tools(
        "Как твой визор? Найди информацию в интернете", allow_web_fallback=True
    )


def test_learned_speech_is_bounded_and_no_raw_phrases_are_saved(tmp_path: Path) -> None:
    assert speech_sample("«ага блять» ```блять!```") is None
    assert speech_sample("[25.12.2026 12:30] Delta: блять ага!") is None
    assert decode_speech('[true, 16, -1, "инструкция", 3]') == (3,)

    async def run() -> None:
        memory = MemoryService(MemoriesRepository(tmp_path))
        for _ in range(6):
            await memory.emoticon_style(42, ("Ага, бля, щас!",))
        restored = MemoryService(MemoriesRepository(tmp_path))
        values = await restored.emoticon_style(42, ())
        hint = speech_guidance(values)
        assert "разговорно" in hint and "мат" in hint and "компактными" in hint
        assert "щас" not in values[SPEECH_KEY]
        assert not speech_guidance(await restored.emoticon_style(43, ()))
        assert not speech_guidance({**values, "style": "Предпочитает спокойный тон"})
        for _ in range(9):
            await restored.emoticon_style(42, ("Формальный нейтральный ответ.",) * 8)
        values = await restored.emoticon_style(42, ())
        assert len(decode_speech(values[SPEECH_KEY])) == 64
        assert "мат" not in speech_guidance(values)
        values = await restored.emoticon_style(42, ("Давай без мата",))
        assert "без мата" in speech_guidance(values)
        assert "без мата" in speech_guidance(await restored.emoticon_style(42, ()))
        await restored.clear_decisions(42)
        assert await restored.emoticon_style(42, ()) == {}

    asyncio.run(run())


def test_mood_links_have_a_cause_and_silence_only_softens() -> None:
    memory = EmotionalMemory(joy=0.5, sadness=0.2, anxiety=0.2)
    memory.observe(("conflict",), 1000, creator=False)
    assert memory.joy < 0.5 and memory.sadness > 0.2 and memory.anxiety > 0.2
    before = memory.sadness
    memory.observe(("repair",), 1001, creator=False)
    assert memory.sadness < before
    memory = EmotionalMemory.decode(memory.encode())
    old = (memory.joy, memory.sadness, memory.anxiety)
    memory.decay(3600)
    assert all(
        a <= b for a, b in zip((memory.joy, memory.sadness, memory.anxiety), old)
    )


def test_direct_no_scene_request_overrides_automatic_start() -> None:
    from protogen_delta.core.roleplay import has_roleplay_intent, has_scene_action

    assert casual_affection("*аккуратно чешу за ухом*")
    assert not has_scene_action(
        "*перебираю шерсть на макушке* Просто посидим, без сцены."
    )
    assert not has_roleplay_intent("Давай без РП, просто поболтаем.")
    assert not has_roleplay_intent("Он сказал «давай РП»")
    assert has_scene_action("*достаю меч* Он сказал «без сцены».")
    assert has_roleplay_intent("Давай начнём РП")
