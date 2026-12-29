"""Накопленные отношения, привычки и их проявление в текущей беседе."""

import re
from copy import deepcopy
from dataclasses import dataclass

from protogen_delta.core.contact_preferences import contact_change, contact_context
from protogen_delta.core.habit_feedback import Feedback, Preference, Review
from protogen_delta.core.original_habits import HabitIdea
from protogen_delta.core.roleplay import casual_affection
from protogen_delta.core.speech_style import SERIOUS_TONE
from protogen_delta.core.teasing import teasing_rule
from protogen_delta.core.user_state import RelationshipState
from protogen_delta.services.dialogue_quality import possible_irony

CHARACTER_GUIDANCE = (
    "Близость позволяет быть откровеннее и теплее. Собственные вкусы, интересы и позицию "
    "сверяй с личностью, выбранным профилем и своими прежними словами. "
    "Чужой вкус может отличаться. Меняй мнение по понятному доводу и назови его, если это важно. "
    "Отклик на привычку меняет конкретный способ общения. "
    "Если приём не подошёл, выбери другую подачу, сохранив свою позицию. "
    "Уважай просьбу о пространстве, отвечай по делу и спокойно допускай разногласие."
)

_APOLOGY = re.compile(
    r"(?:^|[.!]\s*)(?:дельта,\s*)?(?:извини|прости|извиняюсь|я погорячил(?:ся|ась))"
    r"(?: меня)?(?: за (?:грубость|резкость))?[.!…]*\s*$",
    re.I,
)
_SIGNALS = {
    "quiet": r"просто (?:выслушай|побудь со мной)|мне (?:грустно|страшно|плохо)|без советов|я переживаю",
    "night": r"спокойной ночи|сладких снов|я (?:пош[её]л|пошла) спать|доброй ночи",
    "morning": r"доброе утро|с добрым утром|доброе утречко|доброго утра",
    "opinion": r"а ты (?:как думаешь|что думаешь|бы что выбрал)|тво[её] мнение|"
    r"что (?:ты сам|сам) думаешь|мне интересно тво[её]|как по-твоему|"
    r"не согласен с тобой|не согласна с тобой|а тебе что ближе",
}
_SITUATIONS = {
    key: re.compile(r"\b(?:" + pattern + r")\b", re.I)
    for key, pattern in _SIGNALS.items()
}
_CUES = {
    "quiet": "Начни с одной детали, которая задела собеседника. Дай выговориться, советы только по просьбе.",
    "morning": "Если уместно, встреть утро одной короткой мыслью в своём духе. Не выдумывай сон или планы человека.",
    "night": "У тебя прижилось тихое пожелание на ночь. Можно обыграть деталь беседы и отпустить спать без вопроса.",
    "opinion": "Сразу назови собственный выбор и одну живую причину. Если не согласен, возрази по делу.",
    "progress": "Отметь, что именно у собеседника наконец вышло. Можно по-своему коротко отпраздновать это вместе.",
    "gesture": "Можно ответить на ласку едва заметным движением ушей или узором на визоре в одной фразе, без сцены.",
    "play": "Можно на миг с невозмутимым видом довести шутку собеседника до смешного вывода. Не высмеивай его.",
}


@dataclass(frozen=True, slots=True)
class RelationshipChange:
    state: RelationshipState
    cue: str = ""


def teasing_preference(text: str) -> bool | None:
    """Сохранить прежнее представление настройки для вызывающего кода."""
    rule = teasing_rule(text)
    return None if rule is None else rule == "allow"


def apology(text: str) -> bool:
    return bool(_APOLOGY.search(text.strip()))


def _situation(text: str, mood: str | None, progress: bool) -> str:
    if _SITUATIONS["quiet"].search(text):
        return "quiet"
    if SERIOUS_TONE.search(text) or re.search(
        r"\b(?:не хочу|не надо|не желай|не говори|хватит|перестань)\b", text, re.I
    ):
        return ""
    if casual_affection(text):
        return "gesture"
    if progress:
        return "progress"
    for key, pattern in _SITUATIONS.items():
        if pattern.search(text):
            return key
    return "play" if mood == "playful" else ""


