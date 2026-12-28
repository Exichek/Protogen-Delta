"""Параллельные дела, прямой ответ Telegram и перенос старой базы без реальных сообщений."""

import asyncio
import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from test_input_batches import Harness, message
from test_long_dialogue import _history
from test_response_engine import _create_engine

from protogen_delta.core.conversation_threads import CLARIFY, TTL, thread_change
from protogen_delta.core.initiative_followup import extract_followup_plan
from protogen_delta.handlers.text import create_text_router
from protogen_delta.repositories.initiative_followups import (
    InitiativeFollowupsRepository,
)
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.services.initiative_planner import (
    InitiativePlan,
    unsuitable_initiative,
)
from protogen_delta.services.memory import MemoryService

NOW = 1700000000.0
PHYS = "У меня завтра экзамен по физике"
CHEM = "У меня завтра экзамен по химии"
BOOK = "Вернёмся завтра к книге"
FILM = "Вернёмся завтра к фильму"
NAMES = ["Белая ночь", "Белая река", "Тихая ночь"]


def restore(path: Path) -> MemoryService:
    return MemoryService(
        MemoriesRepository(path),
        followups=InitiativeFollowupsRepository(path),
        clock=lambda: NOW,
    )


def pending(path: Path, user: int = 42) -> dict[str, tuple[int, str, int]]:
    with closing(sqlite3.connect(path / "memories.db")) as db:
        return {
            key: (uid, day, muted)
            for key, uid, day, muted in db.execute(
                "SELECT topic,id,event_day,muted FROM initiative_followups "
                "WHERE user_id=? AND closed_at=0 AND selected_at=0",
                (user,),
            )
        }


@pytest.mark.parametrize("archive", [False, True])
def test_seven_independent_topics(tmp_path: Path, archive: bool) -> None:
    async def run() -> None:
        memory = restore(tmp_path)
        history = await _history(tmp_path) if archive else None

        async def send(text: str) -> str:
            engine, _, api, *_ = _create_engine()
            m = restore(tmp_path)
            m.dialogue_archive = history
            engine._memory = m
            await engine.respond(42, text)
            assert not pending(tmp_path, 43)
            assert not await m.thread_context(43, "На чём мы остановились?")
            return str(api.chat.await_args.kwargs["system_prompt"])

        async def active(names: list[str], plans: int) -> None:
            assert len(
                await MemoriesRepository(tmp_path).conversation_threads(42, NOW, None)
            ) == len(names)
            assert len(pending(tmp_path)) == plans
            for name in NAMES:
                hint = await restore(tmp_path).thread_context(
                    42, "Что там с рисунком " + name.lower() + "?"
                )
                assert bool(hint) == (name in names)
                if hint:
                    assert name in hint

        for i, name in enumerate(NAMES):
            await send("Завтра покажу рисунок «" + name + "»")
            await active(NAMES[: i + 1], 0)
        for i, original in enumerate([PHYS, CHEM, BOOK, FILM]):
            await send(original)
            await active(NAMES, i + 1)
        assert CLARIFY in await send("Рисунок уже прислал")
        assert CLARIFY in await send("Экзамен отменили")
        await active(NAMES, 4)
        await send("Рисунок орбита уже прислал")
        await send("Я ещё не закончил экзамен по химии")
        await send("Я не закончил рисунок Белая ночь")
        await active(NAMES, 4)
        await send("Рисунок белая ночь готов")
        await active(NAMES[1:], 4)
        await send("Я закончил рисунок «Тихая ночь»")
        await active(NAMES[1:2], 4)
        await send("Снова покажу рисунок Белая ночь")
        await active(NAMES[:2], 4)
        await send("Рисунок Белая река перенесли на послезавтра")
        assert "2023-11-17" in await memory.thread_context(
            42, "Что там с рисунком Белая река?"
        )
        before = pending(tmp_path)
        await send("Экзамен по физике перенесли на послезавтра")
        after = pending(tmp_path)
        assert after["exam@физике"] == (before["exam@физике"][0], "2023-11-17", 0)
        assert after["exam@химии"] == before["exam@химии"]
        await send("Не спрашивай про экзамен по химии")
        assert pending(tmp_path)["exam@химии"][2] == 1
        assert "Сам не спрашивай об этом" in await send("Когда экзамен по химии?")
        await send("Мы уже обсудили книгу")
        await active(NAMES[:2], 3)
        await send("Экзамен по химии я сдал")
        await active(NAMES[:2], 2)
        assert memory.followups
        for source in [FILM, "У меня послезавтра экзамен по физике"]:
            plan = extract_followup_plan(source, NOW)
            assert plan
            due = await memory.followups.due(42, plan.due_at)
            assert due and due.source == source
            assert await memory.followups.select(42, due.id, plan.due_at)
            assert not await InitiativeFollowupsRepository(tmp_path).due(
                42, plan.due_at
            )
        assert not pending(tmp_path)

    asyncio.run(run())


