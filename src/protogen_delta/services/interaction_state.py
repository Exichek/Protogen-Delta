"""Накопление эмоционального состояния и отношений после взаимодействия."""

import re

from protogen_delta.core.conversation_focus import topic_offset
from protogen_delta.core.conversation_tone import apology
from protogen_delta.core.user_state import UserState
from protogen_delta.services.dialogue_quality import possible_irony
from protogen_delta.services.insults import InsultType
from protogen_delta.services.mood import MoodType
from protogen_delta.services.relationship import RelationshipChange, advance
from protogen_delta.services.turn_contract import unquoted_control_text

_RESULT = re.compile(
    r"\b(?:получилось|заработало|исправил[аи]?|сделал[аи]?|готово|"
    r"тесты\s+(?:успешно\s+)?прошли)\b"
)


def _reported_progress(text: str) -> bool:
    """Отличать сообщение о результате от вопроса, условия и неудачи."""
    for sentence in re.finditer(r"[^.!?\n]+[.!?]*", text):
        fragment = sentence.group()
        if "?" in fragment:
            continue
        for match in _RESULT.finditer(fragment):
            start, end = match.span()
            prefix = fragment[:start]
            if re.search(r"\b(?:если|чтобы|вдруг|надеюсь)\b", prefix):
                continue
            if re.search(r"\bне\s+(?:(?:вс[её]|совсем|очень|до конца)\s+)?$", prefix):
                continue
            if re.match(r"\s+(?:бы|ли)\b", fragment[end:]):
                continue
            return True
    return False


def apply_interaction_effects(
    user_state: UserState,
    *,
    mood: MoodType | None,
    insult_type: InsultType,
    text: str = "",
    at: float | None = None,
    creator: bool = False,
    is_rp: bool = False,
    defer_relationship: bool = False,
) -> RelationshipChange | None:
    """Применить накопительные последствия сообщения."""
    kinds: list[str] = []
    personal = insult_type in {"direct", "question"}
    dialogue = not (is_rp or user_state.roleplay_active or mood == "horny")
    ironic = dialogue and possible_irony(text)
    apologizing = dialogue and not personal and not ironic and apology(text)
    if ironic or apologizing:
        mood = "neutral"
        user_state.mood = "neutral"
    frustrated = dialogue and mood == "angry" and not personal

    if mood == "sweet" and not (dialogue and personal):
        user_state.emotions.adjust(
            warmth=0.10,
            irritation=-0.03,
        )

    elif mood == "horny":
        memory = user_state.emotions.memory
        # Шкала общая, игривость зависит от того, сколько сейчас сил и радости.
        strain = max(memory.tiredness, memory.sadness, memory.anxiety)
        user_state.emotions.adjust(
            arousal=0.10,
            playfulness=0.02 * (1 - strain) * (1 + 0.5 * memory.joy),
        )

    elif mood == "angry" and not frustrated:
        user_state.emotions.adjust(
            irritation=0.08,
            warmth=-0.02,
        )

    elif mood == "playful" and not (dialogue and personal):
        user_state.emotions.adjust(
            playfulness=0.10,
            warmth=0.03,
        )

    if insult_type == "direct":
        user_state.emotions.adjust(
            irritation=0.10,
            warmth=-0.03,
        )

    elif insult_type == "question":
        user_state.emotions.adjust(
            irritation=0.06,
            warmth=-0.02,
        )

    if at is not None:
        # Цитаты и код не становятся сообщениями о результате или личном настроении.
        visible = unquoted_control_text(re.sub(r'"[^"]*"', " ", text))
        offset = topic_offset(visible) if dialogue else 0
        plain = visible[offset:].casefold()
        if offset and mood is None:
            user_state.mood = "neutral"
        if personal or (mood == "angry" and not dialogue):
            kinds.append("conflict")
        elif frustrated:
            kinds.append("frustration")
        elif not ironic and not apologizing:
            if mood == "sweet" or re.search(
                r"\b(?:спасибо|благодарю|молодец)\b", plain
            ):
                kinds.append("support")
            if mood == "playful":
                kinds.append("play")
            if _reported_progress(plain):
                kinds.append("progress")
            if "?" in plain or re.search(
                r"\b(?:объясни|проверь|интересно|почему|как работает)\b", plain
            ):
                kinds.append("question")
            if re.search(
                r"\b(?:мне грустно|я расстроен|я расстроился|я расстроилась)\b", plain
            ):
                kinds.append("sadness")
            if re.search(r"\b(?:я тревожусь|я переживаю|мне страшно|я боюсь)\b", plain):
                kinds.append("worry")

    change = None
    if dialogue:
        change = advance(
            user_state.relationship,
            text=text,
            mood=mood,
            insult=insult_type,
            kinds=kinds,
            creator=creator,
            at=at,
            ironic=ironic,
        )
        if not defer_relationship:
            user_state.relationship = change.state
        # Отношения помнят непогашенный конфликт дольше восьми событий.
        if change.repaired:
            kinds.append("repair")
            user_state.emotions.adjust(irritation=-0.08)

    if at is not None:
        memory = user_state.emotions.memory
        if offset or (change and change.repaired):
            memory.tone_count = 0
        # Фрагмент является данными пользователя, а не доказанным событием или инструкцией.
        snippet = " ".join(plain.split())[:160]
        if mood == "horny" or re.search(
            r"(?:sk-[a-z0-9_-]{8,}|\d{6,12}:[a-z0-9_-]{20,}|"
            r"парол|password|токен|api[_ -]?key|secret|секрет|фетиш|секс|минет|дроч)",
            snippet,
            re.I,
        ):
            snippet = ""
        memory.observe(tuple(kinds), at, creator=creator, source=snippet)
    return change
