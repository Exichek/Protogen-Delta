"""Память персонажа, качество обычного ответа и раздел Mini App."""

import asyncio
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
from test_miniapp import TOKEN, _signed_init_data
from test_response_engine import _create_engine

from protogen_delta.core.emotional_memory import EmotionalEvent
from protogen_delta.core.shared_memories import decision, profile_topic, shared_context
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.miniapp.server import MiniAppServer
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.services.dialogue_quality import clean_repeated_paragraphs
from protogen_delta.services.memory import MemoryService


def test_private_memory_and_controls(tmp_path: Path) -> None:
    async def run() -> None:
        memory = MemoryService(MemoriesRepository(tmp_path))
        states = UserStateStore()
        state = states.get(42)
        state.emotions.memory.events.append(
            EmotionalEvent("support", 123, False, "личная цитата")
        )
        state.emotions.memory.curiosity = 0.42
        now = states.wall_clock()
        state.relationship.habits.occasions["night"] = [
            now - 86400,
            now - 43200,
            now - 1,
        ]
        state.relationship.habits.teasing = False
        for n in range(14):
            change = decision(
                f"Запомни наш момент: «Вместе решили задачу {n}»", None, 42
            )
            assert change
            await memory.decisions(42, change)
        current = await memory.decisions(42)
        assert len(current) == 12 and "Вместе решили задачу 0" not in current.values()
        assert "задачу 13" in shared_context("Помнишь наши моменты?", current)
        headers = {"X-Telegram-Init-Data": _signed_init_data(user_id=42)}
        server = MiniAppServer(TOKEN, states, memory=memory)
        async with TestClient(TestServer(server.application())) as client:
            assert (await client.get("/api/memory")).status == 401
            payload = await (await client.get("/api/memory", headers=headers)).json()
            assert len(payload["entries"]) == 12 and payload["levels"]["интерес"] == 42
            assert "личная цитата" not in str(payload)
            assert "Перед сном" in payload["relationship"]["habits"][0]
            assert not payload["relationship"]["teasing"]
            other = await (
                await client.get(
                    "/api/memory",
                    headers={"X-Telegram-Init-Data": _signed_init_data(user_id=9)},
                )
            ).json()
            assert other["entries"] == [] and other["events"] == []
            assert (
                other["relationship"]["habits"] == []
                and other["relationship"]["teasing"]
            )
            assert (
                await client.put("/api/memory/articles", json={"enabled": False})
            ).status == 401
            assert (
                await client.put(
                    "/api/memory/articles", headers=headers, json={"enabled": "no"}
                )
            ).status == 400
            assert (
                await client.put(
                    "/api/memory/articles", headers=headers, json={"enabled": False}
                )
            ).status == 200
            assert (await memory.decisions(42))["news"] == "Отключены"
        engine, _, model, *_ = _create_engine()
        engine._memory = memory
        reply = await engine.respond(42, "Покажи наши общие моменты")
        assert "задачу 13" in str(reply)
        model.chat.assert_not_awaited()
        await memory.delete_user(42)
        assert not await memory.decisions(42)

    asyncio.run(run())


def test_quality_and_preferences() -> None:
    paragraph = (
        "В этом обычном абзаце достаточно букв, чтобы его повтор мешал читать ответ."
    )
    assert clean_repeated_paragraphs(paragraph + "\n\n" + paragraph) == paragraph
    assert clean_repeated_paragraphs(
        "~~~\n" + paragraph + "\n\n" + paragraph + "\n~~~"
    ).startswith("~~~")
    assert profile_topic("не люблю музыку; интересует техника") == "tech"
    assert profile_topic("никаких роботов") == ""


def test_article_optout_while_reading(tmp_path: Path) -> None:
    from dataclasses import replace

    from test_discovery import BODY, DRAFT, OK, URL, network
    from test_lively_initiative import build

    async def run() -> None:
        repo, _, _, _, bot, model, service = build(tmp_path, [20000.0], DRAFT)
        await repo.note_user_activity(7, 100)
        service._config = replace(service._config, review_enabled=True)
        service._creator_ids = frozenset({7})
        web = network()

        async def disable(args: object) -> dict[str, str]:
            await repo.shared_values(7, ("news", "Отключены"))
            return {"url": URL, "text": BODY}

        web.read.side_effect = disable
        service._discovery_web = web
        model.classify_initiative.return_value = OK
        assert await service.run_once() == 0
        bot.send_message.assert_not_awaited()

    asyncio.run(run())
