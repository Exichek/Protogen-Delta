"""Положение двух участников, их обзор, дистанция и переносимые предметы."""

import json
import re
from collections.abc import Sequence
from dataclasses import replace

from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.services import scene_limbs as limbs
from protogen_delta.services import scene_space as space
from protogen_delta.services.scene_objects import DELTA as DELTA
from protogen_delta.services.scene_objects import GRIP, HANDS, OWNER, ROOMS
from protogen_delta.services.scene_objects import USER as USER
from protogen_delta.services.scene_objects import (
    grip_conflict,
    grip_for,
    is_grip,
    item_action,
)
from protogen_delta.services.scene_objects import match_location as _match
from protogen_delta.services.scene_objects import object_word, restore
from protogen_delta.services.scene_review import draft_conflict
from protogen_delta.services.turn_contract import unquoted_control_text

# Явный переход отличается от утверждения «я уже стою».
_POSES = {
    "лежит": (r"лежу|лежишь|лежа", r"ложусь|ложишься|лег(?:ла)?|улег(?:ся|лась)"),
    "сидит": (
        r"сижу|сидишь|сидя",
        r"сажусь|садишься|сел[а]?|усел(?:ся|ась)|присел[а]?|усаживаюсь|усаживаясь",
    ),
    "стоит": (
        r"стою|стоишь|стоя",
        r"встаю|встаешь|встал[а]?|поднял(?:ся|ась) на ноги",
    ),
    "на коленях": (
        r"на коленях",
        r"(?:встаю|встал[а]?|опускаюсь|опустил(?:ся|ась)) (?:перед (?:тобой|ним|ней) )?на колени",
    ),
}
_SUPPORT = {
    "на пятках": r"на пятк(?:и|ах)",
    "на спине": r"на спин[уе]",
    "на животе": r"на животе?",
    "на левом боку": r"на лев(?:ый бок|ом боку)",
    "на правом боку": r"на прав(?:ый бок|ом боку)",
    "на боку": r"на бок[у]?",
    "на корточках": r"на корточк(?:ах|и)",
}
_PLACE = {
    "на полу": r"на пол[у]?",
    "на диване": r"на диван[е]?",
    "на кровати": r"на кроват[ьи]",
    "на стуле": r"на стул[е]?",
    "на столе": r"на (?:край стола|стол[е]?)",
    "у стены": r"у стены",
    "у окна": r"у окна",
    "у стола": r"у стола",
    "в кресле": r"в кресл[ое]",
}
_FACING = {
    "спиной к партнёру": r"спиной(?: ко? (?:тебе|мне|партнеру))?",
    "лицом к партнёру": r"лицом ко? (?:тебе|мне|партнеру)|ко? (?:тебе|мне) лицом",
    "боком к партнёру": r"боком ко? (?:тебе|мне|партнеру)",
    "от партнёра": r"отворачиваюсь|отвернул(?:ся|ась)",
}
_CONTACT = {
    "обнимает партнёра": r"(?:обнимаю|обнял[а]?|приобнимаю|приобнял[а]?)(?: тебя)?",
    "прижимается к партнёру": r"(?:прижимаюсь|прижал(?:ся|ась)) к тебе",
    "держит партнёра за руку": r"(?:беру|взял[а]?|держу) (?:тебя за руку|твою (?:(?:левую|правую) )?(?:руку|ладонь))",
    "гладит партнёра": r"(?:глажу|поглаживаю) тебя",
}
_HAND = {
    "держит правую руку партнёра": r"(?:беру|взял[а]?|держу) твою правую (?:руку|ладонь)",
    "держит левую руку партнёра": r"(?:беру|взял[а]?|держу) твою левую (?:руку|ладонь)",
    "на плече партнёра": r"на тво[ею]м? плеч[ое]",
    "на спине партнёра": r"на тво[юе]й? спин[уе]",
    "на голове партнёра": r"на тво[юе]й? голов[уе]",
    "на запястье партнёра": r"на тво(?:е|ем) запястье",
    "на колене партнёра": r"на тво(?:е|ем) колен[ое]",
    "на шее партнёра": r"на тво[юе]й? ше[юе]",
    "на щеке партнёра": r"на тво[юе]й? щек[уе]",
    "на талии партнёра": r"на тво[юе]й? тали[ию]",
}
_FURNITURE = ("кресло", "диван", "тумбочка", "стол", "полка", "кровать", "стул")
_FIXTURE = re.compile(
    r"(?P<room>"
    + "|".join(ROOMS.values())
    + r") (?:у (?:окна|стены) )?(?:стоит|находится|висит) "
    r"(?P<item>" + "|".join(_FURNITURE) + r")$"
)
_SAME_PLACE = re.compile(
    r"\b(?:сажусь|ложусь|опускаюсь|усаживаюсь|сел[а]?|лег(?:ла)?) (?:в|на) "
    r"(?:то же|тот же|ту же|это же|этот же|эту же) (кресло|диван|стул|стол|кровать)\b"
)
_FIELDS = {
    **{leg: set(limbs.KNEES) for leg in limbs.LEGS},
    "взгляд": set(space.GAZE),
    "поза": set(_POSES),
    "опора": set(_SUPPORT),
    "опора рук": {
        "на локтях",
        "на ладонях",
        "на левой ладони",
        "на правой ладони",
        "на левом локте",
        "на правом локте",
    },
    "место": set(_PLACE),
    "комната": set(ROOMS),
    "ведёт": {"партнёра за руку", "партнёра за собой"},
    "просьба": {"пока не открывать книгу"},
    "ориентация": set(_FACING),
    "контакт": set(_CONTACT),
    "левая рука": set(_HAND) | set(GRIP.values()),
    "правая рука": set(_HAND) | set(GRIP.values()),
    "одна рука": set(_HAND) | set(GRIP.values()),
    "движение": {"неподвижно", "двигается"},
}
_ROOM_MOVE = re.compile(
    r"^(?:(?:я|ты|мы|вместе|мы вместе|мы с тобой|оба) )?(?:(?:снова|теперь|вместе|медленно) )?"
    r"((?:вхожу|захожу|перехожу|возвращаюсь|иду|прохожу|ухожу|вышел|вышла|зашел|зашла|"
    r"входишь|заходишь|идешь|переходишь|входим|заходим|переходим|возвращаемся|идем|выходим|"
    r"зашли|вошли|перешли|вернулись|веду тебя|ведешь меня|увожу тебя|тяну тебя за собой)) "
)
_JOINT = re.compile(
    r"^(?:мы (?:с тобой )?)?(?:(?:оба|вместе|теперь) )?"
    r"(лежим|сидим|стоим|легли|сели|встали|повернулись|перевернулись)"
    r"((?: на (?:левом боку|правом боку|боку?|спин[еу]|животе?|диване?|кроват[ьи]|полу?|столе?))*)"
    r"(?: с тобой| вместе| вдвоем)?(?: (" + "|".join(ROOMS.values()) + r"))?"
    r"(?: (рядом|вплотную|спиной друг к другу|спина к спине|лицом друг к другу|лицом к лицу))?$"
)
_SKIP = re.compile(
    r"\b(?:если|бы|будто|словно|представь|допустим|возможно|наверное|помнишь|может|хочу|хочешь|"
    r"раньше|вчера|думал[а]?|казалось|сказал[а]?|"
    r"на (?:(?:этой|этом) )?(?:фото|фотке|фотографии|картинке|рисунке|арте|снимке|скрине|нем|ней)|"
    r"персонаж|он|она|они|кто|почему|зачем|когда|кажется|предположим|наверно)\b"
)
_TURN = re.compile(
    r"\b(?:поворачиваюсь|разворачиваюсь|переворачиваюсь|(?:по|раз|пере)вернул(?:ся|ась)|"
    r"отворачиваюсь|отвернул(?:ся|ась))\b"
)
_BODY_PART = re.compile(
    r"^(?:(?:мой|моя|твой|твоя|левый|правая|левая|пушистый) )*"
    r"(хвост|рука|лапа|ладонь|голова|нос|визор)\b"
)
_RELEASE = re.compile(
    r"\b(?:отпускаю|отпустил[а]?|разжимаю|разомкнул[а]?|отстраняюсь|отхожу|отош[её]л|отодвигаюсь)\b"
)
_STILL = re.compile(
    r"\b(?:не (?:двигаюсь|двигаешься|шевелюсь|шевелишься)|неподвижно|замер(?:ла)?|замираю|лежу и жду)\b"
)
_RESET = re.compile(
    r"^(?:давай )?(?:новая сцена|начнем заново|(?:сцену|рп|rp) (?:с нуля|заново)|начинаем с нуля)$"
)
_WALK = re.compile(
    r"\b(?:отхожу|подхожу|отходишь|подходишь|отступаю|отступаешь|перехожу|"
    r"отошел|отошла|подошел|подошла|перешел|перешла)"
    r"(?: к (окну|стене|столу))?\b"
)
_RECOVERY = re.compile(
    r"\b(?:отхожу|отошел|отошла)\b(?!\s+(?:к|ко|в|на|от (?!шока|испуга|стресса|"
    r"сна|наркоза|пережитого)|назад|подальше|вперед)\b)"
)


