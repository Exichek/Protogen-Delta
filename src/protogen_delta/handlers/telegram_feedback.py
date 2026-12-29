"""Принимать только персональные реакции адресата на доставленный ответ Дельты."""

import logging

from aiogram import Dispatcher
from aiogram.types import MessageReactionUpdated, ReactionTypeEmoji, Update

from protogen_delta.core.telegram_feedback import LIKED
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.reaction_pool import ReactionPool


def register_telegram_feedback(
    dispatcher: Dispatcher, states: UserStateStore, pool: ReactionPool | None = None
) -> None:
    async def on_reaction(event: MessageReactionUpdated, event_update: Update) -> None:
        user = event.user
        if not user or user.is_bot or event.actor_chat is not None:
            return
        chat = event.chat
        if chat.type == "private" and chat.id == user.id:
            scope = None
        elif chat.type in {"group", "supergroup"} and states.tracks_conversation(
            user.id, chat.id
        ):
            scope = chat.id
        else:
            return
        async with states.use_conversation(user.id, scope) as state:
            if pool is not None and scope is None:
                # Обновляем и снятие, даже если с тех пор началась сцена.
                emojis = {
                    (
                        r.emoji.replace("\ufe0f", "")
                        if isinstance(r, ReactionTypeEmoji)
                        else "?"
                    )
                    for r in event.new_reaction
                }
                symbol = (
                    next(iter(emojis))
                    if len(emojis) == 1 and emojis <= LIKED | {"🤔", "👀", "🤗"}
                    else ""
                )
                if (
                    state.age_restricted
                    or state.roleplay_active
                    or state.relationship.habits.contact_space
                ):
                    symbol = ""
                try:
                    await pool.record(
                        user.id,
                        event.message_id,
                        event_update.update_id,
                        symbol,
                        event.date.timestamp(),
                    )
                except Exception:
                    logging.getLogger(__name__).warning(
                        "Не удалось учесть реакцию для возвращения к теме"
                    )
            if state.age_restricted or state.roleplay_active:
                return
            state.relationship.habits.telegram.update(
                event.message_id,
                event_update.update_id,
                [
                    r.emoji if isinstance(r, ReactionTypeEmoji) else "?"
                    for r in event.new_reaction
                ],
                states.wall_clock(),
            )

    # start_polling в aiogram включает типы событий зарегистрированных обработчиков.
    dispatcher.message_reaction.register(on_reaction)
