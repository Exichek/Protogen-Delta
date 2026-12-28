"""Короткие справки о базовом теле из уже загруженного описания Дельты."""

import re
from collections.abc import Sequence

from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.services.turn_contract import unquoted_control_text

_SIZE = re.compile(
    r"\b(?:вес(?:а|ом|ить|ишь|ит|ил|ила)?|вешу|масса|массы|массой|"
    r"рост(?:а|ом)?|высот[аыу]|кг|килограмм\w*|кило|см|сантиметр\w*|метр\w*|высокий|высокая)\b",
    re.I,
)
_SELF = re.compile(
    r"\b(?:ты|тебя|тебе|тво[йяёиею]|твоего|дельт[аы]|весишь|выглядишь|опиши себя|расскажи о себе|ешь|пь[её]шь)\b",
    re.I,
)
_OTHER = re.compile(
    r"\b(?:меня|мой|моя|моего|моей|мо[её]|его|е[её]|он|она|они|чуж\w*|персонаж\w*|рисунк\w*|"
    r"я|вешу|арт(?:е|а|у|ом)?|фото\w*|файл\w*|модел\w*|код\w*|цен\w*|населени\w*|объект\w*|"
    r"компьютер\w*|кот(?:а|ик|ика)?|собак\w*|рейтинг\w*|протоген(?:ы|ов|ам|ами|ах)|средн\w*|обычн\w* протоген\w*)\b",
    re.I,
)
_APPEARANCE = re.compile(
    r"\b(?:выглядишь|внешност\w*|облик\w*|тел[аоу]|опиши себя|расскажи о себе|кто ты)\b",
    re.I,
)
_SHORT = re.compile(
    r"(?:(?:а|и|ну|тогда) )*(?:(?:како[йяе]|сколько|какого) )?(?:у тебя )?"
    r"(?:вес|масса|рост[а]?|высота|весишь|(?:в )?(?:кг|кило|килограммах|метрах|см|сантиметрах)|"
    r"(?:точно )?\d{1,3}(?:[.,]\d+)?(?: (?:или )?\d{1,3})?(?: (?:кг|см))?|"
    r"ты раньше говорил(?:а)?(?: (?:что|про))? \d{1,3}(?: кг| см)?|точно|ты (?:точно )?уверен[а]?)[?!. )]*",
    re.I,
)
_DETAILS = (
    (r"шерст\w*|окрас\w*|грив\w*|хохол\w*|пушист\w*", "Основная шерсть"),
    (r"брон\w*|одежд\w*|одет\w*|пластин\w*|панел\w*", "Нагрудная пластина"),
    (r"брон\w*|одежд\w*|одет\w*", "Обычно твою внешность"),
    (r"пальц\w*|подушеч\w*|лап\w*|когт\w*", "Руки сохраняют"),
    (r"хвост\w*", "Хвост вытянутый"),
    (r"уш(?:и|ей|ами|ки|ек)|уха|ухо|крыл\w*", "Одна голова"),
    (r"рот|рта|ртом|ешь|пь[её]шь|питаешься", "Визор —"),
)
_DETAIL_PATTERNS = [
    (re.compile(r"\b(?:" + pattern + r")\b", re.I), prefix)
    for pattern, prefix in _DETAILS
]


def _visible(text: str) -> bool:
    return (
        len(text) <= 400
        and text == unquoted_control_text(text)
        and not _OTHER.search(text)
    )


def full_body_allowed(text: str) -> bool:
    """Не выдавать размер всего тела за ответ о детали или о чужом облике."""
    return not part_weight(text) and not re.search(
        r"\b(?:у меня|у него|у не[её]|моего персонажа|мой персонаж|мо[яеёий] (?:визор|хвост|лапы|уши))\b",
        text,
        re.I,
    )


def part_weight(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:весит|вес|масса|массу)\s+(?:тво\w*\s+)?"
            r"(?:хвост\w*|визор\w*|лап\w*|уш\w*|шерст\w*)\b",
            text,
            re.I,
        )
    )


def own_measurements(text: str) -> bool:
    """Отличать собственные параметры от вопросов о размере предмета."""
    if part_weight(text) or not (
        _SIZE.search(text) and _SELF.search(text) and _visible(text)
    ):
        return False
    if re.search(
        r"\b(?:весит|вес|масса|рост|высота)\s+"
        r"(?:твоего|твоей|моего|моей|твоих|твой|тво[яёе]|эт\w*|хвост\w*|визор\w*)\b",
        text,
        re.I,
    ):
        return False
    return bool(
        re.search(
            r"\b(?:весишь|весил[аи]?|тво[йяёиею]|у тебя|дельт[аы]|"
            r"ты (?:сам |сейчас )?(?:како\w*|сколько|высок\w*|высоты|рост[а]?|ростом|весом|\d+)|"
            r"(?:роста|ростом|веса|весом|сколько) ты|ты .{0,30}\d+\s*(?:кг|см))\b",
            text,
            re.I,
        )
    )


def _follows_size(text: str, history: Sequence[ConversationTurn], user_id: int) -> bool:
    compare = bool(re.fullmatch(r"(?:а |и )?ты[?!. )]*", text, re.I))
    if not compare and not _SHORT.fullmatch(text):
        return False
    for turn in reversed(history[-4:]):
        if (
            turn.context_closed
            or turn.technical_topic_closed
            or turn.proactive
            or turn.outgoing_id
            or turn.outside_roleplay
            or turn.sender_id not in {None, user_id}
        ):
            break
        prior = turn.user_message.strip()
        if prior != unquoted_control_text(prior):
            break
        if compare:
            return bool(
                _SIZE.search(prior)
                and re.search(r"\b(?:я|мой|у меня|вешу|протогенов)\b", prior, re.I)
                and not re.search(
                    r"\b(?:файл\w*|проект\w*|модел\w*|кот\w*|п[её]с|персонаж\w*)\b",
                    prior,
                    re.I,
                )
            )
        if own_measurements(prior) or (
            _visible(prior) and _SELF.search(prior) and _APPEARANCE.search(prior)
        ):
            return True
        if not _SHORT.fullmatch(prior):
            break
    return False


def body_details(
    text: str, body: str, history: Sequence[ConversationTurn] = (), user_id: int = 0
) -> str:
    """Выбирать факты только по собственным репликам. Ответы и названные числа не источник."""
    text = text.strip()
    if not body or not _visible(text):
        return ""
    direct = bool(_SELF.search(text))
    parts = []
    if (
        own_measurements(text)
        or _follows_size(text, history, user_id)
        or re.fullmatch(
            r"(?:дельта[, ]+)?(?:кто ты|расскажи о себе)[?!. )]*", text, re.I
        )
    ):
        size = next(
            (
                line.partition(". ")[0]
                for line in body.splitlines()
                if line.startswith("Рост около ")
            ),
            "",
        )
        if size:
            parts.append(size.rstrip(".") + ".")
    if direct:
        if part_weight(text):
            parts.append("Масса отдельной части тела не указана.")
        for pattern, prefix in _DETAIL_PATTERNS:
            if pattern.search(text):
                parts.extend(
                    line for line in body.splitlines() if line.startswith(prefix)
                )
        if parts and re.search(r"\bпальц\w*", text, re.I):
            parts.append("Точное число пальцев в базовом описании не указано.")
    if not parts:
        return ""
    return (
        "Базовый образ Дельты. "
        + " ".join(parts)
        + " При расхождении с прежним ответом или догадкой опирайся на эти сведения. "
        "Не придумывай причину расхождения. Отвечай только о том, что спросили."
    )
