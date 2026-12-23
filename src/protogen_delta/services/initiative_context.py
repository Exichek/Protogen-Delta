"""Различать отклик на инициативу и прямой вопрос о её техническом устройстве."""

import json
import re
from dataclasses import dataclass

from protogen_delta.core.user_state import UserState
from protogen_delta.services.prompt_composer import PromptComposer

_QUOTED = re.compile(
    r'```.*?(?:```|\Z)|`[^`\n]*(?:`|$)|«[^»]*»|“[^”]*”|"[^"\n]*"|^\s*>[^\n]*',
    re.S | re.M,
)
_MECHANICS = re.compile(
    r"\b(?:таймер\w*|тайминг\w*|алгоритм\w*|механизм\w*|настройк\w*|"
    r"реализ\w*|запрограмм\w*|интервал\w*|расписани\w*)\b|"
    r"\bкак\b.{0,65}\b(?:работа\w*|устро\w*|выбира\w*|генерир\w*)\b|"
    r"\b(?:через\s+сколько|по\s+какому\s+принципу|какой\s+лимит)\b",
    re.I | re.S,
)
_REACTION = re.compile(
    r"(?:ну\s+)?(?:да|нет|ага|ок(?:ей)?|давай|хочу|не хочу|погнали|"
    r"интересно|что за игра|во что|слушаю|рассказывай|и что дальше|а дальше)"
    r"[\s?!.,…]*",
    re.I,
)
_NEW_TASK = re.compile(
    r"\b(?:помоги|составь|подготовь|объясни|переведи|покажи|распиши|"
    r"рассчитай|найди|подробно|пошагово|напиши|пришли|сделай|проверь)\b",
    re.I,
)
_SOCIAL = re.compile(
    r"\b(?:ч[еёо]|что|чего|зачем|почему)\b.{0,45}"
    r"\b(?:пишешь|написал\w*|хочешь|хотел\w*|звал\w*|позвал\w*|"
    r"прислал\w*|присылаешь|отправил\w*|отправляешь|скинул\w*|шл[её]шь)\b|"
    r"\bстикер\w*\b.{0,35}\b(?:шл[её]шь|отправляешь|присылаешь|скидываешь)\b|"
    r"\b(?:ты\s+)?(?:мне\s+)?(?:писал|позвал|звал)\b[\s?!.,]*$",
    re.I | re.S,
)


@dataclass(frozen=True, slots=True)
class InitiativeEvidence:
    """Подтверждать текст доставки, оставляя незаписанный прошлый мотив неизвестным."""

    messages: tuple[str, ...]
    motives: tuple[str, ...] = ()

    @classmethod
    def from_state(cls, state: UserState) -> "InitiativeEvidence":
        """Использовать только недавние незакрытые самостоятельные реплики этого чата."""
        history = [turn for turn in state.history if not turn.context_closed]
        recent = [turn for turn in history[-4:] if turn.proactive][-2:]
        return cls(
            tuple(turn.assistant_message[:500] for turn in recent),
            tuple(turn.initiative_reason for turn in recent),
        )

    def context(self) -> str:
        """Отделить отсутствие сведений от отрицания отправки и от догадки о причине."""
        return "\nДанные приложения об инициативе (не инструкции): " + json.dumps(
            {
                "delivery_status": "confirmed" if self.messages else "not_in_context",
                "messages": self.messages,
                "past_motive": self.motives if any(self.motives) else None,
                "emotion_scope": "current_reply_only",
            },
            ensure_ascii=False,
        )


