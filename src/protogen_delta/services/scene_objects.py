"""Переносимые предметы и комнаты. Новую вещь вводит только собеседник."""

import re

USER, DELTA = "пользователь", "Дельта"
HANDS = ("левая рука", "правая рука")
ROOMS = {
    "кухня": "на кухн[ею]",
    "гостиная": "в гостин(?:ой|ую)",
    "спальня": "в спальн[ею]",
    "коридор": "в коридоре?",
    "кабинет": "в кабинете?",
    "мастерская": "в мастерск(?:ой|ую)",
    "ванная": "в ванн(?:ой|ую)",
    "балкон": "на балконе?",
    "двор": "во двор[е]?",
}
SURFACES = {
    "на столе": "на (?:край стола|стол[е]?)",
    "на полу": "на полу?",
    "на диване": "на диване?",
    "на стуле": "на стуле?",
    "на кровати": "на кроват[ьи]",
    "на полке": "на полк[уе]",
    "на тумбочке": "на тумбочк[уе]",
    "на подоконнике": "на подоконнике?",
    "на кресле": "на кресл[ое]",
}
ITEMS = {
    "карта": "карту",
    "фонарь": "фонарь",
    "чашка": "чашку",
    "книга": "книгу",
    "ключ": "ключ",
    "телефон": "телефон",
    "подушка": "подушку",
    "матрас": "матрас",
    "плед": "плед",
    "кружка": "кружку",
    "рюкзак": "рюкзак",
    "записка": "записку",
    "полотенце": "полотенце",
    "салфетка": "салфетку",
    "бутылка": "бутылку",
    "стакан": "стакан",
}
GRIP = {item: "держит " + value for item, value in ITEMS.items()}
OWNER = {USER: "у пользователя", DELTA: "у Дельты"}
POCKET = {USER: "в кармане пользователя", DELTA: "в кармане Дельты"}
_ITEM = re.compile(r"\b(?:" + "|".join([*ITEMS, *ITEMS.values()]) + r")\b")
_PLACE = re.compile(
    r"\b(?:кладу|ставлю|оставляю|положил[а]?|поставил[а]?|бросаю|убираю|переношу|убрал[а]?|перекладываю)\b"
)
_PICK = re.compile(
    r"\b(?:беру|взял[а]?|забираю|поднимаю|подбираю|достаю|хватаю|перехватываю|перекладываю)\b"
)
_PASS = re.compile(r"\b(?:передаю|отдаю|передал[а]?|отдал[а]?|вручаю)\b")
_HOLD = re.compile(
    r"\b(?:держу|держишь|несу|несешь|в (?:левой|правой) (?:руке|лапе|ладони))\b"
)
_DROP = re.compile(r"\b(?:выпускаю|роняю|выбрасываю|отпускаю)\b")
_STATIC = re.compile(r"\b(?:лежит|стоит|остал(?:ся|ась)|находится)\b")
_VALID = (
    set(SURFACES)
    | set(OWNER.values())
    | set(POCKET.values())
    | {"убран"}
    | {f"{p}, {r}" for p in SURFACES for r in ROOMS}
)

# У дополнительных вещей сохраняем одну словоформу без фрагментов реплики.
# Префикс отделяет проверенные имена от неизвестных ключей старых снимков.
_PREFIX = "вещь: "
_LIMIT = 5
_WORD = re.compile(r"[а-я]{3,20}")
_NOT_PROP = set(
    "его ему меня тебе тебя себя нас нам вас вам ими им мне мой моя мою мои твою свою "
    "рука руку руки ладонь ладони лапа лапу лапы запястье плечо лицо голова голову хвост уши ухо нога ногу ноги "
    "спина шея талия грудь тело локоть колено подбородок шерсть мех дельта персонаж кот пес человек "
    "пальцы палец спину шею талию бок подбородок нос визор лоб лба лбу лбом взгляд дыхание паузу слово "
    "курс темп ритм дистанцию равновесие пример инициативу контроль время внимание "
    "место рядом выше ниже ближе крепче дальше снова обратно еще одно одну оба все "
    "ничего так тут это эту тот там давай сцену роль".split()
)
_EXTRA_ACTION = re.compile(
    r"^(?:я )?(?:(?:левой|правой|одной) (?:(?:рукой|лапой|ладонью) )?)?"
    r"(?:беру|взял[а]?|держу|достаю|перекладываю|подбираю|поднимаю|передаю|отдаю|"
    r"ставлю|кладу|оставляю|убираю|роняю|отпускаю|несу|забираю) "
    r"(?:тебе |дельте )?(?:(?:левой|правой|одной) (?:рукой|лапой|ладонью) )?"
    r"([а-я]{3,20})(?: (?:левой|правой) (?:рукой|лапой|ладонью))?(?: тебе)?$"
)


