"""Редкие контекстные реакции из размеченного стикерпака."""

import logging
import random
import re
from collections import deque
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from time import monotonic

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from protogen_delta.core.conversation_safety import reference_is_child
from protogen_delta.core.conversation_tone import restrained_turn
from protogen_delta.core.face_gifs import face_heat
from protogen_delta.core.reaction_receipt import restrained_delivery
from protogen_delta.core.reply_outcome import reply_error
from protogen_delta.core.user_state import UserState, UserStateStore
from protogen_delta.repositories.stickers import StickerEntry, StickersRepository
from protogen_delta.services.sticker_capabilities import correct_sticker_capability
from protogen_delta.services.sticker_reaction_context import reaction_context

logger = logging.getLogger(__name__)

_CONTEXT_PATTERNS = {
    "confused": (
        r"\b(?:спорно|не\s+согласен|не\s+согласна|это\s+неверно|"
        r"что[- ]то\s+не\s+так|ты\s+ошибся|ты\s+ошиблась)\b"
    ),
    "greeting": r"^\s*(?:привет\w*|здравствуй\w*|доброе утро|hi|hello|йоу)\b",
    "boop": r"\b(?:буп\w*|boop\w*)\b",
    "bite": r"\b(?:укус\w*|кусь|кус(?:аю|аешь|ает|аем|аете|ают|ал[аи]?|ай|ать|аться)|прикус\w*|bite|biting)\b",
    "kiss": r"\b(?:поцелу\w*|целова\w*|kiss(?:es|ing)?|целу(?:ешь|ет|ем|ете|ют)(?:ся)?)\b|\bцелую\s+тебя\b|[😘]",
    "praise": r"\b(?:похвал\w*|молодец|умница|good[ _-]?boy)\b",
    "coffee": r"\b(?:кофе\w*|coffee|капучино|эспрессо)\b",
    "tired": r"\b(?:устал\w*|сонн\w*|спать|выспаться|sleepy|tired)\b",
    "hungry": r"\b(?:голод\w*|проголод\w*|хочу есть|hungry)\b",
    "food": r"\b(?:ед[ау]|поесть|перекус\w*|кушать|food)\b",
    "sushi": r"\b(?:суши|роллы|sushi)\b",
    "toaster": r"\b(?:тостер\w*|toaster|тост[аы]?|хлеб\w*)\b",
    "laugh": r"\b(?:ахах\w*|хаха\w*|лол|ржу\w*|смешн\w*|lol|rofl|[xх][dд]+)\b|[:;=]-?[dDДд]+|[😂🤣]",
    "oops": r"\b(?:упс|ой|неловк\w*|oops)\b",
    "okay": r"^\s*(?:окей|ок|понял\w*|согласен|okay|ok)\b",
    "oral": r"\b(?:минет\w*|отсос\w*|сос(?:ать|у|ал[аи]?|[её](?:т|шь)|ут|и)|oral)\b",
    "rimming": r"\b(?:римминг\w*|анилингус\w*|rimming)\b",
    "dominance": r"\b(?:доминир\w*|подчини\w*|dominance)\b",
    "humiliation": r"\b(?:униж\w*|humiliation)\b",
    "cuddle": r"\b(?:обним\w*|обня\w*|прижм\w*|cuddle)\b",
    "happy": (
        r"\b(?:спасибо|благодарю|круто|отлично|ништяк|ура|радуюсь)\b|[😊😄🥳]|"
        r"[:=]-?\)+|(?:[а-яё]|\s|^)\){2,}(?=\s|$)"
    ),
    "playful": r"[:;]-?[pр3]|;-?\)|\b(?:uwu|owo)\b|[😜😝]",
    "love": r"[❤💜💕]",
}


_PAIR_TAGS = {
    "cuddle",
    "kiss",
    "praise",
    "oral",
    "rimming",
    "dominance",
    "humiliation",
    "love",
    "horny",
}


