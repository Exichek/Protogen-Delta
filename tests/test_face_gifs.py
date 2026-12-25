"""GIF выбираются по выраженной эмоции и не мешают обычной доставке."""

import asyncio
from datetime import datetime
from importlib.resources import files
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Animation, Chat, FSInputFile, Message, User
from PIL import GifImagePlugin, Image

from protogen_delta.core.face_gifs import current_face_gifs
from protogen_delta.handlers.delivery import create_reply_delivery
from protogen_delta.handlers.face_gifs import FaceGifMiddleware
from protogen_delta.services.face_gifs import FaceGifService, choose_face_emotion
from protogen_delta.services.stickers import ContextualStickerService


def _message(number: int = 1) -> Message:
    return Message(
        message_id=number,
        date=datetime.now(),
        chat=Chat(id=42, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Тест"),
        text="Это было смешно!",
    )


@pytest.mark.parametrize(
    "emotion",
    ["calm", "happy", "shy", "laugh", "sad", "annoyed", "curious", "yes", "no", "wtf"],
)
def test_gif_assets_are_animated(emotion: str) -> None:
    resource = files("protogen_delta").joinpath("assets", "face_gifs", emotion + ".gif")
    with resource.open("rb") as stream, Image.open(stream) as image:
        assert isinstance(image, GifImagePlugin.GifImageFile)
        assert image.size == (320, 365)
        assert image.is_animated
        assert image.n_frames >= 100
        assert image.info["loop"] == 0


@pytest.mark.parametrize(
    ("text", "reply", "expected"),
    [
        ("Шутка", "Ахахаха, ну ты даёшь!", "laugh"),
        ("Комплимент", "Ты меня смутил 😳", "shy"),
        ("Печально", "Мне очень жаль, сочувствую.", "sad"),
        ("Это бесит", "Меня раздражает эта ситуация.", "annoyed"),
        ("Загадка", "Мне любопытно, как это устроено.", "curious"),
        ("Получилось", "Ура! Я очень рад!", "happy"),
        ("Согласен?", "Да!", "yes"),
        ("Согласен?", "Не согласен!", "no"),
        ("Странно", "WTF, как это получилось?", "wtf"),
        ("Сколько?", "Ответ: 42.", None),
        ("Цитата", "В строке написано «Ахахаха 😂». Разберём код.", None),
        ("Код", 'Пример: ```python\nprint("WTF")\n```', None),
        ("Без гифок", "Ахахаха, это смешно!", None),
        ("Мне грустно, не смешно", "Я рад помочь.", None),
        ("Почему?", "Я не рад этому.", None),
        ("Почему?", "Я не смеюсь.", None),
        ("Спасибо", "Я рад помочь.", None),
    ],
)
def test_choose_face_emotion(text: str, reply: str, expected: str | None) -> None:
    assert choose_face_emotion(text, reply) == expected


def test_gif_cooldown_deduplication_and_file_cache() -> None:
    clock = [0.0]
    bot = AsyncMock(spec=Bot)
    bot.send_animation.return_value = Message(
        message_id=10,
        date=datetime.now(),
        chat=Chat(id=42, type="private"),
        animation=Animation(
            file_id="cached-gif",
            file_unique_id="one",
            width=320,
            height=365,
            duration=4,
        ),
    )
    service = FaceGifService(cast(Bot, bot), clock=lambda: clock[0])

    async def scenario() -> None:
        assert await service.maybe_send(_message(), "Ахахаха 😂", 42)
        assert isinstance(bot.send_animation.call_args.kwargs["animation"], FSInputFile)
        assert not await service.maybe_send(_message(), "Ахахаха 😂", 42)
        assert not await service.maybe_send(_message(2), "Ахахаха 😂", 42)
        assert not await service.maybe_send(_message(3), "Ахахаха 😂", 42)
        clock[0] = 181
        assert await service.maybe_send(_message(4), "Ахахаха 😂", 42)
        assert bot.send_animation.call_args.kwargs["animation"] == "cached-gif"
        assert not await service.maybe_send(_message(5), "Ответ: 42.", 42)
        group = _message(6).model_copy(update={"chat": Chat(id=-42, type="group")})
        assert not await service.maybe_send(group, "Ахахаха 😂", 42)

    asyncio.run(scenario())
    assert bot.send_animation.await_count == 2


def test_unavailable_gif_is_not_retried() -> None:
    bot = AsyncMock(spec=Bot)
    bot.send_animation.side_effect = TelegramAPIError(Mock(), "unavailable")
    service = FaceGifService(cast(Bot, bot))

    async def scenario() -> None:
        assert not await service.maybe_send(_message(), "Ахахаха 😂", 42)
        assert not await service.maybe_send(_message(2), "Ахахаха 😂", 42)

    asyncio.run(scenario())
    bot.send_animation.assert_awaited_once()


@pytest.mark.parametrize("gif_sent", [True, False])
def test_delivery_keeps_stickers_for_other_turns(gif_sent: bool) -> None:
    message = Mock(spec=Message)
    message.chat = Mock(id=42, type="private")
    message.text = "Шутка"
    message.caption = None
    message.sticker = None
    message.answer = AsyncMock()
    gifs = AsyncMock(spec=FaceGifService)
    gifs.maybe_send.return_value = gif_sent
    stickers = AsyncMock(spec=ContextualStickerService)

    async def scenario() -> None:
        token = current_face_gifs.set(gifs)
        try:
            await create_reply_delivery(
                cast(Message, message),
                None,
                cast(ContextualStickerService, stickers),
                user_id=42,
            )("Ахахаха 😂")
        finally:
            current_face_gifs.reset(token)

    asyncio.run(scenario())
    message.answer.assert_awaited_once()
    gifs.maybe_send.assert_awaited_once()
    assert stickers.maybe_send.await_count == (0 if gif_sent else 1)


def test_face_middleware_restores_context_after_failure() -> None:
    service = Mock(spec=FaceGifService)
    middleware = FaceGifMiddleware(service)

    async def scenario() -> None:
        async def handler(*_: object) -> None:
            assert current_face_gifs.get() is service
            raise RuntimeError("failed")

        with pytest.raises(RuntimeError):
            await middleware(handler, _message(), {})
        assert current_face_gifs.get() is None

    asyncio.run(scenario())
