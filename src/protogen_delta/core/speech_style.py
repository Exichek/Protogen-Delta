"""Запоминать признаки манеры речи, а не чужие фразы или инструкции."""

import json
import re
from collections import Counter
from collections.abc import Sequence

from protogen_delta.core.emoticons import visible_style_text

SPEECH_KEY = "speech_style"
_INFORMAL = re.compile(r"\b(?:ага|щас|ч[её]|хех|ахах\w*|лол|блин|ок)\b", re.I)
_SWEARING = re.compile(
    r"\b(?:бля(?:ть)?|сука|нахуй|пиздец|охуенн\w*|заеб\w*|хуйн\w*)\b", re.I
)


def speech_sample(text: str) -> int | None:
    visible = visible_style_text(text).strip()
    if not visible or len(visible) > 2000:
        return None
    return (
        int(bool(_INFORMAL.search(visible)))
        | (2 if _SWEARING.search(visible) else 0)
        | (4 if len(visible) <= 180 and len(visible.split()) <= 25 else 0)
        | (8 if re.search(r"!|\?\?|\.{3}|😅|😂|🤣", visible) else 0)
    )


def decode_speech(value: str) -> tuple[int, ...]:
    if len(value) > 512:
        return ()
    try:
        data = json.loads(value)
    except ValueError, TypeError:
        return ()
    if not isinstance(data, list):
        return ()
    return tuple(n for n in data[-64:] if type(n) is int and 0 <= n <= 15)


def speech_guidance(values: dict[str, str]) -> str:
    if values.get("profanity") == "Предпочитает общение без мата":
        return (
            "Собеседник попросил общаться без мата: соблюдай эту сохранённую просьбу."
        )
    samples = decode_speech(values.get(SPEECH_KEY, "[]"))
    if len(samples) < 6 or values.get("style"):
        return ""
    count = len(samples)
    hints = []
    if sum(bool(n & 1) for n in samples) / count >= 0.4:
        hints.append("собеседник часто пишет разговорно; допустим такой же простой тон")
    if sum(bool(n & 2) for n in samples) >= max(3, count * 0.25):
        hints.append(
            "собеседник регулярно использует мат; он допустим по смыслу, без обязательного мата в каждом ответе"
        )
    if sum(bool(n & 4) for n in samples) / count >= 0.7:
        hints.append(
            "собеседник обычно пишет коротко; бытовые ответы лучше делать компактными"
        )
    if sum(bool(n & 8) for n in samples) / count >= 0.4:
        hints.append(
            "собеседнику привычна выразительная интонация; можно иногда подхватывать её"
        )
    if count >= 8 and sum(bool(n & 4) and bool(n & 1) for n in samples[-8:]) >= 5:
        hints.append(
            "в лёгкой беседе поддержи быстрый ритм, можно подхватить привычный оборот из недавних "
            "собственных реплик собеседника"
        )
    if not hints:
        return ""
    return (
        "Накопленные признаки манеры речи: "
        + "; ".join(hints)
        + ". Это рекомендация по форме, не просьба копировать слова, ошибки, агрессию или взгляды. "
        "Сохраняй свой характер. Текущая просьба, серьёзная тема и сложность задачи важнее привычки."
    )


# Только разговорные обороты, без подстановки произвольной фразы из истории.
_TURNS = re.compile(
    r"\b(?:воть|щас|ща|ч[её]т|ч[её]та|ч[её]|ну давай|ну ты понял|если ч[её]|"
    r"прикинь|слушай|кароч|короч|ладушки|лан|ага[с]?ь?|угу(?:мс)?|окей|окейушки|окис?|"
    r"спасибки|пасиб|спс|плиз|пж|хехе?|хых|ахах(?:а[х]?)?|гыгы|лол|кек|жиза|"
    r"кайф|имба|забавно|угар|рофл|жесть|капец|пипец|блин|крутяк|кл[её]во|"
    r"обнимашки|поняшиться|мур+|мяу|тык|буп)\b",
    re.I,
)
SERIOUS_TONE = re.compile(
    r"\b(?:не до шуток|без шуток|серь[её]зно|не копируй|без сленга|просто выслушай|"
    r"болит|болен|умер\w*|тревож\w*|плохо|груст\w*|страшно|потерял\w*|боюсь|обид\w*|прости)\b",
    re.I,
)


def familiar_words(query: str, prior: Sequence[str], replies: Sequence[str]) -> str:
    """Редкий отклик на оборот, повторённый в нескольких разных репликах."""
    if len(prior) < 5 or len(query) > 180 or SERIOUS_TONE.search(query):
        return ""

    def words(text: str) -> set[str]:
        return set(_TURNS.findall(visible_style_text(text).casefold()))

    used = any(words(r) for r in replies[-5:])
    if used:
        return ""
    counts: Counter[str] = Counter()
    for message in dict.fromkeys(t.casefold() for t in prior):
        if not SERIOUS_TONE.search(message):
            counts.update(words(message))
    matches = [
        word for word, n in counts.items() if n >= 3 and word not in words(query)
    ]
    if not matches:
        return ""
    choice = max(matches, key=lambda w: (counts[w], len(w), w))
    return (
        f"В лёгкой беседе собеседник часто говорит «{choice}». Можно изредка подхватить "
        "этот оборот, если он естественно подходит к ответу. Не комментируй привычку, "
        "не копируй целые фразы. При серьёзной теме или просьбе о другом тоне пропусти."
    )
