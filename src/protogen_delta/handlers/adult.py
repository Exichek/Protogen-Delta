"""Статус доступа и совместимость со старыми кнопками Telegram."""

from collections.abc import Awaitable, Callable

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    Message,
)

from protogen_delta.core.telegram_commands import ModeChange
from protogen_delta.core.user_state import ContentMode, UserStateStore

_CALLBACK_PREFIX = "adult"

ADULT_ENABLED_TEXT = (
    "🔞 Режим 18+ включён по умолчанию. Тон общения зависит от разговора."
)
SOFT_ENABLED_TEXT = "Для этого профиля доступно обычное общение."

FOREIGN_CALLBACK_TEXT = "Эта настройка предназначена не тебе."
AGE_RESTRICTED_TEXT = (
    "Ты сообщил, что тебе нет 18. Для этого профиля доступен обычный режим общения."
)


def _parse_callback(data: str) -> tuple[ContentMode, int] | None:
    """Разобрать callback выбора режима."""
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != _CALLBACK_PREFIX:
        return None
    raw_mode, raw_user_id = parts[1:]
    if raw_mode not in {"adult", "soft"}:
        return None
    try:
        user_id = int(raw_user_id)
    except ValueError:
        return None
    mode: ContentMode = "adult" if raw_mode == "adult" else "soft"
    return mode, user_id


def create_adult_router(
    user_states: UserStateStore,
    on_mode_change: ModeChange | None = None,
    *,
    restrict_minor: Callable[[int], Awaitable[None]] | None = None,
) -> Router:
    """Создать роутер команды и кнопок возрастного режима."""
    router = Router(name=__name__)

    @router.message(Command("adult"))
    async def adult_command(message: Message) -> None:
        """Показать статус без предложения сменить режим."""
        if message.from_user is None:
            return
        async with user_states.use(message.from_user.id) as state:
            enabled = state.content_mode == "adult" and not state.age_restricted
        await message.answer(ADULT_ENABLED_TEXT if enabled else SOFT_ENABLED_TEXT)

    @router.callback_query(F.data.startswith(f"{_CALLBACK_PREFIX}:"))
    async def adult_callback(callback: CallbackQuery) -> None:
        """Сохранить подтверждённый пользователем режим."""
        parsed = _parse_callback(callback.data or "")
        if parsed is None:
            await callback.answer()
            return
        mode, expected_user_id = parsed
        if callback.from_user.id != expected_user_id:
            await callback.answer(FOREIGN_CALLBACK_TEXT, show_alert=True)
            return

        if mode == "soft" and restrict_minor is not None:
            await restrict_minor(expected_user_id)
        async with user_states.use(expected_user_id) as state:
            if mode == "adult" and state.age_restricted:
                await callback.answer(AGE_RESTRICTED_TEXT, show_alert=True)
                return
            state.content_mode = mode
            if mode == "soft":
                state.age_restricted = True
                state.stop_roleplay()

        if on_mode_change is not None:
            await on_mode_change(expected_user_id, mode)

        if isinstance(callback.message, Message):
            await callback.message.edit_text(
                ADULT_ENABLED_TEXT if mode == "adult" else SOFT_ENABLED_TEXT,
                reply_markup=None,
            )
        await callback.answer()

    return router
