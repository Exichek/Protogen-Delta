"""Бот узнаёт только свою подтверждённую GIF и не ищет свой образ в интернете."""

import asyncio
from datetime import datetime
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock

from aiogram import Bot
from aiogram.types import Animation, Chat, Message, User
from test_response_engine import TEST_USER_ID, _create_engine

from protogen_delta.core.face_gifs import (
    FACE_GIF_PREFIX,
    face_gif_receipt,
    own_face_question,
)
from protogen_delta.core.reaction_receipt import (
    reaction_receipt_scope,
    with_reaction_receipt,
)
from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.repositories.outgoing_messages import OutgoingMessagesRepository
from protogen_delta.services.face_gifs import FaceGifService


def test_sent_gif_is_remembered_and_reply_identity_survives_restart(
    tmp_path: Path,
) -> None:
    bot = AsyncMock(spec=Bot)
    bot.id = 99
    chat = Chat(id=42, type="private")
    animation = Animation(
        file_id="own", file_unique_id="one", width=320, height=365, duration=4
    )
    sent = Message(
        message_id=20,
        date=datetime.now(),
        chat=chat,
        from_user=User(id=99, is_bot=True, first_name="Delta"),
        animation=animation,
    )
    incoming = Message(
        message_id=1,
        date=datetime.now(),
        chat=chat,
        from_user=User(id=42, is_bot=False, first_name="Тест"),
        text="Шутка",
    )
    bot.send_animation.return_value = sent
    repo = OutgoingMessagesRepository(tmp_path)
    service = FaceGifService(cast(Bot, bot), outgoing=repo)

    async def run() -> None:
        with reaction_receipt_scope():
            assert await service.maybe_send(incoming, "Ахахаха 😂", 42)
            history = with_reaction_receipt("Ахахаха 😂")
            assert FACE_GIF_PREFIX in history and "смех" in history
        assert face_gif_receipt.get() is None
        assert await repo.pending(42, 0, 1e12) == ()
        restored = FaceGifService(
            cast(Bot, bot), outgoing=OutgoingMessagesRepository(tmp_path)
        )
        reply = incoming.model_copy(update={"reply_to_message": sent})
        assert "базовый образ" in (await restored.describe_reply(reply) or "")
        unknown = sent.model_copy(update={"message_id": 21})
        assert (
            await restored.describe_reply(
                reply.model_copy(update={"reply_to_message": unknown})
            )
            is None
        )
        forged = sent.model_copy(update={"from_user": incoming.from_user})
        assert (
            await restored.describe_reply(
                reply.model_copy(update={"reply_to_message": forged})
            )
            is None
        )

    asyncio.run(run())


def test_own_gif_question_uses_local_receipt_but_explicit_web_request_keeps_tools() -> (
    None
):
    history = (
        ConversationTurn("Шутка", FACE_GIF_PREFIX + "смех; базовый образ Дельты."),
    )
    assert own_face_question(
        "Кстати, этот гиф что за зверь? Ты сам так выглядишь?", history
    )
    assert own_face_question("Это ты?", history)
    assert not own_face_question("Кто это на чужом гифе?", ())
    assert not own_face_question("Найди в интернете историю зверя на GIF", history)

    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        engine._user_states.get(TEST_USER_ID).history.extend(history)
        await engine.respond(
            TEST_USER_ID, "Кстати, этот гиф что за зверь? Ты сам так выглядишь?"
        )
        args = model.chat.await_args.kwargs
        assert not {"web_search", "fetch_web_page"} & set(args["tool_names"])
        assert "подтверждённой собственной GIF-мимике" in args["system_prompt"]
        await engine.respond(TEST_USER_ID, "Найди в интернете кто придумал этот вид")
        assert "web_search" in model.chat.await_args.kwargs["tool_names"]

    asyncio.run(run())
