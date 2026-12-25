"""Подключить GIF к доставке ответа, сохранив изоляцию параллельных сообщений."""

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject

from protogen_delta.core.face_gifs import current_face_gifs, face_gif_reply
from protogen_delta.services.face_gifs import FaceGifService


class FaceGifMiddleware(BaseMiddleware):
    def __init__(self, service: FaceGifService) -> None:
        self._service = service

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        token = current_face_gifs.set(self._service)
        reply_token = face_gif_reply.set(None)
        try:
            if isinstance(event, Message):
                try:
                    target = await self._service.describe_reply(event)
                    if isinstance(target, str):
                        face_gif_reply.set(target)
                except Exception:
                    pass
            return await handler(event, data)
        finally:
            current_face_gifs.reset(token)
            face_gif_reply.reset(reply_token)
