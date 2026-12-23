"""Проверки самостоятельных реплик и отложенных разговоров без сети."""

import asyncio
from pathlib import Path

import pytest
from test_initiative_followups import NOW
from test_lively_initiative import build

from protogen_delta.core.initiative_followup import extract_followup_plan
from protogen_delta.core.user_state import UserState
from protogen_delta.repositories.initiative_followups import (
    InitiativeFollowupsRepository,
)
from protogen_delta.services.conversation_grounding import opinion_context
from protogen_delta.services.initiative_planner import (
    InitiativePlan,
    unsuitable_initiative,
)
from protogen_delta.services.interaction_state import apply_interaction_effects
from protogen_delta.services.proactive import _ConversationSnapshot
from protogen_delta.services.state_context import build_state_context

TOPIC = "Давай завтра вернёмся к фильму"
DUE = NOW + 86400


@pytest.mark.parametrize(
    "text",
    [
        "«Завтра вернёмся к фильму»",
        "Завтра вернёмся к диагнозу",
        "Завтра вернёмся к проекту?",
        "Завтра вернёмся к фильму, пароль 123",
        "Давай не будем завтра возвращаться к фильму",
    ],
)
def test_no_implicit_consent(text: str) -> None:
    assert extract_followup_plan(text, NOW) is None


@pytest.mark.parametrize(
    "reply,accepted",
    [
        ("Вернёмся к фильму?", True),
        ("Как прошёл экзамен?", False),
        ("Я тут посмотрел фильм. Обсудим?", False),
    ],
)
def test_resume_only_requested_topic(
    tmp_path: Path, reply: str, accepted: bool
) -> None:
    async def run() -> None:
        memories, _, _, _, bot, model, service = build(tmp_path, [DUE], reply)
        await memories.note_user_activity(7, DUE - 10000)
        repo = InitiativeFollowupsRepository(tmp_path)
        await repo.observe(7, (TOPIC,), NOW)
        assert not await repo.due(7, DUE - 1)
        service._followups = repo
        assert await service.run_once() == int(accepted)
        assert bot.send_message.await_count == int(accepted)
        assert (
            model.chat.await_count == 1
            and TOPIC in model.chat.await_args.kwargs["user_message"]
        )
        assert not await repo.due(7, DUE)

    asyncio.run(run())


@pytest.mark.parametrize(
    "cancel",
    [
        "Не возвращайся к фильму",
        "Мы уже обсудили фильм",
        "Не спрашивай о моих планах",
        "",
    ],
)
def test_closure_and_expiry(tmp_path: Path, cancel: str) -> None:
    async def run() -> None:
        memories, *_ = build(tmp_path, [DUE])
        await memories.note_user_activity(7, NOW)
        repo = InitiativeFollowupsRepository(tmp_path)
        await repo.observe(7, (TOPIC,), NOW)
        assert await repo.due(7, DUE)
        if cancel:
            await repo.observe(7, (cancel,), DUE)
        assert not await repo.due(7, DUE if cancel else DUE + 43200)

    asyncio.run(run())


@pytest.mark.parametrize(
    "text",
    [
        "Я вчера гулял по парку.",
        "Ты обещал рассказать, помнишь?",
        "Как настроение? Чем занят?",
        "Ага ага ага",
        "<think>тест",
        "Причина инициативы: пауза",
        "Ты опять грустишь?",
        "Как прошёл экзамен?",
    ],
)
def test_unsupported_messages(text: str) -> None:
    assert unsuitable_initiative(text, InitiativePlan("thought", "", ""))


def test_plan_is_not_proof_of_success() -> None:
    plan = InitiativePlan("followup", "", "", "Завтра у меня экзамен")
    assert unsuitable_initiative("Поздравляю! Как прошёл экзамен?", plan)
    assert unsuitable_initiative("Как собеседование?", plan)
    assert not unsuitable_initiative("Удалось сходить на экзамен?", plan)


def test_tone_without_private_quotes() -> None:
    state = UserState(emotions_updated_at=130)
    apply_interaction_effects(
        state,
        mood="neutral",
        insult_type="none",
        text="Мне грустно из-за сюрприза",
        at=100,
    )
    apply_interaction_effects(
        state, mood="playful", insult_type="none", text="Ха", at=120
    )
    context = " ".join(_ConversationSnapshot.from_state(state).emotion_context)
    assert "сюрприза" not in context and "без дежурного оптимизма" in context
    assert "сюрприза" in " ".join(build_state_context(state))
    assert "лёгкая шутка" in " ".join(build_state_context(state, dialogue_at=1100))


def test_opinion_is_requested_outside_quotes() -> None:
    assert "собственную оценку" in opinion_context("Я же прав?")
    assert not opinion_context("Переведи «Я же прав?»")
