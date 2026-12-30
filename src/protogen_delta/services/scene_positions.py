"""Положение двух участников. В снимок попадают только значения из словаря."""

import json
import re
from collections.abc import Sequence
from dataclasses import replace

from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.services.scene_review import draft_conflict
from protogen_delta.services.turn_contract import unquoted_control_text

USER, DELTA = "пользователь", "Дельта"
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
    "на талии партнёра": r"на тво[юе]й? тали[ию]",
    "держит фонарь": r"фонар[ьи]",
    "держит карту": r"карт[ау]",
    "держит чашку": r"чашку",
}
_FIELDS = {
    "поза": set(_POSES),
    "опора": set(_SUPPORT),
    "опора рук": {"на локтях", "на ладонях"},
    "место": set(_PLACE),
    "на столе": {"подушка", "матрас", "матрас и подушка"},
    "ориентация": set(_FACING),
    "контакт": set(_CONTACT),
    "левая рука": set(_HAND),
    "правая рука": set(_HAND),
    "одна рука": set(_HAND),
    "движение": {"неподвижно", "двигается"},
}
_JOINT = re.compile(
    r"^(?:мы (?:с тобой )?)?(?:(?:оба|вместе|теперь) )?"
    r"(лежим|сидим|стоим|легли|сели|встали|повернулись|перевернулись)"
    r"((?: на (?:левом боку|правом боку|боку?|спин[еу]|животе?|диване?|кроват[ьи]|полу?|столе?))*)"
    r"(?: с тобой| вместе| вдвоем)?$"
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
    r"\b(?:отхожу|подхожу|перехожу|отошел|отошла|подошел|подошла|перешел|перешла)"
    r"(?: к (окну|стене))?\b"
)
_RECOVERY = re.compile(
    r"\b(?:отхожу|отошел|отошла)\b(?!\s+(?:к|ко|в|на|от (?!шока|испуга|стресса|"
    r"сна|наркоза|пережитого)|назад|подальше|вперед)\b)"
)


def starts_new_scene(text: str) -> bool:
    """Распознать прямой перезапуск вне цитат, вопросов и предположений."""
    return any(_RESET.fullmatch(part) for part in _clauses(text))


