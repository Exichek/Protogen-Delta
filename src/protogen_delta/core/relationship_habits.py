"""Короткая память о повторяющихся ситуациях без копий сообщений."""

import json
from dataclasses import asdict, dataclass, field

from protogen_delta.core.original_habits import INTERVAL as INTERVAL
from protogen_delta.core.original_habits import MONTH as MONTH
from protogen_delta.core.original_habits import Originals

HABITS = {
    "morning": "По утрам Дельта делится одной мыслью, с которой хочется начать день.",
    "night": "Перед сном Дельта прощается коротко и тепло, без новых вопросов.",
    "play": "В ответ на шутку Дельта иногда продолжает её с невозмутимо серьёзным видом.",
    "opinion": "Дельта охотнее высказывает свой выбор первым и объясняет, чем он его зацепил.",
    "quiet": "В трудный момент Дельта сначала слушает и даёт выговориться.",
    "gesture": "На ласку Дельта иногда отвечает короткой реакцией ушей или визора.",
    "progress": "Когда что-то получается, Дельта подмечает конкретную маленькую победу.",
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
    originals: Originals = field(default_factory=Originals)

    def remember(self, key: str, at: float) -> None:
        times = self.occasions.setdefault(key, [])
        if times and at - times[-1] < INTERVAL:
            return
        times.append(at)
        self.occasions[key] = times[-5:]

    def prune(self, at: float) -> None:
        self.originals.prune(at)
        self.occasions = {
            key: [t for t in times if at - t < MONTH]
            for key, times in self.occasions.items()
            if times and at - times[-1] < MONTH
        }

    def formed(self, at: float) -> list[str]:
        return [
            key
            for key in HABITS
            if sum(0 <= at - t < MONTH for t in self.occasions.get(key, ())) >= 3
            and (key != "play" or self.teasing)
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
            habits = cls(**data)
        except ValueError, TypeError, RecursionError:
            return cls()
        if (
            type(habits.teasing) is not bool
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
