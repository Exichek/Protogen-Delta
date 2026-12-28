"""Выбор с причиной переживает месяц, не переносится между людьми и сохраняется после доставки."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.character_preferences import preference_choice
from protogen_delta.core.shared_memories import character_cue
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.response_engine import ResponseEngine

CHOICE = "Я предпочитаю электронику, потому что люблю многослойный звук."
CHANGE = "Я теперь предпочитаю джаз, потому что живое соло оказалось интереснее."


def test_taste_does_not_invent_unrelated_hobbies() -> None:
    for message in [
        "Что ты любишь готовить?",
        "Что ты любишь в архитектуре?",
        "Что бы ты выбрал на ужин?",
    ]:
        cue = character_cue(message)
        assert "электроника" not in cue and "фантастика" not in cue
    assert "устройстве техники" in character_cue("Чем ты увлекаешься?")


@pytest.mark.parametrize(
    "reply",
    [
        "Я предпочитаю джаз.",
        "Ты предпочитаешь джаз, потому что любишь соло.",
        "Если бы я предпочитал джаз, то выбрал бы соло.",
        "«" + CHOICE + "»",
    ],
)
def test_unconfirmed_choice_is_not_saved(reply: str) -> None:
    assert preference_choice("Какая музыка тебе нравится?", reply) is None


def test_month_and_two_people(tmp_path: Path) -> None:
    async def run() -> None:
        now = 1_800_000_000.0

        def start() -> tuple[ResponseEngine, AsyncMock, DeltaNotesService]:
            engine, _, api, *_ = _create_engine()
            engine._user_states = UserStateStore(
                persistence=UserStateRepository(tmp_path), wall_clock=lambda: now
            )
            notes = DeltaNotesService(DeltaNotesRepository(tmp_path), clock=lambda: now)
            engine._delta_notes = notes
            return engine, api, notes

        engine, api, notes = start()
        api.chat.return_value = CHOICE
        await engine.respond(42, "Какая музыка тебе нравится?")
        assert len(await notes.repository.entries(42)) == 1
        for day in range(1, 31):
            now += 86400
            engine, api, notes = start()
            api.chat.return_value = "Ответ"
            await engine.respond(
                42,
                (
                    "Сегодня просто выслушай, без советов."
                    if day % 2
                    else "Ура, наконец получилось!"
                ),
            )
            await engine.respond(43, "Привет, как твои дела?")
            await engine.respond(42, "А какая музыка тебе нравится?")
            assert CHOICE in api.chat.await_args.kwargs["system_prompt"]
            await engine.respond(43, "А какая музыка тебе нравится?")
            assert CHOICE not in api.chat.await_args.kwargs["system_prompt"]
        api.chat.return_value = CHANGE
        await engine.respond(42, "Мне не нравится эта шутка про музыку")
        assert (await notes.repository.entries(42))[0].text == CHOICE
        await engine.respond(
            42,
            "Попробуй джаз, обрати внимание на живые соло. Какая музыка тебе теперь ближе?",
        )
        assert (await notes.repository.entries(42))[0].text == CHANGE
        assert len(await notes.repository.entries(42)) == 1
        generation = await notes.repository.generation(42)
        await notes.repository.delete(42)
        with pytest.raises(ValueError):
            await notes.remember_preference(
                42, ("music", CHOICE), generation, "Какая музыка тебе нравится?"
            )

    asyncio.run(run())


def test_delivery_failure_does_not_create_preference(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        notes = DeltaNotesService(DeltaNotesRepository(tmp_path))
        engine._delta_notes = notes
        api.chat.return_value = CHOICE

        async def fail(text: str) -> None:
            raise OSError("delivery failed")

        with pytest.raises(OSError):
            await engine.respond(42, "Какая музыка тебе нравится?", deliver=fail)
        assert not await notes.repository.entries(42)

    asyncio.run(run())


def test_manual_taste_has_priority() -> None:
    from protogen_delta.core.appearance_profile import AppearanceProfile
    from protogen_delta.core.character_preferences import preference_enabled

    state = UserStateStore().get(42)
    state.delta_default_profile = AppearanceProfile(personality="Саркастичный").encode()
    assert preference_enabled(state)
    state.delta_default_profile = AppearanceProfile(preferences="Люблю джаз").encode()
    assert not preference_enabled(state)
    state.delta_default_profile = ""
    state.delta_appearance = "other"
    assert not preference_enabled(state)