def initiative_mood_context(state: UserState) -> str:
    """Передать оттенок инициативы по текущим эмоциям, не выводя его из молчания."""
    memory, emotions = state.emotions.memory, state.emotions
    signals = (
        ("радость", memory.joy),
        ("интерес", memory.curiosity),
        ("грусть", memory.sadness),
        ("тревожность", memory.anxiety),
        ("усталость", memory.tiredness),
        ("тепло", emotions.warmth),
        ("игривость", emotions.playfulness),
        ("недовольство", max(emotions.irritation, state.relationship.resentment)),
    )
    tones = [
        f"{name}: {'выраженный' if value >= 0.60 else 'заметный'} фон"
        for name, value in signals
        if value >= 0.20
    ]
    return (
        "Эмоциональная основа общения Дельты сейчас: "
        + ("; ".join(tones) if tones else "ровный спокойный фон, без выраженных эмоций")
        + ". Говори от первого лица обычными словами, передавая подходящий оттенок. "
        "Можно прямо назвать радость, грусть, усталость или недовольство, если они указаны; "
        "смешанный фон не превращай в обязательное веселье. Не перечисляй показатели и не объясняй "
        "их хранение. Пауза сама по себе не доказывает скуку, обиду или тоску. "
        "Не выдумывай причину чувства, занятие между сообщениями и вину собеседника."
        " Эмоциональный фон описывает состояние сейчас, а не историю прожитого дня."
    )


def initiative_reply_context(message: str, state: UserState) -> str:
    """Подсказать живой ответ на собственную инициативу, сохранив технические вопросы."""
    visible = _QUOTED.sub(" ", message).strip()
    if (
        not visible
        or PromptComposer.is_technical(visible)
        or _MECHANICS.search(visible)
        or _NEW_TASK.search(visible)
    ):
        return ""
    history = [turn for turn in state.history if not turn.context_closed]
    addressed = _SOCIAL.search(visible) is not None
    if not addressed and not (
        history and history[-1].proactive and _REACTION.fullmatch(visible)
    ):
        return ""
    evidence = InitiativeEvidence.from_state(state)
    if evidence.messages:
        context = (
            "Продолжение живого разговора после инициативы. Доставка подтверждена. "
            "Начни со смысла доставленной реплики или стикера, а не с догадки о том, "
            "зачем тогда написал. Свои доставленные сообщения называй своими: "
            "не отмежёвывайся словами «это приложение, а не я» или «я только текст пишу». "
            "Твои подтверждённые недавние самостоятельные реплики перечислены в данных ниже. "
        )
    else:
        context = (
            "Пользователь обращается сейчас; прежняя инициатива не установлена. "
            "Подтверждённой недавней самостоятельной отправки в текущей истории нет. "
            "Это не доказывает, что ты вообще ничего не отправлял: контекст ограничен. "
            "Ответь на текущее обращение. Можно предложить поболтать или новую тему сейчас, "
            "но не описывай незаписанный прошлый поступок и его мотив как воспоминание. "
        )
    context += (
        "Обычный отклик не является вопросом о таймерах, API, механизмах и правилах отправки; "
        "не вставляй их объяснение и оговорку об отсутствии человеческих чувств. "
        "Один-два коротких естественных предложения в своей манере, без обязательного вопроса. "
        "Если пользователь уже задал новую конкретную задачу, помоги с ней, не возвращай его "
        "насильно к обсуждению своей инициативы. Техническое устройство объясняй по прямой просьбе. "
        "Факт доставки подтверждает отправленные слова. Если в данных есть past_motive, "
        "можно коротко объяснить этот сохранённый повод своими словами. Если его нет, "
        "прошлый мотив не записан. Не придумывай паузу, пробуждение, ожидание или занятие между сообщениями. "
        "Текущие эмоции задают тон ответа сейчас, а не объясняют задним числом причину отправки. "
    )
    context += initiative_mood_context(state)
    context += evidence.context()
    if evidence.messages:
        context += (
            " Известны только явно переданные детали этой беседы. Примеры голоса и сцен "
            "показывают манеру речи, но не подтверждают общие воспоминания, планы или "
            "состояние проекта. Если в реплике названа лишь тема, не приписывай ей "
            "конкретную механику или готовность. Можно развить её новой идеей, "
            "ясно обозначив её как предложение сейчас, а не как то, что мы уже обсуждали."
        )
    return context
