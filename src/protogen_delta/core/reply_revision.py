"""Контекст единственной доставки с учётом исправленного входящего текста."""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class ReplyRevision:
    key: str
    original: str
    message: str
    reply: str = ""
    version: int = 0
    source_at: float = 0
    recallable: bool = False
    erased: bool = False
    roleplay_before: bool | None = None
    scene_turn: bool = False
    sent: list[int] = field(default_factory=list)
    record: Callable[[int], Awaitable[None]] | None = None

    @property
    def changed(self) -> bool:
        return self.message != self.original


current_revision: ContextVar[ReplyRevision | None] = ContextVar(
    "reply_revision", default=None
)
