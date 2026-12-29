"""Явные пожелания к дистанции в обычной личной беседе."""

import re
from dataclasses import dataclass

from protogen_delta.services.turn_contract import unquoted_control_text

_ALONE = re.compile(
    r"^(?:(?:я )?хочу |мне (?:хочется |нужно ))побыть (?:один|одной|одному|наедине с собой)$|"
    r"^(?:дай мне |оставь мне )немного (?:пространства|времени для себя)$",
    re.I,
)
_NO_TOUCH = re.compile(
    r"^(?:(?:пока |сейчас )?(?:давай )?(?:без (?:ласки|ласк|нежности|флирта)|"
    r"не (?:обнимай|трогай|флиртуй)(?: меня| со мной)?))$",
    re.I,
)
_JOINT_PAUSE = re.compile(
    r"^(?:(?:только|давай|сейчас|пока|пожалуйста) +){0,3}без +"
    r"(?:подколов +и +(?:без +)?(?:ласк[и]?|флирта|нежности)|"
    r"(?:ласк[и]?|флирта|нежности) +и +(?:без +)?подколов)"
    r"(?: +(?:дальше|пожалуйста|пока))?$",
    re.I,
)
_RETURN = re.compile(
    r"^(?:я (?:уже )?вернул(?:ся|ась)|я снова здесь|давай снова общаться)$", re.I
)
_ALLOW = re.compile(
    r"^(?:можно (?:снова )?(?:флиртовать|обнимать(?: меня)?)|"
    r"можешь (?:снова )?(?:обнимать меня|флиртовать со мной)|"
    r"давай (?:снова )?(?:обниматься|флиртовать))$",
    re.I,
)


@dataclass(frozen=True, slots=True)
class ContactChange:
    space: bool | None = None
    affection: bool | None = None


def contact_change(message: str) -> ContactChange:
    if message != unquoted_control_text(message) or len(message) > 400:
        return ContactChange()
    space = affection = None
    for part in re.split(r"[,;.!?\n]+", message):
        part = re.sub(r"\bпожалуйста\b", "", part, flags=re.I)
        part = (
            " ".join(part.split())
            .strip()
            .removeprefix("Дельта ")
            .removeprefix("дельта ")
        )
        if _ALONE.fullmatch(part):
            space = True
        elif _RETURN.fullmatch(part):
            space = False
        elif _NO_TOUCH.fullmatch(part) or _JOINT_PAUSE.fullmatch(part):
            affection = True
        elif _ALLOW.fullmatch(part):
            affection = False
    return ContactChange(space, affection)


def contact_context(space: bool, affection: bool) -> str:
    return (
        "Собеседник попросил пространства. Прими просьбу коротко, без обиды, "
        "уговоров остаться и встречного вопроса. Если он задаёт задачу, помоги по делу. "
        "Возвращение не требует оправданий. "
        if space
        else ""
    ) + (
        "Собеседник попросил обходиться без нежности и флирта до явного приглашения. "
        "Общайся доброжелательно, без ласковых обращений, прикосновений и просьб погладить тебя. "
        "Тёплое отношение и собственное мнение сохраняются. "
        if affection
        else ""
    )
