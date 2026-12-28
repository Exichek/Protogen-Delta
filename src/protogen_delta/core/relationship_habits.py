"""Короткая память о повторяющихся ситуациях без копий сообщений."""

import json
import re
from dataclasses import asdict, dataclass, field

from protogen_delta.core.habit_feedback import (
    REPLY_WINDOW,
    Feedback,
    Preference,
    Review,
    answer_digest,
    answer_text,
)
from protogen_delta.core.original_habits import INTERVAL as INTERVAL
from protogen_delta.core.original_habits import MONTH as MONTH
from protogen_delta.core.original_habits import Originals, compatible_habit, keywords
from protogen_delta.core.teasing import TeasingRule
from protogen_delta.core.telegram_feedback import TelegramFeedback

HABITS = {
    "morning": "По утрам Дельта делится одной мыслью, с которой хочется начать день.",
    "night": "Перед сном Дельта прощается коротко и тепло, без новых вопросов.",
    "play": "В ответ на шутку Дельта иногда продолжает её с невозмутимо серьёзным видом.",
    "opinion": "Дельта охотнее высказывает свой выбор первым и объясняет, чем он его зацепил.",
    "quiet": "В трудный момент Дельта сначала слушает и даёт выговориться.",
    "gesture": "На ласку Дельта иногда отвечает короткой реакцией ушей или визора.",
    "progress": "Когда что-то получается, Дельта подмечает конкретную маленькую победу.",
}


VARIANTS = {
    "morning": "По утрам Дельта коротко подхватывает первую тему собеседника без напутствий.",
    "night": "Перед сном Дельта просто желает доброй ночи одной фразой без украшений.",
    "play": "Дельта откликается на шутку короткой улыбкой и оставляет собеседнику последнюю реплику.",
    "opinion": "Дельта называет свой выбор одной фразой, подробности оставляет до вопроса.",
    "quiet": "В трудный момент Дельта коротко выражает поддержку без пересказа чужих переживаний.",
    "gesture": "На ласку Дельта отвечает тёплыми словами без описания движений.",
    "progress": "Дельта отмечает, что помогло добиться результата, без торжественных поздравлений.",
}


