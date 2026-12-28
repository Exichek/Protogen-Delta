"""Явные пожелания к будущим инициативам в личном чате."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from protogen_delta.core.contact_preferences import contact_change
from protogen_delta.core.initiative_followup import MSK
from protogen_delta.core.initiative_limits import QUIET_END_HOUR
from protogen_delta.services.turn_contract import unquoted_control_text


@dataclass(frozen=True, slots=True)
class InitiativePreferences:
    """None сохраняет прежнюю паузу. Приглашение к игре действует один ход."""

    pause_until: float | None = None
    games: str = "neutral"
    wait_for_user: bool = False


_PAUSE = re.compile(
    r"(?:(?:пока|больше|сегодня) )?не (?:пиши|беспокой|отвлекай)"
    r"(?: мне| меня)?(?: сам| первым)?"
    r"(?: (?P<until>до завтра|до утра|до (?:[01]?\d|2[0-3]):[0-5]\d)"
    r"| на (?:(?P<count>[1-9]\d{0,2}|один|два|три|пару) )?"
    r"(?P<unit>час(?:а|ов)?|минут(?:у|ы)?))?"
)
_NO_GAMES = re.compile(
    r"(?:давай )?(?:без игр|не хочу играть|не будем играть|хватит игр|"
    r"(?:больше )?не предлагай(?: мне)? (?:больше )?(?:игры|игр|играть))"
)
_GAMES = re.compile(
    r"(?:хочу (?:по)?играть|давай (?:по)?играем|можешь (?:снова )?предлагать игры)"
    r"(?: в (?:слова|города|загадки))?"
)


def _deadline(match: re.Match[str], now: float) -> float:
    if unit := match["unit"]:
        count = match["count"] or "1"
        number = (
            int(count)
            if count.isdigit()
            else {"один": 1, "два": 2, "три": 3, "пару": 2}[count]
        )
        return now + number * (3600 if unit.startswith("час") else 60)
    if not match["until"] and not match[0].startswith("сегодня "):
        return -1
    local = datetime.fromtimestamp(now, MSK)
    if match["until"] == "до утра":
        end = local.replace(hour=QUIET_END_HOUR, minute=0, second=0, microsecond=0)
        return (end if end > local else end + timedelta(days=1)).timestamp()
    if match["until"] in (None, "до завтра"):
        return (
            (local + timedelta(days=1))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )
    hour, minute = map(int, match["until"][3:].split(":"))
    end = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (end if end > local else end + timedelta(days=1)).timestamp()


def preferences(text: str, now: float) -> InitiativePreferences:
    """Разбирать самостоятельные фразы, исключая команды, цитаты и примеры кода."""
    if text.lstrip().startswith(("/", "*")):
        return InitiativePreferences()
    pause = None
    games = "neutral"
    wait = contact_change(text).space is True
    visible = unquoted_control_text(text).casefold()
    visible = re.sub(r",? *\bпожалуйста\b,?", " ", visible)
    for part in re.split(r"[,;.!?\n]+", visible):
        phrase = " ".join(part.split()).removeprefix("дельта ")
        phrase = re.sub(
            r"^(до завтра|до утра|до \d{1,2}:\d\d) (не .+)$", r"\2 \1", phrase
        )
        if match := _PAUSE.fullmatch(phrase):
            pause = _deadline(match, now)
        elif phrase in {"можешь снова писать", "можешь писать", "пиши снова"}:
            pause = 0.0
        elif _NO_GAMES.fullmatch(phrase):
            games = "avoid"
        elif _GAMES.fullmatch(phrase):
            games = "invite"
        elif phrase in {
            "я занят",
            "я занята",
            "я на работе",
            "у меня совещание",
            "не сейчас",
            "я спать",
            "я пошёл спать",
            "я пошла спать",
        }:
            wait = True
    return InitiativePreferences(pause, games, wait)
