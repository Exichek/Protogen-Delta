"""Принимать только персональные реакции адресата на доставленный ответ Дельты."""

from aiogram import Dispatcher
from aiogram.types import MessageReactionUpdated, ReactionTypeEmoji, Update

from protogen_delta.core.user_state import UserStateStore


def register_telegram_feedback(dispatcher: Dispatcher, states: UserStateStore) -> None:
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