def starts_new_scene(text: str) -> bool:
    """Распознать прямой перезапуск вне цитат, вопросов и предположений."""
    return any(_RESET.fullmatch(part) for part in _clauses(text))


def _clauses(text: str) -> list[str]:
    visible = (
        unquoted_control_text(text[:16000])
        .lower()
        .replace("ё", "е")
        .replace("лежу и жду", "лежу неподвижно")
    )
    # Вопрос за ремаркой не отменяет действия. Условные примеры вроде
    # «А если *я встану*?» по-прежнему разбираются вместе с вводной частью.
    visible = re.sub(
        r"(?<![\w*])\*([^*\n]+)\*(?![\w*]|\s*\?)",
        r"*\1*\n",
        visible,
    )
    visible = re.sub(
        r",\s+(?=(?:а )?как тебе (?:это |эта |этот )?(?:фото|картин|арт|рисун|снимок))",
        "\n",
        visible,
    )
    visible = re.sub(r",\s+(?=(?:обеими|двумя) (?:руками|лапами)\b)", " ", visible)
    parts = []
    for sentence in re.findall(r"[^.!?;\n]+[.!?;]?", visible):
        if re.search(r"\bя\s+не\b", sentence):
            sentence = re.sub(r",\s*помнишь\s*\?$", ".", sentence)
        if sentence.endswith("?") or _SKIP.search(sentence):
            continue
        subject = ""
        for raw in re.split(r"[*,:;.!…\n]|\s+(?:а|но|и|затем|потом)\s+", sentence):
            part = " ".join(raw.split())
            if not part:
                continue
            if re.search(r"\bмы\b", part) and not (
                _JOINT.fullmatch(part)
                or _ROOM_MOVE.match(part)
                or re.fullmatch(
                    r"мы (?:с тобой )?" + "(?:" + "|".join(ROOMS.values()) + ")", part
                )
            ):
                break
            if explicit := re.search(r"\b(я|ты|дельта)\b", part):
                subject = explicit[1]
            elif limb := _BODY_PART.match(part):
                # В «хвост дрогнул и лёг» подлежащее сохраняется и после союза.
                subject = limb[1]
            elif subject and re.match(
                r"^(?:сел[а]?|лег(?:ла)?|встал[а]?|замер(?:ла)?|(?:по|раз|пере)вернул(?:ся|ась)|"
                r"обнял[а]?|усел(?:ся|ась)|неподвижно|спиной|лицом|боком)\b",
                part,
            ):
                part = subject + " " + part
            else:
                subject = ""
            parts.append(part)
    return parts


