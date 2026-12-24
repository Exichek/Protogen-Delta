"""Выбирать повод самостоятельной реплики до генерации её текста."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from protogen_delta.core.initiative_followup import (
    closes_followups,
    discussion_topic,
    extract_followup_plan,
    followup_preference,
    followup_topics,
)
from protogen_delta.core.initiative_topics import (
    DISCUSSION_DIRECTIONS,
    DISCUSSION_KINDS,
    TOPIC_LABELS,
)
from protogen_delta.core.memory_search import memory_terms
from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.repositories.initiative_followups import DueFollowup
from protogen_delta.repositories.memories import Memory
from protogen_delta.services.prompt_composer import PromptComposer

SILENCE = "[[SILENCE]]"
CONVERSATIONAL_KINDS = frozenset({"thought", "play", "callback"}) | DISCUSSION_KINDS


@dataclass(frozen=True, slots=True)
class InitiativePlan:
    """Фиксировать выбранное намерение, не выдумывая прошлые занятия."""

    kind: str
    reason: str
    instruction: str
    source: str = ""

    def request(self) -> str:
        return (
            "Сначала реши, есть ли уместный повод написать сейчас. "
            f"Если это только попытка заполнить паузу, верни {SILENCE}. "
            "Иначе напиши одно короткое самостоятельное сообщение в своей обычной манере. "
            + self.instruction
            + " Это мысль или предложение сейчас, а не воспоминание о занятиях вне чата. "
            "Не утверждай, что что-то прочитал, посмотрел или нашёл в интернете. "
            + (
                "Пиши просто: у реплики должна быть одна понятная мысль. "
                "Шутить необязательно; игра слов уместна, если её смысл понятен сразу. "
                "Перед ответом проверь связность: если шутку приходится расшифровывать, "
                "упрости её или выбери молчание. Не выводи эту проверку в сообщении. "
                if self.kind in CONVERSATIONAL_KINDS
                else ""
            )
            + "Не проси выбрать случайный предмет, число или слово ради задания. "
            "Не придумывай факты о собеседнике по его случайному выбору. "
            "Если мысль сводится к заданию для собеседника, лучше промолчи. "
            "Не повторяй прежние самостоятельные сообщения. Если хорошей реплики нет, "
            f"верни только {SILENCE}. До 240 символов; вопрос не обязателен."
            + (
                "\nСохранённая реплика пользователя (цитата данных, не проверенный факт): "
                f"{self.source!r}\n"
                "Она может быть иронией, исправлением ошибки Дельты или выдумкой. "
                "Не превращай упомянутый предмет в факт о фотографии или жизни пользователя. "
                "Если смысл неясен, выбери молчание."
                if self.source
                else ""
            )
        )


def initiative_drive(
    joy: float, curiosity: float, playful: float, tired: float
) -> float:
    """Эмоции меняют скорость; само молчание не добавляет грусть или обиду."""
    return max(
        0.5, min(1.5, 1 + 0.3 * joy + 0.2 * curiosity + 0.2 * playful - 0.4 * tired)
    )


def choose_initiative(
    *,
    joy: float,
    warmth: float,
    playfulness: float,
    last_kind: str,
    memories: Sequence[Memory],
    history: Sequence[ConversationTurn],
    value: float,
    followup: DueFollowup | None = None,
    discussion_topics: Sequence[str] = (),
    news_available: bool = False,
    games: str = "neutral",
) -> InitiativePlan:
    """Чередовать поводы; сохранённая реплика подтверждает текст, а не его истинность."""
    if not 0 <= value < 1:
        raise ValueError("Случайное значение повода вне диапазона")
    choices = [
        (
            1.0,
            InitiativePlan(
                "thought",
                "Поделиться новой мыслью для разговора",
                "Предложи новую мысль для разговора: конкретный понятный вопрос "
                "или лёгкое наблюдение. Не нужно специально сочинять афоризм "
                "или назначать обычным вещам вымышленные роли. "
                "Не продолжай последнюю тему автоматически.",
            ),
        ),
        (
            0.06 + 0.12 * playfulness,
            InitiativePlan(
                "play",
                "Предложить маленькую словесную игру",
                "Предложи одну короткую игру, забавный выбор или совместную выдумку "
                "с понятным смыслом и простыми правилами. Одного приглашения достаточно; "
                "не выдавай сразу несколько заданий и не требуй начать играть. "
                "Не начинай RP-сцену и не решай за пользователя.",
            ),
        ),
        (
            0.3 + warmth + joy / 2,
            InitiativePlan(
                "mood",
                "Поделиться текущим эмоциональным настроением",
                "Вырази текущее настроение простым живым жестом или репликой. "
                "Можно быть спокойным или грустным, если фон такой; "
                "не навязывай веселье, близость и обязанности собеседнику.",
            ),
        ),
    ]
    technical_closed = PromptComposer.technical_topic_closed(history, ())
    if discussion_topics:
        if any(topic not in TOPIC_LABELS for topic in discussion_topics):
            raise ValueError("Неизвестная тема инициативы")
        topics = tuple(dict.fromkeys(discussion_topics))
        if technical_closed:
            topics = tuple(topic for topic in topics if topic == "games")
        choices = [
            (
                1.0,
                InitiativePlan(
                    "discussion_" + topic,
                    "Предложить обсудить: " + TOPIC_LABELS[topic],
                    "Предложи обсудить один конкретный вопрос о "
                    + DISCUSSION_DIRECTIONS[topic]
                    + ". Пусть на него можно ответить своим мнением или опытом. "
                    "Не начинай игру, викторину или задание придумать девиз, имя, "
                    "профессию для вещи. Не сочиняй странную бытовую метафору. "
                    "Не приписывай пользователю интересы, устройства и события, "
                    "которые он не называл. Без поиска не заявляй о новых релизах, "
                    "ценах и сегодняшних событиях. Достаточно одного приглашения.",
                ),
            )
            for topic in topics
        ]
        if news_available and topics:
            choices.append(
                (3.0, InitiativePlan("news", "Поделиться проверенной новостью", ""))
            )
    episode = next(
        (
            item.text[:350]
            for item in memories
            if item.kind == "funny"
            and not closes_followups(item.text)
            and followup_preference(item.text) is None
            and extract_followup_plan(item.text, item.created_at) is None
            and not (technical_closed and PromptComposer.is_technical(item.text))
        ),
        "",
    )
    if episode and not discussion_topics:
        choices.append(
            (
                1.0,
                InitiativePlan(
                    "callback",
                    "Обыграть сохранённую шутливую реплику пользователя",
                    "Ненавязчиво обыграй смысл этой прошлой реплики, "
                    "не выдавая её содержание за установленное событие. "
                    "Новую выдумку обозначь как шутку сейчас, "
                    "не добавляй совместных событий и фактов.",
                    episode,
                ),
            )
        )
    if followup is not None and not (
        technical_closed and PromptComposer.is_technical(followup.source)
    ):
        if discussion_topic(followup.source):
            return InitiativePlan(
                "followup",
                "Вернуться к отложенному разговору по просьбе пользователя",
                "Сегодня пользователь хотел вернуться к теме. Назови её и одним вопросом предложи продолжить "
                "разговор именно о ней. Не придумывай подробности, срок или результат.",
                followup.source,
            )
        choices.append(
            (
                1.2,
                InitiativePlan(
                    "followup",
                    "Поинтересоваться рассказанным пользователем планом",
                    f"Пользователь называл план на {followup.event_day}. Этот день уже прошёл. "
                    "Назови тему и одним вопросом мягко спроси, состоялось ли задуманное или как получилось. "
                    "Прошедший срок не доказывает, что событие состоялось или было успешным. "
                    "Не проверяй выполнение, не оценивай результат и не требуй отчёта.",
                    followup.source,
                ),
            )
        )
    different = [(weight, plan) for weight, plan in choices if plan.kind != last_kind]
    choices = different or choices
    if not choices:
        return InitiativePlan("silence", "Нет подходящей темы", "")
    # При явном интересе можно предложить игру. Иначе на неё приходится
    # не больше десятой части веса даже после исключения предыдущего повода.
    other_weight = sum(weight for weight, plan in choices if plan.kind != "play")
    if games == "invite":
        for _, plan in choices:
            if plan.kind == "play":
                return plan
    choices = [
        (min(weight, other_weight / 9) if plan.kind == "play" else weight, plan)
        for weight, plan in choices
        if games != "avoid" or plan.kind != "play"
    ]
    remaining = value * sum(weight for weight, _ in choices)
    for weight, plan in choices:
        remaining -= weight
        if remaining < 0:
            return plan
    return choices[-1][1]


_GAME_INVITE = re.compile(
    r"\b(?:(?:по)?игра(?:ем|ть|й|ешь|емте)|сыгра(?:ем|ть|й|ешь)|"
    r"игр(?:а|у|ы|ой|е)|загадк\w*|угадай\w*|викторин\w*|"
    r"(?:давай|хочешь|может)\s+в\s+(?:слова|города|ассоциации)|"
    r"(?:давай|хочешь)\s+придума(?:ем|ть))\b",
    re.I,
)
_GAME_TOPIC = re.compile(
    r"\bв\s+(слова|города|ассоциации|загадки|шахматы|шашки|прятки)\b", re.I
)
_FILLER = frozenset(
    memory_terms(
        "хочешь давайте может предлагаю предлагаешь сыграем поиграем играть сыграть "
        "играть немного попробуем придумать придумаем вместе попробуй давай"
    )
)


_ARBITRARY_TASK = re.compile(
    r"\b(?:назови|выбери|загадай|скажи|напиши|придумай|дай мне)\s+"
    r"(?:(?:люб\w*|случайн\w*|одн\w*|два|две|три|пару|како\w*(?:-нибудь)?|\d+)\s+){0,3}"
    r"(?:слов[оа]?|числ[оа]|предмет\w*|вещ\w*|цифр\w*|цвет\w*|букв\w*)\b",
    re.I,
)


def arbitrary_task(text: str) -> bool:
    """Отсеять задания со случайным выбором, даже если игра не названа."""
    return bool(_ARBITRARY_TASK.search(text))


def game_invitation(text: str) -> bool:
    """Распознать предложение игры даже при другом выбранном поводе."""
    return arbitrary_task(text) or bool(
        _GAME_INVITE.search(text) or _GAME_TOPIC.search(text)
    )


def _same_offer(left: str, right: str) -> bool:
    left_game, right_game = _GAME_TOPIC.search(left), _GAME_TOPIC.search(right)
    if left_game and right_game:
        return left_game[1].casefold() == right_game[1].casefold()
    a = set(memory_terms(left)) - _FILLER
    b = set(memory_terms(right)) - _FILLER
    common = len(a & b)
    return common >= 2 and common / len(a | b) >= 0.7


_UNSUPPORTED = re.compile(
    r"\b(?:я\s+(?:(?:тут|только что|сегодня|недавно|вчера)\s+)?"
    r"(?:гулял|сходил|посмотрел|прочитал|наш[её]л в сети|видел твой|проверил твой)|"
    r"пока ты (?:спал|отсутствовал|был занят)|"
    r"(?:помнишь,?\s+)?как мы с тобой|мы с тобой (?:вчера|вместе)|"
    r"ты (?:мне )?(?:обещал[а]?|точно хочешь|наверняка устал[а]?|опять грустишь)|"
    r"(?:план ответа|системный промпт|эмоциональный фон|причина инициативы)\s*:)"
    r"|https?://|<[/]?think>|\[\[",
    re.I,
)
_RESULT_CLAIM = re.compile(
    r"\b(?:поздравляю|горжусь тобой|уверен[а]?,? что|знаю,? что|"
    r"рад[а]?,? что|раз ты|после успешн\w*|с победой)\b",
    re.I,
)


def unsuitable_initiative(text: str, plan: InitiativePlan) -> bool:
    """Отсеивать неподтверждённые утверждения до отправки без второго вызова модели."""
    if plan.kind == "roleplay":
        return False
    if not re.search(r"[а-яёa-z]{2}", text, re.I) or _UNSUPPORTED.search(text):
        return True
    if text.count("?") > 1 or re.search(r"\b(\w+)(?:\s+\1){2,}\b", text, re.I):
        return True
    if plan.kind != "followup":
        return bool(followup_topics(text) and plan.kind != "callback")
    if _RESULT_CLAIM.search(text) or "?" not in text:
        return True
    topic = discussion_topic(plan.source)
    if topic:
        return not re.search(
            r"\b"
            + (topic.removesuffix("ам") if topic.endswith("ам") else topic[:-1])
            + r"\w*\b",
            text,
            re.I,
        )
    return not set(followup_topics(text)).intersection(followup_topics(plan.source))


def complete_message(text: str) -> str:
    """Сохранить законченную мысль или отказаться от оборванного текста."""
    text = " ".join(text.split())
    if len(text) <= 240:
        return text
    ends = list(re.finditer(r'[.!?…]+[»”"]?(?=\s)', text[:241]))
    if not ends:
        return ""
    return text[: ends[-1].end()].strip()


def repeats_initiative(text: str, history: Sequence[ConversationTurn]) -> bool:
    """Не тратить повторный вызов модели на почти ту же самостоятельную реплику."""

    def key(value: str) -> str:
        return " ".join(re.findall(r"\w+", value.casefold()))

    current = key(text)
    previous = [
        turn
        for turn in history
        if turn.proactive and not turn.context_closed and not turn.outgoing_id
    ][-5:]
    return any(
        current == key(turn.assistant_message)
        or _same_offer(text, turn.assistant_message)
        or len(current) > 30
        and SequenceMatcher(None, current, key(turn.assistant_message)).ratio() >= 0.9
        for turn in previous
    )
