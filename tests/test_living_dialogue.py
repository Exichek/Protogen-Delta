"""Жесты, сохранённый контекст и границы персонального разговора."""

import asyncio
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.delta_notes import notes_scope
from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.repositories.user_facts import FactChange, UserFactsRepository
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.dialogue_quality import conversation_pace
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.prompt_composer import PromptComposer
from protogen_delta.services.user_facts import UserFactsService


@pytest.mark.parametrize(
    "gesture",
    [
        "*тихо обнял*",
        "*осторожно бупнул*",
        "*бупнула тебя в нос*",
        "*бупнул в визор*",
        "*обняла*",
        "*прижался к тебе*",
        "*чешу за ухом*",
        "*улыбнулся*",
        "*вздохнул*",
        "*обнял и уткнулся носом в шерсть*",
    ],
)
def test_gesture_respects_mode(gesture: str) -> None:
    engine, _, model, *_ = _create_engine()

    async def run() -> None:
        await engine.respond(42, gesture)
        assert not engine._user_states.get(42).roleplay_active
        assert "Короткий контакт" in model.chat.await_args.kwargs["system_prompt"]
        await engine.respond(42, "*обнял и достал меч*")
        assert engine._user_states.get(42).roleplay_active
        await engine.respond(42, gesture)
        assert engine._user_states.get(42).roleplay_active
        await engine.respond(42, "Стоп РП, как дела?")
        assert not engine._user_states.get(42).roleplay_active

    asyncio.run(run())


def test_ordinary_tone_does_not_remove_personality() -> None:
    engine, _, model, _, mood, _ = _create_engine()
    mood.classify.return_value = "horny"

    async def run() -> None:
        await engine.respond(42, "Какие игры ты любишь?")
        assert "последствия выбора" in model.chat.await_args.kwargs["system_prompt"]
        await engine.respond(42, "Просто выслушай, чёт умаялся")
        assert "важнее выслушать" in model.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


def test_pace_follows_current_request() -> None:
    history = [ConversationTurn("Ой", "Что?"), ConversationTurn("Ладно", "Рассказать?")]
    assert not conversation_pace("ага", history)
    assert not conversation_pace("Теперь подробно объясни, как работает поиск", history)
    assert "Подхвати новость" in conversation_pace("Ура, наконец получилось!", history)
    assert "Быстрая переписка" in conversation_pace("вот это поворот)", history)
    assert "короткого отклика" in conversation_pace("Спасибо)", [])


def test_history_preserves_corrections_near_the_boundary() -> None:
    turns = [
        ConversationTurn(
            f"юзер{n} " + "ж" * 420 + f" итог{n}", f"ответ{n} " + "ы" * 430
        )
        for n in range(8)
    ]
    selected = PromptComposer.compact_history(turns)
    assert len(selected.summary) <= 2000
    assert all(
        f"юзер{i}" in selected.summary and f"итог{i}" in selected.summary
        for i in range(4)
    )
    turns[3] = replace(turns[3], context_closed=True)
    limited = PromptComposer.compact_history(turns, history_chars=1000)
    assert "итог6" in limited.summary and "юзер3" not in limited.summary
    assert len(limited.recent) == 1


def test_personal_creative_threads_expire_and_cancel(tmp_path: Path) -> None:
    now = [1000.0]

    def memory() -> MemoryService:
        return MemoryService(MemoriesRepository(tmp_path), clock=lambda: now[0])

    async def run() -> None:
        m = memory()
        for text in [
            "«Завтра дорисую уши»",
            "Может, завтра нарисую уши",
            "Не буду рисовать уши",
            "Он сказал, что дорисую уши",
        ]:
            await m.thread_context(42, text)
        assert not await m.thread_context(42, "Ну как?", has_image=True)
        await m.thread_context(42, "Завтра дорисую тебе уши и скину")
        m = memory()
        assert "ушей" in await m.thread_context(42, "Ну как?", has_image=True)
        assert not await m.thread_context(43, "Ну как?")
        assert not await m.thread_context(42, "Как прошёл день?")
        await m.thread_context(42, "Вечером покажу анимацию")
        assert not await m.thread_context(42, "Ну как?")
        await m.thread_context(42, "Анимацию отменил")
        assert "ушей" in await m.thread_context(42, "Ну как?")
        await m.thread_context(42, "Передумал")
        assert not await m.thread_context(42, "Ну как?")
        await m.thread_context(42, "Давай завтра вернёмся к твоей мордочке")
        assert "визора" in await m.thread_context(42, "На чём мы остановились?")
        now[0] += 7 * 86400
        assert not await m.thread_context(42, "На чём мы остановились?")

    asyncio.run(run())


