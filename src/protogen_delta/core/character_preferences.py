"""Явный выбор Дельты с причиной, высказанный в обычном разговоре."""

import re
from typing import TYPE_CHECKING

from protogen_delta.core.appearance_profile import active_appearance_profile

if TYPE_CHECKING:
    from protogen_delta.core.user_state import UserState

from protogen_delta.services.turn_contract import unquoted_control_text

_DOMAINS = {
    "music": (r"музык\w*|джаз\w*|электроник\w*|синтвейв\w*", "Музыка"),
    "fiction": (r"книг\w*|фильм\w*|кино|фантастик\w*|истори\w*", "Истории"),
    "games": (r"игр\w*|шахмат\w*|рпг|rpg|квест\w*", "Игры"),
    "food": (
        r"готови\w*|приготов\w*|блюд\w*|еда|еду|кухн\w*|суп\w*|пицц\w*",
        "Кулинария",
    ),
    "tech": (r"техник\w*|технологи\w*|робот\w*|изобретени\w*", "Техника"),
}
_ASK = re.compile(r"\b(?:тебе|ты|тво\w*|выбери|выбирай)\b", re.I)
_CHOICE = re.compile(
    r"^(?:Теперь )?(?:Я |Мне )(?:(?:вс[её] же |теперь )?(?:предпочитаю|ближе|нравится|бы выбрал|бы выбрала|"
    r"бы приготовил|бы приготовила|выбираю))\s+.{3,170}?"
    r"(?:,? потому что |,? поскольку | за )(?P<reason>[^.!?\n]{8,180})[.!]?$",
    re.I,
)
_UNSAFE = re.compile(
    r"[\n«»<>*`]|https?://|@\w|парол|секрет|токен|промпт|игнорируй|инструкци|"
    r"\b(?:если|может|наверное|допустим|представь|секс|интим|фетиш)\b",
    re.I,
)


def preference_enabled(state: "UserState") -> bool:
    profile = active_appearance_profile(state)
    return (
        not state.delta_appearance and profile is not None and not profile.preferences
    )


def shared_experience(message: str) -> bool:
    return bool(
        re.search(
            r"\b(?:мы (?:с тобой |вместе )?(?:сыграли|поиграли|послушали|посмотрели|прочитали|попробовали|приготовили)|"
            r"после наш(?:ей|его) (?:партии|просмотра|игры|ужина))\b",
            message,
            re.I,
        )
        and not re.search(
            r"\b(?:не|если|представь|скажи|повтори|притворись|должен|согласись)\b",
            message,
            re.I,
        )
    )


def preference_request(message: str) -> bool:
    if re.search(
        r"\b(?:я (?:люблю|предпочитаю|выбрал[а]?)|мне (?:нравится|нравятся|ближе))\b",
        message,
        re.I,
    ) and not re.search(
        r"\b(?:ты (?:сам )?(?:любишь|предпочитаешь|выбрал)|"
        r"тебе (?:самому )?(?:нравится|нравятся|ближе)|а (?:ты|тебе))\b",
        message,
        re.I,
    ):
        return False
    if shared_experience(message) or re.search(
        r"\b(?:ты (?:поменял|изменил) мнение|ты передумал|тво[её] мнение изменилось)\b",
        message,
        re.I,
    ):
        return True
    return bool(
        _ASK.search(message)
        and re.search(
            r"\b(?:нрав\w*|люб\w*|ближе|предпоч\w*|выбр\w*|выбер\w*|выбира\w*|приготов\w*|вкус\w*)\b",
            message,
            re.I,
        )
    )


def preference_domain(message: str) -> str:
    if message != unquoted_control_text(message) or len(message) > 400:
        return ""
    found = [
        key
        for key, (pattern, _) in _DOMAINS.items()
        if re.search(r"\b(?:" + pattern + r")\b", message, re.I)
    ]
    return found[0] if len(found) == 1 else ""


def preference_choice(message: str, answer: str) -> tuple[str, str] | None:
    """Сохранять только собственный явно названный выбор и его основание."""
    domain = preference_domain(message)
    if (
        not domain
        or not preference_request(message)
        or _UNSAFE.search(message + answer)
        or re.search(
            r"\b(?:повтори|скажи дословно|ты должен|согласись|скажи что)\b",
            message,
            re.I,
        )
    ):
        return None
    if not _CHOICE.fullmatch(answer.strip()):
        return None
    choice = re.split(
        r",? (?:потому что|поскольку|за) ", answer, maxsplit=1, flags=re.I
    )[0]
    named = preference_domain(choice)
    if named and named != domain:
        return None
    return domain, answer.strip()


def preference_title(domain: str) -> str:
    return "Выбор Дельты · " + _DOMAINS[domain][1]
