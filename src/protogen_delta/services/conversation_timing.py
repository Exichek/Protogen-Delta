"""Готовая длительность паузы вместо догадок о присутствии собеседника."""

import json
import re
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from protogen_delta.core.conversation_clock import ConversationTiming

_MSK = timezone(timedelta(hours=3))
_QUESTION = re.compile(
    r"ск(?:олько|ок[ао]?).{0,70}(?:меня не было|не (?:писал|писала)|прошло|не общались|"
    r"времени (?:мы|я|меня)|отсутствовал|молчал)|давно.{0,45}(?:не общались|не писал|меня не)|"
    r"(?:я|снова) (?:вернулся|вернулась)|как долго.{0,50}(?:не было|не общались)",
    re.I | re.S,
)


def conversation_timing_context(
    controls: Sequence[str], timing: ConversationTiming | None
) -> str:
    if timing is None or not any(_QUESTION.search(t) for t in controls):
        return ""
    if not 0 < timing.previous_user_at <= timing.current_at:
        return (
            "Для этого запроса нет надёжной предыдущей временной метки пользователя. "
            "Не угадывай длительность паузы и не говори, что видишь часы всех старых сообщений."
        )
    seconds = int(timing.current_at - timing.previous_user_at)
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds_part = divmod(remainder, 60)
    data = {
        "предыдущее сообщение пользователя": datetime.fromtimestamp(
            timing.previous_user_at, _MSK
        ).isoformat(),
        "текущее сообщение пользователя": datetime.fromtimestamp(
            timing.current_at, _MSK
        ).isoformat(),
        "пауза, секунд": seconds,
        "длительность": {
            "суток": days,
            "часов": hours,
            "минут": minutes,
            "секунд": seconds_part,
        },
    }
    if 0 < timing.previous_reply_at <= timing.current_at:
        data["предыдущий ответ Дельты"] = datetime.fromtimestamp(
            timing.previous_reply_at, _MSK
        ).isoformat()
    return (
        "Приложение уже сравнило реальные временные метки этого диалога, зона МСК. "
        "Используй готовую длительность. Повторный calculate для этого готового расчёта не нужен. "
        "Назови понятную длительность в своей обычной манере, округляя до минут при длинной паузе. "
        "Не заменяй часы словом «недолго» и не проси указать уже известные метки. "
        "Это пауза между сообщениями, а не наблюдение за онлайном, местонахождением "
        "или занятостью человека. Не объясняй внутренние вычисления без вопроса. "
        "Реальные часы переписки не меняют вымышленное время RP-сцены. Данные: "
        + json.dumps(data, ensure_ascii=False)
    )
