"""Изменения профиля внешности через движок ответов."""

import logging
import re
from collections.abc import Sequence
from dataclasses import asdict

from protogen_delta.core.appearance_profile import (
    AppearanceProfile,
    active_appearance_profile,
)
from protogen_delta.core.appearance_species import AppearanceSpecies
from protogen_delta.core.conversation_safety import reference_is_child
from protogen_delta.core.llm_budget import user_scoped
from protogen_delta.core.roleplay import (
    has_delta_appearance_intent,
    has_delta_appearance_reset,
)
from protogen_delta.core.user_state import StateKey, UserState, UserStateStore
from protogen_delta.services.appearance_analysis import (
    AppearanceAnalyzer,
    declared_species,
    validate_reference_notes,
    validate_species_hint,
)
from protogen_delta.services.appearance_description import validate_description
from protogen_delta.services.deepseek import DeepSeekError, ImageInput
from protogen_delta.services.reply_models import (
    AppearanceAnalysisError,
    ResponseBusyError,
)
from protogen_delta.services.species_catalog import species_catalog
from protogen_delta.services.visual_model import VisualModel

logger = logging.getLogger(__name__)


class AppearanceUpdates:
    """Использовать общую блокировку доставки при изменении внешности."""

    _user_states: UserStateStore
    _appearance_model: VisualModel
    _delivering_users: set[StateKey]

    @user_scoped
    async def set_delta_appearance_from_image(
        self,
        user_id: int,
        image: ImageInput,
        *,
        thumbnail: str = "",
        species_hint: str = "",
        update_existing: bool = False,
        reference_notes: str = "",
    ) -> str:
        """Назначить внешность через Mini App без запуска RP и генерации реплики."""
        notes = validate_reference_notes(reference_notes)
        if user_id in self._delivering_users:
            raise ResponseBusyError
        self._delivering_users.add(user_id)
        try:
            async with self._user_states.use_conversation(user_id) as state:
                result = await self._update_delta_appearance(
                    "Хочу тебя видеть в таком облике",
                    state,
                    (image,),
                    species_hint=species_hint,
                    update_existing=update_existing,
                    reference_notes=notes,
                )
                if result != "updated":
                    raise AppearanceAnalysisError
                state.delta_appearance_thumbnail = thumbnail
                return state.delta_appearance
        finally:
            self._delivering_users.remove(user_id)

    @user_scoped
    async def set_delta_appearance_from_text(
        self, user_id: int, text: str, *, expected_appearance: str | None = None
    ) -> str:
        """Применить декларативное описание, не генерируя новые признаки."""
        description = validate_description(text)
        if user_id in self._delivering_users:
            raise ResponseBusyError
        self._delivering_users.add(user_id)
        try:
            async with self._user_states.use_conversation(user_id) as state:
                if expected_appearance is not None and (
                    state.delta_appearance != expected_appearance
                ):
                    raise ValueError(
                        "Облик уже изменился. Открой панель заново перед редактированием."
                    )
                state.delta_appearance = description
                if expected_appearance is None:
                    state.delta_appearance_profile = ""
                if expected_appearance is None:
                    state.delta_reference_restricted = reference_is_child(description)
                elif reference_is_child(description):
                    state.delta_reference_restricted = True
                if state.delta_reference_restricted:
                    state.stop_roleplay()
                if expected_appearance is None:
                    state.delta_appearance_thumbnail = ""
                hint = declared_species(description)
                if hint or expected_appearance is None:
                    state.delta_species = (
                        AppearanceSpecies(hint, None, "user", "declared").encode()
                        if hint
                        else ""
                    )
            return description
        finally:
            self._delivering_users.remove(user_id)

    @user_scoped
    async def set_delta_appearance_profile(
        self,
        user_id: int,
        profile: AppearanceProfile,
        *,
        expected_appearance: str,
        expected_profile: AppearanceProfile,
    ) -> None:
        """Сохранить ручные черты только для текущего собственного облика."""
        profile = AppearanceProfile.from_payload(asdict(profile))
        if user_id in self._delivering_users:
            raise ResponseBusyError
        self._delivering_users.add(user_id)
        try:
            async with self._user_states.use_conversation(user_id) as state:
                current = active_appearance_profile(state)
                if (
                    state.delta_appearance != expected_appearance
                    or current != expected_profile
                ):
                    raise ValueError(
                        "Облик или его профиль изменился. Открой панель заново."
                    )
                if state.delta_appearance:
                    state.delta_appearance_profile = profile.encode()
                else:
                    state.delta_default_profile = profile.encode()
        finally:
            self._delivering_users.remove(user_id)

    @user_scoped
    async def set_roleplay_character_from_image(
        self,
        user_id: int,
        image: ImageInput,
        *,
        thumbnail: str = "",
        species_hint: str = "",
        reference_notes: str = "",
    ) -> str:
        """Прочитать референс персонажа пользователя, сохранив облик Дельты."""
        notes = validate_reference_notes(reference_notes)
        hint = validate_species_hint(species_hint)
        if user_id in self._delivering_users:
            raise ResponseBusyError
        self._delivering_users.add(user_id)
        try:
            async with self._user_states.use_conversation(user_id) as state:
                caption = "Референс RP-персонажа пользователя, не Дельты. " + repr(
                    notes
                )
                rules = (
                    "Только нейтральное описание внешности явно взрослого персонажа; "
                    "при детском или неясном возрасте исключи интимные детали."
                    if state.content_mode == "adult" and not state.age_restricted
                    else "Не включай откровенные сексуальные подробности."
                )
                try:
                    result = await AppearanceAnalyzer(self._appearance_model).analyze(
                        (image,), caption, rules, species_hint=hint, subject="user"
                    )
                except (
                    DeepSeekError,
                    ValueError,
                    TimeoutError,
                    RecursionError,
                ) as error:
                    raise AppearanceAnalysisError from error
                state.roleplay_character = result.description
                state.roleplay_character_thumbnail = thumbnail
                state.roleplay_character_restricted = (
                    result.minor_reference or reference_is_child(caption)
                )
                if state.roleplay_character_restricted:
                    state.stop_roleplay()
                return result.description
        finally:
            self._delivering_users.remove(user_id)

    @user_scoped
    async def set_delta_species(
        self,
        user_id: int,
        name: str,
        *,
        expected_appearance: str,
        expected_species: AppearanceSpecies | None,
    ) -> str:
        """Сохранить явное уточнение вида без повторного визуального запроса."""
        hint = validate_species_hint(name)
        if not hint:
            raise ValueError("Укажи вид персонажа.")
        if user_id in self._delivering_users:
            raise ResponseBusyError
        self._delivering_users.add(user_id)
        try:
            async with self._user_states.use_conversation(user_id) as state:
                previous = AppearanceSpecies.decode(state.delta_species)
                if (
                    state.delta_appearance != expected_appearance
                    or previous != expected_species
                ):
                    raise ValueError(
                        "Облик или вид уже изменился. Открой панель заново."
                    )
                body = state.delta_appearance
                if previous is not None:
                    header = (
                        "Вид со слов пользователя: " + previous.name + ". "
                        if previous.source == "user"
                        else ("Вероятно, " if previous.status == "probable" else "")
                        + previous.name
                        + ". "
                    )
                    if body.startswith(header):
                        header_length = len(header)
                        body = body[header_length:]
                description = validate_description(
                    "Вид со слов пользователя: " + hint + ". " + body
                )
                card = species_catalog().find(hint)
                metadata = AppearanceSpecies(
                    hint,
                    card.id if card else None,
                    "user",
                    "declared",
                    visual_check="unconfirmed",
                )
                state.delta_appearance = description
                state.delta_species = metadata.encode()
                if reference_is_child(hint):
                    state.delta_reference_restricted = True
                if state.delta_reference_restricted:
                    state.stop_roleplay()
                return description
        finally:
            self._delivering_users.remove(user_id)

    async def _update_delta_appearance(
        self,
        user_message: str,
        user_state: UserState,
        images: Sequence[ImageInput],
        *,
        species_hint: str = "",
        update_existing: bool = False,
        reference_notes: str = "",
    ) -> str | None:
        """Сохранить или сбросить назначенный по изображению облик Дельты."""
        if has_delta_appearance_reset(user_message):
            user_state.delta_appearance = ""
            user_state.delta_species = ""
            user_state.delta_appearance_thumbnail = ""
            user_state.delta_appearance_profile = ""
            user_state.delta_reference_restricted = False
            return "cleared"
        if not images or not has_delta_appearance_intent(user_message):
            return None

        reference_caption = user_message + (
            "\nКомментарий к референсу (данные): " + repr(reference_notes)
            if reference_notes
            else ""
        )

        adult_details = (
            "Если видна взрослая анатомия, назови её нейтрально и точно."
            if user_state.content_mode == "adult"
            and not user_state.age_restricted
            and not reference_is_child(reference_caption)
            else "Не включай в карточку откровенные сексуальные подробности."
        )
        hint = validate_species_hint(species_hint) or declared_species(user_message)
        previous = AppearanceSpecies.decode(user_state.delta_species)
        same_character = update_existing or bool(
            re.search(
                r"(?:тот же|того же|этот же|того самого)\s+(?:персонаж|облик)",
                user_message,
                re.I,
            )
        )
        if not hint and same_character and previous and previous.source == "user":
            hint = previous.name
        try:
            result = await AppearanceAnalyzer(self._appearance_model).analyze(
                images, reference_caption, adult_details, species_hint=hint
            )
        except DeepSeekError, ValueError, TimeoutError, RecursionError:
            logger.warning(
                "Не удалось извлечь назначенный облик Дельты из изображения",
                exc_info=True,
            )
            return None

        if not same_character:
            user_state.delta_appearance_profile = ""
        user_state.delta_appearance = result.description
        user_state.delta_species = result.species.encode()
        user_state.delta_reference_restricted = (
            result.minor_reference or reference_is_child(reference_caption)
        )
        if user_state.delta_reference_restricted:
            user_state.stop_roleplay()
        user_state.delta_appearance_thumbnail = ""
        return "updated"
