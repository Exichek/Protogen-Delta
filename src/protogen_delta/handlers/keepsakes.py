"""Передавать только текущее личное вложение инструментам шкатулки."""

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject

from protogen_delta.core.keepsakes import KeepsakeAttachment, keepsake_attachment


class KeepsakeMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        value = None
        if (
            isinstance(event, Message)
            and event.chat.type == "private"
            and event.from_user is not None
            and event.from_user.id == event.chat.id
            and not event.from_user.is_bot
            and event.forward_origin is None
        ):
            target = (
                event
                if any(
                    getattr(event, kind, None)
                    for kind in (
                        "document",
                        "photo",
                        "video",
                        "audio",
                        "voice",
                        "animation",
                    )
                )
                else event.reply_to_message
            )
            if (
                target is not None
                and target.chat.id == event.chat.id
                and target.forward_origin is None
            ):
                for kind, extension, mime in (
                    ("document", ".bin", "application/octet-stream"),
                    ("photo", ".jpg", "image/jpeg"),
                    ("video", ".mp4", "video/mp4"),
                    ("animation", ".gif", "image/gif"),
                    ("audio", ".mp3", "audio/mpeg"),
                    ("voice", ".ogg", "audio/ogg"),
                ):
                    file = (
                        target.photo[-1]
                        if kind == "photo" and target.photo
                        else getattr(target, kind, None)
                    )
                    if file is not None:
                        value = KeepsakeAttachment(
                            event.chat.id,
                            file.file_id,
                            file.file_unique_id,
                            getattr(file, "file_name", None)
                            or "Воспоминание" + extension,
                            getattr(file, "mime_type", None) or mime,
                            file.file_size or 0,
                            kind,
                        )
                        break
        token = keepsake_attachment.set(value)
        try:
            return await handler(event, data)
        finally:
            keepsake_attachment.reset(token)
