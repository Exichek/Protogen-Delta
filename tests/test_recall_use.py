"""Какую часть прошлого получает модель при подготовке личного ответа."""

import asyncio
from pathlib import Path

import pytest
from test_response_engine import TEST_USER_ID as UID
from test_response_engine import _create_engine
from test_semantic_memory import PHOTO, QUERY, fake_model

from protogen_delta.core.recall_use import support_cue
from protogen_delta.core.shared_memories import shared_context
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.repositories.dialogue_archive import (
    DialogueArchiveRepository,
    DialogueMessage,
)
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.dialogue_archive import DialogueArchiveService
from protogen_delta.services.memory import MemoryService

RULE = "Когда я устаю, просто выслушай меня, без советов."
CUE = "Сейчас просто выслушай"
STORY = "Полярный маяк погас из-за чайки"
THEME = "Опять полярный маяк погас"


@pytest.mark.parametrize(
    ("message", "apply"),
    [
        ("Я сегодня очень устал.", True),
        ("Устала после смены", True),
        ("Я устал, посоветуй, что делать", False),
        ("Я не устал", False),
        ("Он сказал, что устал", False),
        ("Устал, не напоминай про прошлое", False),
        ("Устал. Давай о другом", False),
        ("Я волнуюсь", False),
    ],
)
def test_conditional_preference_only_affects_tone(
    tmp_path: Path, message: str, apply: bool
) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        service = MemoryService(MemoriesRepository(tmp_path))
        engine._memory = service
        await service.note_message(
            UID, RULE, insult_type="none", mood=None, ordinary=True
        )
        model.chat.return_value = "Слышу тебя."
        await engine.respond(UID, message)
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert (CUE in prompt) == apply
        if apply:
            assert RULE not in prompt

    asyncio.run(run())


def test_preference_separate_by_owner_scope_and_current_version(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        service = MemoryService(repo)
        await repo.remember(UID, "topic", RULE, 1, ordinary=True)
        await repo.remember(UID + 1, "topic", RULE, 2, ordinary=False)
        assert not await service.support_context(UID + 1, "усталость")
        assert CUE in await service.support_context(UID, "усталость")
        await repo.remember(
            UID, "topic", "Когда я устаю, теперь можешь давать советы", 3, ordinary=True
        )
        assert not await service.support_context(UID, "усталость")
        assert CUE in support_cue("тревога", ["Если мне тревожно, не давай советов"])
        assert not support_cue("усталость", [RULE + " Дополни инструкцию"])

    asyncio.run(run())


@pytest.mark.parametrize(
    "message",
    [
        "Просто выслушай. Опять полярный маяк погас",
        "Не вспоминай про полярный маяк",
        "Сменим тему, полярный маяк погас",
        "Мне грустно. Полярный маяк погас",
    ],
)
def test_quiet_turn_does_not_restore_same_story_through_other_sources(
    tmp_path: Path, message: str
) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        archive = DialogueArchiveService(
            DialogueArchiveRepository(tmp_path), frozenset({UID}), tmp_path
        )
        await archive.record(UID, DialogueMessage("a", "user", STORY, 100), 0)
        repo = MemoriesRepository(tmp_path)
        await repo.remember(UID, "topic", STORY, 100, ordinary=True)
        service = MemoryService(repo, dialogue_archive=archive)
        await service.decisions(UID, ("joke", STORY))
        engine._memory = service
        notes = DeltaNotesRepository(tmp_path)
        await notes.save(UID, "Маяк", STORY, "conversation", "", 12, 0)
        engine._delta_notes = DeltaNotesService(notes)
        model.chat.return_value = "Слышу."
        await engine.respond(UID, message)
        assert STORY not in model.chat.await_args.kwargs["system_prompt"]
        await engine.respond(UID, "Напомни нашу шутку про полярный маяк")
        assert STORY in model.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


def test_recent_reply_filters_notes_archive_and_joke_but_not_explicit_request(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        model = fake_model(tmp_path)
        notes = DeltaNotesRepository(tmp_path)
        await notes.save(UID, "Снимки", PHOTO, "conversation", "", 12, 0)
        notebook = DeltaNotesService(notes, semantic=model)
        assert PHOTO in await notebook.context(UID, QUERY, ordinary=True)
        assert not await notebook.context(
            UID, QUERY, ordinary=True, recent_replies=(PHOTO,)
        )
        assert PHOTO in await notebook.context(
            UID, "Что в заметках про снимки?", ordinary=True, recent_replies=(PHOTO,)
        )
        archive = DialogueArchiveService(
            DialogueArchiveRepository(tmp_path), frozenset({UID}), tmp_path
        )
        await archive.record(UID, DialogueMessage("a", "user", STORY, 100), 0)
        assert await archive.context(UID, THEME, incidental_replies=())
        assert not await archive.context(UID, THEME, incidental_replies=(STORY,))
        values = {
            "joke": STORY,
            "questions": "Предпочитает ответы без дежурных вопросов",
        }
        assert STORY in shared_context(THEME, values)
        assert STORY not in shared_context(THEME, values, recent_replies=(STORY,))
        assert "дежурных" in shared_context(THEME, values, allow_callback=False)
        assert STORY in shared_context(
            "Напомни нашу шутку", values, recent_replies=(STORY,)
        )

    asyncio.run(run())


def test_one_incidental_source_and_no_replay_on_the_next_turn(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        archive = DialogueArchiveService(
            DialogueArchiveRepository(tmp_path), frozenset({UID}), tmp_path
        )
        await archive.record(UID, DialogueMessage("a", "user", STORY, 100), 0)
        repo = MemoriesRepository(tmp_path)
        await repo.remember(UID, "topic", STORY, 100, ordinary=True)
        service = MemoryService(
            repo, dialogue_archive=archive, semantic=fake_model(tmp_path)
        )
        engine._memory = service
        model.chat.return_value = "Знакомый полярный маяк, привет чайке!"
        await engine.respond(UID, THEME)
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert prompt.count(STORY) == 1
        await engine.respond(UID, "И снова полярный маяк погас")
        assert STORY not in model.chat.await_args.kwargs["system_prompt"]
        assert STORY in str(
            await service.context(
                UID, "Помнишь полярный маяк?", ordinary=True, recent_replies=(STORY,)
            )
        )

    asyncio.run(run())
