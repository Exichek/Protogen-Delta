"""Передать в историю только подтверждённую реакцию текущего ответа."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from protogen_delta.core.face_gifs import face_gif_receipt

reaction_receipt: ContextVar[str | None] = ContextVar("reaction_receipt", default=None)


delivered_parts: ContextVar[tuple[int, ...] | None] = ContextVar(
    "delivered_parts", default=None
)


@contextmanager
def reaction_receipt_scope() -> Iterator[None]:
    parts = delivered_parts.set(())
    token = reaction_receipt.set(None)
    gif_token = face_gif_receipt.set(None)
    try:
        yield
    finally:
        delivered_parts.reset(parts)
        reaction_receipt.reset(token)
        face_gif_receipt.reset(gif_token)


def with_reaction_receipt(reply: str) -> str:
    """Оставить видимый ответ прежним, дополнив его историю фактом действия."""
    emoji = reaction_receipt.get()
    if emoji is not None:
        reply += (
            "\n\n[Подтверждённое действие Дельты: поставил реакцию "
            + emoji
            + " на сообщение пользователя этого хода. Это моя отправленная реакция.]"
        )
    if receipt := face_gif_receipt.get():
        reply += "\n\n[" + receipt + "]"
    return reply
