"""Консервативно распознавать собственный нейтральный план с явным днём."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from protogen_delta.services.turn_contract import unquoted_control_text

MSK = timezone(timedelta(hours=3))
TOPICS = {
    "interview": r"собеседовани\w*",
    "exam": r"экзамен\w*|зач[её]т\w*",
    "presentation": r"презентаци\w*|выступлени\w*",
    "project": r"защит[ау]\s+(?:диплом\w*|проект\w*)",
    "release": r"релиз\w*",
    "competition": r"турнир\w*|соревновани\w*",
}
# Только явно отложенная беседа. Не извлекаем произвольные личные темы.
_DISCUSSION = re.compile(
    r"(?:давай\s+)?(?:верн[её]мся\s+(?P<day>завтра|послезавтра)\s+к\s+"
    r"|(?P<when>завтра|послезавтра)\s+верн[её]мся\s+к\s+)"
    r"(?P<topic>книге|книгам|фильму|фильмам|музыке|проекту|дизайну|рисунку|рассказу)[.!]?",
    re.I,
)


def discussion_topic(text: str) -> str:
    match = _DISCUSSION.fullmatch(text.strip())
    return match["topic"].casefold() if match else ""


_DAY = re.compile(r"\b(?:сегодня|завтра|послезавтра|\d{4}-\d{2}-\d{2})\b", re.I)
_OWN = re.compile(
    r"\b(?:у\s+меня|мне\s+предстоит|пойду|поеду|буду|иду|сдаю|сдам|выступаю|"
    r"участвую|защищаю|запускаю|я\s+(?:(?:сегодня|завтра|послезавтра)\s+)?на)\b",
    re.I,
)
_UNCERTAIN = re.compile(
    r"\b(?:если|может|возможно|наверно|наверное|вряд|допустим|представь|например|"
    r"спросил\w*|сказал\w*|говорил\w*|рассказал\w*|думаю)\b",
    re.I,
)
_SENSITIVE = re.compile(
    r"\b(?:врач\w*|медицин\w*|больниц\w*|диагноз\w*|болезн\w*|лечени\w*|"
    r"секс\w*|интим\w*|свидани\w*|псих\w*|похорон\w*|смерт\w*)\b",
    re.I,
)
_CLOSED = re.compile(
    r"\b(?:не|нет|отмен\w*|перен[её]с\w*|передумал\w*|прош[её]л|прошла|"
    r"сдал\w*|сходил\w*|состоял\w*|закончил\w*|завершил\w*)\b",
    re.I,
)
_STOP = re.compile(
    r"(?:^|[.!?\n])\s*(?:дельта[,\s]+)?(?:пожалуйста[,\s]+)?"
    r"(?:не\s+(?:спрашивай|напоминай|интересуйся|надо (?:спрашивать|напоминать))|забудь)\b",
    re.I,
)
_SECRET = re.compile(
    r"sk-[\w-]+|\b(?:пароль|password|api[_ -]?key|токен|ключ)\b|\d{10,}", re.I
)
_COMPLETED = re.compile(
    r"\b(?:прош[её]л|прошла|сдал\w*|сходил\w*|состоял\w*|закончил\w*|завершил\w*)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class FollowupPlan:
    topic: str
    source: str
    event_day: str
    due_at: float
    expires_at: float


def visible_plan_text(text: str) -> str:
    """Пересылки отсекаются вызывающим кодом; здесь убрать цитаты и команды."""
    if not 1 <= len(text) <= 600 or text.lstrip().startswith(("/", "*")):
        return ""
    return unquoted_control_text(text).strip()


def followup_topics(text: str) -> tuple[str, ...]:
    return tuple(
        key
        for key, pattern in TOPICS.items()
        if re.search(r"\b(?:" + pattern + r")\b", text, re.I)
    )


def closes_followups(text: str) -> bool:
    return bool(_STOP.search(text))


def followup_preference(text: str) -> bool | None:
    """Явный отказ относится ко всем планам; отдельная отмена не меняет настройку."""
    if re.search(
        r"(?:^|[.!?\n])\s*(?:дельта[,\s]+)?(?:пожалуйста[,\s]+)?"
        r"не\s+(?:спрашивай|интересуйся|надо спрашивать)\b.{0,40}\bплан\w*",
        text,
        re.I,
    ):
        return False
    if re.match(
        r"(?:можешь|разрешаю)\s+(?:снова\s+)?(?:спрашивать|интересоваться)\b.{0,40}\bплан\w*",
        text,
        re.I,
    ):
        return True
    return None


def closed_followup_topics(text: str) -> tuple[str, ...]:
    if "?" in text or _UNCERTAIN.search(text):
        return ()
    if re.search(r"\b(?:ещ[её]|пока) не сдал[аи]?\b", text, re.I):
        return ()
    completed = any(
        not re.search(r"\bне(?:\s+\w+){0,2}\s*$", text[: m.start()], re.I)
        or m[0].casefold().startswith("сдал")
        for m in _COMPLETED.finditer(text)
    )
    rejected = re.search(r"\bне\s+(?:пойду|буду|сдам|участвую|иду|еду)\b", text, re.I)
    cancelled = any(
        not re.search(r"\bне(?:\s+\w+){0,2}\s*$", text[: match.start()], re.I)
        for match in re.finditer(
            r"\b(?:отмен\w*|перен[её]с\w*|передумал\w*)\b", text, re.I
        )
    )
    if re.search(
        r"\b(?:не (?:возвращайся|возвращаемся|будем возвращаться)|"
        r"не надо возвращаться|давай не будем продолжать|мы уже обсудили|тему закрыли)\b",
        text,
        re.I,
    ):
        return ("discussion",)
    return followup_topics(text) if completed or rejected or cancelled else ()


def closed_followup_days(text: str, now: float) -> tuple[str, ...] | None:
    """Дни завершённого события; None — без даты, () — неоднозначный срок."""
    if not _COMPLETED.search(text):
        return None
    days = re.findall(
        r"\b(?:послезавтра|завтра|сегодня|позавчера|вчера|\d{4}-\d{2}-\d{2}|"
        r"на\s+прошлой\s+неделе|неделю\s+назад)\b",
        text,
        re.I,
    )
    if not days:
        return (
            ()
            if re.search(
                r"\b(?:прошл\w*|назад|раньше|позже|понедельник\w*|вторник\w*|"
                r"сред[ауе]|четверг\w*|пятниц\w*|суббот\w*|воскресень\w*)\b",
                text,
                re.I,
            )
            else None
        )
    if len(days) != 1:
        return ()
    today = datetime.fromtimestamp(now, MSK).date()
    value = " ".join(days[0].casefold().split())
    offsets = {
        "позавчера": -2,
        "вчера": -1,
        "сегодня": 0,
        "завтра": 1,
        "послезавтра": 2,
        "неделю назад": -7,
    }
    if value in offsets:
        return ((today + timedelta(days=offsets[value])).isoformat(),)
    if value == "на прошлой неделе":
        start = today - timedelta(days=today.weekday() + 7)
        return tuple((start + timedelta(days=index)).isoformat() for index in range(7))
    try:
        return (datetime.strptime(value, "%Y-%m-%d").date().isoformat(),)
    except ValueError:
        return ()


def extract_followup_plan(text: str, now: float) -> FollowupPlan | None:
    """Не угадывать срок; спросить после указанного дня, а не в разгар события."""
    visible = visible_plan_text(text)
    discussion = _DISCUSSION.fullmatch(text.strip())
    if discussion:
        offset = (
            1 if (discussion["day"] or discussion["when"]).casefold() == "завтра" else 2
        )
        date = datetime.fromtimestamp(now, MSK).date() + timedelta(days=offset)
        start = datetime.combine(date, datetime.min.time(), MSK)
        return FollowupPlan(
            "discussion",
            visible,
            date.isoformat(),
            (start + timedelta(hours=12)).timestamp(),
            (start + timedelta(days=1)).timestamp(),
        )
    topics = followup_topics(visible)
    days = list(_DAY.finditer(visible))
    if (
        len(topics) != 1
        or len(days) != 1
        or "?" in visible
        or visible != text.strip()
        or _SECRET.search(visible)
        or not _OWN.search(visible)
        or _UNCERTAIN.search(visible)
        or _SENSITIVE.search(visible)
        or _CLOSED.search(visible)
    ):
        return None
    today = datetime.fromtimestamp(now, MSK).date()
    value = days[0].group().casefold()
    if value in {"сегодня", "завтра", "послезавтра"}:
        day = today + timedelta(
            days={"сегодня": 0, "завтра": 1, "послезавтра": 2}[value]
        )
    else:
        try:
            day = datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            return None
    if not today <= day <= today + timedelta(days=14):
        return None
    due = datetime.combine(day + timedelta(days=1), datetime.min.time(), MSK).replace(
        hour=12
    )
    return FollowupPlan(
        topics[0],
        visible,
        day.isoformat(),
        due.timestamp(),
        (due + timedelta(days=3)).timestamp(),
    )


# Разные события одного типа в один день различаются ещё и предметом.
_SUBJECT = re.compile(
    r"\b(?:экзамен\w*|зач[её]т\w*)\s+по\s+([а-яёa-z-]+(?:\s+(?!(?:и|на|уже|я|мне|мы|так|в|у|ещ[её]|не|"
    r"сегодня|завтра|послезавтра|вчера|отмен\w*|перен\w*|сдал\w*|прош\w*|закончил\w*|"
    r"завершил\w*|состо\w*|будет)\b)[а-яёa-z-]+){0,2})",
    re.I,
)
_EVENT_LABELS = {
    "exam": "экзамен",
    "interview": "собеседование",
    "presentation": "презентация",
    "project": "защита проекта",
    "release": "релиз",
    "competition": "соревнование",
}


def plan_label(source: str) -> str:
    if topic := discussion_topic(source):
        return "вернуться к " + topic
    keys = followup_topics(source)
    label = _EVENT_LABELS[keys[0]] if len(keys) == 1 else "план"
    if subject := plan_subject(source):
        label += " по " + subject
    return label


_DISCIPLINES = {
    "book": r"книг[а-яё]*",
    "film": r"фильм[а-яё]*",
    "music": r"музык[а-яё]*",
    "design": r"дизайн[а-яё]*",
    "project": r"проект[а-яё]*",
    "art": r"рисун[а-яё]*",
    "story": r"рассказ(?:а|у|е|ом|ы)?",
}
_MOVE = re.compile(r"\bперен(?:[её]с|есл[аи]|ошу|осим|если)\b", re.I)
_AGAIN = re.compile(r"^(?:можешь|можно|разрешаю) снова спрашивать\b", re.I)


def plan_subject(text: str) -> str:
    m = _SUBJECT.search(text)
    return " ".join(m[1].casefold().split())[:60] if m else ""


def plan_key(topic: str, source: str) -> str:
    if topic == "discussion":
        return next(
            (
                "discussion@" + key
                for key, pattern in _DISCIPLINES.items()
                if re.search(r"\b" + pattern + r"\b", source, re.I)
            ),
            topic,
        )
    subject = plan_subject(source)
    return "exam@" + subject if topic == "exam" and subject else topic


def split_exams(message: str) -> tuple[str, ...]:
    """Два явно названных предмета одного дня. Остальные перечисления не угадывать."""
    m = re.fullmatch(
        r"((?:(?:у меня|сегодня|завтра|послезавтра) ){2})экзамен[ы]? по ([а-яё-]+) и "
        r"(?:(?:экзамен )?по )?([а-яё-]+)[.!]?",
        message.strip(),
        re.I,
    )
    if m and not _SENSITIVE.search(message) and not _SECRET.search(message):
        return tuple(m[1] + "экзамен по " + v for v in (m[2], m[3]))
    return (message,)


def plan_reference(text: str) -> str:
    topics = followup_topics(text)
    if len(split_exams(text)) > 1 or len(_SUBJECT.findall(text)) > 1:
        return ""
    if topics:
        return plan_key(topics[0], text) if len(topics) == 1 else ""
    keys = [
        key
        for key, pattern in _DISCIPLINES.items()
        if re.search(r"\b" + pattern + r"\b", text, re.I)
    ]
    return "discussion@" + keys[0] if len(keys) == 1 else ""


@dataclass(frozen=True, slots=True)
class PlanEdit:
    action: str
    key: str
    days: tuple[str, ...] | None = None
    destination: str = ""
    outcome: str = ""


def plan_outcome(text: str) -> str:
    if re.search(
        r"\b(?:отмен\w*|передумал\w*|не (?:пойду|буду|сдам|участвую|иду|еду))\b",
        text,
        re.I,
    ):
        return "cancelled"
    if "exam" in followup_topics(text) and re.search(r"\bне сдал[аи]?\b", text, re.I):
        return "failed"
    if _COMPLETED.search(text) or re.search(r"\bобсудили\b", text, re.I):
        return "finished"
    return "closed"


def plan_edit(message: str, now: float, target: str | None = None) -> PlanEdit | None:
    text = visible_plan_text(message)
    if (
        not text
        or text != message.strip()
        or _UNCERTAIN.search(text)
        or _SECRET.search(text)
        or re.search(
            r"\b(?:он|она|они|друг|подруга|друга|подруги|цитата|пример|код)\b",
            text,
            re.I,
        )
    ):
        return None
    key = plan_reference(text)
    ref = plan_reference(target) if target else ""
    if (
        target is not None
        and not key
        and not re.fullmatch(
            r"(?:я )?(?:уже )?(?:не спрашивай(?: об этом)?|не надо спрашивать|забудь|сдал[аи]?|отменили|"
            r"закончил[аи]?|обсудили|закрыли|перенесли на (?:завтра|послезавтра))[.! ]*",
            text,
            re.I,
        )
    ):
        return None
    if target is not None and (not key or key == "exam"):
        if not ref or (key and ref.split("@")[0] != key):
            return None
        key = ref
    if "?" in text:
        return PlanEdit("read", key) if key else None
    if closes_followups(text):
        forget = bool(re.search(r"\bзабудь\b", text, re.I))
        if forget and re.fullmatch(
            r"забудь (?:(?:мои|все|эти) )?планы[.! ]*", text, re.I
        ):
            return PlanEdit("forget", "*")
        if key or re.fullmatch(
            r"не (?:спрашивай|напоминай|надо спрашивать)(?: об этом)?[.! ]*", text, re.I
        ):
            return PlanEdit("forget" if forget else "mute", key)
    if key and _AGAIN.match(text):
        return PlanEdit("allow", key)
    if key and re.fullmatch(r"(?:снова открой|открой снова|переоткрой) .+", text, re.I):
        dates = _DAY.findall(text)
        if len(dates) <= 1:
            return PlanEdit(
                "reopen", key, destination=dates[0].casefold() if dates else ""
            )
        return None
    if key and _MOVE.search(text) and not re.search(r"\bне\b", text, re.I):
        days = _DAY.findall(text)
        if len(days) > 1:
            return None
        return PlanEdit("move", key, destination=days[0].casefold() if days else "")
    if not key and re.fullmatch(
        r"(?:тему закрыли|мы уже обсудили|не возвращайся к этому)[.! ]*", text, re.I
    ):
        return PlanEdit("close", "discussion", outcome=plan_outcome(text))
    if not key:
        return None
    changed = closed_followup_topics(text)
    if (
        changed
        or (
            key.startswith("discussion@")
            and re.search(r"\b(?:отменили|отменяю|обсудили)\b", text, re.I)
            and not re.search(r"\bне\b", text, re.I)
        )
        or (
            target
            and re.fullmatch(
                r"(?:я )?(?:уже )?(?:сдал[аи]?|отменили|закончил[аи]?|обсудили|закрыли)[.! ]*",
                text,
                re.I,
            )
        )
    ):
        return PlanEdit(
            "close", key, closed_followup_days(text, now), outcome=plan_outcome(text)
        )
    if re.search(r"\b(?:помнишь|напомни|когда|что там)\b", text, re.I):
        return PlanEdit("read", key)
    return None


def moved_plan(source: str, destination: str, now: float) -> FollowupPlan | None:
    """Сохранить предмет исходного плана, не перенося старый день в подсказку."""
    topic = discussion_topic(source)
    if topic:
        return extract_followup_plan(f"Вернёмся {destination} к {topic}", now)
    return extract_followup_plan(_DAY.sub(destination, source, count=1), now)
