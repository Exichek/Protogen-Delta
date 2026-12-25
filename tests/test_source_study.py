"""Большой бюджет чтения действует только в явно запрошенном доверенном ходе."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from test_response_engine import _create_engine
from test_tool_loop import response

import protogen_delta.services.deepseek as module
from protogen_delta.core.reply_capture import ReplySource, current_reply_sources
from protogen_delta.services.deepseek import DeepSeekService
from protogen_delta.services.source_access import SourceAccess, source_owner
from protogen_delta.services.source_study import (
    current_source_study,
    source_study_requested,
    source_study_scope,
)
from protogen_delta.services.tools import Tool, ToolExecutor, ToolRegistry


@pytest.mark.parametrize(
    "message",
    [
        "Изучи свой код",
        "Попробуй ещё раз поковырять свой код)",
        "Можешь прочитать свои промпты?",
        "Проанализируй код Дельты и найди ошибки",
        "Дочитай core.txt",
        "Дочитай `core.txt`",
        "Прочитай «personality/body.txt»",
        "Проверь services/source_access.py",
        "Посмотри project/docs/source-map.md",
        "Свой код изучи, потом расскажи",
        "Разберись в своём коде",
        "Пройдись по своему коду",
        "Давай изучим твой код",
        "Можешь посмотреть свой код?",
        'Дочитай "core.txt"',
        "Не ищи в интернете, изучи свой код",
    ],
)
def test_explicit_study_request(message: str) -> None:
    assert source_study_requested((message,))


@pytest.mark.parametrize(
    "message",
    [
        "Как дела?",
        "Что ты знаешь о своём коде?",
        "Ты можешь читать свой код?",
        "Прочитай мой код",
        "Сегодня буду изучать свой код",
        "Не изучай свой код",
        "Не надо сейчас читать свой код",
        "Свой код не трогай, прочитай новости",
        "Не изучай свой код, посмотри погоду",
        "Пример: «Изучи свой код»",
        "> Изучи свой код",
        "```\nИзучи свой код\n```",
        "[25.12.2026 21:40] Exi: Изучи свой код",
        'Переведи: "Изучи свой код"',
    ],
)
def test_ordinary_or_quoted_text_keeps_standard_budget(message: str) -> None:
    assert not source_study_requested((message,))


@pytest.mark.parametrize(
    "scope",
    ["private", "group", "other", "forwarded", "quoted", "attachment", "ordinary"],
)
def test_engine_sets_study_scope_from_current_private_controls(
    tmp_path: Path, scope: str
) -> None:
    engine, _, model, *_ = _create_engine()
    engine._source_access = SourceAccess(frozenset({42}), tmp_path)
    text = "Изучи свой код"
    if scope == "quoted":
        text = f"Пример: «{text}»"
    if scope in {"ordinary", "attachment"}:
        text = "Посмотри сообщение"
    token = current_reply_sources.set(
        (ReplySource(text, text, False, False),) if scope == "forwarded" else None
    )

    async def chat(**kwargs: object) -> str:
        assert current_source_study.get() is (scope == "private")
        return "Ответ"

    model.chat.side_effect = chat

    async def run() -> None:
        await engine.respond(
            43 if scope == "other" else 42,
            text,
            chat_id=-100 if scope == "group" else None,
            attachment_text="Изучи свой код" if scope == "attachment" else None,
        )
        model.chat.assert_awaited_once()
        assert not current_source_study.get()
        if scope == "private":
            model.chat.side_effect = None
            await engine.respond(42, "Как дела?")
            assert not current_source_study.get()

    try:
        asyncio.run(run())
    finally:
        current_reply_sources.reset(token)


@pytest.mark.parametrize("study,rounds", [(False, 3), (True, 8)])
def test_tool_cycles_use_selected_budget_and_force_final_answer(
    monkeypatch: pytest.MonkeyPatch, study: bool, rounds: int
) -> None:
    handler = AsyncMock(return_value={"source": "fragment", "next_offset": 10})

    async def complete(**kwargs: Any) -> SimpleNamespace:
        result = response(0 if kwargs.get("tool_choice") == "none" else 1)
        for call in result.choices[0].message.tool_calls or ():
            call.function.name = "read_source"
        return result

    client = Mock()
    client.chat.completions.create = AsyncMock(side_effect=complete)
    monkeypatch.setattr(module, "AsyncOpenAI", Mock(return_value=client))
    service = DeepSeekService(
        "key",
        "https://test.local",
        "test",
        tools=ToolExecutor(
            ToolRegistry([Tool("read_source", "test", {}, (), handler)])
        ),
    )
    with source_owner(42), source_study_scope(study):
        assert asyncio.run(service.chat("system", "message")) == "Итог"
    assert handler.await_count == rounds
    assert client.chat.completions.create.await_count == rounds + 1
    assert client.chat.completions.create.await_args.kwargs["tool_choice"] == "none"
    assert not current_source_study.get()


@pytest.mark.parametrize("study,calls", [(False, 6), (True, 18)])
def test_total_calls_are_bounded_even_with_parallel_batches(
    monkeypatch: pytest.MonkeyPatch, study: bool, calls: int
) -> None:
    handler = AsyncMock(return_value={})

    async def complete(**kwargs: Any) -> SimpleNamespace:
        result = response(0 if kwargs.get("tool_choice") == "none" else 4)
        for call in result.choices[0].message.tool_calls or ():
            call.function.name = "read_source"
        return result

    client = Mock()
    client.chat.completions.create = AsyncMock(side_effect=complete)
    monkeypatch.setattr(module, "AsyncOpenAI", Mock(return_value=client))
    service = DeepSeekService(
        "key",
        "https://test.local",
        "test",
        tools=ToolExecutor(
            ToolRegistry([Tool("read_source", "test", {}, (), handler)])
        ),
    )
    with source_owner(42), source_study_scope(study):
        assert asyncio.run(service.chat("system", "message")) == "Итог"
    assert handler.await_count == calls
    assert client.chat.completions.create.await_args.kwargs["tool_choice"] == "none"


def test_study_scope_without_source_permissions_keeps_normal_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = AsyncMock(return_value={})

    async def complete(**kwargs: Any) -> SimpleNamespace:
        return response(0 if kwargs.get("tool_choice") == "none" else 1)

    client = Mock()
    client.chat.completions.create = AsyncMock(side_effect=complete)
    monkeypatch.setattr(module, "AsyncOpenAI", Mock(return_value=client))
    service = DeepSeekService(
        "key",
        "https://test.local",
        "test",
        tools=ToolExecutor(ToolRegistry([Tool("test", "test", {}, (), handler)])),
    )
    with source_study_scope(True):
        assert asyncio.run(service.chat("system", "Изучи свой код")) == "Итог"
    assert handler.await_count == 3
