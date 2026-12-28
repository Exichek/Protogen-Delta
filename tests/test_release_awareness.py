"""Замечание о новой возможности учитывается по доставленному содержимому."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_response_engine import _create_engine

import protogen_delta.services.release_journal as module
from protogen_delta.services.release_journal import ReleaseJournal, is_release_question

DATA = {
    "release_id": "test-update",
    "date": "2026-12-28",
    "changes": ["Добавил поиск заметок по словам и сохранение основания вывода."],
}
NOTICE = "Установленная версия ещё не была предложена"


def setup_release(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        module,
        "load_json",
        lambda name: dict(DATA) if name == "release_journal.json" else {"releases": []},
    )


def test_delivered_reply_controls_seen_and_daily_offer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_release(monkeypatch)

    async def run() -> None:
        now = 1_800_000_000.0
        journal = ReleaseJournal(tmp_path, frozenset({42}), clock=lambda: now)
        engine, _, api, *_ = _create_engine()
        engine._release_journal = journal
        api.chat.return_value = "Привет) Как ты?"
        await engine.respond(42, "Привет.")
        assert NOTICE in api.chat.await_args.kwargs["system_prompt"]
        assert not journal._seen(42) and not await journal.notice(42)
        assert not await journal.context(42, initiative=True)
        assert await journal.context(42, question="Что нового?")
        now += 86401
        journal = ReleaseJournal(tmp_path, frozenset({42}), clock=lambda: now)
        engine._release_journal = journal
        api.chat.return_value = "Теперь мне проще искать заметки по словам — меньше шансов потерять занятную мысль)"
        with pytest.raises(OSError):
            await engine.respond(
                42, "Привет.", deliver=AsyncMock(side_effect=OSError("failed"))
            )
        assert not journal._seen(42) and await journal.notice(42)
        await engine.respond(42, "Как ты?")
        assert journal._seen(42)
        assert not await ReleaseJournal(
            tmp_path, frozenset({42}), clock=lambda: now
        ).notice(42)
        assert await journal.notice(43) == ""
        assert not await journal.notice(42, question="Что нового в Blender?")
        await engine.respond(42, "Что нового в твоей сборке?")
        assert "test-update" in api.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


def test_mention_requires_change_not_ignorance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_release(monkeypatch)
    journal = ReleaseJournal(tmp_path, frozenset({42}))
    for reply in [
        "Привет)",
        "Я стал лучше тебя понимать.",
        "Не знаю, что обновилось в поиске заметок по словам.",
        "Пример: «Теперь проще искать заметки по словам».",
    ]:
        assert not journal.mentions_update(reply)
    assert journal.mentions_update("Теперь проще искать заметки по словам.")
    assert journal.mentions_update("В новой версии сохраняю основание вывода.")


@pytest.mark.parametrize(
    "message",
    [
        "Что нового в Telegram?",
        "Какие обновления Blender вышли?",
        "Обновления Python интересные?",
        "Расскажи новости Windows.",
        "Переведи «Что нового в твоей сборке?»",
    ],
)
def test_external_and_quoted_updates_are_separate(message: str) -> None:
    assert not is_release_question(message)


def test_update_waits_during_support_task_and_distance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_release(monkeypatch)

    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        journal = ReleaseJournal(tmp_path, frozenset({42}))
        engine._release_journal = journal
        for message in [
            "Обними меня",
            "Просто выслушай, начальник опять недоволен отчётом.",
            "И он опять вернул отчёт.",
            "Что посоветуешь насчёт отчёта?",
            "Хочу побыть один.",
            "Давай без флирта.",
        ]:
            await engine.respond(42, message)
            assert NOTICE not in api.chat.await_args.kwargs["system_prompt"]
            assert not journal._seen(42)

    asyncio.run(run())


def test_new_release_gets_its_own_offer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_release(monkeypatch)

    async def run() -> None:
        journal = ReleaseJournal(tmp_path, frozenset({42}), clock=lambda: 1000)
        await journal.acknowledge(42, "Привет.")
        assert not journal._seen(42) and not await journal.notice(42)
        newer = {**DATA, "release_id": "second"}
        monkeypatch.setattr(
            module,
            "load_json",
            lambda name: (
                newer if name == "release_journal.json" else {"releases": [DATA]}
            ),
        )
        updated = ReleaseJournal(tmp_path, frozenset({42}), clock=lambda: 1001)
        assert await updated.notice(42)

    asyncio.run(run())