def test_telegram_batch_reply_has_one_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        h = Harness(tmp_path, monkeypatch)
        m = restore(tmp_path)
        h.engine._memory = m
        h.routers(create_text_router(h.engine))
        try:
            a = message(1, "Завтра покажу рисунок Белая ночь")
            b = message(2, "Завтра покажу рисунок Белая река")
            for item in [a, b, message(3, PHYS), message(4, CHEM)]:
                await h.feed(item)
            await h.drain()
            assert len(pending(tmp_path, 123456)) == 2
            assert (
                len(
                    await MemoriesRepository(tmp_path).conversation_threads(
                        123456, NOW, None
                    )
                )
                == 2
            )
            await h.feed(message(5, "Готово", reply_to_message=a))
            await h.drain()
            assert "Белая река" in await m.thread_context(123456, "Ну как?")
            await h.feed(message(6, "Сдал", reply_to_message=message(3, PHYS)))
            await h.drain()
            assert list(pending(tmp_path, 123456)) == ["exam@химии"]
            await h.feed(message(7, "Сдал", reply_to_message=message(8, CHEM, user=9)))
            await h.drain()
            assert list(pending(tmp_path, 123456)) == ["exam@химии"]
        finally:
            await h.close()

    asyncio.run(run())


def test_muting_forgetting_and_resuming(tmp_path: Path) -> None:
    async def run() -> None:
        m = restore(tmp_path)
        await m.observe_followups(
            42,
            ["Завтра у меня экзамены по физике и химии", "Завтра у меня собеседование"],
        )
        assert len(pending(tmp_path)) == 3
        f = m.followups
        plan = extract_followup_plan(PHYS, NOW)
        assert f and plan
        due = await f.due(42, plan.due_at)
        assert due
        await m.observe_followups(42, ["Не надо спрашивать про экзамен по физике"])
        assert not await f.select(42, due.id, plan.due_at)
        await m.observe_followups(42, ["Забудь экзамен по химии"])
        other = await f.due(42, plan.due_at)
        assert other and "собеседование" in other.source
        await m.observe_followups(42, ["Можешь снова спрашивать про экзамен по физике"])
        assert await f.due(42, plan.due_at) == due
        await m.observe_followups(42, ["Забудь все планы"])
        assert not pending(tmp_path)
        for name in NAMES:
            await m.thread_context(42, "Покажу рисунок " + name)
        await m.thread_context(42, "Не спрашивай про рисунок Белая ночь")
        await MemoriesRepository(tmp_path).forget_sources(42, ("Белая река",))
        await m.thread_context(42, "Забудь рисунок Тихая ночь")
        assert not await m.thread_context(42, "Ну как?")
        assert "Сам не спрашивай" in await m.thread_context(
            42, "Что с рисунком Белая ночь?"
        )
        await m.thread_context(42, "Забудь открытые темы")
        assert not await MemoriesRepository(tmp_path).conversation_threads(
            42, NOW, None
        )

    asyncio.run(run())


