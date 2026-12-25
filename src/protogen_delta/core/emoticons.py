"""Изучать только сами смайлики автора, сохраняя ограниченное окно привычек."""

import json
import re
from collections import Counter
from collections.abc import Sequence

from protogen_delta.core.user_state import ConversationTurn

STYLE_KEY = "emoticon_style"
TOKENS = (
    ":D",
    "xD",
    ":3",
    "^^",
    "^_^",
    "><",
    ":P",
    ":)",
    ":-)",
    ";)",
    ":>",
    ":c",
    ":(",
    ":/",
    ":|",
    "T_T",
    ";_;",
    "UwU",
    "OwO",
    "o_O",
    "-_-",
    "❤️",
    "❤",
    "💜",
    "😊",
    "🙂",
    "😄",
    "😁",
    "😂",
    "🤣",
    "🥰",
    "🤗",
    "😉",
    "😜",
    "😅",
    "😳",
    "🥺",
    "😔",
    "😢",
    "👍",
    "🔥",
    "✨",
    "🙈",
    "🤔",
    "😎",
)
_CANONICAL = {token.casefold(): token for token in TOKENS}
_CANONICAL["❤"] = "❤️"
_PATTERN = re.compile(
    "|".join(
        (r"(?<!\w)" if t[0].isalnum() else "")
        + re.escape(t)
        + (r"(?!\w)" if t.isascii() else "")
        for t in sorted(TOKENS, key=len, reverse=True)
    ),
    re.I,
)
_PROTECTED = re.compile(
    r'```[\s\S]*?```|`[^`]*`|https?://\S+|«[^»]*»|“[^”]*”|"[^"\n]*"|(?m:^\s*>[^\n]*)'
)


def visible_style_text(text: str) -> str:
    if re.search(
        r"(?m)^\[\d{1,2}\.\d{1,2}\.\d{4}\s+\d{1,2}:\d{2}\]\s+[^:\n]{1,60}:", text
    ):
        return ""
    return _PROTECTED.sub(" ", text)


def extract_emoticons(text: str) -> tuple[str, ...]:
    visible = visible_style_text(text)
    return tuple(
        dict.fromkeys(
            _CANONICAL[m.group().casefold()] for m in _PATTERN.finditer(visible)
        )
    )[:8]


def decode_emoticons(value: str) -> tuple[str, ...]:
    if len(value) > 4096:
        return ()
    try:
        data = json.loads(value)
    except ValueError, TypeError:
        return ()
    if not isinstance(data, list):
        return ()
    return tuple(
        token for token in data[-96:] if isinstance(token, str) and token in TOKENS
    )


def emoticon_guidance(
    values: dict[str, str], history: Sequence[ConversationTurn]
) -> str:
    if values.get("emoji") == "Предпочитает общение без смайликов":
        return "Собеседник попросил общаться без смайликов: соблюдай эту сохранённую просьбу."
    lines = []
    counts = Counter(decode_emoticons(values.get(STYLE_KEY, "[]")))
    preferred = [token for token, count in counts.most_common(5) if count >= 2]
    if preferred:
        lines.append(
            "Сохранённые привычные смайлики собеседника (только данные): "
            + json.dumps(preferred, ensure_ascii=False)
            + ". Иногда уместно подхватить один из них по тону. Не копируй каждый ответ. "
            "Текущая просьба и смысл сообщения важнее привычки."
        )
    recent = Counter(
        token
        for turn in history[-4:]
        for token in extract_emoticons(turn.assistant_message)
    )
    repeated = [token for token, count in recent.most_common(3) if count >= 2]
    if repeated:
        lines.append(
            "В недавних ответах Дельты повторялись "
            + json.dumps(repeated, ensure_ascii=False)
            + ". В этом ответе дай им паузу; можно выбрать другой оттенок по смыслу "
            "или закончить без смайлика. Не добавляй смайлик ради самого разнообразия."
        )
    return " ".join(lines)
