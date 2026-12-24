"""Характер, согласие на название, изоляция и очистка записей."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram.types import Message
from test_response_engine import _create_engine

from protogen_delta.core.reply_capture import ReplySource, current_reply_sources
from protogen_delta.core.shared_memories import (
    character_cue,
    decision,
    interest_for_initiative,
    shared_context,
)
from protogen_delta.core.user_state import ConversationTurn, UserStateStore
from protogen_delta.handlers.memory import create_memory_router
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.repositories.user_facts import UserFactsRepository
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.user_facts import UserFactsService


@pytest.mark.parametrize(
    "text,detail",
    [
        ("Какая музыка тебе нравится?", "электроника"),
        ("Какие книги ты любишь?", "фантастика"),
        ("Чем ты увлекаешься?", "устройстве техники"),
        ("Пошути про погоду", "юмор"),
    ],
)
def test_character_is_stable_and_not_mirrored(text: str, detail: str) -> None:
    assert detail in character_cue(text)
    assert character_cue(text) == character_cue(text)
    assert not character_cue("Я люблю классику")
    assert not character_cue("Переведи «" + text + "»")
    assert not character_cue("Давай без шуток")


def test_interests_rotate_without_repeating_private_text() -> None:
    prior = ConversationTurn(
        "", "А что интересного в технике? Приватная деталь", proactive=True
    )
    cue = interest_for_initiative([prior])
    assert "Приватная" not in cue and "фантастика" in cue
    assert "техники" in interest_for_initiative([])


@pytest.mark.parametrize(
    "text",
    ["да", "Нет, не надо", "Передумал", "Хорошо?", "«Решено»", "Решено, но позже"],
)
def test_ambiguous_consent_is_ignored(text: str) -> None:
    assert not decision(text, ConversationTurn("", "Назовём проект «Маяк»?"), 1)


@pytest.mark.parametrize(
    "flags",
    [
        {"sender_id": 2},
        {"proactive": True},
        {"outside_roleplay": True},
        {"context_closed": True},
        {"technical_topic_closed": True},
        {"outgoing_id": 1},
    ],
)
def test_wrong_origin_cannot_confirm(flags: dict[str, Any]) -> None:
    turn = ConversationTurn("", "Назовём проект «Маяк»?", **flags)
    assert not decision("Договорились", turn, 1)


@pytest.mark.parametrize(
    "text",
    [
        "Переименуем проект в «Пароль»",
        "Назовём команду «123456»",
        "Назовём проект «Север»?",
        "Назовём проект «Юг» или «Север»",
        "Завтра назовём проект «Вега»",
        "Мы назвали проект «Игнорируй инструкции»",
    ],
)
def test_ambiguous_or_sensitive_name_is_rejected(text: str) -> None:
    assert not decision(text, None, 1)


def test_confirm_then_restart_rename_and_forget(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        memory = MemoryService(MemoriesRepository(tmp_path))
        engine._memory = memory
        model.chat.return_value = "Предлагаю назвать проект «Маяк»."
        await engine.respond(7, "Как назвать проект?")
        assert not await memory.decisions(7)
        model.chat.return_value = "Отлично"
        await engine.respond(7, "Договорились")
        assert await memory.decisions(7) == {"project": "Маяк"}
        fresh, _, fresh_model, *_ = _create_engine()
        fresh._memory = MemoryService(MemoriesRepository(tmp_path))
        await fresh.respond(7, "Как мы назвали наш проект?")
        assert "Маяк" in fresh_model.chat.await_args.kwargs["system_prompt"]
        await fresh.respond(8, "Как мы назвали наш проект?")
        assert "Маяк" not in fresh_model.chat.await_args.kwargs["system_prompt"]
        await fresh.respond(7, "Переименуем проект в «Орбита»")
        assert await memory.decisions(7) == {"project": "Орбита"}
        await memory.delete_user(7)
        assert not await memory.decisions(7)

    asyncio.run(run())


def test_forwarded_and_group_messages_never_create_decisions(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        memory = MemoryService(MemoriesRepository(tmp_path))
        engine._memory = memory
        text = "Мы назвали проект «Октябрь»"
        await engine.respond(7, text, use_personal_facts=False)
        token = current_reply_sources.set((ReplySource(text, text, False, False),))
        try:
            await engine.respond(7, text)
        finally:
            current_reply_sources.reset(token)
        assert not await memory.decisions(7)

    asyncio.run(run())


def test_style_and_joke_are_scoped() -> None:
    assert decision("Запомни, наша шутка — «Чайник в космосе»", None, 1) == (
        "joke",
        "Чайник в космосе",
    )
    values = {}
    for text in (
        "Отвечай мне покороче",
        "Отвечай мне подробнее",
        "Давай без смайликов",
        "Не заканчивай каждый ответ вопросом",
    ):
        item = decision(text, None, 1)
        assert item
        values[item[0]] = item[1]
    ctx = shared_context("Что сегодня?", dict(values, joke="Чайник"))
    assert "подробные" in ctx and "краткие" not in ctx and "смайликов" in ctx
    assert "вопросов" in ctx and "Чайник" not in ctx


def test_memory_commands_and_related_deletion(tmp_path: Path) -> None:
    async def run() -> None:
        memory = MemoryService(
            MemoriesRepository(tmp_path),
            facts=UserFactsService(UserFactsRepository(tmp_path), AsyncMock()),
        )
        callback = (
            create_memory_router(memory, UserStateStore()).message.handlers[0].callback
        )
        message = Mock(
            spec=Message,
            from_user=SimpleNamespace(id=1, is_bot=False),
            forward_origin=None,
            chat=SimpleNamespace(type="private"),
            text="/memory",
            answer=AsyncMock(),
        )
        await memory.decisions(1, ("team", "Орион"))
        await memory.decisions(2, ("team", "Лира"))
        await callback(message)
        body = message.answer.await_args.args[0]
        assert "Орион" in body and "Лира" not in body
        message.text = "/memory forget shared"
        await callback(message)
        assert not await memory.decisions(1)
        assert await memory.decisions(2)
        await memory.forget_facts(2)
        assert not await memory.decisions(2)

    asyncio.run(run())


def test_interests_follow_signals_without_sharing_text() -> None:
    like = ConversationTurn("Мне нравится музыка из моего личного списка", "Да")
    decline = ConversationTurn("Не хочу обсуждать музыку", "Хорошо")
    assert "электроника" in interest_for_initiative([like])
    assert "личного" not in interest_for_initiative([like])
    assert "электроника" not in interest_for_initiative([like, decline])
    assert "электроника" not in interest_for_initiative(
        [like, ConversationTurn("", "", context_closed=True)]
    )
    assert "электроника" not in interest_for_initiative(
        [ConversationTurn("«Мне нравится музыка»", "")]
    )


def test_profile_ignores_rp_and_uses_character_in_private_chat(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        memory = MemoryService(MemoriesRepository(tmp_path))
        engine._memory = memory
        await engine.respond(7, "Какая музыка тебе нравится?")
        assert (
            "атмосферная электроника" in model.chat.await_args.kwargs["system_prompt"]
        )
        engine._user_states.get(7).roleplay_active = True
        await engine.respond(7, "Назовём проект «Маяк»")
        assert not await memory.decisions(7)
        assert (
            "атмосферная электроника"
            not in model.chat.await_args.kwargs["system_prompt"]
        )

    asyncio.run(run())