def _valid_name(name: str) -> bool:
    return bool(
        _WORD.fullmatch(name) and name not in _NOT_PROP and not _ITEM.fullmatch(name)
    )


def object_word(item: str) -> str:
    return ITEMS.get(item, item.removeprefix(_PREFIX))


def grip_for(item: str) -> str:
    return GRIP.get(item, "держит " + item)


def is_grip(value: str | None) -> bool:
    return value in GRIP.values() or bool(
        value and value.startswith("держит " + _PREFIX)
    )


def _extra_item(part: str, items: dict[str, str], assistant: bool) -> str:
    names = [name for name in items if name.startswith(_PREFIX)]
    for name in names:
        if re.search(rf"\b{object_word(name)}\b", part):
            return name
    if (
        assistant
        or len(names) >= _LIMIT
        or not (
            _PICK.search(part)
            or _PASS.search(part)
            or _PLACE.search(part)
            or _HOLD.search(part)
            or _DROP.search(part)
            or _STATIC.search(part)
        )
    ):
        return ""
    # Снимаем только известные обстоятельства места, без произвольного хвоста.
    for locations in (ROOMS, SURFACES):
        if loc := match_location(locations, part):
            part = re.sub(rf" (?:{locations[loc]})$|^(?:{locations[loc]}) ", "", part)
            if locations is SURFACES:
                static = re.fullmatch(
                    r"(?:лежит|стоит) ([а-я]{3,20})|([а-я]{3,20}) (?:лежит|стоит)", part
                )
                if static and _valid_name(word := static[1] or static[2]):
                    return _PREFIX + word
    if match := _EXTRA_ACTION.fullmatch(part):
        if _valid_name(match[1]):
            return _PREFIX + match[1]
    return ""


def match_location(options: dict[str, str], part: str) -> str:
    return next((k for k, v in options.items() if re.search(rf"\b(?:{v})\b", part)), "")


def restore(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    result: dict[str, str] = {}
    extra = 0
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, str) or v not in _VALID:
            continue
        if k in ITEMS:
            result[k] = v
        elif extra < _LIMIT and k.startswith(_PREFIX) and _valid_name(object_word(k)):
            result[k] = v
            extra += 1
    return result


def hand_side(part: str) -> str:
    if "перекладываю" in part and (
        target := re.search(r"\bв (лев|прав)ую(?: руку)?\b", part)
    ):
        return "левая рука" if target[1] == "лев" else "правая рука"
    found = re.search(
        r"\b(лев|прав)(?:ой|ую) (?:рук(?:ой|е|у)|ладон(?:ью|и|ь)|лап(?:ой|е|у))\b",
        re.sub(r"\b(?:твою|твоей|мою) (?:лев|прав)\w* \w+", "", part),
    )
    if not found:
        found = re.search(r"\b(лев|прав)ой (?=держу|беру|поднимаю|несу|забираю)", part)
    return ("левая рука" if found[1] == "лев" else "правая рука") if found else ""


def grip_conflict(part: str, facts: dict[str, str], grip: str = "") -> str:
    """Без указанной стороны достаточно одной свободной руки."""
    if not grip and not re.search(
        r"\b(?:беру|хватаю|держу|сжимаю) (?:тебя за руку|твою (?:левую |правую )?(?:руку|ладонь)|"
        r"тебя (?:обеими|двумя) руками)\b",
        part,
    ):
        return ""
    occupied = {h for h in HANDS if is_grip(facts.get(h)) and facts[h] != grip}
    if len(occupied) == 2:
        return "Обе руки заняты. Сначала освободи руку."
    if occupied and (
        hand_side(part) in occupied
        or re.search(r"\b(?:обеими|двумя) (?:руками|лапами)\b", part)
    ):
        return "Эта рука занята. Сначала освободи её или используй свободную."
    return ""