class Scene:
    """Снимок до хода позволяет переиграть отредактированную реплику без будущих ходов."""

    def __init__(self, saved: str = "") -> None:
        self.actors: dict[str, dict[str, str]] = {USER: {}, DELTA: {}}
        self.items: dict[str, str] = {}
        self.layout: dict[str, str] = {}
        self.distance = ""
        if not saved:
            return
        try:
            data = json.loads(saved)
        except ValueError, RecursionError:
            return
        if not isinstance(data, dict):
            return
        self.items = restore(data.get("предметы"))
        layout = data.get("мебель")
        if isinstance(layout, dict):
            self.layout = {
                k: v
                for k, v in layout.items()
                if k in _FURNITURE and isinstance(v, str) and v in ROOMS
            }
        if data.get("дистанция") in (space.FAR, space.NEAR):
            self.distance = data["дистанция"]
        for actor, facts in self.actors.items():
            raw = data.get(actor)
            if isinstance(raw, dict):
                for key, allowed in _FIELDS.items():
                    value = raw.get(key)
                    if isinstance(value, str) and value in allowed:
                        facts[key] = value

                for name in ("подушка", "матрас"):
                    if actor == DELTA and raw.get("на столе") in (
                        name,
                        "матрас и подушка",
                    ):
                        self.items.setdefault(name, "на столе")
                grips = {**GRIP, **{k: grip_for(k) for k in self.items}}
                for side in HANDS:
                    for name, grip in grips.items():
                        if (
                            raw.get(side) == grip
                            and self.items.get(name) == OWNER[actor]
                        ):
                            facts[side] = grip
                        if (
                            facts.get(side) == grip
                            and self.items.setdefault(name, OWNER[actor])
                            != OWNER[actor]
                        ):
                            facts.pop(side)

    def save(self) -> str:
        data: dict[str, object] = dict(self.actors)
        if self.distance:
            data["дистанция"] = self.distance
        if self.layout:
            data["мебель"] = self.layout
        if self.items:
            data["предметы"] = self.items
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    def _separate(self) -> None:
        for facts in self.actors.values():
            facts.pop("контакт", None)
            facts.pop("ведёт", None)
            for hand in ("левая рука", "правая рука", "одна рука"):
                if "партнёра" in facts.get(hand, ""):
                    facts.pop(hand)

    def _relocate(self) -> None:
        self._separate()
        self.distance = ""
        for facts in self.actors.values():
            facts.pop("ориентация", None)
            if facts.get("взгляд") != "глаза закрыты":
                facts.pop("взгляд", None)

    def _joint(self, match: re.Match[str], assistant: bool) -> str:
        """Общую позу задаёт собеседник. Одинаковая опора не задаёт направление взгляда."""
        verb, detail, location, relation = match.groups()
        room = _match(ROOMS, location) if location else ""
        pose = {
            "лежим": "лежит",
            "легли": "лежит",
            "сидим": "сидит",
            "сели": "сидит",
            "стоим": "стоит",
            "встали": "стоит",
        }.get(verb, "")
        support = _match(_SUPPORT, detail)
        place = _match(_PLACE, detail)
        transition = verb not in ("лежим", "сидим", "стоим")
        places = {f["место"] for f in self.actors.values() if "место" in f}
        if (
            not assistant
            and not place
            and len(places) > 1
            and re.search(r"\b(?:вместе|с тобой|вдвоем)\b", match[0])
        ):
            # Раньше были в разных местах. Кто к кому переместился — неизвестно.
            for facts in self.actors.values():
                facts.pop("место", None)
        if transition and not assistant:
            self._separate()
        for actor, facts in self.actors.items():
            if transition or (room and facts.get("комната") != room):
                for leg in limbs.LEGS:
                    facts.pop(leg, None)
            if room and facts.get("комната") != room:
                if assistant:
                    return "Не меняй общую комнату без перехода."
                self._relocate()
                facts.pop("место", None)
                facts["комната"] = room
                facts.pop("опора рук", None)
            changed = transition or bool(
                pose
                and pose != facts.get("поза")
                or support
                and support != facts.get("опора")
                or place
                and place != facts.get("место")
            )
            if not changed:
                continue
            if assistant and actor == USER:
                return "Не придумывай совместное движение за собеседника."
            facts.pop("ориентация", None)
            for leg in limbs.LEGS:
                facts.pop(leg, None)
            facts.pop("опора рук", None)
            facts.pop("опора", None)
            facts.pop("движение", None)
            if pose:
                facts["поза"] = pose
            if support:
                facts["опора"] = support
            if place:
                facts["место"] = place
            elif pose == "стоит":
                facts.pop("место", None)
        if relation:
            if (
                assistant
                and self.distance == space.FAR
                and relation in ("рядом", "вплотную", "лицом к лицу", "спина к спине")
            ):
                return "Не сближай персонажей без движения."
            if relation in ("рядом", "вплотную", "лицом к лицу", "спина к спине"):
                self.distance = space.NEAR
            if relation.startswith(("спин", "лицом")):
                facing = (
                    "спиной к партнёру"
                    if relation.startswith("спин")
                    else "лицом к партнёру"
                )
                for facts in self.actors.values():
                    if facts.get("ориентация") != facing:
                        if assistant:
                            return "Не разворачивай собеседника за него."
                        self._separate()
                        facts["ориентация"] = facing
                        if facts.get("взгляд") != "глаза закрыты":
                            facts.pop("взгляд", None)
        return ""

    def _room(self, part: str, assistant: bool) -> str | None:
        room = _match(ROOMS, part)
        if not room:
            return None
        move = _ROOM_MOVE.match(part)
        if not move and not re.fullmatch(
            r"(?:я|ты|мы|мы с тобой) " + ROOMS[room], part
        ):
            return None
        verb = move[1] if move else ""
        joint = (
            part.startswith(("мы ", "оба ", "вместе "))
            or verb.endswith(("ем", "им", "лись", "ли"))
            or verb == "возвращаемся"
        )
        leading = verb in (
            "веду тебя",
            "ведешь меня",
            "увожу тебя",
            "тяну тебя за собой",
        )
        other = (
            part.startswith("ты ")
            or verb.endswith("ишь")
            or verb.startswith("ведешь")
            or verb == "идешь"
        )
        actor = DELTA if assistant != other else USER
        affected = (USER, DELTA) if joint or leading else (actor,)
        if assistant and USER in affected:
            if move or self.actors[USER].get("комната") != room:
                return "Не перемещай собеседника без его действия."
        if (
            assistant
            and not move
            and self.actors[actor].get("комната") not in (None, room)
        ):
            return "Для смены комнаты сначала опиши переход."
        if move or any(
            self.actors[p].get("комната") not in (None, room) for p in affected
        ):
            self._relocate()
        for person in affected:
            facts = self.actors[person]
            if move or facts.get("комната") not in (None, room):
                for key in (
                    *limbs.LEGS,
                    "место",
                    "поза",
                    "опора",
                    "опора рук",
                    "ориентация",
                    "движение",
                ):
                    facts.pop(key, None)
            facts["комната"] = room
        if leading:
            self.distance = space.NEAR
            self.actors[actor]["ведёт"] = (
                "партнёра за руку" if "за руку" in part else "партнёра за собой"
            )
        return ""

    def observe(self, text: str, *, assistant: bool = False) -> str:
        """Вернуть первое явное противоречие. Модель не управляет собеседником."""
        conflict = ""
        for part in _clauses(text):
            if "книга" in self.items:
                delta = self.actors[DELTA]
                if not assistant:
                    if re.fullmatch(
                        r"(?:пока )?не (?:открывай|раскрывай)(?: книгу| ее)?(?: пока)?",
                        part,
                    ):
                        delta["просьба"] = "пока не открывать книгу"
                    elif re.fullmatch(
                        r"(?:теперь |уже )?(?:можно )?(?:открой|открывай|открыть|раскрой|раскрывай)(?: книгу| ее)?",
                        part,
                    ):
                        delta.pop("просьба", None)
                elif delta.get("просьба") and re.search(
                    r"(?<!не )\b(?:открываю|раскрываю|открыл|раскрыл|листаю) (?:книгу|ее|страницы)\b",
                    part,
                ):
                    conflict = (
                        conflict
                        or "Пока просили не открывать книгу. Сохрани её закрытой."
                    )
                    continue
            if fixture := _FIXTURE.fullmatch(part):
                room = _match(ROOMS, fixture["room"])
                name = fixture["item"]
                if assistant and self.layout.get(name) not in (None, room):
                    return (
                        "Не переносишь ли ты мебель в другую комнату? Сверь обстановку."
                    )
                if room:
                    self.layout[name] = room
                continue
            if assistant and (seat := _SAME_PLACE.search(part)):
                prior = self.layout.get(seat[1])
                if prior and self.actors[DELTA].get("комната") not in (None, prior):
                    return "Эта мебель осталась в другой комнате. Сначала вернись туда."
            if (room_issue := self._room(part, assistant)) is not None:
                conflict = conflict or room_issue
                continue
            if joint := _JOINT.fullmatch(part):
                conflict = conflict or self._joint(joint, assistant)
                continue
            if not assistant and _RESET.fullmatch(part):
                self.items.clear()
                self.layout.clear()
                self.distance = ""
                for facts in self.actors.values():
                    facts.clear()
                continue
            subject = re.search(r"\b(я|ты|дельта)\b", part)
            other = bool(
                subject
                and (subject[1] == "ты" or subject[1] == "дельта" and not assistant)
            )
            if not subject and re.search(
                r"\b(?:лежишь|сидишь|стоишь|двигаешься|шевелишься|встаешь|садишься|ложишься|"
                r"берешь|хватаешь|кладешь|поднимаешь|опускаешь|перехватываешь|переносишь|отпускаешь|"
                r"держишь|несешь|поворачиваешься|задаешь темп|подхватываешь темп|"
                r"подходишь|отходишь|отступаешь|смотришь|глядишь|отводишь взгляд|закрываешь глаза|открываешь глаза)\b",
                part,
            ):
                other = True
            if re.match(r"^тво(?:я|ю|ей) (?:лев|прав)\w* (?:рук|лап|ладон)", part):
                other = True
            actor = DELTA if assistant != other else USER
            facts = self.actors[actor]
            still = bool(_STILL.search(part) and not _BODY_PART.match(part))
            part = re.sub(
                r"\bне (?:двигаюсь|двигаешься|шевелюсь|шевелишься)\b", "", part
            )
            denied = bool(re.search(r"\b(?:не|никогда|никто)\b", part))
            if (
                assistant
                and not denied
                and self.actors[USER].get("движение") == "неподвижно"
                and re.search(
                    r"\b(?:(?:подхватываю|ловлю|повторяю|подстраиваюсь под) твой (?:темп|ритм)|"
                    r"на каждый (?:твой )?толчок|в такт твоим движениям)\b",
                    part,
                )
            ):
                conflict = conflict or "Собеседник неподвижен. Не приписывай ему ритм."
            if re.search(
                r"\b(?:руки|рука|голова|ладонь|лапа|карта|чашка|фонарь|хвост|нос|визор|кот|пес)\b",
                part,
            ):
                # «Рука лежит» не задаёт положение всего тела.
                body = False
            else:
                body = True
            pose = ""
            changed = False
            if body:
                if part.startswith("дельта "):
                    part = re.sub(
                        r"^дельта (леж|сид|сто)ит\b",
                        lambda m: {"леж": "лежу", "сид": "сижу", "сто": "стою"}[m[1]],
                        part,
                    )
                for name, (static, transition) in reversed(_POSES.items()):
                    changed = bool(re.search(rf"\b(?:{transition})\b", part))
                    if changed or re.search(rf"\b(?:{static})\b", part):
                        pose = name
                        break
            turned = body and bool(_TURN.search(part) or "поворачиваешься" in part)
            moving = bool(
                re.search(
                    r"\b(?:двигаюсь|двигаешься|шевелюсь|шевелишься|(?:задаю|задаешь|подхватываешь) темп|"
                    r"начинаю двигаться|начинаешь двигаться|возобновляю движение)\b",
                    part,
                )
            )
            if assistant and actor == USER:
                if not denied and re.search(
                    r"\b(?:берешь|хватаешь|кладешь|поднимаешь|опускаешь|перехватываешь|переносишь|отпускаешь) "
                    r"(?:(?:мою|свою|левую|правую|мое|свое|левое|правое) ){0,3}(?:руку|лапу|ладонь|ногу|колено)\b",
                    part,
                ):
                    return "Не перемещай конечности собеседника от его имени."
                if not denied and (
                    pose
                    and pose != facts.get("поза")
                    or (changed or moving)
                    and facts.get("движение") == "неподвижно"
                    or (direction := _match(_FACING, part))
                    and direction != facts.get("ориентация")
                    or turned
                    or space.approaching(part)
                    or (space.has_distance(part) and self.distance != space.FAR)
                    or (gaze := _match(space.GAZE, part))
                    and gaze != facts.get("взгляд")
                ):
                    conflict = (
                        conflict or "Не меняй позу и движения собеседника за него."
                    )
                continue
            if assistant and re.search(
                r"\bу тебя в (?:левой|правой) (?:руке|лапе|ладони)\b", part
            ):
                continue
            if denied:
                if not assistant and pose and not changed and facts.get("поза") == pose:
                    facts.pop("поза", None)
                    facts.pop("опора", None)
                continue
            partner = self.actors[USER if actor == DELTA else DELTA]
            apart = bool(
                facts.get("комната")
                and partner.get("комната") not in (None, facts["комната"])
            )
            if space.has_distance(part):
                self._separate()
                self.distance = space.FAR
            elif space.approaching(part):
                if assistant and apart:
                    return "Сначала перейди в комнату собеседника."
                if (
                    assistant
                    and facts.get("поза") in ("лежит", "сидит", "на коленях")
                    and _WALK.search(part)
                ):
                    return "Прежде чем подойти пешком, встань."
                self._separate()
                facts.pop("ориентация", None)
                if facts.get("взгляд") != "глаза закрыты":
                    facts.pop("взгляд", None)
                self.distance = space.NEAR
                if partner.get("комната"):
                    facts["комната"] = partner["комната"]
            if space.behind(part):
                if assistant and (apart or self.distance == space.FAR):
                    return "Сначала окажись рядом с собеседником."
                if (
                    assistant
                    and not space.approaching(part)
                    and partner.get("ориентация") == "лицом к партнёру"
                ):
                    return "Ты перед собеседником. Не оказывайся за спиной без перемещения."
                if partner.get("ориентация") != "спиной к партнёру":
                    self._separate()
                    partner["ориентация"] = "спиной к партнёру"
                    if partner.get("взгляд") != "глаза закрыты":
                        partner.pop("взгляд", None)
            if limbs.detach(part, facts, partner):
                continue
            if (leg := limbs.leg_pose(part, facts, assistant)) is not None:
                if leg:
                    return leg
                continue
            if assistant and (busy := limbs.hand_conflict(part, facts, partner)):
                return busy
            if assistant and (busy := grip_conflict(part, facts)):
                return busy
            if space.contact(part) or "партнёра" in _match(_HAND, part):
                if assistant and (apart or self.distance == space.FAR):
                    return "До собеседника не дотянуться. Учти расстояние и сначала подойди."
                if self.distance == space.FAR:
                    self.distance = space.NEAR
            if re.search(r"\bодной (?:рукой|лапой|ладонью)\b", part) and re.search(
                r"\b(?:ухватываюсь|беру|тянусь|поднимаю|убираю|хватаю|касаюсь|держу)\b",
                part,
            ):
                previous = facts.get("левая рука", "")
                if previous.startswith("на ") and previous == facts.get("правая рука"):
                    facts["одна рука"] = previous
                    del facts["левая рука"], facts["правая рука"]
            if (
                issue := item_action(part, actor, self.actors, self.items, assistant)
            ) is not None:
                conflict = conflict or issue
                continue
            if re.search(
                r"\b(?:веду тебя за руку|тяну тебя за собой|веду тебя за собой)\b", part
            ):
                if assistant and partner.get("ведёт"):
                    conflict = (
                        conflict
                        or "Сейчас ведёт собеседник. Не перехватывай движение без перехода."
                    )
                    continue
                if assistant and partner.get("движение") == "неподвижно":
                    conflict = (
                        conflict or "Собеседник неподвижен. Не перемещай его за собой."
                    )
                    continue
                partner.pop("ведёт", None)
                facts["ведёт"] = (
                    "партнёра за руку" if "за руку" in part else "партнёра за собой"
                )
            if pose and (room := _match(ROOMS, part)):
                if (
                    assistant
                    and not changed
                    and facts.get("комната") not in (None, room)
                ):
                    conflict = conflict or "Не меняй комнату без перехода."
                    continue
                facts["комната"] = room
            relocated = body and bool(
                re.search(
                    r"\b(?:перебираюсь|перебрался|перебралась|пересаживаюсь)\b", part
                )
            )
            if relocated and (destination := _match(_PLACE, part)):
                self._relocate()
                for field in ("поза", "опора", "опора рук", "движение", "ориентация"):
                    facts.pop(field, None)
                facts["место"] = destination
            if assistant and facts.get("место") == "на столе":
                items = {
                    name
                    for name, place in self.items.items()
                    if place == "на столе"
                    or place == "на столе, " + facts.get("комната", "")
                }
                if "матрас" not in items and re.search(
                    r"\b(?:упираюсь|опираюсь|утыкаюсь|вжимается|вбивает)\b.{0,32}\b(?:в|на) матрас\b",
                    part,
                ):
                    conflict = (
                        conflict
                        or "Ты на столе. Не подменяй опору матрасом без перехода."
                    )
                if "подушка" not in items and re.search(
                    r"\b(?:киваю на подушку рядом|утыкаюсь в подушку|вцепляюсь в подушку)\b",
                    part,
                ):
                    conflict = (
                        conflict or "Ты на столе. Не добавляй подушку из ниоткуда."
                    )
            if pose:
                old = facts.get("поза")
                if assistant and pose != old and not changed:
                    conflict = (
                        conflict
                        or "Сохрани свою позу. Не описывай другую без перехода."
                    )
                    continue
                if pose != old or changed:
                    for side in limbs.LEGS:
                        facts.pop(side, None)
                    facts.pop("опора", None)
                    facts.pop("опора рук", None)
                    if old or changed:
                        self._separate()
                        if (
                            pose == "стоит"
                            or old == "стоит"
                            or facts.get("место") == "на стуле"
                            and pose == "лежит"
                        ):
                            facts.pop("место", None)
                facts["поза"] = pose
            if turned:
                self._separate()
                facts.pop("ориентация", None)
                if facts.get("взгляд") != "глаза закрыты":
                    facts.pop("взгляд", None)
                facts.pop("опора рук", None)
                if "на бок" in part or "на спину" in part or "на живот" in part:
                    facts.pop("опора", None)
            if still:
                facts["движение"] = "неподвижно"
            elif changed or turned or moving:
                facts.pop("движение", None)
                if moving:
                    facts["движение"] = "двигается"
            if pose or turned:
                if support := _match(_SUPPORT, part):
                    if (
                        assistant
                        and not (changed or turned)
                        and facts.get("опора") not in (None, support)
                    ):
                        conflict = conflict or "Не меняй опору без движения."
                    facts["опора"] = support
                if place := _match(_PLACE, part):
                    if (
                        assistant
                        and not (changed or turned)
                        and facts.get("место") not in (None, place)
                    ):
                        conflict = conflict or "Не меняй место без перехода."
                    facts["место"] = place
            if support_match := re.search(
                r"\b(?:опираюсь на|упираюсь|приподнимаюсь на) (лев|прав)(?:ую|ой|ом|ый) "
                r"(ладонью|ладонь|локте|локоть|локтем)\b",
                part,
            ):
                side = "левая рука" if support_match[1] == "лев" else "правая рука"
                if support_match[2].startswith("ладон"):
                    if assistant and is_grip(facts.get(side)):
                        conflict = conflict or "Нельзя опереться занятой ладонью."
                        continue
                    facts.pop(side, None)
                    facts["опора рук"] = "на " + support_match[1] + "ой ладони"
                else:
                    facts["опора рук"] = "на " + support_match[1] + "ом локте"
                continue
            if re.search(
                r"\b(?:приподнимаюсь|опираюсь|поднимаюсь|лежу) на локтях\b", part
            ):
                facts["опора рук"] = "на локтях"
            elif re.search(r"\b(?:упираюсь ладонями|опираюсь на ладони)\b", part):
                if assistant and any(is_grip(facts.get(h)) for h in HANDS):
                    conflict = conflict or "Одна из ладоней занята."
                    continue
                facts["опора рук"] = "на ладонях"
            if body and (
                pose
                or turned
                or re.match(r"^(?:я |ты )?(?:спиной|боком|лицом)\b", part)
            ):
                facing = _match(_FACING, part)
                if facing and not re.search(r"спиной ко? (?!мне|тебе|партнеру)", part):
                    if facts.get("ориентация") != facing:
                        if (
                            assistant
                            and not (changed or turned)
                            and facts.get("ориентация")
                        ):
                            return "Сначала повернись. Не меняй направление тела без движения."
                        if facts.get("взгляд") != "глаза закрыты":
                            facts.pop("взгляд", None)
                        self._separate()
                    facts["ориентация"] = facing
            if issue := space.sight(part, facts, partner, assistant, apart):
                return issue
            if facts.get("поза") in ("лежит", "сидит", "на коленях") or re.search(
                r"\bот (?:шока|испуга|стресса|сна|наркоза|пережитого)\b", part
            ):
                if _RECOVERY.search(part):
                    part = _RECOVERY.sub("", part)
                    if facts.get("движение") == "двигается":
                        facts.pop("движение")
            if _RELEASE.search(part):
                self._separate()
            if body and (walk := _WALK.search(part)):
                for side in limbs.LEGS:
                    facts.pop(side, None)
                self._separate()
                if not space.approaching(part) and not space.has_distance(part):
                    far = self.distance == space.FAR
                    self._relocate()
                    if far:
                        self.distance = space.FAR
                for field in ("место", "движение", "опора", "опора рук"):
                    facts.pop(field, None)
                if facts.get("поза") != "стоит":
                    facts.pop("поза", None)
                if walk[1]:
                    facts["место"] = {
                        "окну": "у окна",
                        "стене": "у стены",
                        "столу": "у стола",
                    }[walk[1]]
            if not other and (contact := _match(_CONTACT, part)):
                if not re.search(r"\b(?:кота|его|ее|себя|подушку|друга)\b", part):
                    facts["контакт"] = contact
            if other:
                part = re.sub(r"\bмо(ю|ей|ем|е)\b", r"тво\1", part)
            # «Кладу тебе на спину руки» и «кладу руки на твою спину»
            # задают один контакт. Единственное число без стороны её не задаёт.
            if re.search(r"\b(?:кладу|положил[а]?|держу)\b", part):
                part = re.sub(
                    r"\bтебе ((?:(?:обе|левую|правую)? ?(?:руки|руку|ладони|ладонь|лапы|лапу) )?)"
                    r"на (спину|голову|талию)\b",
                    r"\1на твою \2",
                    part,
                )
                if re.search(r"\b(?:руки|ладони|лапы)\b", part) and not re.search(
                    r"\b(?:твои|его|ее|их|чужие)\b", part
                ):
                    target = _match(_HAND, part)
                    if target.startswith("на ") and "партнёра" in target:
                        if assistant and any(is_grip(facts.get(h)) for h in HANDS):
                            conflict = (
                                conflict
                                or "Обе руки не свободны. Учти, что ты держишь."
                            )
                            continue
                        facts.pop("опора рук", None)
                        facts.pop("одна рука", None)
                        facts["левая рука"] = facts["правая рука"] = target
                        continue
            if re.search(
                r"\b(?:убираю|убрал[а]?|опускаю) (?:обе )?(?:руки|ладони|лапы)\b", part
            ):
                facts.pop("опора рук", None)
                for side in ("левая рука", "правая рука", "одна рука"):
                    if facts.get(side, "").startswith("на "):
                        facts.pop(side)
                continue
            hand = re.search(
                r"\b(лев|прав)ой (?:рукой|ладонью|лапой)\b", part
            ) or re.search(
                r"\b(лев|прав)(?:ая|ую|ой)(?: рукой| руку| рука| ладонь| ладонью| лапой| лапу| лапа)?\b",
                re.sub(r"\bтвою (?:левую|правую) (?:руку|ладонь)\b", "", part),
            )
            if not hand and (target := _match(_HAND, part)) in limbs.LINKS.values():
                if target not in facts.values():
                    facts["одна рука"] = target
            if hand:
                facts.pop("одна рука", None)
                key = "левая рука" if hand[1] == "лев" else "правая рука"
                if (
                    hand[1] in facts.get("опора рук", "")
                    or facts.get("опора рук") == "на ладонях"
                ):
                    facts.pop("опора рук", None)
                if re.search(
                    r"\b(?:убираю|убрал[а]?|опускаю|отпускаю|отпустил[а]?|выпускаю|кладу (?:карту|фонарь|чашку))\b",
                    part,
                ):
                    facts.pop(key, None)
                elif value := _match(_HAND, part):
                    if assistant and is_grip(facts.get(key)):
                        conflict = conflict or "Сначала освободи занятую руку."
                    else:
                        facts[key] = value
        return conflict

    def apply_turn(self, turn: ConversationTurn) -> None:
        if turn.scene_direct and not (turn.outside_roleplay or turn.proactive):
            self.observe(turn.user_message)
            self.observe(turn.assistant_message, assistant=True)

    def conflict(
        self, reply: str, message: str, *, base_appearance: bool = True
    ) -> str:
        """Проверить черновик на копии, не выдавая его за выполненные действия."""
        if issue := draft_conflict(reply, base_appearance=base_appearance):
            return issue
        visible = unquoted_control_text(message)
        if (
            re.search(
                r"\b(?:поправ\w*|ошиб\w*|перепутал\w*|не .{1,40},? а |я же)\b",
                visible,
                re.I,
            )
            and not re.search(r"сме[хюя]|смешок|хихик|усме[хш]|ахах", visible, re.I)
            and re.search(
                r"\b(?:твой (?:смешок|смех)|ты (?:сме[её]шься|хихикаешь|усмехаешься))\b",
                unquoted_control_text(reply),
                re.I,
            )
        ):
            return "Поправка собеседника не означает, что он смеётся."
        # Не приписывать реквизиту точное место задним числом.
        for part in _clauses(reply):
            if not re.search(
                r"\b(?:беру|достаю|хватаю|поднимаю|стягиваю|снимаю)\b", part
            ) or re.search(r"\bне\b", part):
                continue
            for item in ("полотенце", "салфетка", "бутылка", "стакан"):
                word = object_word(item)
                if not re.search(rf"\b{word}\b", part):
                    continue
                place = self.items.get(item, "")
                if not place and not re.search(
                    rf"\b(?:{item}|{word})\b", visible, re.I
                ):
                    return "Не добавляй предмет из ниоткуда. Обойдись без него или спроси, где он."
                source = re.search(
                    r"\b(?:со? (стола|тумбочки|полки|кровати|подоконника))\b", part
                )
                if source and place:
                    surface = {
                        "стола": "столе",
                        "тумбочки": "тумбочке",
                        "полки": "полке",
                        "кровати": "кровати",
                        "подоконника": "подоконнике",
                    }[source[1]]
                    if place.split(",")[0] != "на " + surface:
                        return "Предмет лежит в другом месте. Не перемещай его задним числом."
        draft = Scene(self.save())
        if issue := draft.observe(reply, assistant=True):
            return issue
        for item, owner in self.items.items():
            if owner == OWNER[USER] and draft.items.get(item) != owner:
                # Передача уже учтена в снимке. Отдельно допускаем прямое
                # приглашение взять предмет, который всё ещё у собеседника.
                allowed = any(
                    re.search(
                        r"\b(?:возьми|забери|бери|протягиваю тебе|вручаю тебе)\b", part
                    )
                    and not re.search(r"\bне\b", part)
                    and re.search(rf"\b{object_word(item)}\b", part)
                    for part in _clauses(message)
                )
                if not allowed:
                    return "Предмет ещё у собеседника. Дождись передачи."
        return ""


