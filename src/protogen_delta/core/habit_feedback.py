"""Отклик на конкретный ответ. Реплики и цитаты в привычках не сохраняются."""

import hashlib
import re
from dataclasses import dataclass

from protogen_delta.core.original_habits import MONTH, HabitIdea

DAY = 86400
REPLY_WINDOW = 7200


def answer_text(reply: str) -> str:
    """Не оценивать служебные квитанции о реакциях и GIF."""
    return reply.partition("\n\n[")[0].strip()[:600]


def answer_digest(reply: str) -> str:
    return hashlib.sha256(answer_text(reply).encode()).hexdigest()[:24]


@dataclass(frozen=True, slots=True)
class Review:
    key: str
    behavior: str
    answer: str
    topic: str = ""
    telegram_vote: str = ""

    def payload(self) -> dict[str, str]:
        data = {"behavior": self.behavior, "answer": self.answer, "topic": self.topic}
        if self.telegram_vote:
            data["telegram_vote"] = self.telegram_vote
        return data


@dataclass(frozen=True, slots=True)
class Feedback:
    reaction: str
    revision: HabitIdea | None = None
    from_telegram: bool = False

    @classmethod
    def parse(cls, raw: object, review: Review, message: str) -> Feedback | None:
        if not isinstance(raw, dict) or set(raw) - {
            "reaction",
            "quote",
            "evidence",
            "revision",
        }:
            return None
        quote, evidence, reaction = (
            raw.get("quote"),
            raw.get("evidence"),
            raw.get("reaction"),
        )
        # Довод в пользу другого варианта не является критикой подачи.
        # Прямой отзыв о манере можно оставить даже рядом с несогласием.
        if re.search(
            r"\b(?:не соглас(?:ен|на)|считаю иначе|предпочитаю другое|"
            r"я (?:бы )?(?:лучше |вс[её] же )?(?:выбрал[аи]?|предпоч[её]л|предпочла)|"
            r"мне (?:больше нравится|ближе)|у меня другое мнение)\b",
            message,
            re.I,
        ) and not re.search(
            r"\b(?:шутк\w*|подкол\w*|подкалыв\w*|манер\w*|подач\w*|привычк\w*|тон\w*|"
            r"формулировк\w*|фраз\w*|при[её]м\w*|сравнени\w*|названи\w*|перестань|прекрати|не надо так)\b",
            message,
            re.I,
        ):
            return None
        if (
            not isinstance(reaction, str)
            or reaction not in {"like", "miss", "stop", "change"}
            or not isinstance(quote, str)
            or not 3 <= len(quote.strip()) <= 100
            or quote not in review.answer
        ):
            return None
        if evidence == "telegram":
            if reaction == review.telegram_vote and reaction in {"like", "miss"}:
                return cls(reaction, from_telegram=True)
            return None
        if (
            not isinstance(evidence, str)
            or not 3 <= len(evidence.strip()) <= 100
            or evidence not in message
            or not re.search(r"[а-яёa-z]{3}", evidence, re.I)
            or re.fullmatch(
                r"\W*(?:спасибо|круто|класс|хаха+|хах|ахах\w*|понятно|ладно|супер|ага|окей|ясно|норм|отлично|ок)\W*",
                message,
                re.I,
            )
        ):
            return None
        revision = None
        if review.topic and reaction in {"miss", "change"}:
            revision = HabitIdea.parse(
                {"topic": review.topic, "description": raw.get("revision")},
                (review.topic,),
            )
        return cls(reaction, revision)


@dataclass(slots=True)
class Preference:
    score: int = 0
    adapted: bool = False
    at: float = 0
    stopped: bool = False

    def muted(self, now: float) -> bool:
        return (self.stopped and now - self.at < MONTH) or (
            self.score < 0 and now - self.at < DAY
        )

    def label(self, now: float) -> str:
        if self.muted(now):
            return "На паузе"
        if self.score == 2:
            return "Прижилась"
        if self.score < 0:
            return "Пробует осторожнее"
        if self.adapted:
            return "Изменил по твоему отклику"
        if self.score == 1:
            return "Был тёплый отклик"
        return ""

    def cue(self) -> str:
        if self.score == 2:
            return " Этот приём уже несколько раз зашёл. Подхвати его по-новому, если уместно."
        if self.score == 1:
            return " Этот приём однажды понравился. Варьируй формулировку."
        if self.score < 0:
            return " В прошлый раз это не зашло. Только очень коротко и по ситуации, при сомнении пропусти."
        return ""

    @classmethod
    def decode(cls, raw: object) -> Preference | None:
        if not isinstance(raw, dict):
            return None
        try:
            pref = cls(**raw)
        except TypeError:
            return None
        if (
            type(pref.score) is not int
            or pref.score not in (-1, 0, 1, 2)
            or type(pref.adapted) is not bool
            or type(pref.stopped) is not bool
            or type(pref.at) not in (int, float)
            or not 0 <= pref.at <= 253402300799
        ):
            return None
        return pref
