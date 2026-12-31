"""Проверки черновика RP и подсказки по недавним ответам без изменения реплик."""

import re
from collections.abc import Sequence

from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.services.reply_proofreading import forehead_spans
from protogen_delta.services.turn_contract import unquoted_control_text

_REWRITE = re.compile(
    r"\b(лицом|спиной|затылком|стою|сижу|лежу)\b[^.!?*\n]{0,40}?"
    r"(?:—|–|-|,)\s*(?:а |нет,? )?(?:точнее|вернее|поправка|то есть)[, —-]+"
    r"(?:(?:к тебе|я|уже) )?(лицом|спиной|затылком|стою|сижу|лежу)\b"
)
_FACE = re.compile(
    r"\b(?:(?:вытираю|стираю|смахиваю|утираю|смахнул[а]?|вытер(?:ла)?) "
    r"(?:ладонью |лапой |рукавом )?(?:испарину|пот) со? (?:(?:своего|моего) )?(?:лба|визора)|"
    r"(?:мой )?визор (?:мутный|мутнеет|помутнел|запотел) от (?:моего )?пота|"
    r"(?:по (?:моему )?лбу (?:стекает|катится) (?:капля )?пота?|"
    r"лбом (?:почти )?в (?:матрас|подушку|стол|стену))|"
    r"(?:облизываю|облизывая|смачиваю|кусаю) (?:свои )?(?:пересохшие|сухие) губы)\b"
)
_BROW = re.compile(r"\b(?:поднимаю|приподнимаю|вскидываю) (?:одну )?бровь\b")
FACE_CONFLICT = (
    "У тебя визор с мимикой. На месте лба тоже визор. Убери человеческую физиологию лица из ремарки. "
    "Сохрани смысл и свою интонацию, можно обойтись без описания лица."
)


def draft_conflict(reply: str, *, base_appearance: bool) -> str:
    """Не переносить ограничения базового облика на собеседника и другие образы."""
    visible = unquoted_control_text(reply[:16000]).lower().replace("ё", "е")
    for sentence in re.findall(r"[^.!?*\n]+[.!?]?", visible):
        if sentence.endswith("?") or re.search(
            r"\b(?:если|бы|представь|цитирую|раньше|помнишь|например|на фото|на арте)\b",
            sentence,
        ):
            continue
        for correction in _REWRITE.finditer(sentence):
            first, last = correction.groups()
            if {first, last} in ({"лицом", "спиной"}, {"лицом", "затылком"}) or (
                first != last and {first, last} <= {"стою", "сижу", "лежу"}
            ):
                return (
                    "В действии остались две несовместимые версии. Перепиши его целиком "
                    "без поправки вслух. Оставь только подтверждённое положение."
                )
        if not base_appearance:
            continue
        if (
            any(forehead_spans(sentence))
            or re.search(
                r"\b(?:морщу|наморщил[а]?|хмурю|нахмурил[а]?) (?:свой )?лоб\b", sentence
            )
            and not re.search(r"\bне\b", sentence)
        ):
            return FACE_CONFLICT
        for clause in re.split(r"[,;]|\s+(?:а|но|и)\s+", sentence):
            if re.search(
                r"\b(?:ты|тво\w*|его|ее|ему|ей|тебе|не|чуж\w*|он|она)\b", clause
            ):
                continue
            if _FACE.search(clause) or (
                _BROW.search(clause)
                and not re.search(
                    r"визор|диспле|экран|линия|пиксел|символ|рису", sentence
                )
            ):
                return FACE_CONFLICT
    return ""


_MOTIFS = {
    "хмыканье": r"\bхмык\w*",
    "прищур": r"\b(?:прищур\w*|щурюсь)\b",
    "движение ушей": (
        r"\b(?:ухо|уши|ухом|ушами|ушки)\b.{0,30}(?:дер[гн]|вздр|шевел|приж|подн|опуск)|"
        r"(?:дер[гн]|шевел|приж|подн|опуск)\w*.{0,22}\b(?:ухо|уши|ухом|ушами|ушки)\b"
    ),
    "движение хвоста": (
        r"\bхвост\w*.{0,30}(?:кач|мах|дер[гн]|вил|стук)|"
        r"(?:кач|мах|дер[гн]|вил|стуч)\w*.{0,22}\bхвостом\b"
    ),
    "описание голоса": r"\bголос(?:ом|а|е)?\b",
    "поворот головы": r"\b(?:поворачиваю|повернул[а]?|разворачиваю) голову\b",
    "свечение визора": r"\bвизор\w*\b.{0,32}(?:вспых|свет|полос|миг|мерца|всполох)",
    "замирание": r"\b(?:замираю|замерла|замер)\b",
    "выдох": r"\bвыдох\w*\b",
}


def _repeated_edges(texts: list[str]) -> list[str]:
    # Сравниваем только внутри одного канала: речь и ремарка могут начинаться по-разному.
    result = []
    for action in (True, False):
        samples = []
        for text in texts:
            parts = re.findall(r"(?<!\*)\*([^*\n]+)\*(?!\*)", text)
            body = " ".join(parts) if action else re.sub(r"\*[^*\n]+\*", " ", text)
            words = re.findall(r"[а-яa-z]+", body.replace("ё", "е"))
            if len(words) >= 3:
                samples.append(words)
        if len(samples) < 2:
            continue
        for sl, label in ((slice(0, 2), "начало"), (slice(-3, None), "окончание")):
            edges = [tuple(s[sl]) for s in samples]
            if len(set(edges)) < len(edges):
                result.append(label + (" ремарки" if action else " реплики"))
    return result


def variation_hint(recent: Sequence[ConversationTurn]) -> str:
    """Считать разные ответы, а не число упоминаний в одной реплике."""
    texts = [
        unquoted_control_text(t.assistant_message[:2000]).lower().replace("ё", "е")
        for t in recent[:12]
    ]
    repeated = [
        label
        for label, pattern in _MOTIFS.items()
        if sum(bool(re.search(pattern, text)) for text in texts[:4]) >= 2
        or sum(bool(re.search(pattern, text)) for text in texts) >= 3
    ]
    repeated.extend(_repeated_edges(texts[:4]))
    if not repeated:
        return ""
    return (
        "\nВ последних ответах уже повторялись "
        + ", ".join(repeated)
        + ". Если это просто украшение, пропусти его. Можно ответить одной репликой."
    )
