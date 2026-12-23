"""Пользовательское управление проактивными сообщениями."""

from datetime import datetime
from time import time

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from protogen_delta.core.initiative_followup import MSK
from protogen_delta.repositories.memories import MemoriesRepository


def create_proactive_router(repository: MemoriesRepository) -> Router:
    """Создать роутер команды /proactive."""
    router = Router(name=__name__)

    @router.message(Command("proactive"), F.chat.type == "private")
    async def proactive(message: Message) -> None:
        if message.from_user is None or message.forward_origin is not None:
            return
        parts = (message.text or "").split(maxsplit=1)
        action = parts[1].strip().lower() if len(parts) > 1 else "status"
        if action not in {"on", "off", "status"}:
            await message.answer("Использование: /proactive on, off или status")
            return
        if action == "status":
            enabled = await repository.proactive_enabled(message.from_user.id)
        else:
            enabled = action == "on"
            await repository.set_proactive(message.from_user.id, enabled, time())
        state = "включены" if enabled else "выключены"
        lines = [f"Проактивные сообщения {state}."]
        if enabled:
            wishes = await repository.initiative_preferences(message.from_user.id)
            until = wishes.pause_until
            if until and until < 0:
                lines.append("Пауза до команды /proactive on.")
            elif until and until > time():
                end = datetime.fromtimestamp(until, MSK)
                lines.append(
                    f"Пауза до {end:%d.%m %H:%M} МСК. Снять её можно командой /proactive on."
                )
            if wishes.games == "avoid":
                lines.append(
                    "Игры не предлагаю. Чтобы вернуть их, напиши «Можешь снова предлагать игры»."
                )
        await message.answer("\n".join(lines))

    return router