@dataclass(slots=True)
class Habits:
    """До пяти отметок на привычку, отдельные ограничения для отношений и подсказок."""

    occasions: dict[str, list[float]] = field(default_factory=dict)
    window: float = -1
    turns: int = 0
    positive: float = -1
    conflict: float = -1
    suggested: float = -1
    teasing: bool = True
    teasing_until: float = 0
    teasing_pause: bool = False
    scene_no_teasing: bool = False
    contact_space: bool = False
    affection_paused: bool = False
    originals: Originals = field(default_factory=Originals)

    telegram: TelegramFeedback = field(default_factory=TelegramFeedback)
    pending: str = ""
    digest: str = ""
    preferences: dict[str, Preference] = field(default_factory=dict)

    def apply_teasing(self, rule: TeasingRule, at: float) -> None:
        """Срок не может сократить уже установленную общую границу."""
        if rule == "scene":
            self.scene_no_teasing = True
            return
        if rule == "allow":
            self.scene_no_teasing = False
            self.teasing = True
            self.teasing_until = 0
            self.teasing_pause = False
            return
        if rule == "until_allowed":
            self.teasing_until = 0
            self.teasing_pause = False
            self.occasions.pop("play", None)
        else:
            if not self.teasing and not self.teasing_until:
                return
            # Следующая полночь по Москве (UTC+3) либо полчаса тишины.
            end = (
                at + 1800
                if rule == "pause"
                else ((at + 10800) // 86400 + 1) * 86400 - 10800
            )
            if end < self.teasing_until:
                return
            self.teasing_until = end
            self.teasing_pause = rule == "pause"
        self.teasing = False

    def teasing_duration(self) -> str:
        if not self.teasing:
            if self.teasing_pause:
                return "до получасовой паузы в общении"
            if self.teasing_until:
                return "до конца сегодняшнего дня по Москве"
            return "до явного разрешения снова подкалывать"
        return "до конца этой сцены" if self.scene_no_teasing else ""

    def permits(self, description: str) -> bool:
        return (
            not self.affection_paused
            or not re.search(
                r"\b(?:обним\w*|ласк\w*|нежн\w*|флирт\w*|прикоснов\w*|поглаж\w*)\b",
                description,
                re.I,
            )
        ) and compatible_habit(
            description, teasing=self.teasing and not self.scene_no_teasing
        )

    def description(self, key: str) -> str:
        pref = self.preferences.get(key)
        return VARIANTS[key] if pref and pref.adapted else HABITS[key]

    def ready(self, key: str, at: float) -> bool:
        pref = self.preferences.get(key)
        return not pref or not pref.muted(at)

    def suggest(self, key: str, at: float) -> str:
        self.pending, self.suggested, self.digest = key, at, ""
        return self.preferences.get(key, Preference()).cue()

    def delivered(self, reply: str) -> None:
        if self.pending and not self.digest and reply:
            self.digest = answer_digest(reply)
        else:
            self.pending = self.digest = ""

    def review(self, reply: str, at: float) -> Review | None:
        key = self.pending
        if (
            not key
            or not 0 <= at - self.suggested <= REPLY_WINDOW
            or self.digest != answer_digest(reply)
        ):
            return None
        vote = self.telegram.vote(reply, at)
        answer = answer_text(reply)
        if key in self.formed(at):
            return Review(key, self.description(key), answer, telegram_vote=vote)
        for item in self.originals.items:
            if (
                item.id == key
                and at - item.last < MONTH
                and self.permits(item.description)
            ):
                return Review(key, item.description, answer, item.topic, vote)
        return None

    def react(self, review: Review, feedback: Feedback, at: float) -> None:
        """Один сигнал на показ. Повторная неудача меняет поведение или убирает его."""
        key = review.key
        item = next((x for x in self.originals.items if x.id == key), None)
        if not item and key not in self.formed(at):
            return
        if feedback.revision and not self.permits(feedback.revision.description):
            return
        pref = self.preferences.setdefault(key, Preference())
        pref.at = at
        if feedback.reaction == "like":
            pref.score = min(2, max(pref.score, 0) + 1)
            return
        if feedback.reaction == "miss" and (pref.score >= 0 or feedback.from_telegram):
            pref.score = -1
            return
        if feedback.reaction != "stop":
            if item is None and not pref.adapted:
                pref.adapted, pref.score = True, 0
                return
            idea = feedback.revision
            if (
                item
                and idea
                and idea.topic == item.topic
                and not (
                    self.originals.blocked.keys() & keywords(idea.description).keys()
                )
                and all(
                    i.description.casefold() != idea.description.casefold()
                    for i in self.originals.items
                )
            ):
                item.revise(idea, at)
                pref.adapted, pref.score = True, 0
                return
        if item:
            self.originals.remove(key, at)
            self.preferences.pop(key, None)
        else:
            pref.stopped = True
            self.occasions.pop(key, None)

    def remember(self, key: str, at: float) -> None:
        times = self.occasions.setdefault(key, [])
        if times and at - times[-1] < INTERVAL:
            return
        times.append(at)
        self.occasions[key] = times[-5:]

    def prune(self, at: float) -> None:
        if self.teasing_until and at >= self.teasing_until:
            self.teasing = True
            self.teasing_until = 0
            self.teasing_pause = False
        self.originals.prune(at)
        if not self.telegram.active(at):
            self.telegram = TelegramFeedback()
        valid = HABITS.keys() | {i.id for i in self.originals.items}
        self.preferences = {
            k: v
            for k, v in self.preferences.items()
            if k in valid and at - v.at < MONTH
        }
        if self.pending not in valid or at - self.suggested > REPLY_WINDOW:
            self.pending = self.digest = ""
        self.occasions = {
            key: [t for t in times if at - t < MONTH]
            for key, times in self.occasions.items()
            if times and at - times[-1] < MONTH
        }

    def formed(self, at: float, *, include_paused: bool = False) -> list[str]:
        return [
            key
            for key in HABITS
            if sum(0 <= at - t < MONTH for t in self.occasions.get(key, ())) >= 3
            and (key != "play" or not self.teasing_duration())
            and (include_paused or self.ready(key, at))
        ]

    def encode(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def decode(cls, value: str) -> Habits:
        def timestamp(n: object) -> bool:
            return (
                isinstance(n, (int, float))
                and not isinstance(n, bool)
                and 0 <= n <= 253402300799
            )

        if not isinstance(value, str) or len(value) > 24576:
            return cls()
        try:
            data = json.loads(value)
            if not isinstance(data, dict):
                return cls()
            data["originals"] = Originals.decode(data.get("originals"))
            data["telegram"] = TelegramFeedback.decode(data.get("telegram"))
            prefs = data.pop("preferences", {})
            habits = cls(**data)
            valid = HABITS.keys() | {i.id for i in habits.originals.items}
            if isinstance(prefs, dict):
                habits.preferences = {
                    k: pref
                    for k, v in prefs.items()
                    if k in valid and (pref := Preference.decode(v))
                }
            if (
                not isinstance(habits.pending, str)
                or habits.pending not in valid
                or not isinstance(habits.digest, str)
                or not re.fullmatch("[a-f0-9]{24}", habits.digest)
            ):
                habits.pending = habits.digest = ""
        except ValueError, TypeError, RecursionError:
            return cls()
        if (
            type(habits.contact_space) is not bool
            or type(habits.affection_paused) is not bool
            or type(habits.teasing) is not bool
            or type(habits.teasing_pause) is not bool
            or type(habits.scene_no_teasing) is not bool
            or not timestamp(habits.teasing_until)
            or (habits.teasing_pause and not habits.teasing_until)
            or (habits.teasing and habits.teasing_until)
            or type(habits.turns) is not int
            or not 0 <= habits.turns <= 6
            or any(
                t != -1 and not timestamp(t)
                for t in (
                    habits.window,
                    habits.positive,
                    habits.conflict,
                    habits.suggested,
                )
            )
            or not isinstance(habits.occasions, dict)
        ):
            return cls()
        for key, times in habits.occasions.items():
            if (
                key not in HABITS
                or not isinstance(times, list)
                or not 1 <= len(times) <= 5
                or not all(timestamp(t) for t in times)
                or any(b - a < INTERVAL for a, b in zip(times, times[1:]))
            ):
                return cls()
        return habits
