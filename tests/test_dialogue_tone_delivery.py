"""Один ответ проходит через движок, доставку и оба представления Mini App."""

import asyncio
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram import Bot
from aiogram.types import Message
from aiohttp.test_utils import TestClient, TestServer
from test_message_reactions import _message
from test_miniapp import TOKEN, _signed_init_data
from test_response_engine import _create_engine

from protogen_delta.core.conversation_tone import calm_face, restrained_turn
from protogen_delta.core.face_gifs import current_face_gifs
from protogen_delta.core.user_state import ConversationTurn, UserState
from protogen_delta.handlers.delivery import create_reply_delivery
from protogen_delta.miniapp.server import MiniAppServer
from protogen_delta.repositories.stickers import StickerEntry, StickersRepository
from protogen_delta.services.face_gifs import FaceGifService, choose_face_emotion
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.message_reactions import (
    MessageReactionService,
    choose_message_reaction,
)
from protogen_delta.services.stickers import ContextualStickerService


@pytest.mark.parametrize(
    "text",
    [
        "Без шуток, пожалуйста 😂",
        "Не подкалывай меня больше. Ахаха",
        "Меня уволили 😂",
        "Просто выслушай, ахаха",
        "Ответь серьёзно 😂",
    ],
)
def test_nervous_laughter(text: str) -> None:
    state = UserState()
    state.emotions.playfulness = 0.8
    assert choose_face_emotion(text, "Я рад, что ты написал.") is None
    assert choose_message_reaction(text, "Я рядом.", state) is None
    assert choose_face_emotion(text, "Мне очень жаль.") == "sad"


def test_personal_tone_has_a_time_limit() -> None:
    assert not restrained_turn("Он сказал «без шуток» и заржал 😂")
    assert not restrained_turn("Серьёзно? Ахаха 😂")
    state = UserState()
    state.history_updated_at = 100
    state.history.append(ConversationTurn("Просто выслушай", "Тут.", sender_id=42))
    assert calm_face(state, 42, 999)
    assert not calm_face(state, 43, 999)
    assert not calm_face(state, 42, 1000)
    state.history.append(ConversationTurn("", "Привет", proactive=True))
    assert not calm_face(state, 42, 101)


def test_tone_through_delivery_and_miniapp(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, model, _, classifier, _ = _create_engine()
        classifier.classify.return_value = "playful"
        states = engine._user_states
        state = states.get(42)
        state.content_mode = "soft"
        state.emotions.playfulness = 0.7
        state.emotions.memory.joy = 0.8
        bot = AsyncMock(spec=Bot)
        bot.send_animation.return_value = _message(71)
        bot.set_message_reaction.return_value = True
        repo = StickersRepository(tmp_path)
        repo.upsert(StickerEntry("ha", "ha", ("laugh",)))
        repo.upsert(StickerEntry("joy", "joy", ("happy",)))
        stickers = ContextualStickerService(bot, repo, states, chance=1, min_replies=1)
        reactions = MessageReactionService(bot, states, chance=1)
        memory = Mock(spec=MemoryService)
        memory.decisions = AsyncMock(return_value={})
        app = MiniAppServer(TOKEN, states, memory=memory).application()
        headers = {"X-Telegram-Init-Data": _signed_init_data()}

        async def turn(i: int, text: str, reply: str) -> None:
            incoming = Mock(spec=Message, wraps=_message(i, text=text))
            real = _message(i, text=text)
            for attr in (
                "chat",
                "from_user",
                "forward_origin",
                "sticker",
                "text",
                "caption",
                "message_id",
            ):
                setattr(incoming, attr, getattr(real, attr))
            incoming.answer = AsyncMock(return_value=_message(100 + i))
            model.chat.return_value = reply
            deliver = create_reply_delivery(
                cast(Message, incoming),
                None,
                stickers,
                user_id=42,
                reaction_service=reactions,
            )
            await engine.respond(42, text, deliver=deliver)
            incoming.answer.assert_awaited_once()
            assert state.relationship.habits.telegram.symbol(1000) == ""

        token = current_face_gifs.set(FaceGifService(bot))
        try:
            async with TestClient(TestServer(app)) as client:
                await turn(
                    1,
                    "Без шуток, просто выслушай 😂 Напарник отменил встречу.",
                    "Я рад, что ты рассказал.",
                )
                await turn(2, "И он даже не предупредил, ахаха", "Я рядом.")
                bot.send_animation.assert_not_awaited()
                bot.set_message_reaction.assert_not_awaited()
                bot.send_sticker.assert_not_awaited()
                assert (
                    "сейчас без шуток" in model.chat.await_args.kwargs["system_prompt"]
                )
                assert all(
                    event.kind != "play" for event in state.emotions.memory.events
                )
                for path in ("/api/profile", "/api/memory"):
                    data = await (await client.get(path, headers=headers)).json()
                    assert data["calm_face"]
                    if "levels" in data:
                        assert data["levels"]["радость"] == 80
                    else:
                        assert data["dominant_emotion"] == "радость"
                await turn(3, "Сменим тему. Ахаха, мем про тостер 😂", "Ахаха, да!")
                bot.send_animation.assert_awaited_once()
                bot.set_message_reaction.assert_awaited_once()
                assert "моя отправленная реакция" in state.history[-1].assistant_message
                assert not calm_face(state, 42, 1000)
                bot.send_sticker.assert_not_awaited()
                await turn(4, "Вот ещё мем 😂", "Хороший мем.")
                bot.send_sticker.assert_awaited_once_with(chat_id=42, sticker="ha")
        finally:
            current_face_gifs.reset(token)

    asyncio.run(run())