def relationship_summary(state: RelationshipState) -> str:
    if state.resentment >= 0.15:
        return "Дельта пока осторожнее в разговоре. Тёплое отношение и осадок после ссоры могут сосуществовать."
    if state.trust >= 0.25 and state.affection >= 0.20:
        return "Дельта общается тепло и открыто. Ему проще делиться своим мнением и по-дружески спорить."
    if state.trust >= 0.25:
        return (
            "Дельта охотнее говорит прямо, даже когда его мнение отличается от твоего."
        )
    if state.affection >= 0.20:
        return "Дельта относится к тебе с теплом и чаще отвечает на нежность."
    if state.familiarity >= 0.25:
        return "Дельта уже узнаёт привычный ритм ваших разговоров."
    return "Вы пока узнаёте друг друга."


def relationship_view(state: RelationshipState, at: float) -> dict[str, object]:
    h = state.habits

    def label(key: str) -> str:
        return h.preferences.get(key, Preference()).label(at)

    def basic(key: str) -> str:
        return h.description(key) + (" · " + label(key) if label(key) else "")

    return {
        "summary": relationship_summary(state),
        "telegram_reaction": h.telegram.status(at),
        "habits": [basic(key) for key in h.formed(at, include_paused=True)],
        "teasing": not h.teasing_duration(),
        "teasing_duration": h.teasing_duration(),
        "originals": [
            i.public() | ({"status": label(i.id)} if label(i.id) else {})
            for i in h.originals.items
        ],
    }


def _tone(state: RelationshipState) -> str:
    if state.resentment >= 0.15:
        return "Пока отвечай сдержаннее, без подколов. Не требуй оправданий, не отказывай в помощи."
    if state.trust >= 0.25:
        return "Можешь прямо выразить собственный вкус и спокойно не согласиться. Не спорь для вида."
    if state.affection >= 0.20:
        return "Если человек сам проявляет тепло, можно ответить чуть нежнее. Не требуй внимания в ответ."
    if state.familiarity >= 0.25:
        return "Можно сразу подхватить знакомую тему без повторного знакомства и пересказа."
    return ""


def advance(
    previous: RelationshipState,
    *,
    text: str,
    mood: str | None,
    insult: str,
    kinds: list[str],
    creator: bool,
    at: float | None,
    ironic: bool,
) -> RelationshipChange:
    """Рассчитать состояние отдельно, чтобы применить его после успешного ответа."""
    state = deepcopy(previous)
    h = state.habits
    if at is not None:
        h.prune(at)
        if h.window < 0 or at - h.window >= 1800:
            h.window, h.turns = at, 0
    contact = contact_change(text)
    if contact.space is not None or contact.affection is not None:
        if contact.space is not None:
            h.contact_space = contact.space
        if contact.affection is not None:
            h.affection_paused = contact.affection
        rule = teasing_rule(text)
        if rule and rule != "scene":
            h.apply_teasing(rule, at or 0)
        h.pending = h.digest = ""
        return RelationshipChange(
            state, contact_context(h.contact_space, h.affection_paused)
        )
    if at is None or h.turns < 6:
        state.adjust(familiarity=0.01 if state.familiarity < 0.25 else 0.005)
        if at is not None:
            h.turns += 1

    rule = teasing_rule(text)
    if rule and rule != "scene":
        h.apply_teasing(rule, at or 0)
        return RelationshipChange(state)

    if insult in {"direct", "question"}:
        if at is not None and h.conflict >= 0 and 0 <= at - h.conflict < 300:
            return RelationshipChange(
                state, "Сохрани спокойную границу без новой перепалки."
            )
        direct = insult == "direct"
        state.adjust(
            trust=-0.05 if direct else -0.03,
            affection=-0.03 if direct else -0.02,
            resentment=0.08 if direct else 0.05,
        )
        if at is not None:
            h.conflict = at
        return RelationshipChange(
            state,
            "Скажи прямо, что именно задело, если уместно. Без ответного оскорбления.",
        )
    if not ironic and apology(text):
        if at is not None and h.conflict >= 0 and 0 <= at - h.conflict <= 86400:
            h.conflict = -1
            state.adjust(resentment=-0.03, trust=0.012)
            return RelationshipChange(
                state,
                "Прими извинение спокойно. Не продолжай ссору и не требуй повторять его.",
            )
        return RelationshipChange(state)

    if ironic or mood in {"angry", "horny"} or insult != "none":
        return RelationshipChange(state)

    if h.contact_space:
        h.pending = h.digest = ""
        return RelationshipChange(
            state, contact_context(h.contact_space, h.affection_paused)
        )

    key = _situation(text, mood, "progress" in kinds)
    if key == "gesture" and h.affection_paused:
        key = ""
    if key == "play" and h.teasing_duration():
        key = ""
    if at is not None and key and h.ready(key, at):
        h.remember(key, at)
    if key != "quiet" and (at is None or h.positive < 0 or at - h.positive >= 900):
        positive = False
        if key == "opinion":
            state.adjust(trust=0.025, resentment=-0.01)
            positive = True
        elif mood == "sweet" or key == "gesture":
            state.adjust(trust=0.01, affection=0.03, resentment=-0.01)
            positive = True
        elif key in {"progress", "play", "night", "morning"} or "support" in kinds:
            state.adjust(trust=0.01, affection=0.01, resentment=-0.006)
            positive = True
        if positive:
            if at is not None:
                h.positive = at
            if creator:
                state.adjust(trust=0.003, affection=0.005)
    hints = []
    if (
        key != "quiet"
        and not h.affection_paused
        and not SERIOUS_TONE.search(text)
        and (tone := _tone(state))
    ):
        hints.append(tone)
    if (
        at is not None
        and key in h.formed(at)
        and (h.suggested < 0 or at - h.suggested >= 3600)
        and (
            key == "quiet"
            or (state.resentment < 0.15 and (h.conflict < 0 or at - h.conflict >= 7200))
        )
    ):
        variant = h.preferences.get(key)
        cue = h.description(key) if variant and variant.adapted else _CUES[key]
        hints.append(
            "Твоя привычка в этом разговоре. "
            + cue
            + h.suggest(key, at)
            + " Текущая просьба важнее."
        )
    if re.search(
        r"\b(?:какие у тебя (?:появились )?привычки|наши привычки|что у нас за привычки|"
        r"как ты (?:сейчас )?ко мне относишься|как ты относишься ко мне|что ты ко мне чувствуешь)\b",
        text,
        re.I,
    ):
        visible = [
            item
            for item in h.originals.items
            if h.permits(item.description) and h.ready(item.id, at or 0)
        ]
        if visible:
            hints.append(h.originals.context(visible))
        hints.append(
            "На вопрос об отношениях ответь своими словами, без баллов и выдуманных эпизодов. "
            + relationship_summary(state)
            + " "
            + " ".join(h.description(k) for k in h.formed(at or 0))
        )
    return RelationshipChange(state, " ".join(hints))


