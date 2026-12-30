"""Переписать текстовый ответ по последней редакции без повторных действий."""

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any
from weakref import WeakValueDictionary

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from protogen_delta.core.conversation_safety import declares_minor
from protogen_delta.core.memory_origin import MemoryOrigin, origin_scope
from protogen_delta.core.message_utils import split_message
from protogen_delta.core.reply_revision import ReplyRevision
from protogen_delta.core.roleplay import has_roleplay_intent, has_scene_action
from protogen_delta.repositories.reply_revisions import ReplyRevisionsRepository

logger = logging.getLogger(__name__)


def joined(inputs: list[dict]) -> str:
    if len(inputs) == 1:
        return str(inputs[0]["text"])
    return "\n\n".join(f"[Сообщение {i+1}]\n{x['text']}" for i, x in enumerate(inputs))


class ReplyRevisions:
    def __init__(
        self, repository: ReplyRevisionsRepository, engine: Any, bot: Bot
    ) -> None:
        self.repository, self.engine, self.bot = repository, engine, bot
        self.pending: OrderedDict[tuple[int, int], tuple[int, str]] = OrderedDict()
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._registration = asyncio.Lock()

    def latest(self, message: Message) -> Message:
        item = self.pending.get((message.chat.id, message.message_id))
        return message.model_copy(update={"text": item[1]}) if item else message

    async def begin(
        self, key: str, owner: int, chat: int, inputs: list[dict], original: str
    ) -> ReplyRevision:
        async with self._registration:
            values = [dict(x) for x in inputs]
            for item in values:
                pending = self.pending.pop((chat, item["id"]), None)
                if pending:
                    item["text"] = pending[1]
                    item["update_id"] = pending[0]
            await self.repository.begin(
                key,
                owner,
                chat,
                values,
                edited=values != inputs,
                original=original,
                source_at=max(
                    (float(x["at"]) for x in inputs if "at" in x), default=None
                ),
            )

        async def record(message_id: int) -> None:
            await self.repository.sent(key, owner, message_id)

        stored = await self.repository.get(key, owner)
        if stored is None:
            raise asyncio.CancelledError
        return ReplyRevision(
            key,
            original,
            original,
            record=record,
            version=0,
            source_at=stored["created_at"],
        )

    async def _replace(self, record: dict, reply: str) -> None:
        chunks = split_message(reply)
        ids = list(record["reply_ids"])
        new_ids = []
        for index, text in enumerate(chunks):
            if index < len(ids):
                try:
                    await self.bot.edit_message_text(
                        chat_id=record["chat"],
                        message_id=ids[index],
                        text=text,
                        parse_mode=None,
                    )
                except TelegramAPIError as error:
                    if "message is not modified" not in str(error):
                        raise
                new_ids.append(ids[index])
            else:
                message = await self.bot.send_message(
                    record["chat"], text, parse_mode=None
                )
                new_ids.append(message.message_id)
                await self.repository.sent(
                    record["key"], record["owner"], message.message_id
                )
        required = len(chunks)
        for obsolete in ids[required:]:
            await self.bot.delete_message(record["chat"], obsolete)
        await self.repository.set_ids(record["key"], record["owner"], new_ids)

    async def _latest_reply(
        self, ctx: ReplyRevision, owner: int, reply: str
    ) -> tuple[dict, str]:
        record = await self.repository.get(ctx.key, owner)
        if record is None:
            raise asyncio.CancelledError
        text = ctx.original if record["version"] == 0 else joined(record["inputs"])
        if text != ctx.message:
            reply = await self._regenerate(record, text, ctx.message, reply)
            ctx.message = text
            ctx.version = record["version"]
        ctx.reply = reply
        return record, reply

    async def _regenerate(self, record: dict, text: str, old: str, draft: str) -> str:
        async def current() -> bool:
            latest = await self.repository.get(record["key"], record["owner"])
            return latest is not None and latest["version"] == record["version"]

        previous = old or record["source_text"] or joined(record["source_inputs"])
        if record["scene_turn"] is None and record["applied"] >= 0:
            # В старых записях до миграции нет режима ответа. Однозначные
            # признаки сцены сохраняем до замены исходного текста.
            if (
                has_scene_action(previous)
                or has_roleplay_intent(previous)
                or has_scene_action(draft)
            ):
                record["scene_turn"] = True
        origin = MemoryOrigin(
            record["key"],
            record["version"],
            record["created_at"],
            correcting=True,
            current=current,
            legacy=not record["linked"],
            scene_turn=bool(record["scene_turn"]),
        )
        with origin_scope(origin):
            reply = await self.engine.revise_reply(
                record["owner"],
                text,
                previous,
                draft,
                source_key=record["key"],
            )
            if not isinstance(reply, str):
                raise TypeError("Исправленный ответ должен быть текстом.")
            return reply

    def delivery(
        self, owner: int, ctx: ReplyRevision, deliver: Callable[[str], Awaitable[None]]
    ) -> Callable[[str], Awaitable[None]]:
        async def send(reply: str) -> None:
            async with self._locks.setdefault(ctx.key, asyncio.Lock()):
                if ctx.erased:
                    # Явное забывание уже удалило исходник. Отправляем только ответ этого хода.
                    await deliver(reply)
                    return
                while True:
                    record, reply = await self._latest_reply(ctx, owner, reply)
                    check = await self.repository.get(ctx.key, owner)
                    if check is None:
                        raise asyncio.CancelledError
                    if check["version"] == record["version"]:
                        break
                await deliver(reply)
                await self.repository.finish(
                    ctx.key,
                    owner,
                    record["version"],
                    reply,
                    message=ctx.message,
                    inputs=record["inputs"],
                    recallable=ctx.recallable,
                    scene_turn=ctx.scene_turn,
                )
                while True:
                    current = await self.repository.get(ctx.key, owner)
                    if current is None:
                        raise asyncio.CancelledError
                    if current["version"] == record["version"]:
                        break
                    record, reply = await self._latest_reply(ctx, owner, reply)
                    await self._replace(record, reply)
                    await self.repository.finish(
                        ctx.key,
                        owner,
                        record["version"],
                        reply,
                        message=ctx.message,
                        inputs=record["inputs"],
                        scene_turn=ctx.scene_turn,
                    )
                ctx.reply = reply

        return send

    async def edited(self, message: Message, update_id: int) -> None:
        if not message.from_user or message.chat.type != "private" or not message.text:
            return
        owner = message.from_user.id
        if message.forward_origin or owner != message.chat.id:
            return
        if declares_minor(message.text):
            await self.engine.restrict_minor(owner)
        async with self._registration:
            pending_key = (owner, message.message_id)
            prior = self.pending.get(pending_key)
            if prior and prior[0] >= update_id:
                return
            self.pending[pending_key] = (update_id, message.text)
            while len(self.pending) > 128:
                self.pending.popitem(last=False)
            key = await self.repository.edit(
                owner, message.chat.id, message.message_id, message.text, update_id
            )
        if key is None:
            return
        async with self._locks.setdefault(key, asyncio.Lock()):
            record = await self.repository.get(key, owner)
            if record is None or not record["reply_ids"] or record["applied"] < 0:
                return
            while record["version"] != record["applied"]:
                text = joined(record["inputs"])
                reply = await self._regenerate(record, text, "", record["output"])
                check = await self.repository.get(key, owner)
                if check is None:
                    return
                if check["version"] != record["version"]:
                    record = check
                    continue
                await self._replace(record, reply)
                await self.repository.finish(
                    key,
                    owner,
                    record["version"],
                    reply,
                    message=text,
                    inputs=record["inputs"],
                    scene_turn=record["scene_turn"],
                )
                await self.engine.replace_revision_history(owner, key, text, reply)
                record = await self.repository.get(key, owner)
                if record is None:
                    return
