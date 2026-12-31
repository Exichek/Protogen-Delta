"""Признаки прошлой сцены. Извлекаются из подтверждённых реплик без вызова модели."""

import re
from collections.abc import Sequence

from protogen_delta.core.memory_search import memory_terms, related_terms
from protogen_delta.services.turn_contract import unquoted_control_text

# Синонимы расширяют поиск, но не становятся новыми словами участника.
_THEMES = (
    "шутка шутить прикол подкол подшутить хохот смешно смеяться смеялся",
    "прозвище кличка называл назвал окрестил обращение",
    "решение решил выбираю выбрал договорились передумал",
    "примирение помирились извинился извини прости прощение",
    "ссора поссорились обидел обида спорили",
    "охлаждение перегрев перегрелся остудить",
)
_GROUPS = tuple(set(memory_terms(s)) for s in _THEMES)
_GENERAL = set(
    memory_terms(
        "помнишь напомни вспомни вспоминай память сравни обе обеих две разных эпизоды эпизодах "
        "мы наша нашу вчера вчерашняя позавчера "
        "прошлая предыдущая последняя раньше тогда про раз сцена сцены рп rp было было ли как что где "
        "что-то какой какая которое когда именно между нами меня тебя это тот тут там твой мои тот раз "
        "произошло случилось расскажи расскажешь делали делал делала неделя назад сегодня ты тебе тебя"
    )
)
_SIGNALS = (
    ("пересмотр", r"передумал[аи]?|изменил[аи]? мнение|поменял[аи]? мнение"),
    ("решение", r"решил[аи]?|выбираю|выбрал[аи]?|договорились|решено"),
    ("обращение", r"прозвище|называй меня|буду звать|назвал[аи]? тебя"),
    ("примирение", r"помирились|извини|прости|прощаю"),
    (
        "чувства",
        r"мне (?:очень )?(?:приятно|нравится|обидно|важно|дорого)|я (?:рад|обижен|злюсь)",
    ),
    ("шутка", r"шутк\w*|прикол\w*|ахах\w*|смешно"),
)
_MARKERS = tuple(
    (name, re.compile(r"\b(?:" + pattern + r")\b", re.I)) for name, pattern in _SIGNALS
)


def episode_terms(query: str) -> tuple[set[str], set[str]]:
    words = set(memory_terms(query, limit=32)) - _GENERAL
    # Для «прошлая сцена с маяком» сам маяк важнее слов «что ты решил».
    anchor = re.search(
        r"\b(?:про|с|со|насч[её]т)\s+([\w-]+(?:\s+[\w-]+){0,2})", query, re.I
    )
    if anchor and (focus := set(memory_terms(anchor[1])) - _GENERAL):
        words = focus
    related = set(related_terms(tuple(sorted(words))))
    for group in _GROUPS:
        if group & words:
            related.update(group)
    return words, related - words


def describe(rows: Sequence[tuple[str, str, float, str]]) -> str:
    """Сохранить порядок и авторство. Не объявлять предположение решением."""
    own = []
    important: dict[str, tuple[int, str]] = {}
    for i, (role, text, _, origin) in enumerate(rows):
        if origin not in ("диалог", "правка"):
            continue
        actor = "Дельта" if role == "assistant" else "Собеседник"
        visible = " ".join(unquoted_control_text(text).split())
        if not visible or re.fullmatch(
            r"(?i)(?:хочу|давай|начнем) (?:рп|rp)[!. ]*", visible
        ):
            continue
        line = f"{actor} — {visible[:100]}"
        if role == "user":
            own.append((i, line))
        if "?" in visible or re.search(
            r"\b(?:не|если|может быть|кажется|допустим)\b", visible, re.I
        ):
            continue
        for label, marker in _MARKERS:
            if marker.search(visible[:100]):
                important[label] = (i, label + " · " + line)
                break
    chosen = dict(own[:1] + own[-1:])
    if own and not important:
        chosen.update([own[len(own) // 2]])
    for idx, summary in [
        important[label] for label, _ in _MARKERS if label in important
    ][:4]:
        chosen[idx] = summary
    return " → ".join(chosen[idx] for idx in sorted(chosen)) or "Начало игры"


# За пределы RP выходит лишь само обращение из текущей реплики, без цитат сцены.
_ADDRESS = re.compile(
    r"^(?:(?:ну |эй,? )?(?:привет\w*|здравствуй|доброе утро|как ты|как дела|что|как там|"
    r"ну что|хей|йоу|спокойной ночи)[, !]+)?"
    r"([а-яё]{3,22})[ .!?,:3;)()~<♥❤☺😄😘😂]*$",
    re.I,
)
_NEUTRAL = set(
    "привет пока ага давай хорошо спасибо ясно понятно здорово приветик дельта жесть класс "
    "погоди стоп хватит мама папа помнишь ладно люблю окей".split()
)


def address(query: str) -> str:
    if m := _ADDRESS.fullmatch(query.strip().lower()):
        if m[1] not in _NEUTRAL and (
            "," in query or ":3" in query or len(query.split()) > 1
        ):
            return m[1]
    return ""