def with_original_habit(
    change: RelationshipChange, text: str, idea: HabitIdea | None, at: float
) -> RelationshipChange:
    """Применять только на подходящей теме и в пределах общего интервала подсказок."""
    state = change.state
    h = state.habits
    if (
        h.contact_space
        or state.resentment >= 0.15
        or (h.conflict >= 0 and at - h.conflict < 7200)
        or possible_irony(text)
        or _SITUATIONS["quiet"].search(text)
        or re.search(
            r"\b(?:не надо|не нужно|прости|извини|без шуток|давай без|не подкалывай)\b",
            text,
            re.I,
        )
    ):
        return change
    if idea and not h.permits(idea.description):
        idea = None
    item = h.originals.observe(text, at, idea)
    if (
        not item
        or not h.permits(item.description)
        or not h.ready(item.id, at)
        or (h.suggested >= 0 and at - h.suggested < 3600)
    ):
        return change
    cue = (
        h.originals.context([item])
        + h.suggest(item.id, at)
        + (
            " Если тема действительно та же, можешь ненавязчиво проявить привычку своими словами. "
            "Не объявляй её и не подменяй ею ответ. Если не подходит или человек против, пропусти."
        )
    )
    return RelationshipChange(state, (change.cue + " " + cue).strip())


def with_feedback(
    change: RelationshipChange, review: Review, feedback: Feedback, at: float
) -> RelationshipChange:
    """Не отвечать на отзыв повторением приёма или просьбой об оценке."""
    h = change.state.habits
    h.pending = h.digest = ""
    h.react(review, feedback, at)
    if feedback.from_telegram:
        return RelationshipChange(
            change.state,
            "Не повторяй приём сразу. Не озвучивай оценку и не проси подтвердить её.",
        )
    cue = (
        "Собеседнику понравился конкретный приём. Не повторяй его тут же."
        if feedback.reaction == "like"
        else "Собеседнику не подошёл этот приём. Прими отклик спокойно, не спорь и не повторяй приём."
    )
    return RelationshipChange(
        change.state,
        cue + " Ответь по сути, без обсуждения внутренних настроек и просьб об оценке.",
    )
