"""Изоляция владельца шкатулки и текущего Telegram-вложения."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class KeepsakeAttachment:
    user_id: int
    file_id: str
    unique_id: str
    name: str
    mime: str
    size: int
    kind: str = "document"


keepsake_attachment: ContextVar[KeepsakeAttachment | None] = ContextVar(
    "keepsake_attachment", default=None
)
keepsake_owner: ContextVar[int | None] = ContextVar("keepsake_owner", default=None)
keepsake_written: ContextVar[bool] = ContextVar("keepsake_written", default=False)
keepsake_generation: ContextVar[int | None] = ContextVar(
    "keepsake_generation", default=None
)
keepsake_requested: ContextVar[bool] = ContextVar("keepsake_requested", default=False)
keepsake_delivery: ContextVar[bool] = ContextVar("keepsake_delivery", default=False)
keepsake_sent: ContextVar[bool] = ContextVar("keepsake_sent", default=False)


@contextmanager
def keepsake_scope(
    owner: int | None,
    *,
    single_source: bool = True,
    generation: int | None = None,
    requested: bool = False,
    delivery: bool = False,
) -> Iterator[None]:
    token = keepsake_owner.set(owner)
    written = keepsake_written.set(False)
    version = keepsake_generation.set(generation)
    explicit = keepsake_requested.set(requested)
    delivery_token = keepsake_delivery.set(delivery)
    sent = keepsake_sent.set(False)
    attachment = keepsake_attachment.set(
        keepsake_attachment.get() if single_source else None
    )
    try:
        yield
    finally:
        keepsake_owner.reset(token)
        keepsake_written.reset(written)
        keepsake_generation.reset(version)
        keepsake_requested.reset(explicit)
        keepsake_delivery.reset(delivery_token)
        keepsake_sent.reset(sent)
        keepsake_attachment.reset(attachment)
