"""Источник записи памяти, независимый от короткой истории диалога."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from protogen_delta.core.reply_revision import current_revision


@dataclass(frozen=True)
class MemoryOrigin:
    key: str
    version: int
    created_at: float
    correcting: bool = False
    legacy: bool = False
    current: Callable[[], Awaitable[bool]] | None = None
    scene_turn: bool = False


_origin: ContextVar[MemoryOrigin | None] = ContextVar("memory_origin", default=None)


def memory_origin() -> MemoryOrigin | None:
    if origin := _origin.get():
        return origin
    revision = current_revision.get()
    if revision is not None and revision.source_at > 0:
        return MemoryOrigin(revision.key, revision.version, revision.source_at)
    return None


@contextmanager
def origin_scope(origin: MemoryOrigin) -> Iterator[None]:
    token = _origin.set(origin)
    try:
        yield
    finally:
        _origin.reset(token)