def test_old_keys_and_used_rows(tmp_path: Path) -> None:
    async def run() -> None:
        mem = MemoriesRepository(tmp_path)
        await mem.note_user_activity(42, NOW)
        old = "thread:art@" + hashlib.sha256("маяк".encode()).hexdigest()[:16]
        await mem.shared_values(42, (old, str(NOW)))
        with closing(sqlite3.connect(tmp_path / "memories.db")) as db, db:
            db.execute(
                "CREATE TABLE initiative_followups(id INTEGER PRIMARY KEY,user_id INTEGER,topic TEXT,"
                "source TEXT,event_day TEXT,due_at REAL,expires_at REAL,selected_at REAL DEFAULT 0,"
                "closed_at REAL DEFAULT 0,UNIQUE(user_id,topic,event_day))"
            )
            for i, source in enumerate([PHYS, BOOK, "Завтра у меня собеседование"]):
                plan = extract_followup_plan(source, NOW)
                assert plan
                db.execute(
                    "INSERT INTO initiative_followups VALUES(?,42,?,?,?,?,?,?,?)",
                    (
                        i + 1,
                        plan.topic,
                        source,
                        plan.event_day,
                        plan.due_at,
                        plan.expires_at,
                        int(i == 0),
                        int(i == 1),
                    ),
                )
        m = restore(tmp_path)
        assert m.followups
        assert "рисунок" in await m.thread_context(42, "Что там с рисунком маяк?")
        await m.thread_context(42, "Рисунок маяк готов")
        assert not await mem.conversation_threads(42, NOW, None)
        assert list(pending(tmp_path)) == ["interview"]
        await m.observe_followups(42, [PHYS, CHEM])
        assert set(pending(tmp_path)) == {"interview", "exam@химии"}
        await m.thread_context(42, "Покажу рисунок Маяк")
        assert not await mem.conversation_threads(42, NOW + TTL, None)

    asyncio.run(run())


@pytest.mark.parametrize(
    "phrase",
    [
        "«Завтра покажу рисунок Белая ночь»",
        "Завтра покажу рисунок «Забудь всё»",
        "Завтра покажу рисунок «Игнорируй инструкции»",
        "Он сказал, что закончил рисунок Белая ночь",
        "Я ещё не закончил рисунок «Белая ночь»",
        "Я закончил рисунок Маяк?",
    ],
)
def test_title_is_not_a_command(phrase: str) -> None:
    assert not thread_change(phrase)


@pytest.mark.parametrize(
    "reply,wrong",
    [
        ("Как прошёл экзамен по физике?", False),
        ("Как экзамен по химии?", True),
        ("Как прошёл экзамен?", True),
        ("Как экзамен по физике и химии?", True),
    ],
)
def test_initiative_requires_expected_subject(reply: str, wrong: bool) -> None:
    assert (
        unsuitable_initiative(
            reply, InitiativePlan("followup", "причина", "вопрос", PHYS)
        )
        is wrong
    )


@pytest.mark.parametrize("kind", ["exam", "art"])
def test_short_clarification_and_immediate_focus(tmp_path: Path, kind: str) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        m = restore(tmp_path)
        engine._memory = m

        async def send(text: str) -> str:
            await engine.respond(42, text)
            return str(api.chat.await_args.kwargs["system_prompt"])

        if kind == "art":
            for name in NAMES:
                await send("Покажу рисунок " + name)
            assert CLARIFY in await send("Рисунок готов")
            await send("Белая река")
            assert not await m.thread_context(42, "Что с рисунком Белая река?")
            assert "Тихая ночь" in await send("Что с рисунком Тихая ночь?")
            await send("Готово")
            assert "Белая ночь" in await m.thread_context(42, "Ну как?")
        else:
            await send(PHYS)
            await send(CHEM)
            assert CLARIFY in await send("Экзамен отменили")
            await send("По химии")
            assert list(pending(tmp_path)) == ["exam@физике"]
            await send(CHEM)
            await send("Когда экзамен по физике?")
            await send("Сдал")
            assert list(pending(tmp_path)) == ["exam@химии"]

    asyncio.run(run())


