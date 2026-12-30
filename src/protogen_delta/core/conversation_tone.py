"""Согласовать тон обычной беседы с мимикой и добровольными реакциями."""

import re
from collections.abc import Sequence

from protogen_delta.core.conversation_focus import conversation_focus
from protogen_delta.core.teasing import teasing_rule
from protogen_delta.core.user_state import ConversationTurn, UserState
from protogen_delta.services.turn_contract import unquoted_control_text

_ADMISSION = (
    r"(?:я )?(?:погорячил(?:ся|ась)|сорвал(?:ся|ась)|перегнул[а]?|"
    r"был[а]? не ?прав[а]?|зря (?:нагрубил[а]?|наехал[а]?|резко ответил[а]?))"
)
_APOLOGY = re.compile(
    r"(?:^|[.!]\s*)(?:дельта[,! ]+\s*)?(?:(?:извини|прости|извиняюсь)"
    r"(?: меня)?(?:,? пожалуйста)?(?: за (?:грубость|резкость|тон|мои слова))?"
    rf"(?:[,!.… ]+{_ADMISSION})?|{_ADMISSION}[,!.… ]+(?:прости|извини)|я погорячил(?:ся|ась))"
    r"[.!… )]*(?::3|❤️?|🙏)?\s*$",
    re.I,
)
_SOBER = re.compile(
    r"\b(?:не до шуток|без шуток|без смеха|не шути|не смешно|не весело|не смейся|"
    r"без подколов|не подкалывай|(?:давай|говори|ответь|я|теперь|сейчас) (?:по-)?серь[её]зно|"
    r"серь[её]зно[, ]+пожалуйста|мне (?:грустно|плохо|страшно|больно|тревожно)|"
    r"я (?:боюсь|расстроена?|переживаю|заболела?)|меня уволили|не высыпаюсь|"
    r"умер(?:ла|ли|ло)?|потерял[аи]?|болею)\b",
    re.I,
)


def apology(text: str) -> bool:
    """Прямое извинение за тон, без догадки по одному несогласию."""
    return bool(_APOLOGY.search(text.strip()))


def restrained_turn(
    text: str, history: Sequence[ConversationTurn] = (), user_id: int | None = None
) -> bool:
    """Нервный смех не отменяет прямую просьбу или продолжение рассказа."""
    visible = unquoted_control_text(text)
    return bool(
        _SOBER.search(visible)
        or apology(text)
        or teasing_rule(visible) not in {None, "allow"}
        or conversation_focus(visible, history, user_id) == "listen"
    )


def calm_face(state: UserState, user_id: int, now: float) -> bool:
    """Учитывать только недавний завершённый ход в этом диалоге."""
    if (
        state.roleplay_active
        or not state.history
        or not state.history_updated_at
        or not 0 <= now - state.history_updated_at < 900
    ):
        return False
    last = state.history[-1]
    if (
        last.proactive
        or last.context_closed
        or last.outside_roleplay
        or last.sender_id not in {None, user_id}
    ):
        return False
    return restrained_turn(last.user_message, tuple(state.history)[:-1], user_id)
