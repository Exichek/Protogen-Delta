"""Короткие повторы в доставленных ответах без хранения новой истории."""

import re
from collections.abc import Sequence

from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.services.turn_contract import unquoted_control_text

_RECEIPT = re.compile(
    r"\n\n\[(?:Подтверждённое действие Дельты|Подтверждённая GIF-мимика Дельты):"
)
_QUESTION = re.compile(r"(?P<words>[^.!?…)\n]{1,140})\?+(?:[\W_]|:3)*$")
_REQUEST = re.compile(
    r"\b(?:повтори\w*|повторяй|ещ[её] раз|задай|задавай|спроси|спрашивай|"
    r"вопрос\w*|викторин\w*|интервью|загадк\w*|напомни|цитир\w*|переведи|"
    r"напиши|придумай|составь|процитируй)\b",
    re.I,
)


def last_question(text: str) -> tuple[str, str]:
    """Отделить финальный вопрос от фразы перед ним и от служебной квитанции."""
    plain = _RECEIPT.split(text, maxsplit=1)[0].rstrip()
    start = max(0, len(plain) - 200)
    match = _QUESTION.search(plain, start)
    if not match or match.start() == start and start > 0:
        return "", ""
    words = match["words"]
    offset = match.start()
    if "?" not in unquoted_control_text(plain)[
        offset:
    ] or words != unquoted_control_text(words):
        return "", ""
    key = " ".join(re.findall(r"\w+", words.casefold().replace("ё", "е")))
    return plain[:offset].rstrip(), key


def repeated_question(
    key: str, history: Sequence[ConversationTurn], user_id: int | None = None
) -> bool:
    if len(key.split()) < 3:
        return False
    for turn in reversed(history[-4:]):
        if (
            turn.context_closed
            or turn.technical_topic_closed
            or turn.outside_roleplay
            or turn.scene_before
            or user_id is not None
            and turn.sender_id not in {None, user_id}
        ):
            break
        if not turn.outgoing_id and last_question(turn.assistant_message)[1] == key:
            return True
    return False


def without_repeated_question(
    reply: str, message: str, history: Sequence[ConversationTurn], user_id: int
) -> str:
    """Убрать только дословный вопрос после законченной самостоятельной мысли."""
    if (
        "?" in message
        or _REQUEST.search(message)
        or "\n" in reply
        or reply != unquoted_control_text(reply)
        or any(symbol in reply for symbol in ("*", "|", "[", "]", "~"))
    ):
        return reply
    prefix, key = last_question(reply)
    if (
        len(prefix) >= 8
        and prefix.endswith((".", "!", "…"))
        and "?" not in prefix
        and repeated_question(key, history, user_id)
    ):
        return prefix
    return reply
