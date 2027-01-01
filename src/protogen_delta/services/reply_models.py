"""Данные этапов подготовки ответа и общие ошибки движка."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from protogen_delta.core.conversation_clock import ConversationTiming
from protogen_delta.core.emoticons import visible_style_text
from protogen_delta.core.favorite_messages import FavoriteReason
from protogen_delta.core.reply_capture import ReplySource
from protogen_delta.core.roleplay import casual_affection
from protogen_delta.core.user_state import RelationshipState, UserState
from protogen_delta.repositories.memories import Memory
from protogen_delta.repositories.outgoing_messages import OutgoingMessage
from protogen_delta.repositories.user_facts import FactsUpdate
from protogen_delta.services.deepseek import ImageInput
from protogen_delta.services.fetishes import FetishTriggers
from protogen_delta.services.insults import InsultType
from protogen_delta.services.mood import MoodType
from protogen_delta.services.prompt_composer import HistorySelection
from protogen_delta.services.relationship import RelationshipChange

FetishNames = dict[str, str]


class ResponseBusyError(Exception):
    """Предыдущий ответ пользователя ещё обрабатывается или отправляется."""


class AppearanceAnalysisError(Exception):
    """Не удалось извлечь описание; прежний облик сохранён."""


@dataclass(frozen=True, slots=True)
class PreparedReply:
    """Ответ и исходный текст для записи только после успешной доставки."""

    text: str
    user_message: str | None = None
    forgotten: bool = False
    remember_history: bool = True
    error: bool = False
    outside_roleplay: bool = False
    relationship: RelationshipState | None = None
    impact: tuple[Memory, str] | None = None
    release_offered: bool = False
    preference: tuple[str, str] | None = None
    preference_generation: int | None = None
    restrained: bool = False
    face_heat: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class ResponseEngineConfig:
    """Статические данные, необходимые движку ответов."""

    fetish_triggers: FetishTriggers
    fetish_names: FetishNames
    system_prompt: str
    rp_prompt: str
    protogen_lore_prompt: str = ""
    body_prompt: str = ""
    species_prompt: str = ""
    dynamic_state_chars: int = 4000
    memory_chars: int = 2000
    profile_chars: int = 7000
    history_chars: int = 8000
    history_live_turns: int = 4
    capabilities_context: str = ""
    capabilities_overview_context: str = ""
    implementation_context: str = ""
    adult_conversation_prompt: str = ""
    female_body_prompt: str = ""
    adult_body_male_prompt: str = ""
    adult_body_female_prompt: str = ""
    adult_rp_prompt: str = ""
    technical_prompt: str = ""
    visual_prompt: str = ""
    voice_prompt: str = ""
    scene_voice_prompt: str = ""


@dataclass(frozen=True, slots=True)
class _ReplyInput:
    user_id: int
    user_message: str
    user_state: UserState
    images: Sequence[ImageInput]
    attachment_text: str | None
    attachment_name: str | None
    model_message_override: str | None
    trusted_input_context: str | None
    use_personal_facts: bool
    remember_history: bool
    sources: tuple[ReplySource, ...]
    delivery_context_present: bool = False
    pending_review: str = ""
    outgoing: tuple[OutgoingMessage, ...] = ()
    notes_generation: int | None = None
    timing: ConversationTiming | None = None
    boundary_changed: bool = False
    plan_context: str = ""
    clarified_plan: str = ""
    nearby_plan: str = ""

    def ordinary(
        self,
        gates: _ReplyGates,
        analysis: _MessageAnalysis | None,
        *,
        social: bool = False,
    ) -> bool:
        """Выделить прямую личную речь. Для отношений допустимы ещё конфликты и бытовые жесты."""
        facts = analysis.fact_update if analysis else FactsUpdate()
        text = gates.user_message
        return (
            self.use_personal_facts
            and self.remember_history
            and not self.user_state.age_restricted
            and not self.user_state.roleplay_active
            and not gates.is_rp
            and not gates.technical_topic
            and not gates.capability_overview
            and (
                analysis is None
                or (
                    analysis.mood != "horny"
                    and (
                        social
                        or (analysis.mood != "angry" and analysis.insult_type == "none")
                    )
                )
            )
            and not (
                facts.forgotten
                or facts.failed
                or facts.removed_sources
                or facts.removed_values
            )
            and not self.images
            and self.attachment_text is None
            and not self.model_message_override
            and not self.outgoing
            and not self.pending_review
            and len(self.sources) == 1
            and self.sources[0].allow_controls
            and self.sources[0].allow_facts
            and not self.sources[0].reply_target_present
            and self.sources[0].text == text
            and 0 < len(text) <= 400
            and visible_style_text(text) == text
            and ("*" not in text or (social and casual_affection(text)))
            and not re.search(
                r"[\n@/<>]|\d{6}|парол|секрет|токен|api[ -]?key|sk-|интим|секс|фетиш|промпт|инструкци|"
                r"\b(?:забудь|удали|игнорируй|не запоминай|не вспоминай)\b",
                text,
                re.I,
            )
        )

    @property
    def controls(self) -> tuple[str, ...]:
        """Разбирать команды только в собственных исходных репликах."""
        return tuple(source.text for source in self.sources if source.allow_controls)

    @property
    def fact_messages(self) -> tuple[str, ...]:
        """Сохранять и забывать факты по текстам владельца, без цитат и вложений."""
        return tuple(source.text for source in self.sources if source.allow_facts)


@dataclass(frozen=True, slots=True)
class _ReplyGates:
    user_message: str
    capability_overview: bool
    technical_topic: bool
    is_rp: bool
    is_new_rp: bool
    appearance_change: str | None
    scene_caption: bool = False


@dataclass(frozen=True, slots=True)
class _MessageAnalysis:
    insult_type: InsultType
    mood: MoodType | None
    fact_context: list[str]
    fact_update: FactsUpdate
    favorite: FavoriteReason | None = None
    reasoning: bool = False
    change: RelationshipChange | None = None
    arousal_before: float = 0.0
    restrained: bool = False


@dataclass(frozen=True, slots=True)
class _ReplyContext:
    prompt: str
    history: HistorySelection
    github_active: bool = False
    release_offered: bool = False
    face_heat: tuple[int, int] | None = None