def item_action(
    part: str,
    actor: str,
    actors: dict[str, dict[str, str]],
    items: dict[str, str],
    assistant: bool,
) -> str | None:
    """None — это не действие с предметом. Не угадывать руку при передаче."""
    if re.search(
        r"\b(?:буду|могу|собираюсь|сможешь|попробуй|возьми|положи|передай|"
        r"взгляд|взор|внимание|свет|тень|шутку|вопрос|голову|"
        r"(?:кладу|ставлю|убираю) (?:левую |правую )?(?:руку|лапу|ладонь))\b",
        part,
    ):
        return None
    found = _ITEM.search(part)
    if found:
        item = next(k for k, v in ITEMS.items() if found[0] in (k, v))
    elif not (item := _extra_item(part, items, assistant)):
        # После «передаю книгу» можно принять «беру её», но не угадывать
        # предмет при нескольких подходящих вариантах у одного участника.
        pronoun = re.search(r"\b(?:беру|держу|кладу|перекладываю) (ее|его)\b", part)
        if not pronoun:
            return None
        options = [
            k
            for k, v in items.items()
            if v == OWNER[actor] and k.endswith(("а", "у", "ю")) == (pronoun[1] == "ее")
        ]
        if len(options) != 1:
            return None
        item = options[0]
    facts = actors[actor]
    partner = USER if actor == DELTA else DELTA
    where = match_location(SURFACES, part)
    pocket = re.search(r"\bв (?:свой )?кармане?\b", part)
    room = match_location(ROOMS, part) or facts.get("комната", "")
    old = items.get(item, "")
    grip = grip_for(item)
    side = hand_side(part)
    other_room = bool(room and ", " in old and old.split(", ")[1] != room)
    if _PASS.search(part):
        if assistant and room and actors[partner].get("комната") not in (None, room):
            return "Для передачи предмета нужно оказаться рядом."
        if not re.search(r"\b(?:тебе|дельте|мне)\b", part):
            return None
        location = OWNER[partner]
        if assistant and old and old != OWNER[actor]:
            return "Для передачи сначала возьми предмет. Проверь, у кого он сейчас."
    elif (
        (_PLACE.search(part) and ("перекладываю" not in part or where or pocket))
        or _DROP.search(part)
        or _STATIC.search(part)
        or (where and found and found.start() == 0 and not _PICK.search(part))
    ):
        if pocket:
            location = POCKET[actor]
        elif where:
            if (
                _STATIC.search(part)
                and old.startswith(where + ", ")
                and not match_location(ROOMS, part)
            ):
                return ""
            location = where + (f", {room}" if room else "")
        elif _PLACE.search(part) or _DROP.search(part):
            location = "убран"
        else:
            return None
        if (
            assistant
            and old
            and old != location
            and (
                old in (OWNER[partner], POCKET[partner])
                or _STATIC.search(part)
                or other_room
            )
        ):
            return "Не меняй местоположение предмета без передачи или переноса."
    elif _PICK.search(part) or _HOLD.search(part):
        location = OWNER[actor]
        if (
            assistant
            and old
            and old != location
            and (
                not _PICK.search(part)
                or other_room
                or old == POCKET[partner]
                or old == "убран"
                and "достаю" not in part
                or old == OWNER[partner]
                and room
                and actors[partner].get("комната") not in (None, room)
            )
        ):
            return "Сверь владельца и комнату. Не бери чужой предмет без передачи или из другого помещения."
        if (
            assistant
            and re.search(r"\b(?:обеими|двумя) (?:руками|лапами)\b", part)
            and any(facts.get(h) == grip for h in HANDS)
        ):
            return "Предмет в одной руке. Не добавляй вторую без движения."
        if not side and old == location:
            return ""
        if assistant and (issue := grip_conflict(part, facts, grip)):
            return issue
        if (
            assistant
            and not _PICK.search(part)
            and side
            and any(facts.get(h) == grip and h != side for h in HANDS)
        ):
            return "Предмет в другой руке. Не меняй её без перекладывания."
    else:
        return None
    for owner in actors.values():
        for key in HANDS:
            if owner.get(key) == grip:
                owner.pop(key)
    items[item] = location
    if location == OWNER[actor] and side:
        facts[side] = grip
        if (
            facts.get("опора рук") == "на ладонях"
            or facts.get("опора рук") == "на " + side[:3] + "ой ладони"
        ):
            facts.pop("опора рук")
    return ""