def _rising_tags(text: str) -> set[str]:
    """Дополнительные поводы только внутри подтверждённого флирта."""
    visible = _reaction_text(text)
    return {
        tag
        for tag, pattern in (
            (
                "cuddle",
                r"\b(?:прижимаюсь|прижал(?:ся|ась)|обхватываю|поглаживаю|глажу|ласкаю)\b",
            ),
            ("kiss", r"\b(?:целую|чмок\w*|целуй)\b|💋"),
            ("praise", r"\b(?:хороший мальчик|умничка|молодчин\w*)\b"),
        )
        if re.search(pattern, visible, re.I)
    }


def _adult_stickers_allowed(state: UserState) -> bool:
    return (
        state.content_mode == "adult"
        and not state.age_restricted
        and not state.delta_reference_restricted
        and not state.roleplay_character_restricted
        and not reference_is_child(state.roleplay_character)
    )


def sticker_reply_tags(text: str) -> set[str]:
    """Учитывать эмоцию Дельты в ремарках, а не темы справочного ответа."""
    actions = " ".join(re.findall(r"\*([^*\n]+)\*", text))
    patterns = {
        "laugh": r"\b(?:рассмеял\w*|засмеял\w*|хохот\w*|сме[яё]\w*)\b",
        "happy": r"\b(?:улыбнул\w*|заулыбал\w*|обрадовал\w*)\b",
        "oops": r"\b(?:смутил\w*|покраснел\w*)\b",
    }
    return {
        tag for tag, pattern in patterns.items() if re.search(pattern, actions, re.I)
    }


def _reaction_text(text: str) -> str:
    """Считать поводом слова автора, исключая код, URL и явные цитаты."""
    return re.sub(
        r'```[\s\S]*?```|`[^`]*`|https?://\S+|«[^»]*»|“[^”]*”|"[^"\n]*"',
        "",
        text,
    )


def declines_stickers(text: str) -> bool:
    """Не отправлять реакцию в ответ на явное нежелание получать стикеры."""
    return bool(
        re.search(
            r"\b(?:не\s+(?:надо|нужно|нужны|хочу|присылай|отправляй|кидай|"
            r"скидывай|шли|показывай)|перестань|отключи|убери)\b.{0,40}"
            r"\b(?:стикер\w*|stickers?)\b|"
            r"\b(?:стикер\w*|stickers?)\b.{0,25}\bне\s+(?:надо|нужны|нужно)|"
            r"\bбез\s+(?:стикер\w*|stickers?)\b",
            _reaction_text(text),
            re.IGNORECASE,
        )
    )


def sticker_context_tags(text: str) -> set[str]:
    """Найти конкретный повод для реакции без нового запроса к модели."""
    text = _reaction_text(text)
    return {
        tag
        for tag, pattern in _CONTEXT_PATTERNS.items()
        if re.search(pattern, text, re.IGNORECASE)
    }


def has_sticker_request(
    text: str, *, previous_user_message: str = "", previous_reply: str = ""
) -> bool:
    """Распознать просьбу показать реакцию, исключая код и обсуждение настройки."""
    if declines_stickers(text):
        return False
    visible = _reaction_text(text)
    has_excluded_content = visible != text
    text = visible.lower()
    if not re.search(r"\b(?:стикер\w*|stickers?)\b", text):
        if not all(
            re.search(r"\b(?:стикер\w*|stickers?)\b", _reaction_text(context), re.I)
            for context in (previous_user_message, previous_reply)
        ):
            return False
        return bool(
            not has_excluded_content
            and len(text) <= 120
            and re.fullmatch(
                r"\s*(?:ну\s+)?(?:пожалуйста\s+)?(?:"
                r"(?:скинь|пришли|кинь|отправь|покажи|дай|давай)\s*"
                r"(?:(?:мне|сюда)\s+)?"
                r"(?:какой[- ]?(?:нибудь|то)|что[- ]нибудь|любой|один|одного|"
                r"пример|хоть\s+один|ещ[её](?:\s+(?:один|пример))?)?"
                r"|ещ[её](?:\s+(?:один|раз|пример))?)"
                r"(?:\s+пожалуйста)?(?:\s|[^\w\s]|[:;=]-?[dдpр3]|[xх][dд]+)*",
                text,
            )
        )
    if re.search(
        r"\b(?:не\s+(?:надо|нужно|хочу|присылай|отправляй|кидай)|"
        r"перестань|отключи|убери|опиши|распознай|добавить|настроить)\b",
        text,
    ):
        return False
    return bool(
        re.search(
            r"\b(?:покажи|пришли|скинь|кинь|отправь|дай|send|show)\b|"
            r"\b(?:есть|умеешь|можешь)\b.{0,45}\bстикер\w*\b|"
            r"\bстикер\w*\b.{0,45}\b(?:есть|умеешь|можешь)\b",
            text,
        )
    )


