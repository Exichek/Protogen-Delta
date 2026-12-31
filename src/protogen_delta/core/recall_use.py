"""Когда уместна отсылка к прошлому в обычном личном разговоре."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from protogen_delta.core.conversation_focus import topic_offset
from protogen_delta.core.memory_revisions import personal_recall, recall_topic
from protogen_delta.core.semantic_match import anchors, declines_recall
from protogen_delta.services.turn_contract import unquoted_control_text


def mentioned(text: str, replies: tuple[str, ...]) -> bool:
    if not replies:
        return False
    details = anchors(text)
    return any(len(details & anchors(reply)) >= 2 for reply in replies)


def requested(text: str) -> bool:
    return bool(
        personal_recall(text)
        or recall_topic(text)
        or re.search(
            r"\b(?:заметк\w*|избранн\w*|записн\w* книжк\w*|что ты записал|"
            r"(?:наш\w*|общ\w*) (?:момент\w*|шутк\w*|воспоминани\w*)|"
            r"чем ты (?:сейчас )?увлекаешься|что тебя (?:сейчас )?интересует|"
            r"твои (?:нынешние |новые )?интересы|что тебе понравилось)\b",
            unquoted_control_text(text),
            re.I,
        )
    )


@dataclass(frozen=True)
class RecallUse:
    quiet: bool = False
    situation: str = ""
    incidental: bool = False


_STATES = {
    "усталость": (r"устал[а]?|вымотал(?:ся|ась)|без сил", r"устаю|устал[а]?|без сил"),
    "тревога": (
        r"тревожусь|волнуюсь|нервничаю|мне тревожно",
        r"волнуюсь|мне тревожно|нервничаю|тревожусь",
    ),
}


def recall_use(
    text: str,
    *,
    ordinary: bool,
    restrained: bool,
    focus: str,
    space: bool,
    direct: bool,
) -> RecallUse:
    if declines_recall(text):
        return RecallUse(quiet=True)
    visible = unquoted_control_text(text).strip()
    if direct or personal_recall(visible):
        return RecallUse()
    if space or focus == "listen" or topic_offset(visible):
        return RecallUse(quiet=True)
    if not ordinary or requested(visible):
        return RecallUse(quiet=restrained)
    for name, (signal, _) in _STATES.items():
        if re.match(
            r"^(?:(?:я|сегодня|уже|совсем|очень|снова|опять|так|что-то) )*(?:"
            + signal
            + r")\b",
            visible,
            re.I,
        ):
            return RecallUse(quiet=True, situation="" if focus == "task" else name)
    return RecallUse(quiet=restrained, incidental=not restrained)


def support_cue(situation: str, messages: Iterable[str]) -> str:
    """Только явная личная просьба для этого состояния, от новых к старым."""
    condition = _STATES[situation][1]
    rule = re.compile(
        r"^(?:запомни[,:]? )?(?:когда|если) (?:я )?(?:"
        + condition
        + r")\b[, —-]*(.*)$",
        re.I,
    )
    for message in messages:
        match = rule.fullmatch(" ".join(message.split()))
        if not match:
            continue
        # Не откатываемся к старой просьбе, если новая формулировка неоднозначна.
        if re.fullmatch(
            r"(?:пожалуйста,? )?(?:(?:просто )?(?:выслушай|послушай)(?: меня)?"
            r"(?:,? без советов)?|без советов|не давай (?:мне )?советов)[.! ]*",
            match[1],
            re.I,
        ):
            return (
                "Сейчас просто выслушай и коротко откликнись своими словами, без советов. "
                "Не ссылайся на прежнюю просьбу и не пересказывай прошлые разговоры."
            )
        break
    return ""
