"""Локальная вычитка. Применяются только распознанные правки исходной строки."""

import re
from collections.abc import Iterator

from protogen_delta.services.turn_contract import unquoted_control_text

# Не нормализуем разговорные сокращения, намеренные повторы и пунктуацию.
_TYPOS = {
    "визорром": "визором",
    "протгоен": "протоген",
    "чуствую": "чувствую",
    "чувсвую": "чувствую",
    "чуствуешь": "чувствуешь",
    "улыбаюь": "улыбаюсь",
    "прижимаюь": "прижимаюсь",
    "помншь": "помнишь",
    "пожалуста": "пожалуйста",
    "вобщем": "в общем",
    "немогу": "не могу",
    "незнаю": "не знаю",
}
_SPELLING = re.compile(r"\b(?:" + "|".join(_TYPOS) + r")\b", re.I)
_VISOR = {
    "лоб": "визор",
    "лба": "визора",
    "лбу": "визору",
    "лбом": "визором",
    "лбе": "визоре",
}
_FOREHEAD = re.compile(r"\b(?:лоб|лб[ауе]|лбом)\b", re.I)
_TOUCH = re.compile(
    r"\b(?:прижимаюсь|прижался|прижалась|упираюсь|уперся|уперлась|утыкаюсь|"
    r"уткнулся|уткнулась|касаюсь|коснулся|коснулась|прислоняюсь|прислонился|"
    r"прислонилась|ткнувшись|прижавшись|уткнувшись|упершись|прикасаюсь|ткнулся|ткнулась|тыкаюсь|бодаюсь|прижимаясь|"
    r"утыкаясь|упираясь|касаясь|тычусь|стукаюсь|стукнулся|ткнусь|прижмусь|"
    r"упрусь|уткнусь|прислонюсь|коснусь|стучу|трусь|касаюсь твоего лба своим)"
    r"(?: (?:тебе|к тебе|в тебя|к твоей щеке|слегка|тихо|легонько|мягко|своим)){0,3} $"
)
_OWN = re.compile(
    r"\b(?:мой|моего|моему|моим|моем|у меня на|мне по|мне на|меня в|у меня|"
    r"(?:прижимаю|прислоняю|опускаю|подставляю|утыкаю|упираю|тру|потираю|"
    r"касаюсь своего|хлопаю себя по|"
    r"прикладываю (?:лапу|ладонь|руку) ко?(?: своему)?|"
    r"провожу (?:лапой|ладонью|пальцами) по)(?: (?:свой|своего|своему))?) $"
)
_SKIP = re.compile(
    r"\b(?:не|нет|вместо|никакого|слово|цитирую|если бы|представь|на фото|на арте|раньше)\b"
)


def forehead_spans(visible: str) -> Iterator[tuple[int, int, str]]:
    """У «касаюсь лбом твоего лба» меняется только первая часть."""
    for match in _FOREHEAD.finditer(visible):
        word = match[0].lower()
        start, end = match.span()
        begin = max(0, start - 120)
        head = re.split(r"[,;.!?*\n]", visible[begin:start])[-1]
        left = " ".join(head.lower().replace("ё", "е").split()) + " "
        stop = end + 42
        right = visible[end:stop].lower()
        if (
            _SKIP.search(left)
            or re.match(
                r"\s+(?:нет|отсутствует|у тебя|тебе|твой|не существует)\b", right
            )
            and word != "лбом"
        ):
            continue
        if re.search(
            r"\b(?:называется|пишется|анатомия|слова|словом|говори|называть)\b", left
        ):
            continue
        if re.search(
            r"\b(?:сказал|спросил|ответил|выдал|спрашиваешь|говоришь)\w* (?:мне|меня) в $",
            left,
        ):
            continue
        if (
            word == "лбом"
            and _TOUCH.search(left)
            or _OWN.search(left)
            or word == "лбом"
            and not left.strip()
            and re.match(r"\s+(?:упираюсь|прижимаюсь|касаюсь|утыкаюсь)\b", right)
        ):
            form = _VISOR[word]
            if word == "лбу" and re.search(r"\bна (?:моем )?$", left):
                form = "визоре"
            if word == "лбу" and visible.endswith("ко ", 0, start):
                yield start - 3, end, "к визору"
            else:
                yield start, end, form


# Согласование по явно названному подлежащему. В «хвост и уши дрогнули»
# и «его рука» нет оснований менять владельца или единственное число.
_SUBJECTS = {
    "визор": 0,
    "хвост": 0,
    "взгляд": 0,
    "голос": 0,
    "ладонь": 1,
    "лапа": 1,
    "рука": 1,
    "голова": 1,
    "ухо": 2,
    "сердце": 2,
    "плечо": 2,
    "уши": 3,
    "глаза": 3,
    "пальцы": 3,
    "ладони": 3,
    "лапы": 3,
    "руки": 3,
}
_GROUPS = (
    "мой моя моё мои",
    "твой твоя твоё твои",
    "дрогнул дрогнула дрогнуло дрогнули",
    "вздрогнул вздрогнула вздрогнуло вздрогнули",
    "замер замерла замерло замерли",
    "качнулся качнулась качнулось качнулись",
    "дёрнулся дёрнулась дёрнулось дёрнулись",
    "опустился опустилась опустилось опустились",
    "поднялся поднялась поднялось поднялись",
    "вспыхнул вспыхнула вспыхнуло вспыхнули",
    "потемнел потемнела потемнело потемнели",
    "засветился засветилась засветилось засветились",
    "задрожал задрожала задрожало задрожали",
    "остался осталась осталось остались",
)
_AGREEMENT = {
    word.replace("ё", "е"): forms.split() for forms in _GROUPS for word in forms.split()
}
_SUBJECT = re.compile(
    r"(?:^|[.!?*\n…]|[,;] (?:а |но )?)\s*(?:(мой|моя|мо[её]|мои|твой|твоя|тво[её]|твои) )?"
    r"("
    + "|".join(_SUBJECTS)
    + r") (?:(?:слегка|чуть|вдруг|тихо|снова|едва|медленно|на миг) ){0,2}([а-яё]+)\b",
    re.I,
)


def agreement_edits(visible: str) -> Iterator[tuple[int, int, str]]:
    for match in _SUBJECT.finditer(visible):
        verb = match[3].lower().replace("ё", "е")
        if verb not in _AGREEMENT or verb in (
            "мой",
            "моя",
            "мое",
            "мои",
            "твой",
            "твоя",
            "твое",
            "твои",
        ):
            continue
        index = _SUBJECTS[match[2].lower()]
        for group in (1, 3):
            if match[group]:
                original = match[group].lower().replace("ё", "е")
                target = _AGREEMENT[original][index]
                if original != target.replace("ё", "е"):
                    yield (*match.span(group), target)


def proofread(text: str, *, base_appearance: bool) -> str:
    """Сохранить цитаты, ссылки, код, регистр и каждый символ вне правок."""
    visible = unquoted_control_text(text)
    edits = [
        (m.start(), m.end(), _TYPOS[m[0].lower()]) for m in _SPELLING.finditer(visible)
    ]
    edits.extend(agreement_edits(visible))
    if base_appearance:
        edits.extend(forehead_spans(visible))
    if not edits:
        return text
    parts = []
    cursor = 0
    for start, end, word in sorted(edits):
        original = text[start:end]
        if original.isupper() or not (original.islower() or original.istitle()):
            continue
        parts.extend(
            [text[cursor:start], word.capitalize() if original.istitle() else word]
        )
        cursor = end
    return "".join([*parts, text[cursor:]])