def _match(options: dict[str, str], text: str) -> str:
    return next((k for k, p in options.items() if re.search(rf"\b(?:{p})\b", text)), "")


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
            if re.search(r"\bмы\b", part) and not _JOINT.fullmatch(part):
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
        if not saved:
            return
        try:
            data = json.loads(saved)
        except ValueError, RecursionError:
            return
        for actor, facts in self.actors.items():
            raw = data.get(actor) if isinstance(data, dict) else None
            if isinstance(raw, dict):
                for key, allowed in _FIELDS.items():
                    value = raw.get(key)
                    if isinstance(value, str) and value in allowed:
                        facts[key] = value

    def save(self) -> str:
        return json.dumps(self.actors, ensure_ascii=False, separators=(",", ":"))

    def _separate(self) -> None:
        for facts in self.actors.values():
            facts.pop("контакт", None)
            for hand in ("левая рука", "правая рука", "одна рука"):
                if "партнёра" in facts.get(hand, ""):
                    facts.pop(hand)

    def _joint(self, match: re.Match[str], assistant: bool) -> str:
        """Общую позу задаёт собеседник. Одинаковая опора не задаёт направление взгляда."""
        verb, detail = match.groups()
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
        return ""

    def _table_items(self, part: str) -> None:
        if not re.search(r"\b(?:на столе?|со стола)\b", part) or re.search(
            r"\bне\b", part
        ):
            return
        props = self.actors[DELTA]
        items = set(props.get("на столе", "").split(" и ")) - {""}
        for item, pattern in (
            ("подушка", r"\bподушк[ауи]\b"),
            ("матрас", r"\bматрас[а]?\b"),
        ):
            if not re.search(pattern, part):
                continue
            if re.search(r"\b(?:нет|убираю|убрал[а]?|со стола)\b", part):
                items.discard(item)
            else:
                items.add(item)
        if items:
            props["на столе"] = " и ".join(sorted(items))
        else:
            props.pop("на столе", None)

    def observe(self, text: str, *, assistant: bool = False) -> str:
        """Вернуть первое явное противоречие. Модель не управляет собеседником."""
        conflict = ""
        for part in _clauses(text):
            if joint := _JOINT.fullmatch(part):
                conflict = conflict or self._joint(joint, assistant)
                continue
            if not assistant and _RESET.fullmatch(part):
                for facts in self.actors.values():
                    facts.clear()
                continue
            if not assistant:
                self._table_items(part)
            subject = re.search(r"\b(я|ты|дельта)\b", part)
            other = bool(
                subject
                and (subject[1] == "ты" or subject[1] == "дельта" and not assistant)
            )
            if not subject and re.search(
                r"\b(?:лежишь|сидишь|стоишь|двигаешься|шевелишься|встаешь|садишься|ложишься|"
                r"поворачиваешься|задаешь темп|подхватываешь темп)\b",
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
                if not denied and (
                    pose
                    and pose != facts.get("поза")
                    or (changed or moving or turned)
                    and facts.get("движение") == "неподвижно"
                    or (direction := _match(_FACING, part))
                    and direction != facts.get("ориентация")
                ):
                    conflict = (
                        conflict or "Не меняй позу и движения собеседника за него."
                    )
                continue
            if denied:
                if not assistant and pose and not changed and facts.get("поза") == pose:
                    facts.pop("поза", None)
                    facts.pop("опора", None)
                continue
            relocated = body and bool(
                re.search(
                    r"\b(?:перебираюсь|перебрался|перебралась|пересаживаюсь)\b", part
                )
            )
            if relocated and (destination := _match(_PLACE, part)):
                self._separate()
                for field in ("поза", "опора", "опора рук", "движение", "ориентация"):
                    facts.pop(field, None)
                facts["место"] = destination
            if assistant and facts.get("место") == "на столе":
                items = facts.get("на столе", "")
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
            if re.search(
                r"\b(?:приподнимаюсь|опираюсь|поднимаюсь|лежу) на локтях\b", part
            ):
                facts["опора рук"] = "на локтях"
            elif re.search(r"\b(?:упираюсь ладонями|опираюсь на ладони)\b", part):
                facts["опора рук"] = "на ладонях"
            if body and (
                pose
                or turned
                or re.match(r"^(?:я |ты )?(?:спиной|боком|лицом)\b", part)
            ):
                facing = _match(_FACING, part)
                if facing and not re.search(r"спиной ко? (?!мне|тебе|партнеру)", part):
                    if facts.get("ориентация") != facing:
                        self._separate()
                    facts["ориентация"] = facing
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
                self._separate()
                for field in ("место", "движение", "опора", "опора рук"):
                    facts.pop(field, None)
                if facts.get("поза") != "стоит":
                    facts.pop("поза", None)
                if walk[1]:
                    facts["место"] = "у окна" if walk[1] == "окну" else "у стены"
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
                        facts.pop("опора рук", None)
                        facts.pop("одна рука", None)
                        facts["левая рука"] = facts["правая рука"] = target
                        continue
            if re.search(r"\bодной (?:рукой|лапой|ладонью)\b", part) and re.search(
                r"\b(?:ухватываюсь|беру|тянусь|поднимаю|убираю|хватаю|касаюсь|держу)\b",
                part,
            ):
                previous = facts.get("левая рука", "")
                if previous.startswith("на ") and previous == facts.get("правая рука"):
                    facts["одна рука"] = previous
                    del facts["левая рука"], facts["правая рука"]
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
            if hand:
                facts.pop("одна рука", None)
                key = "левая рука" if hand[1] == "лев" else "правая рука"
                if re.search(
                    r"\b(?:убираю|убрал[а]?|опускаю|отпускаю|отпустил[а]?|выпускаю|кладу (?:карту|фонарь|чашку))\b",
                    part,
                ):
                    facts.pop(key, None)
                elif value := _match(_HAND, part):
                    if value.startswith("держит") and "партнёра" not in value:
                        for owner in self.actors.values():
                            for side in ("левая рука", "правая рука"):
                                if owner.get(side) == value:
                                    owner.pop(side)
                    facts[key] = value
            elif re.search(r"\b(?:кладу|выпускаю|опускаю|отдаю|передаю)\b", part):
                item = _match(_HAND, part)
                for side in ("левая рука", "правая рука"):
                    if facts.get(side) == item:
                        facts.pop(side)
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
        return Scene(self.save()).observe(reply, assistant=True)


def describes_action(text: str) -> bool:
    """Распознать ход без звёздочек, не меняя сохранённые позы."""
    scene = Scene()
    scene.observe(text)
    return bool(scene.actors[USER]) or any(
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
