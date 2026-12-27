"""Незаконченные совместные темы. Не ставят напоминаний и не создают отправок."""

import hashlib
import re
from collections.abc import Mapping

from protogen_delta.services.turn_contract import unquoted_control_text

TTL = 7 * 86400
PREFIX = "thread:"
_TOPICS = {
    "ears": (r"ушки|уши|ушами|ушам|ушек|ушкам|ушками|ушей", "рисунок ушей"),
    "face": (
        r"мордочк\w*|визор\w*|аватарк\w*|зигзаг\w*",
        "вариант мордочки или визора",
    ),
    "art": (r"рисун\w*|рисовк\w*|арт(?:ы|а|у|ом)?|эскиз\w*|портрет\w*", "рисунок"),
    "motion": (r"анимаци\w*|моргани\w*|гифк\w*", "анимация"),
    "story": (r"рассказ\w*|сюжет\w*|сценари\w*", "рассказ или сюжет"),
    "music": (r"трек\w*|мелоди\w*|музык\w*", "музыка"),
}
_START = re.compile(
    r"(?:(?:я|давай|сегодня|завтра|послезавтра|потом|вечером|позже|ещё|еще)\s+){0,4}"
    r"(?:дорисую|нарисую|доделаю|допишу|покажу|скину|пришлю|верн[её]мся к|сравним)\s+",
    re.I,
)
_FINISH = re.compile(
    (
        r"\b(?:отмена|отменяю|отменил[аи]?|передумал[аи]?|забудь|закрыли|не будем к этому возвращаться|не буду|не надо|"
        r"не возвращайся|не обсуждаем|больше не|уже (?:показал[аи]?|прислал[аи]?|скинул[аи]?)|"
        r"дорисовал[аи]?|доделал[аи]?|дописал[аи]?|обсудили|выбрали|готово)\b"
    ),
    re.I,
)
_CONTINUE = re.compile(
    (
        r"(?:ну |и )?(?:как(?: тебе)?|вот|зацени|смотри|вот что вышло|вот что получилось|"
        r"доделал[аи]?|дорисовал[аи]?|помнишь что я обещал[а]?|"
        r"на ч[её]м (?:мы )?остановились)[?!. )(:3]*"
    ),
    re.I,
)


def thread_change(message: str) -> tuple[str, str] | None:
    text = message.strip()
    if (
        not text
        or len(text) > 140
        or text != unquoted_control_text(text).strip()
        or re.search(
            (
                r"[?*><\n]|https?://|\b(?:он|она|они|если|может|возможно|наверное|попросил\w*|скажи|"
                r"код|пример|слова|цитата)\b"
            ),
            text,
            re.I,
        )
    ):
        return None
    topics = _topics(text)
    finished = next(
        (
            m
            for m in _FINISH.finditer(text)
            if not re.search(r"\bне(?:\s+\w+){0,2}\s*$", text[: m.start()], re.I)
        ),
        None,
    )
    if finished:
        if len(topics) == 1:
            return ("close", topics[0])
        if re.fullmatch(
            (
                r"(?:я )?(?:передумал[аи]?|отмена|готово|уже (?:показал[аи]?|прислал[аи]?|скинул[аи]?)|"
                r"забудь (?:все )?(?:открытые )?темы|тему закрыли|"
                r"не будем к этому возвращаться)[.! ]*"
            ),
            text,
            re.I,
        ):
            return ("clear" if "темы" in text.casefold() else "last", "")
    elif (
        len(topics) == 1
        and _START.match(text)
        and not re.search(
            r"\b(?:не|нет|вряд|но|чуж\w*|его|е[её]|им|ему|ей)\b", text, re.I
        )
    ):
        return ("open", topics[0])
    return None


def _topics(text: str) -> list[str]:
    topics = [
        key
        for key, (pattern, _) in _TOPICS.items()
        if re.search(r"\b(?:" + pattern + r")\b", text, re.I)
    ]
    name = re.search(
        r"\b[Рр]исун(?:ок|ка|ку|ком|ке)\s+([А-ЯЁ][а-яё]{2,23})(?=$|[\s.!,:?])", text
    )
    if name and "art" in topics:
        title = hashlib.sha256(name[1].casefold().encode()).hexdigest()[:16]
        topics = [("art@" + title if key == "art" else key) for key in topics]
    return topics


def thread_relevant(message: str, *, has_image: bool) -> bool:
    text = unquoted_control_text(message).strip()
    return bool(_topics(text) or _CONTINUE.fullmatch(text) or (has_image and not text))


def thread_hint(message: str, values: Mapping[str, str], *, has_image: bool) -> str:
    text = unquoted_control_text(message).strip()
    if _FINISH.search(text) or _START.match(text):
        return ""
    active = [
        key.removeprefix(PREFIX)
        for key in values
        if key.startswith(PREFIX)
        and key.removeprefix(PREFIX).partition("@")[0] in _TOPICS
    ]
    relevant = _topics(text)
    if not relevant and not (_CONTINUE.fullmatch(text) or (has_image and not text)):
        return ""
    candidates = [
        key
        for key in active
        if (not relevant or key in relevant or key.partition("@")[0] in relevant)
        and (not has_image or key not in {"music", "story"})
    ]
    if len(candidates) != 1:
        return ""
    return (
        "Возможная связь с недавним планом собеседника — "
        + _TOPICS[candidates[0].partition("@")[0]][1]
        + ". "
        "Сверь с текущими словами и доступным вложением. Это не доказательство выполнения или содержания файла. "
        "Если связь неясна, не навязывай её. Не обещай напомнить."
    )
