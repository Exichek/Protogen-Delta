"""Штатные реакции на последний доставленный текстовый ответ этого диалога."""

import re
from dataclasses import dataclass, field

from protogen_delta.core.habit_feedback import REPLY_WINDOW, answer_digest

LIKED = frozenset(
    "👍 ❤ 🔥 🥰 👏 😁 🤩 💯 🏆 😍 🎉 🤝 🫶 ❤‍🔥 🤣 😘 😎 🆒 💋 😇".split()
)
DISLIKED = frozenset({"👎", "🤮"})
OTHER = frozenset(
    "🤔 🤯 😱 🤬 😢 💩 🤡 🥱 🥴 😐 🌭 ⚡ 🍌 🖕 😈 😴 😭 🤓 👻 👀 🎃 🙈 🤗 🫡 😨 🤨 😶‍🌫 🐳 🙉 😡 🦄 🗿 💊 🙏 🕊 🙊 💔 🎄 ☃ 💅 🤪 🍓 👨‍💻 🍾 ✍ 😵 🫠".split()
)
KNOWN = LIKED | DISLIKED | OTHER
MAX_PARTS = 12


@dataclass(slots=True)
class TelegramFeedback:
    sent: float = 0
    digest: str = ""
    parts: dict[str, list[int | str]] = field(default_factory=dict)

    @classmethod
    def track(cls, ids: tuple[int, ...], reply: str, now: float) -> TelegramFeedback:
        if not ids or not reply:
            return cls()
        return cls(
            now, answer_digest(reply), {str(i): [-1, ""] for i in ids[:MAX_PARTS]}
        )

    def active(self, now: float) -> bool:
        return bool(self.parts) and 0 <= now - self.sent <= REPLY_WINDOW

    def update(
        self, message_id: int, update_id: int, emojis: list[str], now: float
    ) -> None:
        key = str(message_id)
        part = self.parts.get(key)
        if not part or not self.active(now) or update_id <= int(part[0]):
            return
        # Telegram передаёт всё новое состояние. Смешанные и нестандартные реакции неоднозначны.
        symbols = {symbol.replace("\ufe0f", "") for symbol in emojis}
        value = (
            next(iter(symbols))
            if len(symbols) == 1 and symbols <= KNOWN
            else "?" if symbols else ""
        )
        self.parts[key] = [update_id, value]

    def symbol(self, now: float) -> str:
        if not self.active(now):
            return ""
        values = {str(v) for _, v in self.parts.values() if v}
        if len(values) == 1:
            return values.pop()
        return "?" if values else ""

    def status(self, now: float) -> str:
        if not self.active(now):
            return ""
        symbol = self.symbol(now)
        if symbol == "?":
            return "Telegram передал неоднозначную реакцию. Оценку привычки пропущу."
        if symbol:
            return "Telegram передал реакцию на последний ответ · " + symbol
        if any(int(i) >= 0 for i, _ in self.parts.values()):
            return "Реакция на последний ответ снята."
        return "На последний ответ пока не пришло реакций из Telegram."

    def hint(self, reply: str, now: float) -> str:
        symbol = self.symbol(now)
        if not symbol or symbol == "?" or self.digest != answer_digest(reply):
            return ""
        return (
            "Собеседник поставил на твой предыдущий ответ реакцию Telegram "
            + symbol
            + ". Учти её как слабую подсказку к тону. Не приписывай человеку намерений. "
            "Текущие слова важнее. Не комментируй реакцию без повода."
        )

    def vote(self, reply: str, now: float) -> str:
        # Для частей длинного ответа причина реакции неясна.
        symbol = self.symbol(now)
        if (
            len(self.parts) == 1
            and symbol in LIKED | DISLIKED
            and self.digest == answer_digest(reply)
        ):
            return "like" if symbol in LIKED else "miss"
        return ""

    @classmethod
    def decode(cls, data: object) -> TelegramFeedback:
        if not isinstance(data, dict):
            return cls()
        sent, digest, parts = (data.get(k) for k in ("sent", "digest", "parts"))
        if (
            not isinstance(sent, (int, float))
            or isinstance(sent, bool)
            or not 0 <= sent <= 253402300799
            or not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{24}", digest)
            or not isinstance(parts, dict)
            or not 1 <= len(parts) <= MAX_PARTS
        ):
            return cls()
        for key, pair in parts.items():
            if (
                not isinstance(key, str)
                or not re.fullmatch("[1-9][0-9]{0,18}", key)
                or not isinstance(pair, list)
                or len(pair) != 2
                or type(pair[0]) is not int
                or not -1 <= pair[0] < 2**63
                or not isinstance(pair[1], str)
                or pair[1] not in KNOWN | {"", "?"}
            ):
                return cls()
        return cls(sent, digest, parts)
