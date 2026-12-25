"""Изоляция владельца и одного сохранения собственных заметок за ответ."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

notes_owner: ContextVar[int | None] = ContextVar("notes_owner", default=None)
notes_generation: ContextVar[int | None] = ContextVar("notes_generation", default=None)
notes_written: ContextVar[bool] = ContextVar("notes_written", default=False)


@contextmanager
def notes_scope(owner: int | None, generation: int | None = None) -> Iterator[None]:
    user = notes_owner.set(owner)
    version = notes_generation.set(generation)
    written = notes_written.set(False)
    try:
        yield
    finally:
        notes_owner.reset(user)
        notes_generation.reset(version)
        notes_written.reset(written)