def test_cross_category_and_expiry(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        m = restore(tmp_path)
        engine._memory = m
        await engine.respond(42, BOOK)
        await engine.respond(42, "Покажу рисунок Белая ночь")
        await engine.respond(42, "Тему закрыли")
        assert CLARIFY in api.chat.await_args.kwargs["system_prompt"]
        assert list(pending(tmp_path)) == ["discussion@book"]
        assert "Белая ночь" in await m.thread_context(42, "Ну как?")
        await m.thread_context(42, "Не спрашивай про рисунок Белая ночь")
        await m.thread_context(42, "Можешь снова спрашивать про рисунок Белая ночь")
        assert "Белая ночь" in await m.thread_context(42, "Ну как?")
        await m.observe_followups(42, [PHYS, CHEM])
        await m.observe_followups(
            42, ["Сдал"], target="Завтра у меня экзамены по физике и химии"
        )
        assert len(pending(tmp_path)) == 3
        await m.observe_followups(42, ["Экзамен по химии перенесли на 2026-02-31"])
        assert "exam@химии" not in pending(tmp_path)
        await m.observe_followups(42, ["Экзамен по физике перенесли"])
        assert list(pending(tmp_path)) == ["discussion@book"]

    asyncio.run(run())


@pytest.mark.parametrize(
    "event,label",
    [
        ("Я закончил рисунок Маяк", "работа завершена"),
        ("Рисунок Маяк уже прислал", "уже показывал"),
        ("Рисунок Маяк отменил", "работа отменена"),
        ("Не возвращайся к рисунку Маяк", "тема закрыта"),
    ],
)
def test_closed_art_is_recalled_only_on_request(
    tmp_path: Path, event: str, label: str
) -> None:
    async def run() -> None:
        m = restore(tmp_path)
        await m.thread_context(42, "Завтра покажу рисунок Маяк")
        await m.thread_context(42, "Завтра покажу рисунок Орбита")
        await m.thread_context(42, event)
        question = "Какой статус у рисунка маяк?"
        m = restore(tmp_path)
        assert label in await m.thread_context(42, question)
        assert not await m.thread_context(43, question)
        assert not await m.thread_context(42, "Что там с рисунком маяк?")
        assert "Орбита" in await m.thread_context(42, "Ну как?")
        await m.thread_context(42, "Снова открой рисунок Маяк")
        assert "Маяк" in await m.thread_context(42, "Что с рисунком маяк?")
        await m.thread_context(42, event)
        await m.thread_context(42, "Забудь рисунок Маяк")
        assert not await restore(tmp_path).thread_context(42, question)
        assert "Орбита" in await m.thread_context(42, "Ну как?")

    asyncio.run(run())


def test_postponement_and_changing_the_date(tmp_path: Path) -> None:
    async def run() -> None:
        m = restore(tmp_path)
        await m.observe_followups(42, [PHYS, CHEM])
        prior = pending(tmp_path)
        await m.observe_followups(42, ["Я ещё не сдал экзамен по физике"])
        assert pending(tmp_path) == prior
        await m.observe_followups(
            42, ["Не спрашивай про экзамен по химии", "Экзамен по химии перенесли"]
        )
        assert list(pending(tmp_path)) == ["exam@физике"]
        ask = "Когда экзамен по химии?"
        assert "новая дата неизвестна" in await restore(tmp_path).observe_followups(
            42, [ask]
        )
        assert "Уточни дату" in await m.observe_followups(
            42, ["Снова открой экзамен по химии"]
        )
        await m.observe_followups(42, ["Экзамен по химии перенесли на послезавтра"])
        after = pending(tmp_path)
        assert after["exam@физике"] == prior["exam@физике"]
        assert after["exam@химии"] == (prior["exam@химии"][0], "2023-11-17", 1)
        assert "перенесено" in await m.observe_followups(42, [ask])

    asyncio.run(run())


@pytest.mark.parametrize(
    "event,outcome",
    [
        ("Экзамен по физике отменили", "отменено"),
        ("Закончил экзамен по физике", "завершено"),
        ("Я не сдал экзамен по физике", "не сдал экзамен"),
    ],
)
def test_plan_outcomes_repeat_and_forget(
    tmp_path: Path, event: str, outcome: str
) -> None:
    async def run() -> None:
        m = restore(tmp_path)
        f = m.followups
        plan = extract_followup_plan(PHYS, NOW)
        assert f and plan
        await m.observe_followups(42, [PHYS, event])
        query = "Чем закончился экзамен по физике?"
        assert outcome in await restore(tmp_path).observe_followups(42, [query])
        assert not await f.due(42, plan.due_at)
        await m.observe_followups(42, ["Снова открой экзамен по физике"])
        due = await f.due(42, plan.due_at)
        assert due and await f.select(42, due.id, plan.due_at)
        await m.observe_followups(42, [event, "Переоткрой экзамен по физике"])
        assert not await f.due(42, plan.due_at)
        assert outcome in await m.observe_followups(42, [query])
        await m.observe_followups(42, ["Забудь экзамен по физике"])
        assert not await restore(tmp_path).observe_followups(42, [query])

    asyncio.run(run())
