"""Сверка собственного интереса сохраняет пересмотр без обязательной смены позиции."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from openai.types.chat import ChatCompletionMessage
from test_deepseek_service import _create_response, _create_service
from test_response_engine import _create_engine

from protogen_delta.core.delta_notes import notes_review, notes_scope
from protogen_delta.core.recall_evidence import RecallEvidence, recall_scope
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.tools import ToolExecutor, default_registry

QUESTION = "В грибах тебе интереснее свечение или симбиоз и почему?"


@pytest.mark.parametrize("decision", ["keep", "revise"])
def test_real_tool_round_preserves_choice_and_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, decision: str
) -> None:
    async def run() -> None:
        notes = DeltaNotesService(DeltaNotesRepository(tmp_path), clock=lambda: 200)
        note = await notes.repository.save(
            42,
            "Грибы",
            "Мне интересно свечение грибов.",
            "conversation",
            "",
            100,
            0,
            kind="interest",
            basis="Зацепило свечение.",
        )
        model, _, create, _ = _create_service(monkeypatch)
        model._tools = ToolExecutor(default_registry(delta_notes=notes))
        first = _create_response(None)
        first.choices[0].message = ChatCompletionMessage.model_validate(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "review",
                        "type": "function",
                        "function": {
                            "name": "review_delta_interest",
                            "arguments": json.dumps(
                                {
                                    "decision": decision,
                                    "text": "Мне интереснее симбиоз грибов.",
                                    "basis": "Новый довод об обмене ресурсами.",
                                }
                            ),
                        },
                    }
                ],
            }
        )
        final = _create_response("Моя позиция.")
        final.choices[0].message = ChatCompletionMessage(
            role="assistant", content="Моя позиция."
        )
        create.side_effect = [first, final]
        with notes_scope(42, 0, note.id):
            reply = await model.chat(
                "Личность", QUESTION, tool_names={"review_delta_interest"}
            )
        assert notes_review.get() is None
        assert reply == "Моя позиция."
        assert (
            create.await_args_list[0].kwargs["tool_choice"]["function"]["name"]
            == "review_delta_interest"
        )
        restored = DeltaNotesService(DeltaNotesRepository(tmp_path))
        saved = await restored.repository.get(42, note.id)
        assert saved.text == (
            "Мне интереснее симбиоз грибов." if decision == "revise" else note.text
        )
        assert len(saved.history) == int(decision == "revise")
        if decision == "revise":
            assert saved.history[0]["text"] == note.text
            assert "симбиоз" in await restored.context(42, "Чем ты сейчас увлекаешься?")
        assert not await restored.repository.entries(43)

    asyncio.run(run())


def test_engine_selects_review_only_for_related_own_interest(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        service = DeltaNotesService(DeltaNotesRepository(tmp_path))
        engine._delta_notes = service
        note = await service.repository.save(
            42,
            "Грибы",
            "Интересно свечение грибов.",
            "conversation",
            "",
            100,
            0,
            kind="interest",
        )
        for user, message, enabled in [
            (42, QUESTION, True),
            (43, QUESTION, False),
            (42, "Привет!", False),
            (42, "Какой чай тебе интереснее?", False),
            (42, "Помнишь, мы обсуждали грибы?", False),
        ]:

            async def chat(**kwargs: Any) -> str:
                assert bool(notes_review.get()) == enabled
                assert ("review_delta_interest" in set(kwargs["tool_names"])) == enabled
                return "Ответ"

            model.chat.side_effect = chat
            assert await engine.respond(user, message) == "Ответ"
        await service.repository.set_hidden(42, note.id, True)
        assert await service.interest_review_id(42, QUESTION) is None
        assert await service.interest_review_id(42, "«" + QUESTION + "»") is None

    asyncio.run(run())


def test_stale_review_and_recall_cannot_restore_a_note(tmp_path: Path) -> None:
    async def run() -> None:
        service = DeltaNotesService(DeltaNotesRepository(tmp_path))
        note = await service.repository.save(
            42, "Грибы", "Свечение грибов", "conversation", "", 1, 0, kind="interest"
        )
        with notes_scope(42, 0, note.id):
            with recall_scope(RecallEvidence(42, "Помнишь грибы?")):
                assert await service.interest_review_id(42, QUESTION) is None
                with pytest.raises(ValueError):
                    await service.review_tool({"decision": "revise"})
            await service.repository.delete(42, note.id)
            with pytest.raises(ValueError):
                await service.review_tool(
                    {"decision": "revise", "text": "Симбиоз", "basis": "Новый довод"}
                )
        assert not await service.repository.entries(42)

    asyncio.run(run())


def test_dislike_alone_cannot_overwrite_own_interest(tmp_path: Path) -> None:
    async def run() -> None:
        service = DeltaNotesService(DeltaNotesRepository(tmp_path))
        note = await service.repository.save(
            42,
            "Грибы",
            "Интересно свечение грибов.",
            "conversation",
            "",
            1,
            0,
            kind="interest",
        )
        args = {
            "decision": "revise",
            "text": "Теперь интереснее симбиоз грибов.",
            "basis": "Собеседнику стало скучно.",
        }
        for message in (
            "Светящиеся грибы мне кажутся скучными. Тебе в грибах интереснее другое?",
            "Я сам не люблю светящиеся грибы, скукота. А тебе в грибах что интереснее всего?",
            "Мне это не зашло. Скукота! А тебе что интереснее в грибах?",
        ):
            with notes_scope(42, 0, note.id, message):
                result = await service.review_tool(args)
            assert not result["saved"] and result["decision"] == "keep"
            assert (await service.repository.get(42, note.id)) == note
        with notes_scope(
            42,
            0,
            note.id,
            "Мне кажется скучным свечение, потому что я хочу понять обмен с деревом.",
        ):
            result = await service.review_tool(
                args | {"basis": "Новый вопрос об обмене."}
            )
        assert result["saved"]
        assert result["note"]["history"][0]["text"] == note.text

    asyncio.run(run())