def describes_action(text: str) -> bool:
    """Распознать ход без звёздочек, не меняя сохранённые позы."""
    scene = Scene()
    scene.observe(text)
    return bool(scene.actors[USER] or scene.items or scene.layout) or any(
        re.match(r"^(?:я )?(?:протягиваю|показываю|передаю|даю|несу) тебе\b", part)
        for part in _clauses(text)
    )


def prior_scene(history: Sequence[ConversationTurn], *, carry: bool = False) -> Scene:
    """В обычном случае достаточно предыдущего снимка и одного доставленного ответа."""
    for turn in reversed(history):
        if turn.context_closed:
            return Scene()
        if turn.scene_before:
            scene = Scene(turn.scene_before)
            scene.apply_turn(turn)
            return scene
        if not turn.outside_roleplay and not turn.proactive:
            break
    scene = Scene()
    if carry:
        for turn in history[-3:]:
            if turn.context_closed or turn.outside_roleplay or turn.proactive:
                scene = Scene()
            else:
                scene.apply_turn(turn)
    return scene


def replay_scene(turns: list[ConversationTurn], index: int) -> None:
    """Обновить зависимые снимки в доступной части истории после правки."""
    if not turns[index].scene_before or turns[index].context_closed:
        return
    scene = Scene(turns[index].scene_before)
    for i in range(index, len(turns)):
        turn = turns[i]
        if turn.context_closed:
            break
        if turn.scene_before:
            turns[i] = replace(turn, scene_before=scene.save())
            scene.apply_turn(turn)
