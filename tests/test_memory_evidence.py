"""Синтетические проверки авторства, точных утверждений и повторного открытия SQLite."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.memory_revisions import Revision
from protogen_delta.core.recall_evidence import RecallEvidence, current_recall
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.repositories.dialogue_archive import (
    DialogueArchiveRepository,
    DialogueMessage,
)
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.dialogue_archive import DialogueArchiveService
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.prompt_composer import PromptComposer
from protogen_delta.services.response_engine import ResponseEngine


@pytest.mark.parametrize("with_archive", [False, True])
@pytest.mark.parametrize(("length", "days"), [(30, 1), (100, 7), (100, 8)])
def test_resume(tmp_path: Path, with_archive: bool, length: int, days: int) -> None:
    async def run() -> None:
        cases = json.loads(
            (
                Path(__file__).parents[1] / "scripts/memory_evidence_cases.json"
            ).read_text(encoding="utf-8")
        )
        case = next(c for c in cases if len(c["initial"]["warmup"]) == length)
        now = 1_800_000_000.0

        def start() -> tuple[ResponseEngine, AsyncMock]:
            engine, _, api, *_ = _create_engine()
            engine._user_states = UserStateStore(
                persistence=UserStateRepository(tmp_path), wall_clock=lambda: now
            )
            engine._memory = MemoryService(
                MemoriesRepository(tmp_path),
                clock=lambda: now,
                dialogue_archive=(
                    DialogueArchiveService(
                        DialogueArchiveRepository(tmp_path), frozenset({42}), tmp_path
                    )
                    if with_archive
                    else None
                ),
            )
            return engine, api

        engine, _ = start()
        for i, message in enumerate(case["initial"]["warmup"]):
            answer = await engine.respond(42, message)
            if with_archive:
                assert engine._memory and engine._memory.dialogue_archive
                await engine._memory.dialogue_archive.repository.save_many(
                    42,
                    [
                        DialogueMessage(f"q{i}", "user", message, now),
                        DialogueMessage(f"a{i}", "assistant", answer, now + 0.1),
                    ],
                )
            now += 60
        now += 86400 * days
        restored, api = start()
        await restored.respond(42, case["steps"][0]["message"])
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert (
            "Не сиреневый, а янтарный." in prompt
            and "Не синий, а бордовый." not in prompt
        )
        assert '"статус": "исправлено"' in prompt
        assert current_recall.get() is None

    asyncio.run(run())


@pytest.mark.parametrize(
    ("question", "source", "answer"),
    [
        ("Помнишь поход?", "Поход длился два дня.", "Поход длился 2 дня."),
        ("Помнишь старт?", "Старт был 02.03.2025.", "Старт был 02.03.2025."),
        ("Помнишь шарф?", "Этот шарф из шерсти.", "Шарф из шерсти."),
        (
            "Помнишь поход?",
            "Отменил поход из-за дождя.",
            "Ты отменил поход из-за дождя.",
        ),
        ("Помнишь маяк?", "Маяк как свечка.", "Ты писал «Маяк как свечка»."),
        ("Помнишь шахматы?", "Мы играли в шахматы.", "Мы играли в шахматы."),
        ("Помнишь карту?", "Ты прислал карту.", "Я прислал карту."),
    ],
)
def test_exact_claim_needs_matching_source(
    question: str, source: str, answer: str
) -> None:
    r = RecallEvidence(42, question)
    r.add(43, "архив", "собеседник", source, 1)
    r.add(42, "заметка", "Дельта", source, 2)
    r.add(42, "недавний ход", "Дельта", source, 3)
    r.add(42, "архив", "собеседник", "Представь, " + source, 4)
    assert r.check(answer) != answer
    r.add(42, "эпизод", "собеседник", source, 5)
    assert r.check(answer) == answer


def test_promise_condition_and_action() -> None:
    r = RecallEvidence(42, "Что ты обещал про карту?")
    claim = "Я обещал показать карту."
    for source in [
        "Покажу карту, если успею.",
        "Покажу фильм. А карта у меня дома.",
        "Покажу карту?",
    ]:
        r.add(42, "архив", "Дельта", source, 1)
    assert r.check(claim) != claim
    r.add(42, "архив", "Дельта", "Завтра покажу карту.", 2)
    assert r.check(claim) == claim
    assert "прислал" not in r.check("Я прислал карту.")
    for reply in [
        "Если бы мы играли три дня, я бы выиграл.",
        "Дождь будто шёл сто лет)",
    ]:
        assert r.check(reply) == reply


def test_revised_detail_replaces_duplicates() -> None:
    r = RecallEvidence(42, "Помнишь поход?")
    original = "Поход длился 3 дня."
    r.add(42, "архив", "собеседник", original, 1, Revision("два дня", 2))
    r.add(42, "эпизод", "собеседник", original, 1)
    assert len(r.relevant()) == 1
    assert "3 дня" not in r.check(original)
    assert r.check("Поход длился два дня.") == "Поход длился два дня."


def test_note_is_not_proof(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        notes = DeltaNotesService(DeltaNotesRepository(tmp_path))
        engine._delta_notes = notes
        await notes.repository.save(
            42, "Поход", "Поход длился 9 дней.", "conversation", "", 1, 0
        )

        async def answer(**kwargs: object) -> str:
            prompt = str(kwargs["system_prompt"])
            assert "9 дней" not in prompt and "мнение Дельты" in prompt
            with pytest.raises(ValueError, match="только для чтения"):
                await notes.save_tool(
                    {"title": "Поход", "text": "Поход длился 9 дней."}
                )
            return "Да, поход помню. Он длился 9 дней."

        api.chat.side_effect = answer
        reply = await engine.respond(42, "Помнишь поход?")
        assert "9 дней" not in reply and "поход помню" in reply
        assert len(await notes.repository.entries(42)) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "message",
    [
        "Пошути про дождь",
        "Представь, что идёт дождь",
        "Помнишь, сколько дней шёл дождь?",
        "Как устроен визор у тебя?",
        "Правда ли что ты весишь 65 кг?",
    ],
)
def test_local_request(message: str) -> None:
    assert not PromptComposer.select_tools(message, allow_web_fallback=True) & {
        "get_weather",
        "web_search",
    }


def test_external_request() -> None:
    assert "get_weather" in PromptComposer.select_tools("Будет ли завтра дождь?")
    assert "web_search" in PromptComposer.select_tools(
        "Поищи в интернете, как устроен визор у тебя?"
    )
    assert "web_search" in PromptComposer.select_tools(
        "Правда ли что Венера горячее Меркурия?"
    )


def test_numbers_stay_in_their_clause() -> None:
    r = RecallEvidence(42, "Помнишь, сколько дней длился поход?")
    r.add(
        42,
        "архив",
        "собеседник",
        "Поход длился 2 дня, а отпуск 9 дней. Ремонт занял 5 дней.",
        1,
    )
    assert r.check("Поход длился два дня.") == "Поход длился два дня."
    for n in (5, 9):
        assert str(n) not in r.check(f"Поход длился {n} дней.")
    r.add(42, "эпизод", "собеседник", "Поход длился 3 дня.", 2)
    assert "два дня" not in r.check("Поход длился два дня.")
    assert "3 дня" not in r.check("Поход длился 3 дня.")


def test_refusal_is_not_a_promise() -> None:
    r = RecallEvidence(42, "Что ты обещал про карту?")
    r.add(42, "архив", "Дельта", "Покажу карту.", 1)
    assert "отправить" not in r.check("Я обещал отправить карту.")
    assert "обещал показать" in r.check("Я обещал показать карту.")


def test_legacy_record_supplies_topic_but_not_proof(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        await repo.remember(42, "topic", "Поход длился 5 дней.", 1)
        engine, _, api, *_ = _create_engine()
        engine._memory = MemoryService(repo)
        api.chat.return_value = "Поход длился 5 дней."
        answer = await engine.respond(42, "Помнишь поход?")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert (
            "без подтверждённого авторства" in prompt
            and "Поход длился 5 дней." in prompt
        )
        assert "5 дней" not in answer

    asyncio.run(run())
