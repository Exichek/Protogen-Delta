"""Сроки, источники просьб и независимость характера в обычных диалогах и сценах."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_original_habits import response
from test_response_engine import _create_engine

from protogen_delta.core.habit_feedback import Feedback, Review
from protogen_delta.core.original_habits import INTERVAL, HabitIdea
from protogen_delta.core.relationship_habits import Habits
from protogen_delta.core.reply_capture import ReplySource, current_reply_sources
from protogen_delta.core.teasing import teasing_rule
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.interaction_classification import InteractionClassifier
from protogen_delta.services.relationship import relationship_view

BLOCK = "Не добавляй адресный подкол"
TEASE = "Дельта дразнит собеседника за любовь к кофе."
JOKE = "Дельта шутит про победу кофе над понедельником."


@pytest.mark.parametrize(
    "text",
    [
        "Не подкалывай меня, пожалуйста.",
        "Пожалуйста, не подкалывай меня :)",
        "А можешь не подкалывать меня?",
        "Без подколов, ладно?",
        "Мне неприятны твои подколы",
        "Не подкалывай меня, поговорим о другом",
        "Дельта, хватит меня подкалывать :3",
        "Мне неприятно, когда ты меня подкалываешь",
        "Я же сказал, не подкалывай меня",
        "Пока без подколов",
        "Блин, да не подкалывай меня",
        "Не шути надо мной",
    ],
)
def test_direct_requests(text: str) -> None:
    assert teasing_rule(text) == "until_allowed"


@pytest.mark.parametrize(
    "text",
    [
        "Он сказал, не подкалывай меня",
        "Я не говорил без подколов",
        "Это не значит что надо без подколов",
        "Переведи: «Давай без подколов»",
        "Если я скажу, не подкалывай меня",
        "Можно снова подкалывать меня?",
        "Хватит подкалывать моего друга",
        "Я не просил, давай без подколов",
        "Давай снова шутить",
        "Пошути о погоде",
        "В коде написано `без подколов`",
        "*он шепчет* не подкалывай меня",
    ],
)
def test_no_permission_by_guessing(text: str) -> None:
    assert teasing_rule(text) is None


@pytest.mark.parametrize(
    "mood,insult",
    [("angry", "direct"), ("horny", "none"), ("neutral", "none"), ("playful", "none")],
)
def test_explicit_control_survives_classification(mood: str, insult: str) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        engine._interaction_classifier = InteractionClassifier(api, "mood", "insult")
        api.classify_interaction.return_value = response(mood=mood, insult=insult)
        await engine.respond(7, "А можешь не подкалывать меня?")
        assert BLOCK in api.chat.await_args.kwargs["system_prompt"]
        assert not engine._user_states.get(7).relationship.habits.teasing
        assert not engine._user_states.get(7).relationship.resentment
        await engine.respond(7, "Пошути про погоду")
        assert BLOCK in api.chat.await_args.kwargs["system_prompt"]
        await engine.respond(7, "Можешь меня снова подкалывать")
        assert engine._user_states.get(7).relationship.habits.teasing

    asyncio.run(run())


def test_scopes_and_restart(tmp_path: Path) -> None:
    async def run() -> None:
        now = datetime.fromisoformat("2026-12-28T23:59:30+03:00").timestamp()
        engine, _, api, *_ = _create_engine()

        def restore() -> None:
            engine._user_states = UserStateStore(
                wall_clock=lambda: now, persistence=UserStateRepository(tmp_path)
            )

        async def send(text: str, blocked: bool) -> None:
            await engine.respond(7, text)
            assert (BLOCK in api.chat.await_args.kwargs["system_prompt"]) == blocked

        restore()
        await send("Давай без подколов сегодня", True)
        view = relationship_view(engine._user_states.get(7).relationship, now)
        assert "Москве" in str(view["teasing_duration"])
        now += 29
        restore()
        await send("Добрый вечер", True)
        now += 1
        await send("Уже полночь", False)
        await send("Ладно, спорить можно) Только давай без подколов сейчас.", True)
        now += 1799
        await send("Поговорим об играх", True)
        now += 900
        restore()
        await send("Я тут", True)
        now += 1800
        await send("Я вернулся", False)
        await send("Пока без подколов", True)
        await send("Сегодня без подколов", True)
        now += 3 * 86400
        restore()
        await send("Поделись своим мнением", True)
        await send("Подкалывай меня снова", False)
        await send("Сейчас без подколов", True)
        now += 3 * 86400
        restore()
        await send("Что нового?", False)
        await send("Без подколов", True)
        await engine.respond(8, "Привет")
        assert BLOCK not in api.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


def test_scene_does_not_cancel_general_boundary() -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        state = engine._user_states.get(7)
        state.roleplay_active = True
        await engine.respond(7, "В этой сцене без подколов")
        assert BLOCK in api.chat.await_args.kwargs["system_prompt"]
        assert state.relationship.habits.scene_no_teasing
        state.stop_roleplay()
        await engine.respond(7, "Привет")
        assert BLOCK not in api.chat.await_args.kwargs["system_prompt"]
        await engine.respond(7, "Не подкалывай меня, пожалуйста")
        state.roleplay_active = True
        await engine.respond(7, "*машу рукой*")
        assert BLOCK in api.chat.await_args.kwargs["system_prompt"]
        state.stop_roleplay()
        assert not state.relationship.habits.teasing

    asyncio.run(run())


def test_forwarded_text_and_delivery_error() -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        text = "Без подколов"
        token = current_reply_sources.set((ReplySource(text, text, False, False),))
        try:
            await engine.respond(7, text)
        finally:
            current_reply_sources.reset(token)
        assert engine._user_states.get(7).relationship.habits.teasing
        with pytest.raises(OSError):
            await engine.respond_and_deliver(
                7, text, AsyncMock(side_effect=OSError("test"))
            )
        await engine.respond(7, "Как день?")
        assert BLOCK in api.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


@pytest.mark.parametrize(
    "description",
    [
        "Дельта обычно принимает мнение собеседника без возражений.",
        "Дельта без споров соглашается с собеседником.",
        "Дельта высмеивает собеседника за выбор кофе.",
        "Дельта копирует вкусы собеседника при выборе музыки.",
    ],
)
def test_ideas_cannot_replace_character(description: str) -> None:
    assert (
        HabitIdea.parse({"topic": "кофе", "description": description}, ("кофе",))
        is None
    )


def test_revised_and_old_habits_respect_boundary() -> None:
    h = Habits()
    for now in (0, INTERVAL):
        h.originals.observe("Пью кофе", now, None)
    now = 2 * INTERVAL
    item = h.originals.observe("Пью кофе", now, HabitIdea("кофе", JOKE))
    assert item
    h.apply_teasing("until_allowed", now)
    h.react(
        Review(item.id, JOKE, "Кофе победил", "кофе"),
        Feedback("change", HabitIdea("кофе", TEASE)),
        now,
    )
    assert item.description == JOKE
    assert h.permits(JOKE) and not h.permits(TEASE)
    assert not h.permits("Дельта слегка шутит над собеседником за выбор кофе.")
    assert not h.permits("Дельта подтрунивает над собеседником за выбор кофе.")
    assert not Habits.decode('{"teasing":false}').teasing
    h.apply_teasing("allow", now + 1)
    assert h.permits(TEASE)
    assert item.kind == "шутка о ситуации"
    h.react(
        Review(item.id, JOKE, "Кофе победил", "кофе"),
        Feedback("change", HabitIdea("кофе", TEASE)),
        now + 1,
    )
    raw = json.loads(h.encode())
    saved = raw["originals"]["items"][0]
    assert saved.pop("kind") == "адресный подкол"
    restored = Habits.decode(json.dumps(raw))
    assert restored.originals.items[0].kind == "адресный подкол"
    saved["kind"] = "приветствие"
    assert Habits.decode(json.dumps(raw)).originals.items[0].kind == "адресный подкол"
    h.apply_teasing("today", now)
    h.apply_teasing("scene", now)
    h.prune(now + 86400)
    assert h.teasing_duration() == "до конца этой сцены"


@pytest.mark.parametrize("description,allowed", [(JOKE, True), (TEASE, False)])
def test_week_later_habit_is_selective(
    tmp_path: Path, description: str, allowed: bool
) -> None:
    async def run() -> None:
        now = 1700000000

        def store() -> UserStateStore:
            return UserStateStore(
                wall_clock=lambda: now, persistence=UserStateRepository(tmp_path)
            )

        engine, _, api, *_ = _create_engine()
        engine._user_states = store()
        engine._interaction_classifier = InteractionClassifier(api, "mood", "insult")
        api.classify_interaction.return_value = response()
        for m in ["С утра варю кофе", "Захотелось кофе с корицей"]:
            await engine.respond(7, m)
            now += INTERVAL
        api.classify_interaction.return_value = response(
            habit=dict(topic="кофе", description=description)
        )
        await engine.respond(7, "Налил кофе с молоком")
        assert description in api.chat.await_args.kwargs["system_prompt"]
        api.classify_interaction.return_value = response()
        await engine.respond(7, "Без подколов, ладно?")
        now += 7 * 86400
        engine._user_states = store()
        await engine.respond(7, "Снова пью кофе")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert BLOCK in prompt and (description in prompt) == allowed
        await engine.respond(7, "Какие у тебя привычки?")
        assert (description in api.chat.await_args.kwargs["system_prompt"]) == allowed
        await engine.respond(8, "Снова пью кофе")
        assert description not in api.chat.await_args.kwargs["system_prompt"]
        assert len(engine._user_states.get(7).relationship.habits.originals.items) == 1

    asyncio.run(run())


def test_different_view_is_not_a_bad_review() -> None:
    review = Review("opinion", "Дельта объясняет свой вкус", "Я выбрал бы прогулку")
    for message in [
        "Не согласен, фильм интереснее",
        "А я бы выбрал кино",
        "Мне больше нравится читать",
    ]:
        assert not Feedback.parse(
            dict(reaction="miss", quote="выбрал", evidence=message), review, message
        )
    message = "Я бы выбрал кино, а вот твоя шутка мне понравилась"
    assert Feedback.parse(
        dict(reaction="like", quote="выбрал", evidence="шутка мне понравилась"),
        review,
        message,
    )
