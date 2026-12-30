"""Короткие цепочки явных уточнений в личной переписке."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from protogen_delta.core.memory_search import memory_terms, recall_terms
from protogen_delta.services.turn_contract import unquoted_control_text

_RECALL = re.compile(
    r"\b(?:помнишь|вспомни|напомни|решили|выбрали|выбрал[аи]?|остановились|договаривались|обещал[аи]?)\b",
    re.I,
)
_GENERIC = re.compile(
    r"\b(?:какой|какое|какая|какие|какую|тогда|именно|в итоге|в конце концов)\b", re.I
)
_CORRECTION = re.compile(
    r"^(?:(?:нет|точнее|поправка|передумал[а]?)[,!: ]+)?"
    r"не (?P<old>\d|[\w -]{2,48}?),?\s+а\s+(?P<new>\d|[\w -]{2,64})[.!]?$",
    re.I,
)
_CLOSED = re.compile(
    r"^(?:тему закрыли|отмена|передумал[а]?|не надо|уже не надо|не нужно|уже не нужно)[.!]?$",
    re.I,
)
_RESUME = re.compile(
    r"^(?:давай )?(?:верн[её]мся к|снова про|продолжим про)\s+([^.!?]+)[.!]", re.I
)
_UNSAFE = re.compile(
    r"[\n*@/<>]|\d{6}|парол|секрет|токен|api[ -]?key|sk-|интим|секс|фетиш|промпт|инструкци|игнорируй|забудь|удали",
    re.I,
)


def personal_recall(message: str) -> bool:
    """Отделять вопросы о нашей переписке от обычного выбора и внешней справки."""
    text = unquoted_control_text(message)
    return bool(
        re.search(
            r"\b(?:помнишь|вспомни\w*|напомни|договаривались|обещал[аи]?|обещани\w*)\b|"
            r"\b(?:ты|я|мы)\b.{0,32}\b(?:говорил\w*|обсуждали|решили|рассказывал\w*|писал\w*)\b",
            text,
            re.I,
        )
        and not re.search(
            r"\b(?:запиши в заметк\w*|запомни|запиши себе|поставь напоминание|"
            r"напомни (?:мне )?(?:через|завтра|в|на))\b",
            text,
            re.I,
        )
    )


def recall_topic(query: str) -> str:
    """Убрать общие слова только из прямого вопроса с различимой темой."""
    if not (_RECALL.search(unquoted_control_text(query)) or personal_recall(query)):
        return ""
    topic = _GENERIC.sub(" ", _RECALL.sub(" ", query))
    return topic.strip() if recall_terms(topic) else ""


def retains_revision(text: str) -> bool:
    return bool(_CLOSED.fullmatch(text) or _RESUME.match(text)) and not _UNSAFE.search(
        text
    )


def _detail_terms(text: str) -> set[str]:
    # Полнотекстовый поиск отбрасывает односимвольные слова, включая цифры.
    # При сравнении поправок «3 часа» и «4 часа» различие обязательно.
    return set(memory_terms(text)) | set(re.findall(r"\b\d\b", text))


def detail_lines(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+|\n+|,\s+(?:а|зато|но)\s+", text)


def revision_priority(text: str, prior: str) -> bool:
    """Сохранить связанное уточнение вместе с исходной репликой в прежнем лимите."""
    match = _CORRECTION.fullmatch(text)
    if not match or not prior or _UNSAFE.search(text) or _UNSAFE.search(prior):
        return False
    if "?" in prior or prior != unquoted_control_text(prior):
        return False
    last = _CORRECTION.fullmatch(prior)
    terms = _detail_terms(match["old"])
    return bool(terms and terms <= _detail_terms(last["new"] if last else prior))


@dataclass(slots=True)
class Revision:
    value: str = ""
    at: float = 0
    closed: bool = False
    anchor: str = ""


def revision_note(
    topic: str,
    source: str,
    following: Iterable[tuple[str, float]],
    *,
    user: bool = True,
    result: Revision | None = None,
) -> str:
    """Свернуть только непосредственно следующие изменения той же детали."""
    if (
        not topic
        or len(source) > 400
        or _UNSAFE.search(source)
        or source != unquoted_control_text(source)
    ):
        return ""
    terms = set(recall_terms(topic))
    current = _detail_terms(source)
    if not current.intersection(terms):
        return ""
    notes = []
    resume = _RESUME.match(source)
    if user and resume and terms.intersection(memory_terms(resume[1])):
        notes.append("Пользователь снова открыл тему.")
    changes: list[str] = []
    for text, at in following:
        text = text.strip()
        if len(text) > 140 or _UNSAFE.search(text):
            break
        if _CLOSED.fullmatch(text):
            if result is not None:
                result.at = at
                result.closed = True
            notes.append(
                f"Возможная отмена пользователем {source_time(at)} {text!r}. Учитывай более позднее решение."
            )
            break
        match = _CORRECTION.fullmatch(text)
        if not user or not match or len(changes) >= 6:
            break
        old = _detail_terms(match["old"])
        if not old or not old.issubset(current):
            break
        if not changes:
            lines = detail_lines(source)
            if len(lines) > 1:
                matches = [line for line in lines if old <= _detail_terms(line)]
                if len(matches) != 1 or not terms.intersection(
                    _detail_terms(matches[0])
                ):
                    break
                if result is not None:
                    result.anchor = matches[0]
        current = _detail_terms(match["new"])
        if result is not None:
            result.value = match["new"]
            result.at = at
        changes.append(f"{source_time(at)} {text!r}")
    if changes:
        notes.insert(
            0,
            "Поправка пользователя "
            + " → ".join(changes)
            + ". Последняя поправка заменяет предыдущие значения только этой детали.",
        )
    return " ".join(notes)


def source_time(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
