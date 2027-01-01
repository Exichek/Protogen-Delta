"""Значимость эпизода и её проявление в отношениях без пересказа личных реплик."""

import re
from collections.abc import Sequence

from protogen_delta.core.favorite_messages import FavoriteReason
from protogen_delta.core.semantic_match import declines_recall
from protogen_delta.core.user_state import RelationshipState

DAY = 86400
WINDOW = 30 * DAY
# Это дополнительный вклад одного нового события. Ссору и извинение
# уже учитывает основной расчёт отношений.
GAINS = {
    "support": (0.008, 0.012),
    "gratitude": (0.006, 0.01),
    "success": (0.012, 0.006),
    "respect": (0.015, 0.0),
    "humor": (0.0, 0.008),
}
MEANING = {
    "support": "собеседник поддержал тебя",
    "gratitude": "твоя поддержка помогла собеседнику",
    "success": "у вас получилось что-то вместе",
    "respect": "собеседник дал место твоему собственному мнению",
    "humor": "у вас была удачная общая шутка",
    "hurt": "резкая реплика задела",
    "repair": "после ссоры собеседник извинился",
}
_ASK = re.compile(
    r"\b(?:как ты (?:сейчас )?(?:ко мне относишься|относишься ко мне)|"
    r"что ты ко мне чувствуешь|почему ты мне (?:доверяешь|стал доверять)|"
    r"что (?:тебе|для тебя) (?:было )?(?:особенно )?(?:дорого|важно|запомнилось) "
    r"(?:между нами|в (?:нашем общении|наших отношениях))|"
    r"что (?:у нас|между нами) изменилось)\b",
    re.I,
)
_OPINION = re.compile(
    r"\b(?:а ты (?:как |что )?думаешь|тво[её] мнение|а ты бы что выбрал|что (?:думаешь|ты сам думаешь))\b",
    re.I,
)
_SUCCESS = re.compile(
    r"\b(?:у нас (?:наконец(?:-то)? )?(?:получилось|заработало|вышло)|"
    r"мы (?:с тобой |вместе |наконец(?:-то)? )*(?:справились|смогли|сделали|победили|починили))\b",
    re.I,
)


def _shared_result(text: str) -> bool:
    # Не присваивать достижения компании собеседника.
    return bool(
        _SUCCESS.search(text)
        and not re.search(
            r"\b(?:(?:вместе|мы|нас) с (?!тобой\b)|с (?:друзьями|другом|подругой|коллегами|командой|"
            r"ним|ней|ними)|на работе|в классе)\b",
            text,
            re.I,
        )
    )


def significance(
    text: str, *, favorite: FavoriteReason | None, mood: str | None
) -> str:
    """Сверить выбор классификатора с адресатом и смыслом текущей реплики."""
    text = " ".join(text.lower().split())
    if (
        declines_recall(text)
        or "?" in text
        or re.search(
            r"\b(?:если|бы|вдруг|якобы|цитирую|запомни|представь|помнишь|"
            r"может быть|надеюсь|будто|не надо|хватит|перестань)\b",
            text,
        )
        or re.search(r'["«»“”]', text)
    ):
        return ""
    if re.search(
        r"\b(?:я (?:ценю|уважаю) тво[её] (?:мнение|решение)|"
        r"мне важно тво[её] (?:собственное )?мнение|"
        r"не (?:соглашайся|поддакивай) (?:со мной|мне) (?:просто так|из вежливости))\b",
        text,
    ):
        return "respect"
    if re.search(r"\b(?:не(?! сдавайся\b)|нет|только казалось|но|зря)\b", text):
        return ""
    if _shared_result(text) and (
        favorite == "shared_success"
        or re.search(
            r"\b(?:наконец(?:-то)?|вместе|с тобой|благодаря тебе|спасибо тебе)\b", text
        )
    ):
        return "success"
    if re.search(
        r"\b(?:ты (?:(?:мне|меня) (?:очень |реально |здорово )?(?:помог|поддержал|выручил)|"
        r"(?:помог|поддержал|выручил) (?:мне|меня))|"
        r"спасибо,? что (?:ты )?(?:рядом|выслушал|поддержал))\b",
        text,
    ):
        return "gratitude"
    if re.search(r"\bя (?:всегда рядом с тобой|рядом с тобой|в тебя верю)\b", text):
        return "support"
    if (
        favorite == "support"
        and mood == "sweet"
        and re.search(r"\b(?:тебя|тобой|тебе)\b", text)
    ):
        return "support"
    if (
        favorite == "humor"
        and mood == "playful"
        and re.search(
            r"\b(?:наш[аиу]?|мы с тобой|вместе|твой прикол|твоя шутка)\b", text
        )
    ):
        return "humor"
    return ""


def reason_for_context(text: str) -> str:
    if re.search(
        r"\b(?:какой (?:наш |общий )?момент (?:тебе |для тебя )?(?:особенно |больше всего )?"
        r"(?:дорог|запомнился)|что тебе (?:особенно |больше всего )?запомнилось (?:из наших|в нашем|между нами))\b",
        text,
        re.I,
    ):
        return "moment"
    if _ASK.search(text):
        return "relationship"
    if _OPINION.search(text) and "?" in text:
        return "opinion"
    if _shared_result(text) and not re.search(
        r"\b(?:если|не|бы|вдруг)\b|\?", text, re.I
    ):
        return "team"
    return ""


def perspective(reason: str, events: Sequence[tuple[str, float]], now: float) -> str:
    """Показать тенденцию из разных дней или один повод. Без текста и баллов."""
    recent = [(k, t) for k, t in events if k in MEANING and 0 <= now - t <= WINDOW]
    if not recent:
        return ""
    strain = next(((k, t) for k, t in recent if k in {"hurt", "repair"}), None)
    if reason == "relationship":
        points = []
        if strain and (now - strain[1] < (7 * DAY if strain[0] == "repair" else DAY)):
            points.append(MEANING[strain[0]])
        seen: set[str] = set()
        for key, at in recent:
            if key not in GAINS or key in seen:
                continue
            seen.add(key)
            repeated = any(k == key and at - t >= DAY for k, t in recent)
            points.append(
                MEANING[key] + (" (так бывало в разные дни)" if repeated else "")
            )
            if len(points) >= 2:
                break
        if not points:
            return ""
        return (
            "Из вашего общения тебе запомнилось, что " + " и ".join(points) + ". "
            "Выбери одно, если уместно, и своими словами свяжи с отношением сейчас. "
            "Не додумывай обстоятельств, не перечисляй метки и не требуй взаимности. "
            "Одна реплика не определяет человека."
        )
    if strain and strain[0] == "hurt" and now - strain[1] < DAY:
        return ""
    if reason == "opinion" and any(k == "respect" for k, _ in recent):
        return "Здесь уже ценили твою самостоятельность. Говори прямо, даже если мнения разойдутся."
    if reason == "team" and any(k == "success" for k, _ in recent):
        return "У вас уже были общие победы. Подхвати радость, если уместно, не присваивая чужую заслугу."
    return ""


def apply_gain(state: RelationshipState, key: str) -> None:
    if key in GAINS:
        trust, affection = GAINS[key]
        state.adjust(trust=trust, affection=affection)
