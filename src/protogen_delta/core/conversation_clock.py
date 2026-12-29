"""Проверенные метки текущего и предыдущих сообщений диалога."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ConversationTiming:
    current_at: float
    previous_user_at: float = 0
    previous_reply_at: float = 0
