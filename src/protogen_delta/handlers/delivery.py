"""Доставка сформированных ответов в Telegram."""

import logging
from asyncio import CancelledError, Event, create_task, sleep, wait_for
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from time import perf_counter

from aiogram import Bot
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from protogen_delta.core.capability_formatting import format_capability_headings
from protogen_delta.core.chat_scope import chat_scope_options
from protogen_delta.core.face_gifs import current_face_gifs
from protogen_delta.core.message_utils import (
    reply_delay_seconds,
    split_message,
    split_reply,
)
from protogen_delta.core.reaction_receipt import delivered_parts, reaction_receipt
from protogen_delta.core.reply_capture import current_reply_capture
from protogen_delta.core.reply_formatting import format_reply_parts
from protogen_delta.core.reply_revision import current_revision
from protogen_delta.services.message_reactions import MessageReactionService
from protogen_delta.services.response_engine import ReplyDelivery
from protogen_delta.services.stickers import ContextualStickerService

logger = logging.getLogger(__name__)


@asynccontextmanager
async def show_typing(
    message: Message,
    bot: Bot | None,
    *,
    initial_delay_seconds: float = 0.7,
) -> AsyncIterator[None]:
    """Показывать статус набора, пока бот формирует содержательный ответ."""
    if initial_delay_seconds < 0:
        raise ValueError("Задержка статуса набора не может быть отрицательной")
    if bot is None or current_reply_capture.get() is not None:
        yield
        return

    stopped = Event()

    async def worker() -> None:
        """Обновлять Telegram chat action до завершения основного ответа."""
        delay = initial_delay_seconds
        while not stopped.is_set():
            try:
                await wait_for(stopped.wait(), timeout=delay)
                return
            except TimeoutError:
                pass
            try:
                await bot.send_chat_action(
                    chat_id=message.chat.id,
                    action=ChatAction.TYPING,
                )
            except TelegramAPIError:
                logger.debug(
                    "Не удалось показать статус набора сообщения",
                    exc_info=True,
                )
                return
            delay = 4.5

    task = create_task(worker())
    try:
        yield
    finally:
        stopped.set()
        await task


def create_reply_delivery(
    message: Message,
    bot: Bot | None,
    sticker_service: ContextualStickerService | None = None,
    *,
    user_id: int | None = None,
    context_tags: Collection[str] = (),
    format_capabilities: bool = False,
    reaction_service: MessageReactionService | None = None,
) -> ReplyDelivery:
    """Создать отправку ответа частями со статусом набора и паузами."""

    async def deliver(reply: str) -> None:
        chunks = split_message(reply) if format_capabilities else split_reply(reply)
        formatted = format_reply_parts(chunks) if not format_capabilities else []
        started = perf_counter()
        sent = 0
        outcome = "failed"
        try:
            for index, chunk in enumerate(chunks):
                if index and bot is not None:
                    try:
                        await bot.send_chat_action(
                            chat_id=message.chat.id,
                            action=ChatAction.TYPING,
                        )
                    except TelegramAPIError:
                        logger.debug(
                            "Не удалось показать статус набора сообщения",
                            exc_info=True,
                        )
                    await sleep(reply_delay_seconds(chunk))
                if format_capabilities:
                    text, entities = format_capability_headings(chunk)
                    result = await message.answer(
                        text, entities=entities, parse_mode=None
                    )
                else:
                    text, entities = formatted[index]
                    if entities:
                        result = await message.answer(
                            text, entities=entities, parse_mode=None
                        )
                    else:
                        result = await message.answer(text)
                    parts = delivered_parts.get()
                    if (
                        parts is not None
                        and isinstance(result, Message)
                        and result.chat.id == message.chat.id
                        and result.message_id > 0
                    ):
                        delivered_parts.set((*parts, result.message_id))
                revision = current_revision.get()
                if revision is not None and isinstance(result, Message):
                    revision.sent.append(result.message_id)
                    if revision.record is not None:
                        await revision.record(result.message_id)
                sent += 1
            revision = current_revision.get()
            if revision is not None and revision.changed:
                outcome = "sent"
                return
            gif_service = current_face_gifs.get()
            gif_sent = False
            if gif_service is not None and user_id is not None and sent:
                try:
                    gif_sent = await gif_service.maybe_send(message, reply, user_id)
                except Exception:
                    logger.warning("Не удалось обработать GIF-мимику")
            reacted = False
            if reaction_service is not None and user_id is not None and sent:
                try:
                    emoji = await reaction_service.maybe_react(message, reply, user_id)
                    if emoji is not None:
                        reaction_receipt.set(emoji)
                        reacted = True
                except Exception:
                    logger.warning("Не удалось обработать реакцию Telegram")
            if (
                not reacted
                and not gif_sent
                and sticker_service is not None
                and user_id is not None
            ):
                try:
                    context_text = message.text or message.caption or ""
                    if message.sticker is not None:
                        emoji = message.sticker.emoji
                        if isinstance(emoji, str):
                            context_text += " " + emoji
                    await sticker_service.maybe_send(
                        chat_id=message.chat.id,
                        user_id=user_id,
                        context_tags=context_tags,
                        context_text=context_text,
                        reply_text=reply,
                        scope_chat_id=chat_scope_options(
                            message.chat.id, message.chat.type
                        ).get("chat_id"),
                    )
                except Exception:
                    logger.exception("Не удалось обработать контекстный стикер")
            outcome = "sent"
        except CancelledError:
            outcome = "cancelled"
            raise
        finally:
            logger.info(
                "Telegram reply outcome=%s chunks=%d/%d duration_ms=%.1f",
                outcome,
                sent,
                len(chunks),
                (perf_counter() - started) * 1000,
            )

    return deliver