@dataclass(slots=True)
class _ReactionState:
    replies_since_sticker: int = 0
    last_sent_at: float | None = None
    last_file_unique_id: str | None = None
    recent: deque[tuple[str, float]] = field(default_factory=lambda: deque(maxlen=5))


class ContextualStickerService:
    """Выбирать стикер из текущего состояния без дополнительного вызова LLM."""

    def __init__(
        self,
        bot: Bot,
        repository: StickersRepository,
        user_states: UserStateStore,
        *,
        chance: float = 0.35,
        cooldown_seconds: float = 180.0,
        min_replies: int = 3,
        clock: Callable[[], float] = monotonic,
        random_value: Callable[[], float] = random.random,
        choose: Callable[[list[StickerEntry]], StickerEntry] = random.choice,
    ) -> None:
        if not 0 <= chance <= 1:
            raise ValueError("chance должна быть от 0 до 1")
        if cooldown_seconds < 0:
            raise ValueError("cooldown_seconds не может быть отрицательным")
        if min_replies <= 0:
            raise ValueError("min_replies должен быть больше нуля")
        self._bot = bot
        self._repository = repository
        self._user_states = user_states
        self._chance = chance
        self._cooldown_seconds = cooldown_seconds
        self._min_replies = min_replies
        self._clock = clock
        self._random_value = random_value
        self._choose = choose
        self._reactions: dict[int, _ReactionState] = {}

    def capabilities_context(self, user_id: int) -> str:
        """Передать модели фактическую доступность пака для текущего пользователя."""
        state = self._user_states.get(user_id)
        available = sum(
            _adult_stickers_allowed(state) or entry.rating == "safe"
            for entry in self._repository.get_all()
        )
        if self._chance == 0 or not available:
            return "Отправка стикеров сейчас отключена или нет доступных реакций."
        return (
            f"У тебя есть настоящие Telegram-стикеры: доступны "
            f"{available} размеченных реакций. Можешь отвечать ими и сам начинать общение. "
            "Не отрицай возможность отправки стикеров. Это твоя возможность в Telegram, а не чужая функция: не пиши "
            "«я не могу отправлять стикеры/картинки», «только мысленно» или "
            "«максимум словесно» и не заменяй её рассказом о визоре. "
            "По прямой просьбе показать стикер можешь прислать пример. "
            "Не утверждай, что стикер уже отправлен, до фактической отправки."
            " Если пользователь реагирует на уже присланный стикер, отвечай как собеседник "
            "по контексту и текущему настроению: что хотел выразить или предложить. "
            "Не заменяй ответ объяснением механизма выбора и не говори «это приложение, а не я». "
            "Технические подробности нужны только по прямой просьбе об устройстве отправки."
        )

    def is_available(self, user_id: int) -> bool:
        """Проверить, включены ли реакции и доступны ли стикеры по возрастному режиму."""
        state = self._user_states.get(user_id)
        return self._chance > 0 and any(
            _adult_stickers_allowed(state) or entry.rating == "safe"
            for entry in self._repository.get_all()
        )

    def is_request(
        self, user_id: int, text: str, *, chat_id: int | None = None
    ) -> bool:
        """Разрешить «скинь какой-то» только после обсуждения стикеров."""
        history = self._user_states.get_conversation(user_id, chat_id).history
        previous = history[-1] if history else None
        return has_sticker_request(
            text,
            previous_user_message=previous.user_message if previous else "",
            previous_reply=previous.assistant_message if previous else "",
        )

    def proactive_available(self) -> bool:
        return self._chance > 0 and any(
            entry.rating == "safe" for entry in self._repository.get_all()
        )

    async def send_proactive(self, user_id: int, context_text: str = "") -> str | None:
        """Одна безопасная самостоятельная реакция; не изображать её пользовательской репликой."""
        if not self.proactive_available() or declines_stickers(context_text):
            return None
        state = self._user_states.get(user_id)
        tags = sticker_context_tags(context_text) | {state.mood}
        if not state.history and not context_text.strip():
            tags.add("greeting")
        if state.emotions.memory.joy >= 0.60:
            tags.add("happy")
        category = reaction_context(
            tags, "", joyful=state.mood == "happy" or state.emotions.memory.joy >= 0.60
        )
        entries = [
            entry
            for entry in self._repository.get_all()
            if entry.rating == "safe"
            and category in entry.context_categories
            and ("greeting" not in entry.tags or "greeting" in tags)
        ]
        if not entries:
            return None
        reaction = self._reactions.setdefault(user_id, _ReactionState())
        now = self._clock()
        recent = {key for key, at in reaction.recent if 0 <= now - at < 1800}
        entries = [entry for entry in entries if entry.file_unique_id not in recent]
        if not entries:
            return None
        best = max(len(tags.intersection(entry.tags)) for entry in entries)
        entries = [
            entry for entry in entries if len(tags.intersection(entry.tags)) == best
        ]
        selected = self._choose(entries)
        try:
            await self._bot.send_sticker(chat_id=user_id, sticker=selected.file_id)
        except TelegramAPIError:
            logger.warning("Proactive sticker outcome=delivery_failed")
            return None
        reaction.recent.append((selected.file_unique_id, self._clock()))
        reaction.last_file_unique_id = selected.file_unique_id
        reaction.last_sent_at = self._clock()
        reaction.replies_since_sticker = 0
        label = selected.name or selected.emoji or ", ".join(selected.tags[:3])
        return f"[Дельта самостоятельно отправил стикер: {label[:120]}]"

    async def send_error(self, *, chat_id: int, user_id: int) -> bool:
        """404 следует за настоящим сбоем; не выбирать его случайной реакцией."""
        if self._chance == 0:
            return False
        entries = [
            entry
            for entry in self._repository.get_all()
            if entry.file_unique_id == "AgADmrIAAjqdEUo" and entry.rating == "safe"
        ]
        if not entries:
            return False
        selected = entries[0]
        try:
            await self._bot.send_sticker(chat_id=chat_id, sticker=selected.file_id)
        except TelegramAPIError:
            logger.warning("Не удалось доставить стикер ошибки")
            return False
        reaction = self._reactions.setdefault(user_id, _ReactionState())
        reaction.last_sent_at = self._clock()
        reaction.last_file_unique_id = selected.file_unique_id
        reaction.recent.append((selected.file_unique_id, reaction.last_sent_at))
        reaction.replies_since_sticker = 0
        return True

    def correct_reply(self, user_id: int, reply: str) -> str:
        """Не отправлять ложное отрицание и не закреплять его в истории."""
        if not self.is_available(user_id):
            return reply
        corrected = correct_sticker_capability(reply)
        if corrected != reply:
            logger.info("Sticker capability outcome=corrected")
        return corrected

    async def maybe_send(
        self,
        *,
        chat_id: int,
        user_id: int,
        context_tags: Collection[str] = (),
        context_text: str = "",
        reply_text: str = "",
        scope_chat_id: int | None = None,
    ) -> bool:
        """Иногда отправить подходящий стикер и сообщить об успехе."""
        if declines_stickers(context_text):
            logger.debug("Sticker reaction outcome=declined")
            return False
        if reply_error.get():
            return await self.send_error(chat_id=chat_id, user_id=user_id)
        reaction = self._reactions.setdefault(user_id, _ReactionState())
        reaction.replies_since_sticker += 1
        requested = self.is_request(user_id, context_text, chat_id=scope_chat_id)
        if not requested and (
            restrained_delivery.get() or restrained_turn(context_text)
        ):
            return False
        semantic_tags = sticker_context_tags(context_text)
        greeting = "greeting" in semantic_tags
        state = self._user_states.get_conversation(user_id, scope_chat_id)
        heat = face_heat.get()
        rising = (
            heat[1] / 100
            if heat
            and heat[1] > heat[0]
            and not requested
            and not greeting
            and scope_chat_id is None
            and chat_id == user_id
            and _adult_stickers_allowed(state)
            and not state.relationship.habits.contact_space
            and not state.relationship.habits.affection_paused
            else 0.0
        )
        if rising:
            semantic_tags.update(_rising_tags(context_text))
        early = (
            not requested
            and not greeting
            and reaction.replies_since_sticker < self._min_replies
        )
        if early and not (
            rising and reaction.replies_since_sticker >= max(2, self._min_replies - 1)
        ):
            logger.debug("Sticker reaction outcome=gap")
            return False

        now = self._clock()
        if reaction.last_sent_at is not None and now - reaction.last_sent_at < (
            min(10.0, self._cooldown_seconds) if requested else self._cooldown_seconds
        ):
            logger.debug("Sticker reaction outcome=cooldown")
            return False
        if self._chance == 0:
            return False

        tags = {tag.strip().lower() for tag in context_tags if tag.strip()}
        semantic_tags.update(sticker_reply_tags(reply_text))
        tags.update(semantic_tags)
        tags.add(state.mood)
        if rising:
            tags.add("horny")
        if state.roleplay_active:
            tags.add("rp")
        category = reaction_context(
            semantic_tags,
            reply_text,
            joyful=state.mood == "happy" or state.emotions.memory.joy >= 0.60,
        )

        entries = [
            entry
            for entry in self._repository.get_all()
            if (
                tags.intersection(entry.tags)
                or requested
                and entry.rating == "safe"
                or category in entry.context_categories
            )
            and (
                entry.rating == "adult"
                or category in entry.context_categories
                or requested
                and "error" not in entry.context_categories
            )
            and ("greeting" not in entry.tags or greeting or requested)
            and (_adult_stickers_allowed(state) or entry.rating == "safe")
            and (entry.rating == "safe" or (tags - {"rp"}).intersection(entry.tags))
        ]
        if not entries:
            logger.debug("Sticker reaction outcome=no_match")
            return False

        if greeting and not requested:
            greeting_entries = [entry for entry in entries if "greeting" in entry.tags]
            entries = greeting_entries or entries

        recent = {key for key, at in reaction.recent if 0 <= now - at < 1800}
        fresh = [entry for entry in entries if entry.file_unique_id not in recent]
        if not fresh and not requested and not greeting:
            return False
        entries = fresh or entries
        if rising:
            pairs = [
                entry
                for entry in entries
                if entry.rating == "adult"
                and entry.set_name == "delta_sticksss"
                and _PAIR_TAGS.intersection(entry.tags, tags)
            ]
            if pairs:
                entries = pairs
            elif early:
                return False
            else:
                rising = 0
        # Явный повод не теряется за случайным фильтром; интервалы остаются общими.
        explicit_match = any(
            semantic_tags.intersection(entry.tags) for entry in entries
        )
        if (
            not requested
            and (not explicit_match or early)
            and self._random_value() >= self._chance + (1 - self._chance) * 0.7 * rising
        ):
            logger.debug("Sticker reaction outcome=probability")
            return False

        def score(entry: StickerEntry) -> int:
            if rising:
                # Общий фон не вытесняет конкретное совпадение (например, объятие).
                return len(semantic_tags.intersection(entry.tags))
            return 10 * len(semantic_tags.intersection(entry.tags)) + len(
                tags.intersection(entry.tags)
            )

        best_score = max(map(score, entries))
        entries = [entry for entry in entries if score(entry) == best_score]
        selected = self._choose(entries)
        try:
            await self._bot.send_sticker(chat_id=chat_id, sticker=selected.file_id)
        except TelegramAPIError:
            logger.warning("Не удалось отправить контекстный стикер", exc_info=True)
            return False

        reaction.replies_since_sticker = 0
        reaction.last_sent_at = now
        reaction.recent.append((selected.file_unique_id, now))
        reaction.last_file_unique_id = selected.file_unique_id
        logger.info(
            "Sticker reaction outcome=sent explicit=%s rating=%s requested=%s",
            explicit_match,
            selected.rating,
            requested,
        )
        return True
