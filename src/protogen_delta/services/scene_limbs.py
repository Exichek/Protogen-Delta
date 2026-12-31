"""Связанные руки и опора ног. Храним только явно названные стороны."""

import re

from protogen_delta.services.scene_objects import HANDS, hand_side, is_grip

LINKS = {
    "левая рука": "держит левую руку партнёра",
    "правая рука": "держит правую руку партнёра",
}
LEGS = ("левая нога", "правая нога")
KNEES = (
    "на полу",
    "на кровати",
    "на диване",
    "на матрасе",
    "на сиденье",
    "на стуле",
    "на весу",
)
_HAND_TASK = re.compile(
    r"\b(?:беру|поднимаю|хватаю|перекладываю|достаю|глажу|обнимаю|сжимаю|касаюсь|"
    r"опираюсь на (?:левую|правую) ладонь|кладу (?:(?:левую|правую) (?:руку|лапу|ладонь)|обе руки))\b"
)
_LINK = re.compile(
    r"\b(?:беру|взял[а]?|держу|сжимаю) твою (лев|прав)ую (?:ладонь|руку|лапу)\b"
)
_LEG = re.compile(
    r"\b(?:(ставлю|кладу|опускаю|переношу|поднимаю|держу) (лев|прав)(?:ую ногу|ое колено|ую стопу)|"
    r"(лев|прав)(?:ая нога|ое колено|ая стопа))"
    r"(?: (?:лежит|стоит|остается))?(?: (на (?:полу?|кроват[ьи]|диване?|матрасе?|сиденье|стуле?|весу)))?\b"
)


def leg_pose(part: str, facts: dict[str, str], assistant: bool) -> str | None:
    match = _LEG.search(part)
    if not match or re.search(r"\b(?:твою|твое|твоя|его|ее|не)\b", part):
        return None
    key = LEGS[int((match[2] or match[3]) == "прав")]
    place = match[4]
    if match[1] == "поднимаю":
        place = "на весу"
    if not place:
        return None
    surface = next(
        (v for v in KNEES if v.startswith(place.replace("кровать", "кровати"))), None
    )
    if not surface:
        return None
    if assistant and not match[1] and facts.get(key) not in (None, surface):
        return "Не подменяй опору ноги без движения. Сверь сторону."
    facts[key] = surface
    return ""


def detach(part: str, facts: dict[str, str], partner: dict[str, str]) -> bool:
    """Отпускание одной ладони не прерывает другие контакты."""
    release = re.search(
        r"\b(?:отпускаю|выпускаю|отпустил[а]?) твою (лев|прав)ую (?:руку|ладонь|лапу)\b",
        part,
    )
    free = re.search(
        r"\b(?:освобождаю|высвобождаю|выдергиваю) (?:свою )?(лев|прав)ую (?:руку|ладонь|лапу)\b",
        part,
    )
    if not (match := release or free):
        return False
    holder = facts if release else partner
    value = LINKS[HANDS[int(match[1] == "прав")]]
    for hand in (*HANDS, "одна рука"):
        if holder.get(hand) == value:
            holder.pop(hand)
    if (
        not any(v in LINKS.values() for v in holder.values())
        and holder.get("контакт") == "держит партнёра за руку"
    ):
        holder.pop("контакт")
        holder.pop("ведёт", None)
    return True


def hand_conflict(part: str, facts: dict[str, str], partner: dict[str, str]) -> str:
    if not _HAND_TASK.search(part):
        return ""
    side = hand_side(part)
    if m := re.search(r"\bопираюсь на (лев|прав)ую ладонь\b", part):
        side = HANDS[int(m[1] == "прав")]
    target = _LINK.search(part)
    goal = HANDS[int(target[1] == "прав")] if target else ""
    if goal and (
        is_grip(partner.get(goal))
        or partner.get("опора рук")
        in ("на ладонях", "на левой ладони" if goal == HANDS[0] else "на правой ладони")
    ):
        return "Эта ладонь собеседника занята. Не освобождай её за него."
    busy = set()
    for hand in HANDS:
        held = LINKS[hand] in partner.values()
        holding = facts.get(hand) in LINKS.values() and facts.get(hand) != LINKS.get(
            goal
        )
        if held or holding or is_grip(facts.get(hand)):
            busy.add(hand)
    if not busy:
        return ""
    both = bool(
        re.search(r"\b(?:(?:обеими|двумя) (?:руками|лапами|ладонями)|обе руки)\b", part)
    )
    if (side in busy or (not side and len(busy) == 2) or both) and any(
        LINKS[h] in partner.values() or facts.get(h) in LINKS.values() for h in busy
    ):
        return "Учти, чья ладонь в чьей руке. Сначала освободи свою руку или используй свободную."
    if side and side in busy and re.search(r"\b(?:глажу|касаюсь|обнимаю)\b", part):
        return "Эта рука занята предметом. Не используй её одновременно для жеста."
    return ""
