"""Расширять бюджет только для собственной явной просьбы изучить код Дельты."""

import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar

from protogen_delta.core.emoticons import visible_style_text

SOURCE_STUDY_ROUNDS = 8
SOURCE_STUDY_CALLS = 18
current_source_study: ContextVar[bool] = ContextVar("source_study", default=False)

_ACTION = re.compile(
    r"\b(?:прочитай|почитай|дочитай|читай|изучи|изучай|разбери|разбирай|"
    r"проанализируй|исследуй|посмотри|проверь|глянь|поковыряй|покопайся|"
    r"разберись|загляни|найди|пройдись|изучим|прочитать|почитать|дочитать|"
    r"изучить|изучать|разобрать|посмотреть|проверить|проанализировать|"
    r"поковырять|покопаться|разобраться)\b",
    re.I,
)
_SELF = r"(?:[ст]во(?:й|я|[её]|и|ю|его|ему|ей|им|их|[её]м|ими)|собственн\w*|дельт\w*)"
_SUBJECT = r"(?:код\w*|исходник\w*|репозитор\w*|промпт\w*|лор\w*)"
_OWN_SOURCE = re.compile(
    rf"\b{_SELF}\b[^.!?;\n]{{0,80}}\b{_SUBJECT}\b|"
    rf"\b{_SUBJECT}\b[^.!?;\n]{{0,80}}\b{_SELF}\b",
    re.I,
)
_FILE = (
    r"(?:(?:project/|core/|services/|repositories/|handlers/|personality/)"
    r"[\w/.-]+\.(?:py|txt|md|js|html|json)|"
    r"(?:core|body|protogen_lore|rp|adult_rp)\.txt)"
)
_QUOTED_FILE = re.compile(rf"(?<!`)`({_FILE})`(?!`)|«({_FILE})»|\"({_FILE})\"")
_SOURCE_FILE = re.compile(rf"(?<![\w/]){_FILE}(?![\w/])", re.I)
_NEGATION = re.compile(
    r"\b(?:не|нельзя|незачем|запрещаю)\s+"
    r"(?:(?:надо|нужно|тебе|сейчас|пока|больше|стоит|следует|просил|прошу|хочу)\s+){0,4}$",
    re.I,
)


def source_study_requested(controls: Sequence[str]) -> bool:
    for message in controls:
        # Имя файла в обратных кавычках — цель чтения, команды внутри цитат скрыты.
        visible = visible_style_text(
            _QUOTED_FILE.sub(
                lambda match: next(value for value in match.groups() if value), message
            )
        )
        for clause in re.split(r"(?<=[.!?;])\s+|\n", visible):
            actions = list(_ACTION.finditer(clause))
            for index, action in enumerate(actions):
                end = (
                    actions[index + 1].start()
                    if index + 1 < len(actions)
                    else len(clause)
                )
                prefix = clause[: action.start()]
                closed_before = re.search(
                    r"\bне\s+(?:трогай|читай|изучай|разбирай|смотри)\b", prefix, re.I
                )
                begin = 0 if index == 0 and not closed_before else action.start()
                subject = clause[begin:end]
                if not (_OWN_SOURCE.search(subject) or _SOURCE_FILE.search(subject)):
                    continue
                if _NEGATION.search(prefix):
                    continue
                if action[0].endswith(("ть", "ться")) and not re.search(
                    r"\b(?:можешь|можно|попробуй|давай|хочешь|предлагаю)\b",
                    prefix,
                    re.I,
                ):
                    continue
                return True
    return False


@contextmanager
def source_study_scope(enabled: bool) -> Iterator[None]:
    token = current_source_study.set(enabled)
    try:
        yield
    finally:
        current_source_study.reset(token)