def test_notes_relevance_forgetting_and_isolation(tmp_path: Path) -> None:
    repo = DeltaNotesRepository(tmp_path)
    notes = DeltaNotesService(repo)
    facts = UserFactsRepository(tmp_path)
    episodes = MemoriesRepository(tmp_path)
    memory = MemoryService(
        episodes, facts=UserFactsService(facts, AsyncMock()), notebook=repo
    )

    async def run() -> None:
        await episodes.remember(42, "topic", "Починил велик", 1)
        await episodes.remember(43, "topic", "Чужой велосипед", 1)
        assert [x.text for x in await episodes.search(42, "велосипед")] == [
            "Починил велик"
        ]
        for i, s in enumerate(
            ["Визор с зигзагом", "Проверить скорость", "План обзора"]
        ):
            await repo.save(42, "Идея", s, "conversation", "", i, 0)
        assert "зигзагом" in await notes.context(42, "Расскажи о визоре")
        assert not await notes.context(42, "Привет")
        await facts.apply(
            42, [FactChange("city", "add", "Тестоград", "Я живу в Тестограде")], 1
        )
        old = await repo.save(
            42, "Место", "Парки в Тестограде", "conversation", "", 4, 0
        )
        await repo.save(43, "Место", "Парки в Тестограде", "conversation", "", 4, 0)
        await memory.forget_facts(42, "city")
        assert "Тестоград" not in await notes.context(42, "Что ты себе записал?")
        assert "Тестоград" in await notes.context(43, "Что ты себе записал?")
        assert (await notes.catalog(42))["entries"][0]["hidden"]
        with notes_scope(42):
            assert not (await notes.list_tool({"query": "Парки"}))["entries"]
            with pytest.raises(ValueError):
                await notes.read_tool({"id": old.id})
        with pytest.raises(ValueError):
            await repo.save(42, "Место", "Старый ответ", "conversation", "", 5, 0)
        assert "зигзагом" in await notes.context(42, "визор")
        await repo.set_hidden(42, old.id, False)
        assert (await repo.get(42, old.id)).text == old.text

    asyncio.run(run())


def test_tone_recovers_after_repair_and_acknowledges_result() -> None:
    from protogen_delta.services.state_context import build_state_context

    engine, *_ = _create_engine()
    state = engine._user_states.get(42)
    observe = state.emotions.memory.observe
    observe(("conflict",), 1, creator=False)
    observe(("repair",), 2, creator=False)
    assert "примирение" in " ".join(build_state_context(state, dialogue_at=3))
    observe(("worry",), 5, creator=False)
    observe(("progress",), 6, creator=False)
    assert "раздели облегчение" in " ".join(build_state_context(state, dialogue_at=7))
    assert "раздели облегчение" not in " ".join(
        build_state_context(state, dialogue_at=9000)
    )


def test_real_engine_uses_only_own_creative_thread(tmp_path: Path) -> None:
    engine, _, model, *_ = _create_engine()
    engine._memory = MemoryService(MemoriesRepository(tmp_path))

    async def run() -> None:
        await engine.respond(42, "Завтра дорисую тебе уши и скину")
        await engine.respond(42, "Ну как?")
        assert "рисунок ушей" in model.chat.await_args.kwargs["system_prompt"]
        await engine.respond(43, "Ну как?")
        assert "рисунок ушей" not in model.chat.await_args.kwargs["system_prompt"]
        await engine.respond(42, "А я передумал насчёт ушей")
        await engine.respond(42, "Ну как?")
        assert (
            "Возможная связь с недавним планом"
            not in model.chat.await_args.kwargs["system_prompt"]
        )

    asyncio.run(run())


def test_booping_does_not_hide_a_scene_action() -> None:
    engine, *_ = _create_engine()

    async def run() -> None:
        await engine.respond(42, "*осторожно бупнул и достал меч*")
        assert engine._user_states.get(42).roleplay_active

    asyncio.run(run())
