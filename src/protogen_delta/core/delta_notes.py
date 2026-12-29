"""Изоляция владельца и одного сохранения собственных заметок за ответ."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

notes_owner: ContextVar[int | None] = ContextVar("notes_owner", default=None)
notes_generation: ContextVar[int | None] = ContextVar("notes_generation", default=None)
notes_review: ContextVar[str | None] = ContextVar("notes_review", default=None)
notes_review_message: ContextVar[str] = ContextVar("notes_review_message", default="")
notes_written: ContextVar[bool] = ContextVar("notes_written", default=False)


@contextmanager
def notes_scope(
    owner: int | None,
    generation: int | None = None,
    review_id: str | None = None,
    review_message: str = "",
) -> Iterator[None]:
    user = notes_owner.set(owner)
    version = notes_generation.set(generation)
    review = notes_review.set(review_id)
    message = notes_review_message.set(review_message)
    written = notes_written.set(False)
    try:
        yield
    finally:
        notes_owner.reset(user)
        notes_generation.reset(version)
        notes_written.reset(written)
        notes_review.reset(review)
        notes_review_message.reset(message)
