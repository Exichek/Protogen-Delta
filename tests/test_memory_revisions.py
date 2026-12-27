"""Восстановление поправок из оставшихся источников без генерации сводки моделью."""

import asyncio
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.memory_revisions import recall_topic, revision_note
from protogen_delta.repositories.dialogue_archive import (
    DialogueArchiveRepository,
    DialogueMessage,
)
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.services.dialogue_archive import (
    DialogueArchiveService,
    current_archive_message,
)
from protogen_delta.services.memory import MemoryService

_ASK = "Помнишь, какой шарф я выбрал?"
_FIRST = "Хочу зелёный шарф для рисунка."
_NEXT = "Нет, не зелёный, а синий."
_FINAL = "Не синий, а янтарный."
_RETURN = "Вернёмся к шарфу. Теперь хочу белый."


async def _seed(path: Path, messages: list[str], *, archive: bool) -> MemoryService:
    repo = DialogueArchiveRepository(path) if archive else None
    ep = MemoriesRepository(path)
    for i, text in enumerate(messages):
        at = 1700000000 + i * 30 + (86400 if text == _RETURN else 0)
        if repo:
            await repo.save(42, DialogueMessage(f"q{i}", "user", text, at))
            await repo.save(42, DialogueMessage(f"a{i}", "assistant", "Ладно)", at + 1))
        await ep.remember(42, "topic", text, at, ordinary=True)
    return MemoryService(
        MemoriesRepository(path),
        dialogue_archive=(
            DialogueArchiveService(
                DialogueArchiveRepository(path), frozenset({42}), path
            )
            if archive
            else None
        ),
    )


@pytest.mark.parametrize("archive", [False, True])
@pytest.mark.parametrize("reopen", [False, True])
def test_long_revision_and_return_reach_model(
    tmp_path: Path, archive: bool, reopen: bool
) -> None:
    async def run() -> None:
        texts = [
            _FIRST,
            _NEXT,
            _FINAL,
            "Тему закрыли.",
            "Выбрал синий рюкзак.",
            "Не синий, а красный.",
        ]
        texts += [f"Музыка номер {i}" for i in range(12)]
        if reopen:
            texts.append(_RETURN)
        memory = await _seed(tmp_path, texts, archive=archive)
        engine, _, model, *_ = _create_engine()
        engine._memory = memory
        await engine.respond(42, _ASK)
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert prompt.count(_FINAL) == 1 and _NEXT in prompt
        assert "2023-11-14 22:14:20 UTC" in prompt
        assert "Возможная отмена" in prompt and "Тему закрыли." in prompt
        assert ("снова открыл тему" in prompt) is reopen
        assert (_RETURN in prompt) is reopen
        assert (
            "Выбрал синий рюкзак." not in prompt
            and "Не синий, а красный." not in prompt
        )
        assert model.chat.await_count == 1

    asyncio.run(run())


@pytest.mark.parametrize("archive", [False, True])
def test_broken_chain_cannot_recover_deleted_revision(
    tmp_path: Path, archive: bool
) -> None:
    async def run() -> None:
        memory = await _seed(tmp_path, [_FIRST, _NEXT, _FINAL], archive=archive)

        async def context() -> str:
            if memory.dialogue_archive:
                return " ".join(
                    await memory.dialogue_archive.context(42, _ASK, trace_changes=True)
                )
            return " ".join(await memory.context(42, _ASK, ordinary=True))

        assert _FINAL in await context()
        if memory.dialogue_archive:
            token = current_archive_message.set("q1")
            try:
                assert _FINAL not in await context()
            finally:
                current_archive_message.reset(token)
            await memory.dialogue_archive.forget_sources(42, (_NEXT,))
        else:
            await MemoriesRepository(tmp_path).forget_sources(42, (_NEXT,))
        result = await context()
        assert _FINAL not in result and _NEXT not in result and _FIRST in result

    asyncio.run(run())


def test_episodes_do_not_cross_hidden_messages_or_users(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        await repo.remember(42, "topic", _FIRST, 0, ordinary=True)
        await repo.remember(43, "topic", _NEXT, 1, ordinary=True)
        await repo.remember(42, "topic", "Вложение", 2)
        await repo.remember(42, "topic", _NEXT, 3, ordinary=True)
        memory = MemoryService(repo)
        assert _NEXT not in " ".join(await memory.context(42, _ASK, ordinary=True))
        await repo.remember(42, "topic", _FIRST, 5, ordinary=True)
        await repo.remember(42, "topic", _NEXT, 606, ordinary=True)
        assert _NEXT not in " ".join(await memory.context(42, _ASK, ordinary=True))
        await repo.remember(42, "topic", _NEXT, 6, ordinary=True)
        assert _NEXT in " ".join(await memory.context(42, _ASK, ordinary=True))
        assert _NEXT not in " ".join(
            await memory.context(42, _ASK, ordinary=True, trace_changes=False)
        )
        assert not await memory.context(44, _ASK, ordinary=True)

    asyncio.run(run())


def test_revision_stops_at_stale_value_or_topic_switch() -> None:
    assert not recall_topic("«Помнишь шарф?»")
    assert not recall_topic("Помнишь, что я выбрал?")
    for text in [
        "Не зелёный, а белый.",
        "Сменим тему.",
        "Не синий, а пароль.",
        "Не синий, а розовый?",
    ]:
        note = revision_note("шарф", _FIRST, [(_NEXT, 1), (text, 2), (_FINAL, 3)])
        assert _NEXT in note and text not in note and _FINAL not in note
    assert not revision_note("шарф", _FIRST, [(_NEXT, 1)], user=False)
    assert not revision_note("шарф", _FIRST, [("Отмена?", 1)])
    assert not revision_note("шарф", "«Зелёный шарф»", [(_NEXT, 1)])
