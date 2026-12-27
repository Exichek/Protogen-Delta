"""Воспоминания за пределами подробной истории. Только синтетическая переписка."""

import asyncio
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.repositories.dialogue_archive import (
    DialogueArchiveRepository,
    DialogueMessage,
)
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.services.dialogue_archive import (
    DialogueArchiveService,
    current_archive_message,
)
from protogen_delta.services.dialogue_quality import promise_evidence
from protogen_delta.services.memory import MemoryService

_SCARF = "Помнишь, какой шарф я выбрал?"
_MAP = "Что ты обещал про карту?"
_CHANGE = "Нет, не зелёный, а тёмно-синий."


async def _history(path: Path) -> DialogueArchiveService:
    repo = DialogueArchiveRepository(path)
    turns = [
        ("Хочу зелёный шарф для рисунка.", "Угу, будет ярко!"),
        (_CHANGE, "Понял)"),
        ("Про путешествие?", "Завтра покажу карту."),
        ("Уже не надо.", "Ладно)"),
        ("Вечером?", "Потом пришлю плейлист."),
        ("А ещё?", "Потом расскажу историю."),
    ] + [("Просто болтаем", "Ага)")] * 12
    messages = []
    for i, (question, answer) in enumerate(turns):
        messages.extend(
            [
                DialogueMessage(f"q{i}", "user", question, 100 + i * 2),
                DialogueMessage(f"a{i}", "assistant", answer, 101 + i * 2),
            ]
        )
    await repo.save_many(42, messages)
    await repo.save(43, DialogueMessage("q1", "user", "Не зелёный, а алый.", 102))
    return DialogueArchiveService(
        DialogueArchiveRepository(path), frozenset({42, 43}), path
    )


def test_restored_context_reaches_model_after_twelve_other_turns(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        archive = await _history(tmp_path)
        engine, _, model, *_ = _create_engine()
        engine._memory = MemoryService(
            MemoriesRepository(tmp_path), dialogue_archive=archive
        )
        await engine.respond(42, _SCARF)
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert (
            "Поправка пользователя" in prompt
            and _CHANGE in prompt
            and "алый" not in prompt
        )
        await engine.respond(42, _MAP)
        prompt = model.chat.await_args.kwargs["system_prompt"]
        assert "Возможная отмена" in prompt and "Уже не надо." in prompt
        assert "не доказательство выполнения" in prompt and "покажу карту" in prompt
        assert "пришлю плейлист" not in prompt and "расскажу историю" not in prompt

    asyncio.run(run())


def test_changes_use_only_current_visible_history(tmp_path: Path) -> None:
    async def run() -> None:
        svc = await _history(tmp_path)
        assert _CHANGE not in " ".join(await svc.context(42, _SCARF))
        assert _CHANGE not in " ".join(
            await svc.context(42, "Шарф", trace_changes=True)
        )
        assert not await svc.context(44, _SCARF, trace_changes=True)
        token = current_archive_message.set("q1")
        try:
            assert _CHANGE not in " ".join(
                await svc.context(42, _SCARF, trace_changes=True)
            )
        finally:
            current_archive_message.reset(token)
        await svc.forget_sources(42, (_CHANGE,))
        assert _CHANGE not in " ".join(
            await svc.context(42, _SCARF, trace_changes=True)
        )
        await svc.delete_user(42)
        assert not await svc.context(42, _MAP, trace_changes=True)
        assert not await promise_evidence(svc.repository, 42, _MAP)

    asyncio.run(run())


@pytest.mark.parametrize(
    ("reply", "gap"),
    [
        ("Не зелёный, а белый?", 1),
        ("Не красный, а белый.", 1),
        ("«Не зелёный, а белый»", 1),
        ("Не зелёный, а пароль.", 1),
        ("Не зелёный, а белый.", 601),
    ],
)
def test_unrelated_or_unsafe_change_is_not_added(
    tmp_path: Path, reply: str, gap: int
) -> None:
    async def run() -> None:
        repo = DialogueArchiveRepository(tmp_path)
        await repo.save(42, DialogueMessage("q", "user", "Зелёный шарф", 1))
        await repo.save(42, DialogueMessage("a", "assistant", "Ладно", 1))
        await repo.save(42, DialogueMessage("r", "user", reply, 1 + gap))
        svc = DialogueArchiveService(repo, frozenset({42}), tmp_path)
        assert reply not in " ".join(await svc.context(42, _SCARF, trace_changes=True))

    asyncio.run(run())


def test_promises_are_filtered_by_sentence_and_author(tmp_path: Path) -> None:
    async def run() -> None:
        repo = DialogueArchiveRepository(tmp_path)
        for i, text in enumerate(
            (
                "Покажу карту?",
                "Расскажу историю. Люблю карту.",
                "Я уже показал карту.",
                "«Покажу карту»",
            )
        ):
            await repo.save(42, DialogueMessage(str(i), "assistant", text, i + 1))
        await repo.save(42, DialogueMessage("u", "user", "Покажу карту.", 6))
        assert not await promise_evidence(repo, 42, _MAP)
        await repo.save(
            42,
            DialogueMessage("a", "assistant", "Покажу пример. Потом пришлю карту.", 7),
        )
        evidence = await promise_evidence(repo, 42, _MAP)
        assert "пришлю карту" in evidence and "пример" not in evidence
        assert not await promise_evidence(repo, 42, "Что я обещал про карту?")
        assert "пришлю карту" in await promise_evidence(
            repo, 42, "Что ты обещал прислать про карту?"
        )
        assert not await promise_evidence(repo, 42, "«Что ты обещал про карту?»")

    asyncio.run(run())
