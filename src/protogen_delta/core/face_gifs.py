"""Передать сервис GIF в доставку только внутри текущего входящего сообщения."""

import re
from collections.abc import Sequence
from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from protogen_delta.core.user_state import ConversationTurn
    from protogen_delta.services.face_gifs import FaceGifService

current_face_gifs: ContextVar["FaceGifService | None"] = ContextVar(
    "face_gifs", default=None
)
# Проценты до и после уместного флирта, только в момент доставки.
face_heat: ContextVar[tuple[int, int] | None] = ContextVar("face_heat", default=None)
face_gif_receipt: ContextVar[str | None] = ContextVar("face_gif_receipt", default=None)
face_gif_reply: ContextVar[str | None] = ContextVar("face_gif_reply", default=None)
FACE_GIF_PREFIX = "Подтверждённая GIF-мимика Дельты: "


def own_face_question(text: str, history: Sequence["ConversationTurn"]) -> bool:
    """Локальные сведения о своей отправке не требуют внешнего источника."""
    if len(text) > 500 or re.search(
        r"https?://|\b(?:найди|поищи|погугли|загугли|интернет\w*|источник\w*)\b",
        text,
        re.I,
    ):
        return False
    target = face_gif_reply.get()
    known = target is not None or any(
        FACE_GIF_PREFIX in turn.assistant_message for turn in history[-3:]
    )
    if not known:
        return False
    return bool(
        re.search(
            r"\b(?:кто|что\s+за\s+зверь|это\s+ты|ты\s+сам|тво[йяёе]|тебя|"
            r"выглядишь|мордоч\w*|голов\w*|нарисован\w*)\b",
            text,
            re.I,
        )
        and (
            target is not None
            or re.search(
                r"гиф\w*|gif|анимаци\w*|это\s+ты|ты\s+сам\s+так\s+выглядишь", text, re.I
            )
        )
    )
