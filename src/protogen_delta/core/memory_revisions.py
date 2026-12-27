"""Короткие цепочки явных уточнений в личной переписке."""

import re
from collections.abc import Iterable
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
    r"не (?P<old>[\w -]{2,48}?),?\s+а\s+(?P<new>[\w -]{2,64})[.!]?$",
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


def recall_topic(query: str) -> str:
    """Убрать общие слова только из прямого вопроса с различимой темой."""
    if not _RECALL.search(unquoted_control_text(query)):
        return ""
    topic = _GENERIC.sub(" ", _RECALL.sub(" ", query))
    return topic.strip() if recall_terms(topic) else ""


def revision_note(
    topic: str,
    source: str,
    following: Iterable[tuple[str, float]],
    *,
    user: bool = True,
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
    current = set(memory_terms(source))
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
            notes.append(
                f"Возможная отмена пользователем {source_time(at)} {text!r}. Учитывай более позднее решение."
            )
            break
        match = _CORRECTION.fullmatch(text)
        if not user or not match:
            break
        old = set(memory_terms(match["old"]))
        if not old or not old.issubset(current):
            break
        current = set(memory_terms(match["new"]))
        changes.append(f"{source_time(at)} {text!r}")
    if changes:
        notes.insert(0, "Поправка пользователя " + " → ".join(changes))
    return " ".join(notes)


def source_time(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
