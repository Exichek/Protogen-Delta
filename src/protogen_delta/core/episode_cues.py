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
    (
        "любимый момент",
        r"мой любимый момент|моя любимая шутка|особенно понравил(?:ся|ось)|хочу запомнить",
    ),
    ("традиция", r"наша традиция|нашей традицией|наш ритуал|наш[ау] шутк[ау]"),
    ("ссора", r"поссорились|я обиделся|меня задело|мне обидно|мне неприятно"),
    ("пересмотр", r"передумал[аи]?|изменил[аи]? мнение|поменял[аи]? мнение"),
    ("решение", r"решил[аи]?|выбираю|выбрал[аи]?|договорились|решено"),
    ("обращение", r"прозвище|называй меня|буду звать|назвал[аи]? тебя"),
    ("примирение", r"помирились|извини|прости|прощаю|я больше не злюсь"),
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
    if name := re.search(
        r"\b(?:называл|назвал|звал|окрестил)[аи]? (?:тебя|меня) ([а-яё]{3,24})\b",
        query,
        re.I,
    ):
        words = set(memory_terms(name[1])) - _GENERAL or words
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
        for sentence in re.findall(r"[^.!?]+[.!?]?", visible):
            if "?" in sentence or re.search(
                r"\b(?:если|может быть|кажется|допустим|не(?! злюсь))\b", sentence, re.I
            ):
                continue
            for label, marker in _MARKERS:
                if label == "любимый момент" and role != "assistant":
                    continue
                if found := marker.search(sentence):
                    start = max(0, found.start() - 28)
                    end = start + 94
                    excerpt = ("…" if start else "") + sentence[start:end].strip()
                    important[label] = (i, f"{label} · {actor} — {excerpt}")
                    break
    chosen = dict(own[:1] + own[-1:])
    if own and not important:
        chosen.update([own[len(own) // 2]])
    selected: dict[int, list[str]] = {}
    for idx, summary in important.values():
        selected.setdefault(idx, []).append(summary)
    for idx, details in selected.items():
        chosen[idx] = " / ".join(details)
    return " → ".join(chosen[idx] for idx in sorted(chosen)) or "Начало игры"


def association_terms(query: str) -> set[str]:
    """Два содержательных слова в короткой реплике, без цитат и просьб забыть."""
    if (
        len(query) > 155
        or query != unquoted_control_text(query)
        or re.search(
            r"\b(?:не|нет|забудь|хватит|стоп|перестань|прекрати|удали|без|обидно)\b|https?://",
            query,
            re.I,
        )
    ):
        return set()
    stop = set(
        memory_terms(
            "опять снова совсем теперь очень только просто сейчас давай хорошо спасибо больше люблю нравится"
        )
    )
    keys = {
        w
        for w in set(memory_terms(query)) - _GENERAL - stop
        if len(w) >= 3 and w.isalpha()
    }
    return keys if 2 <= len(keys) <= 7 else set()


def response_kind(text: str) -> str:
    """Реакция самого Дельты. Выводим только метку, без слов старой игры."""
    clean = unquoted_control_text(text)
    if re.search(
        r"\b(?:не надо|не нравится|хватит|мне неприятно|не хочу|перестань|забудь)\b",
        clean,
        re.I,
    ):
        return "стоп"
    for sentence in re.split(r"(?<=[.!?])\s+", clean):
        if "?" in sentence or re.search(
            r"\b(?:не|если|может|допустим|твой|тебе)\b", sentence, re.I
        ):
            continue
        for label, marker in _MARKERS:
            if label in ("любимый момент", "традиция", "шутка") and marker.search(
                sentence
            ):
                return label
    return ""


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
