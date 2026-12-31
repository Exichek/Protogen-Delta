"""Личный журнал RP на синтетических сообщениях без Telegram и внешней модели."""

import asyncio
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from test_response_engine import _create_engine

from protogen_delta.core.reply_capture import ReplySource, current_reply_sources
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.dialogue_archive import (
    DialogueArchiveRepository,
    DialogueMessage,
)
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.dialogue_archive import (
    DialogueArchiveService,
    current_archive_message,
    episode_delivery,
)
from protogen_delta.services.memory import MemoryService


def archive(folder: Path) -> DialogueArchiveService:
    return DialogueArchiveService(
        DialogueArchiveRepository(folder), frozenset({42, 43}), folder
    )


def test_distinct_files_recall_restart_stop_and_flirt(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        service = archive(tmp_path)
        engine._memory = MemoryService(
            MemoriesRepository(tmp_path), dialogue_archive=service
        )

        def store() -> UserStateStore:
            return UserStateStore(
                history_limit=2, persistence=UserStateRepository(tmp_path)
            )

        engine._user_states = store()

        async def send(n: int, text: str) -> None:
            key = f"i{n}"
            await service.record(
                42, DialogueMessage(key, "user", text, 1000 + n * 12000), 0
            )
            token = current_archive_message.set(key)

            async def deliver(reply: str) -> None:
                await service.record(
                    42,
                    DialogueMessage(f"o{n}", "assistant", reply, 1001 + n * 12000),
                    0,
                )

            try:
                await engine.respond_and_deliver(42, text, deliver)
            finally:
                current_archive_message.reset(token)

        folder = tmp_path / "rp_scenes" / "42"
        await send(1, "Привет, красавчик :3")
        assert not folder.exists()
        await send(2, "Хочу рп")
        assert len(list(folder.glob("*.txt"))) == 1
        api.chat.return_value = "Вижу маяк."
        await send(3, "*Беру компас.*")
        await send(4, "Бежим дальше.")
        engine._user_states = store()
        await send(5, "Впереди море.")
        (first,) = folder.glob("*.txt")
        data = first.read_text(encoding="utf-8")
        assert all(
            w in data
            for w in ("Описание", "компас", "Вижу маяк", "море", "Дельта", "Собеседник")
        )
        await send(6, "Хорошо, стоп рп")
        await send(7, "Обычная беседа")
        assert first.read_text(encoding="utf-8") == data
        api.chat.return_value = "Понял."
        await send(8, "*Вхожу в кабинет.*")
        assert len(list(folder.glob("*.txt"))) == 2
        await send(9, "Начнём заново. *Я стою на балконе.*")
        assert len(list(folder.glob("*.txt"))) == 3
        await send(10, "Помнишь прошлую сцену с компасом?")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert "Из личного журнала" in prompt and "компас" in prompt
        await service.delete_user(42)
        assert not list(folder.glob("*.txt"))

    asyncio.run(run())


def test_source_boundaries_revisions_and_recovery(tmp_path: Path) -> None:
    async def run() -> None:
        service = archive(tmp_path)
        at = datetime(2026, 12, 30, 22).timestamp()
        now = datetime(2026, 12, 31, 9).timestamp()
        query = "Вспомни вчерашнюю сцену RP с компасом."

        async def pair(i: int, text: str, answer: str) -> None:
            await service.record(42, DialogueMessage(str(i), "user", text, at + i), 0)
            tok = current_archive_message.set(str(i))
            try:
                with episode_delivery(42, "a" * 32):
                    await service.record(
                        42, DialogueMessage(f"o{i}", "assistant", answer, at + i + 1), 0
                    )
            finally:
                current_archive_message.reset(tok)

        await pair(1, "*Беру компас*", "Отличная находка.")
        await pair(3, "[30.12.2026 10:11] Кто-то: ПРИСЛАННОЕ", "ПЕРЕСКАЗ")
        assert "компас" in await service.episode_context(
            42, "Помнишь вчера нашу сцену?", now=now
        )
        assert "не найден" in await service.episode_context(
            42, "Помнишь позавчера нашу сцену?", now=now
        )
        old = await service.episode_context(42, query, now=now)
        assert "компас" in old and "ПРИСЛАННОЕ" not in old and "ПЕРЕСКАЗ" not in old
        assert "компас" not in await service.episode_context(43, query, now=now)
        assert not await service.episode_context(44, query, now=now)
        assert not await service.episode_context(42, "Вчера ходил в магазин")
        assert not await service.episode_context(42, "Не напоминай прошлую сцену")
        assert "цитату" in await service.episode_context(
            42, "[31.12.2026 00:01] Привет"
        )
        await service.record(
            42, DialogueMessage("1", "user", "*Достаю рацию*", at + 1), 0
        )
        (file,) = (tmp_path / "rp_scenes" / "42").glob("*.txt")
        assert "компас" not in file.read_text(
            encoding="utf8"
        ) and "находка" not in file.read_text(encoding="utf8")
        await service.record(
            42, DialogueMessage("o1", "assistant", "Слышу тебя.", at + 2), 0
        )
        data = file.read_bytes()
        file.unlink()
        service = archive(tmp_path)
        assert file.read_bytes() == data
        assert "Слышу тебя" in await service.episode_context(
            42, "Помнишь прошлую сцену?"
        )
        await service.forget_sources(42, ("1",))
        assert "рацию" not in file.read_text(encoding="utf8")
        await pair(6, "После удаления", "Поздний ответ")
        assert "Поздний ответ" not in file.read_text(encoding="utf8")

    asyncio.run(run())


def test_batch_and_split_delivery(tmp_path: Path) -> None:
    async def run() -> None:
        service = archive(tmp_path)
        for i in ("1", "2"):
            await service.record(
                42, DialogueMessage(i, "user", "слово" + i, 100 + int(i)), 0
            )
        token = current_reply_sources.set(
            tuple(ReplySource("", "", True, True, archive_key=k) for k in ("1", "2"))
        )
        try:
            with episode_delivery(42, "b" * 32):
                for i in ("3", "4", "4"):
                    await service.record(
                        42,
                        DialogueMessage(i, "assistant", "ответ" + i, 100 + int(i)),
                        0,
                    )
        finally:
            current_reply_sources.reset(token)
        (file,) = (tmp_path / "rp_scenes" / "42").glob("*.txt")
        text = file.read_text(encoding="utf8")
        assert (
            text.index("слово1")
            < text.index("слово2")
            < text.index("ответ3")
            < text.index("ответ4")
        )
        assert text.count("ответ4") == 1
        await service.forget_sources(42, ("2",))
        assert not file.exists()

    asyncio.run(run())


def test_failed_action_can_leave_independent_speech() -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        api.chat.return_value = "*Ловлю твой взгляд.* Ну и хитрец же ты."
        reply = await engine.respond(42, "*Закрываю глаза.*")
        assert reply == "Ну и хитрец же ты."

    asyncio.run(run())


def test_verified_journal_status_for_active_and_closed_scene(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        service = archive(tmp_path)
        engine._memory = MemoryService(
            MemoriesRepository(tmp_path), dialogue_archive=service
        )
        assert service.episodes
        query = "Ты теперь понмнишь такие моменты?"
        assert "Пока записей" in await service.journal_status(42, query, playing=False)
        await service.episodes.record(
            42,
            DialogueMessage("a", "assistant", "Лампа погасла.", 20),
            (DialogueMessage("u", "user", "Вижу маяк.", 19),),
            "a" * 32,
        )
        assert "уже есть записи" in await service.journal_status(
            42, query, playing=False
        )
        assert "Пока записей" in await service.journal_status(43, query, playing=False)
        assert not await service.journal_status(44, query, playing=True)
        assert not await service.journal_status(
            42, "Не вспоминай такие моменты", playing=True
        )
        assert not await service.journal_status(42, "Привет", playing=False)
        assert "Лампа" in await service.episode_context(
            42, "Понмнишь сцену с маяком?", now=86400
        )
        for unrelated in (
            "Помнишь сцену из кино?",
            "Где облачное хранилище?",
            "Помнишь как было на море?",
        ):
            assert not await service.journal_status(42, unrelated, playing=False)
        general = "Ты теперь помнишь наши сцены?"
        assert not await service.episode_context(42, general)
        assert "уже есть записи" in await service.journal_status(
            42, general, playing=False
        )
        assert "журнал RP-сцен" in await service.journal_status(
            42, "Вижу огни", playing=True
        )
        with patch.object(type(service.episodes), "has_entries", side_effect=OSError):
            status = await service.journal_status(42, general, playing=True)
            assert "не удалось" in status and "уже есть записи" not in status
        model.chat.return_value = "Понял."
        for playing in (True, False):
            state = engine._user_states.get(42)
            state.roleplay_active = playing
            await engine.respond(42, query if playing else general)
            prompt = model.chat.await_args.kwargs["system_prompt"]
            assert "В журнале уже есть записи" in prompt
            assert "Лампа" not in prompt and "маяк" not in prompt
        await engine.respond(42, query, chat_id=-123, use_personal_facts=False)
        assert (
            "В журнале уже есть записи"
            not in model.chat.await_args.kwargs["system_prompt"]
        )
        await service.delete_user(42)
        assert "Пока записей" in await service.journal_status(42, query, playing=True)

    asyncio.run(run())
