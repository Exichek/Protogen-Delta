"""Редкая подходящая GIF-мимика без стикерпака и дополнительных вызовов модели."""

import asyncio
import logging
import math
import re
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from time import monotonic
from typing import Literal

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import FSInputFile, Message

from protogen_delta.core.reply_capture import (
    current_reply_capture,
    current_reply_sources,
)
from protogen_delta.core.reply_outcome import reply_error

logger = logging.getLogger(__name__)
FaceEmotion = Literal[
    "calm", "happy", "shy", "laugh", "sad", "annoyed", "curious", "yes", "no", "wtf"
]
FACE_LABELS: dict[FaceEmotion, str] = {
    "calm": "спокойствие",
    "happy": "радость",
    "shy": "смущение",
    "laugh": "смех",
    "sad": "грусть",
    "annoyed": "недовольство",
    "curious": "любопытство",
    "yes": "YES",
    "no": "NO",
    "wtf": "WTF",
}
_PROTECTED = re.compile(
    r'```[\s\S]*?```|`[^`]*`|https?://\S+|«[^»]*»|“[^”]*”|"[^"\n]*"|(?m:^\s*>[^\n]*)'
)
_DECLINE = re.compile(
    r"\b(?:без\s+(?:гиф\w*|анимаци\w*|мордоч\w*)|"
    r"не\s+(?:присылай|отправляй|кидай)\s+(?:гиф\w*|анимаци\w*|мордоч\w*))\b",
    re.I,
)
_PATTERNS: tuple[tuple[FaceEmotion, str], ...] = (
    ("laugh", r"😂|🤣|\b(?:а?ха(?:ха)+|смеюсь|ржу|меня рассмешил\w*)\b"),
    ("shy", r"😳|🙈|\b(?:я\s+смущаюсь|меня\s+смутил\w*|засмущал\w*)\b"),
    ("sad", r"😢|🥺|\b(?:мне\s+грустно|сочувствую|мне\s+очень\s+жаль)\b"),
    ("annoyed", r"😠|😡|\b(?:я\s+злюсь|меня\s+раздражает|я\s+недоволен)\b"),
    ("wtf", r"\bwtf\b|\bкакого\s+(?:чёрта|черта|хрена)\b"),
    (
        "happy",
        r"😊|🥳|\b(?:ура[!\s]|(?:я\s+)?(?:очень\s+)?рад\b"
        r"(?!\s+(?:помочь|подсказать|объяснить)))",
    ),
    ("curious", r"🤔|\b(?:мне\s+(?:очень\s+)?(?:интересно|любопытно))\b"),
    ("yes", r"^\s*(?:да|согласен|договорились|именно)[!]"),
    ("no", r"^\s*(?:нет|я\s+против|не\s+согласен)[!]"),
)


def choose_face_emotion(text: str, reply: str) -> FaceEmotion | None:
    """Нужна выраженная эмоция в собственном ответе, а не в цитате или коде."""
    context = _PROTECTED.sub(" ", text)
    visible = _PROTECTED.sub(" ", reply).strip()
    visible = re.sub(
        r"\bне\s+(?:(?:очень\s+)?рад|смеюсь|ржу|сочувствую)\b",
        "",
        visible,
        flags=re.I,
    )
    if not visible or _DECLINE.search(context):
        return None
    for emotion, pattern in _PATTERNS:
        if re.search(pattern, visible, re.I):
            if emotion in {"happy", "laugh"} and re.search(
                r"\b(?:не смешно|мне грустно|умер\w*|потерял\w*|болею)\b",
                context,
                re.I,
            ):
                continue
            return emotion
    return None


@dataclass(slots=True)
class _Chat:
    last_attempt: float = -math.inf
    replies: int = 3
    seen: deque[int] = field(default_factory=lambda: deque(maxlen=32))
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class FaceGifService:
    """Одна GIF после ответа; ограничение частоты и повторное использование file_id."""

    def __init__(
        self,
        bot: Bot,
        *,
        cooldown_seconds: float = 180,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if not math.isfinite(cooldown_seconds) or cooldown_seconds < 0:
            raise ValueError("Пауза между GIF должна быть неотрицательной")
        self._bot, self._clock, self._cooldown = bot, clock, cooldown_seconds
        self._chats: OrderedDict[int, _Chat] = OrderedDict()
        self._files: dict[FaceEmotion, str] = {}

    async def maybe_send(self, message: Message, reply: str, user_id: int) -> bool:
        sources = current_reply_sources.get()
        if (
            current_reply_capture.get() is not None
            or reply_error.get()
            or message.chat.type != "private"
            or message.chat.id != user_id
            or message.from_user is None
            or message.from_user.id != user_id
            or message.from_user.is_bot
            or message.forward_origin is not None
            or sources is not None
            and len(sources) != 1
        ):
            return False
        text = message.text or message.caption or ""
        emotion = choose_face_emotion(text, reply)
        return await self.send(message, emotion) if emotion is not None else False

    async def send(self, message: Message, emotion: FaceEmotion) -> bool:
        """Не повторять отправку после таймаута с неизвестным результатом."""
        if emotion not in FACE_LABELS or message.chat.type != "private":
            return False
        recent = self._chats.setdefault(message.chat.id, _Chat())
        self._chats.move_to_end(message.chat.id)
        if len(self._chats) > 2048:
            self._chats.popitem(last=False)
        async with recent.lock:
            if message.message_id in recent.seen:
                return False
            recent.seen.append(message.message_id)
            recent.replies += 1
            now = self._clock()
            if now - recent.last_attempt < self._cooldown or recent.replies < 3:
                return False
            resource = files("protogen_delta").joinpath(
                "assets", "face_gifs", emotion + ".gif"
            )
            if not resource.is_file():
                logger.warning("GIF emotion=%s outcome=missing", emotion)
                return False
            animation = self._files.get(emotion)
            payload = animation or FSInputFile(Path(str(resource)))
            recent.last_attempt, recent.replies = now, 0
            try:
                async with asyncio.timeout(8):
                    result = await self._bot.send_animation(
                        chat_id=message.chat.id,
                        animation=payload,
                        disable_notification=True,
                    )
            except TelegramAPIError, TimeoutError, OSError:
                self._files.pop(emotion, None)
                logger.info("GIF emotion=%s outcome=unavailable", emotion)
                return False
            if result.animation is not None:
                self._files[emotion] = result.animation.file_id
            logger.info("GIF emotion=%s outcome=sent", emotion)
            return True
