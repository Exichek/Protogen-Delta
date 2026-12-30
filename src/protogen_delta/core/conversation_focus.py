"""Фокус текущего обычного разговора без отдельного модельного запроса."""

import re
from collections.abc import Sequence

from protogen_delta.core.memory_search import memory_terms
from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.services.turn_contract import unquoted_control_text

_LISTEN = re.compile(
    r"\b(?:просто (?:выслушай|послушай)|без советов|не давай (?:мне )?советов|"
    r"не надо (?:меня )?утешать|(?:не надо|не нужно|не хочу) (?:мне )?советов|"
    r"просто хочу выговориться|не (?:объясняй|говори|подсказывай|рассказывай),? "
    r"(?:мне,? )?что (?:мне )?делать)\b",
    re.I,
)
_HELP = re.compile(
    r"\b(?:посоветуй|помоги|объясни|разбери|реши|составь|проверь|переведи|"
    r"что (?:мне )?делать|как (?:мне )?поступить|что (?:ты )?посоветуешь|"
    r"давай (?:план|советы)|теперь (?:нужны|хочу) советы)\b",
    re.I,
)
_NEW_TOPIC = re.compile(
    r"\b(?:сменим тему|давай (?:о другом|сменим тему|лучше о другом)|"
    r"теперь (?:про|о|об)(?! (?:это\w*|н[её]м|ней|них|том же)\b)|закрыли тему|тема закрыта|поменяем тему|"
    r"вс[её] наладилось|теперь вс[её] хорошо)\b",
    re.I,
)
_SWITCH = re.compile(r"\b(?:а теперь|кстати|к слову)\b", re.I)


def topic_offset(visible: str) -> int:
    """Вернуть начало новой темы после явной просьбы или ноль."""
    offset = 0
    for match in _NEW_TOPIC.finditer(visible):
        if not re.search(r"\b(?:не|если|когда)\s+$", visible[: match.start()], re.I):
            offset = match.end()
    return offset


_GENERIC = set(
    memory_terms(
        "просто выслушай послушай советов надо утешать сейчас сегодня опять снова очень больше совсем"
    )
)
LISTEN_CUE = (
    "Сейчас важнее выслушать. Собеседник продолжает рассказ и пока не просит решения. "
    "Откликнись на конкретную мысль без списка советов, флирта и расспросов. "
    "Не приписывай ему прежние чувства после смены темы."
)


def conversation_focus(
    message: str, history: Sequence[ConversationTurn] = (), user_id: int | None = None
) -> str:
    visible = unquoted_control_text(message)
    listen = list(_LISTEN.finditer(visible))
    help_ = []
    for match in _HELP.finditer(visible):
        if any(cue.start() <= match.start() < cue.end() for cue in listen):
            continue
        prefix = re.split(r"[.!?\n]", visible[: match.start()])[-1]
        if re.search(r"\b(?:потом|позже|затем)\b", prefix, re.I) and not re.search(
            r"\b(?:сейчас|теперь)\b", prefix, re.I
        ):
            continue
        help_.append(match)
    if listen and (not help_ or listen[-1].start() > help_[-1].start()):
        return "listen"
    if help_:
        return "task"
    if topic_offset(visible) or _SWITCH.search(visible):
        return ""
    recent = []
    for turn in reversed(history[-4:]):
        if (
            turn.context_closed
            or turn.technical_topic_closed
            or turn.outside_roleplay
            or (user_id is not None and turn.sender_id not in {None, user_id})
        ):
            break
        if turn.proactive or turn.outgoing_id:
            break
        previous = unquoted_control_text(turn.user_message)
        prior_focus = conversation_focus(previous)
        if prior_focus == "task" or (
            (topic_offset(previous) or _SWITCH.search(previous))
            and prior_focus != "listen"
        ):
            break
        recent.append(previous)
        if _LISTEN.search(previous):
            terms = set(memory_terms(" ".join(recent))) - _GENERIC
            same = bool(terms.intersection(memory_terms(visible)))
            follow = bool(
                len(recent) <= 2
                and len(visible) <= 160
                and re.match(
                    r"^(?:а |и |но |да |нет |ну )?(?:он|она|они|из-за этого|ещ[её])\b",
                    visible,
                    re.I,
                )
            )
            return "listen" if same or follow else ""
    return ""
