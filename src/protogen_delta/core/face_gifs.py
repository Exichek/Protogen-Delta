"""Передать сервис GIF в доставку только внутри текущего входящего сообщения."""

from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from protogen_delta.services.face_gifs import FaceGifService

current_face_gifs: ContextVar["FaceGifService | None"] = ContextVar(
    "face_gifs", default=None
)
