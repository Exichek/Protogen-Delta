"""Проверка предмета разговора перед подстановкой личного воспоминания."""

import re
from collections.abc import Sequence

from protogen_delta.core.memory_search import memory_terms, recall_terms

# Сходство фраз «мой любимый ...» или «как зовут ...» мало говорит о предмете.
_GENERIC = set(
    memory_terms(
        "пожалуйста какой какая какие какое какую как моего моих мою нашу нашего тебя тебе "
        "сколько зовут звали имя кличка любимый нравится поедем едем ездили летим "
        "больше очень опять раньше теперь было стало вчера сейчас вообще помнит "
        "вспомнить можно нужно хочу этого давай хотел почему откуда куда "
        "когда что делал говорил был такой этот расскажи ещё самый"
    )
)
_GROUPS = (
    "пёс пса псу псом собака собачка щенок щенка",
    "кот кошка котёнок котёнка котик",
    "попугай попугая попугаю",
    "фотография фото фотка снимок снимки фотки",
    "машина автомобиль тачка",
    "компьютер комп пк",
    "фильм кино",
    "прикол шутка",
    "смущение смутился",
    "чёлка прядь",
    "усы вибриссы",
    "ссора разругались поругались",
    "прозвище прозвали называл",
)
_WEEK = {
    "пн": "понедельник",
    "вт": "вторник",
    "ср": "среду",
    "чт": "четверг",
    "пт": "пятницу",
    "сб": "субботу",
    "вс": "воскресенье",
}
_DAY = re.compile(r"\b(в|во|на) (пн|вт|ср|чт|пт|сб|вс)\b", re.I)
_DAYS = set(memory_terms(" ".join(_WEEK.values())))


def expand_weekdays(text: str) -> str:
    """Развернуть сокращение с предлогом только для поиска, сохранив саму реплику."""
    return _DAY.sub(lambda m: m[1] + " " + _WEEK[m[2].casefold()], text)


_STEMS = tuple(memory_terms(text) for text in _GROUPS)
_ALIASES = {word: group[0] for group in _STEMS for word in group}
_PETS = {_ALIASES[word] for word in memory_terms("пёс кот попугай")}
_PERSONAL = re.compile(
    r"\b(?:зовут|звали|имя|кличк\w*|любим\w*|(?:едем|ездили|поед\w*|летим|полетим) (?:в|на))\b",
    re.I,
)
_ASK_NAME = re.compile(r"\b(?:зовут|звали|имя|кличк\w*)\b", re.I)
_NAMED = re.compile(
    r"\b(?i:зовут|звали|имя|кличк\w*|назва[лн]\w*|по имени)\b|"
    r"\b(?i:кот\w*|кошк\w*|п[её]с|пса|собак\w*|попуга\w*|щено?к\w*) (?:[—-] )?[А-ЯЁA-Z]\w+"
)
_OTHER = re.compile(
    r"\b(?:друга|подруги|брата|сестры|соседа|коллеги)\b",
    re.I,
)
_NUM = re.compile(r"(?<![\w:])\d+(?:[.,]\d+)?(?!\w)")


def declines_recall(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:не (?:напоминай|вспоминай|возвращайся|поднимай|упоминай)|"
            r"не надо (?:про|вспоминать|напоминать)|(?:закрыли|смени|замн[её]м) тему|тему закрыли)\b",
            text,
            re.I,
        )
    )


def anchors(text: str) -> set[str]:
    return {
        _ALIASES.get(w, w)
        for w in recall_terms(expand_weekdays(text))
        if w not in _GENERIC and not w.isdigit()
    }


def same_subject(query: str, text: str) -> bool:
    """Не подменять названный объект общим шаблоном, другим владельцем или числом."""
    wanted = anchors(query)
    if (
        wanted & _DAYS
        and (days := anchors(text) & _DAYS)
        and not days.intersection(wanted)
    ):
        return False
    if wanted & _PETS and not (wanted & _PETS) <= anchors(text):
        return False
    if wanted & _PETS and _ASK_NAME.search(query) and not _NAMED.search(text):
        return False
    if _PERSONAL.search(query) or wanted & _PETS:
        if wanted and not wanted.intersection(anchors(text)):
            return False
        if _OTHER.findall(query.casefold()) != _OTHER.findall(text.casefold()):
            return False
    numbers = set(_NUM.findall(query))
    return not numbers or numbers <= set(_NUM.findall(text))


def association(
    query: str, documents: list[str], scores: Sequence[float], previous: str = ""
) -> int | None:
    """Сходство с текущей репликой обязательно. Соседний ход может только уточнить тему."""
    words = anchors(query)
    if not words:
        return None
    prior = (
        anchors(previous)
        if previous
        and re.search(
            r"\b(?:опять|ещ[её]|тогда|снова|про это|тот же|там же|а он|а она)\b",
            query,
            re.I,
        )
        else set()
    )
    ranked: list[tuple[float, int, int]] = []
    for i, score in enumerate(scores):
        text = documents[i]
        if not same_subject(query, text):
            continue
        detail = anchors(text)
        if words & _DAYS and not (words & _DAYS) <= detail:
            continue
        shared = min(2, len(detail & words))
        extra = bool(detail & (prior - words))
        ranked.append((score + 0.015 * shared + 0.012 * extra, i, shared))
    if not ranked:
        return None
    ranked.sort(reverse=True)
    value, best, shared = ranked[0]
    # Если предмет вопроса отсутствует в тексте, требуем более уверенный отрыв.
    minimum = 0.79 if shared else 0.81
    if len(ranked) == 1:
        minimum += 0.01 if shared else 0.03
    elif value - ranked[1][0] < (0.015 if shared else 0.025):
        return None
    if scores[best] < minimum:
        return None
    return best
