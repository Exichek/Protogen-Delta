"""Настройки профиля, внешность и описание персонажа Mini App."""

import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict
from typing import Any, Literal, cast
from urllib.parse import unquote

from aiohttp import web

from protogen_delta.core.appearance_profile import (
    AppearanceProfile,
    active_appearance_profile,
)
from protogen_delta.core.appearance_species import AppearanceSpecies
from protogen_delta.core.conversation_safety import (
    reference_is_child,
    validate_stopword,
)
from protogen_delta.core.conversation_tone import calm_face
from protogen_delta.core.emotional_memory import EMOTION_LABELS, EVENT_LABELS
from protogen_delta.core.input_operations import InputOperations
from protogen_delta.core.rate_limiter import UserRateLimiter
from protogen_delta.core.shared_memories import memory_label
from protogen_delta.core.telegram_commands import ModeChange
from protogen_delta.core.user_state import ContentMode, UserState, UserStateStore
from protogen_delta.miniapp.auth import MiniAppUser
from protogen_delta.services.appearance_analysis import (
    validate_reference_notes,
    validate_species_hint,
)
from protogen_delta.services.appearance_description import parse_description_file
from protogen_delta.services.appearance_image import (
    MAX_APPEARANCE_BYTES,
    prepare_appearance_upload,
)
from protogen_delta.services.blocking_work import WorkRunner
from protogen_delta.services.fetishes import FetishTriggers, detect_fetishes
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.relationship import relationship_view
from protogen_delta.services.response_engine import (
    AppearanceAnalysisError,
    ResponseBusyError,
    ResponseEngine,
)

_MAX_PROFILE_FIELD_CHARS = 1000


def _arousal_percent(state: UserState) -> int | None:
    """Показать отдельный показатель только в доступном взрослом режиме."""
    if state.content_mode != "adult" or state.age_restricted:
        return None
    return round(100 * state.emotions.arousal)


def _show_flushed_face(state: UserState) -> bool:
    return (
        (_arousal_percent(state) or 0) >= 85
        and state.mood == "horny"
        and not state.relationship.habits.affection_paused
        and not state.relationship.habits.contact_space
        and not state.delta_reference_restricted
        and not state.roleplay_character_restricted
    )


def _profile(
    state: UserState, user: MiniAppUser, *, appearance_upload_enabled: bool = False
) -> dict[str, Any]:
    """Собрать публичное представление собственного профиля пользователя."""
    levels = {
        label: round(100 * getattr(state.emotions.memory, key))
        for key, label in EMOTION_LABELS.items()
    }
    dominant = max(levels, key=lambda label: levels[label])
    return {
        "dominant_emotion": dominant if levels[dominant] else "спокойствие",
        "arousal": _arousal_percent(state),
        "flushed_face": _show_flushed_face(state),
        "user": {
            "id": user.id,
            "first_name": user.first_name,
            "username": user.username,
        },
        "content_mode": state.content_mode,
        "age_restricted": state.age_restricted,
        "delta_reference_restricted": state.delta_reference_restricted,
        "roleplay_stopword": state.roleplay_stopword,
        "roleplay_allow_profanity": state.roleplay_allow_profanity,
        "roleplay_active": state.roleplay_active,
        "roleplay_configuration": state.roleplay_configuration,
        "user_gender": state.user_gender,
        "roleplay_user_gender": state.roleplay_user_gender,
        "roleplay_character": state.roleplay_character,
        "roleplay_character_thumbnail": (
            state.roleplay_character_thumbnail if state.roleplay_character else ""
        ),
        "roleplay_character_restricted": state.roleplay_character_restricted,
        "delta_appearance_profile": asdict(
            active_appearance_profile(state) or AppearanceProfile()
        ),
        "delta_appearance": state.delta_appearance,
        "delta_appearance_thumbnail": (
            state.delta_appearance_thumbnail if state.delta_appearance else ""
        ),
        "delta_species": (
            asdict(species)
            if (species := AppearanceSpecies.decode(state.delta_species))
            else None
        ),
        "appearance_upload_enabled": appearance_upload_enabled,
        "roleplay_fetishes": list(state.roleplay_fetishes),
        "roleplay_preferences": state.roleplay_preferences,
        "roleplay_boundaries": state.roleplay_boundaries,
    }


class ProfileRoutes:
    def __init__(
        self,
        authenticate: Callable[[web.Request], MiniAppUser],
        user_states: UserStateStore,
        native_work: WorkRunner,
        *,
        memory: MemoryService | None = None,
        response_engine: ResponseEngine | None,
        input_operations: InputOperations | None,
        on_mode_change: ModeChange | None,
        fetish_triggers: FetishTriggers | None,
        fetish_names: dict[str, str] | None,
    ) -> None:
        self._memory = memory
        self._authenticate = authenticate
        self._user_states = user_states
        self._response_engine = response_engine
        self._input_operations = input_operations
        self._on_mode_change = on_mode_change
        self._native_work = native_work
        self._fetish_triggers = fetish_triggers or {}
        self._fetish_names = fetish_names or {}
        self._appearance_pending: set[int] = set()
        self._appearance_slots = asyncio.Semaphore(2)
        self._appearance_limiter = UserRateLimiter(cooldown_seconds=10)

    def routes(self) -> list[web.RouteDef]:
        return [
            web.get("/api/memory", self._memory_view),
            web.put("/api/memory/articles", self._articles),
            web.delete("/api/memory/habits/{habit_id}", self._remove_habit),
            web.get("/api/profile", self._get_profile),
            web.patch("/api/profile", self._update_profile),
            web.delete("/api/profile/roleplay", self._delete_roleplay_profile),
            web.post("/api/profile/appearance", self._upload_appearance),
            web.put("/api/profile/appearance", self._set_text_appearance),
            web.patch("/api/profile/appearance", self._set_text_appearance),
            web.patch("/api/profile/appearance/species", self._set_appearance_species),
            web.delete("/api/profile/appearance", self._reset_appearance),
            web.patch("/api/profile/appearance/behavior", self._set_appearance_profile),
            web.post(
                "/api/profile/character/appearance",
                self._upload_character_appearance,
            ),
        ]

    async def _articles(self, request: web.Request) -> web.Response:
        user = self._authenticate(request)
        if self._memory is None:
            raise web.HTTPServiceUnavailable(text="Память временно недоступна")
        try:
            body = await request.json()
        except ValueError as error:
            raise web.HTTPBadRequest(text="Нужен JSON") from error
        if (
            not isinstance(body, dict)
            or set(body) != {"enabled"}
            or type(body["enabled"]) is not bool
        ):
            raise web.HTTPBadRequest(text="Укажи настройку статей")
        async with self._user_states.use_conversation(user.id):
            await self._memory.decisions(
                user.id, ("news", "Разрешены" if body["enabled"] else "Отключены")
            )
        return web.json_response(
            {"enabled": body["enabled"]}, headers={"Cache-Control": "no-store"}
        )

    async def _remove_habit(self, request: web.Request) -> web.Response:
        user = self._authenticate(request)
        if self._memory is None:
            raise web.HTTPServiceUnavailable(text="Память временно недоступна")
        async with self._user_states.use(user.id) as state:
            originals = state.relationship.habits.originals
            if not originals.remove(
                request.match_info["habit_id"], self._user_states.wall_clock()
            ):
                raise web.HTTPNotFound(text="Привычка уже недоступна. Обнови список.")
            state.relationship.habits.prune(self._user_states.wall_clock())
        return web.json_response(
            {"removed": True}, headers={"Cache-Control": "no-store"}
        )

    async def _memory_view(self, request: web.Request) -> web.Response:
        user = self._authenticate(request)
        if self._memory is None:
            raise web.HTTPServiceUnavailable(text="Память временно недоступна")
        async with self._user_states.use(user.id) as state:
            relationship = relationship_view(
                state.relationship, self._user_states.wall_clock()
            )
            emotions = state.emotions.memory
            levels = {
                label: round(100 * getattr(emotions, key))
                for key, label in EMOTION_LABELS.items()
            }
            arousal = _arousal_percent(state)
            flushed_face = _show_flushed_face(state)
            calm = calm_face(state, user.id, self._user_states.wall_clock())
            events = [
                {"label": EVENT_LABELS[e.kind], "at": e.at}
                for e in reversed(emotions.events[-6:])
                if e.kind in EVENT_LABELS
            ]
        decisions = await self._memory.decisions(user.id)
        return web.json_response(
            {
                "levels": levels,
                "calm_face": calm,
                "relationship": relationship,
                "arousal": arousal,
                "flushed_face": flushed_face,
                "events": events,
                "entries": [
                    {"label": memory_label(k), "value": v}
                    for k, v in decisions.items()
                    if memory_label(k) and k != "news"
                ],
                "articles": decisions.get("news") != "Отключены",
            },
            headers={"Cache-Control": "no-store"},
        )

    async def _get_profile(self, request: web.Request) -> web.Response:
        user = self._authenticate(request)
        async with self._user_states.use(user.id) as state:
            payload = self._profile(state, user)
        return web.json_response(payload, headers={"Cache-Control": "no-store"})

    async def _update_profile(self, request: web.Request) -> web.Response:
        user = self._authenticate(request)
        try:
            payload = await request.json()
        except (ValueError, TypeError) as error:
            raise web.HTTPBadRequest(text="Нужен JSON-объект") from error
        if not isinstance(payload, dict):
            raise web.HTTPBadRequest(text="Нужен JSON-объект")

        allowed = {
            "content_mode",
            "roleplay_active",
            "roleplay_configuration",
            "roleplay_character",
            "expected_character",
            "user_gender",
            "roleplay_user_gender",
            "roleplay_preferences",
            "roleplay_boundaries",
            "roleplay_stopword",
            "roleplay_allow_profanity",
        }
        if set(payload) - allowed:
            raise web.HTTPBadRequest(text="Переданы неизвестные настройки")
        for key in ("user_gender", "roleplay_user_gender"):
            if key in payload and (
                not isinstance(payload[key], str)
                or payload[key] not in {"", "male", "female"}
            ):
                raise web.HTTPBadRequest(
                    text="Выбери мужской, женский род или «Не указан»."
                )
        content_mode = payload.get("content_mode")
        stopword = payload.get("roleplay_stopword")
        if stopword is not None:
            try:
                if not isinstance(stopword, str):
                    raise ValueError("Стоп-слово должно быть текстом.")
                stopword = validate_stopword(stopword)
            except ValueError as error:
                raise web.HTTPBadRequest(text=str(error)) from error
        if content_mode is not None and (
            not isinstance(content_mode, str) or content_mode not in {"soft", "adult"}
        ):
            raise web.HTTPBadRequest(text="Некорректный возрастной режим")
        roleplay_active = payload.get("roleplay_active")
        allow_profanity = payload.get("roleplay_allow_profanity")
        if "roleplay_allow_profanity" in payload and type(allow_profanity) is not bool:
            raise web.HTTPBadRequest(
                text="Настройка мата должна быть включена или выключена."
            )
        if roleplay_active is not None and type(roleplay_active) is not bool:
            raise web.HTTPBadRequest(text="Некорректный RP-режим")
        configuration = payload.get("roleplay_configuration")
        if configuration is not None and (
            not isinstance(configuration, str)
            or configuration not in {"male", "female"}
        ):
            raise web.HTTPBadRequest(text="Некорректная конфигурация Дельты")
        character = payload.get("roleplay_character")
        if character is not None and (
            not isinstance(character, str) or len(character) > 2000
        ):
            raise web.HTTPBadRequest(text="Описание персонажа слишком длинное")
        expected_character = payload.get("expected_character")
        if expected_character is not None and (
            not isinstance(expected_character, str) or len(expected_character) > 2000
        ):
            raise web.HTTPBadRequest(text="Некорректная исходная версия персонажа")
        if character is not None and user.id in self._appearance_pending:
            raise web.HTTPConflict(
                text="Дождись обработки картинки перед изменением персонажа."
            )
        preferences = payload.get("roleplay_preferences")
        if preferences is not None and (
            not isinstance(preferences, str)
            or len(preferences) > _MAX_PROFILE_FIELD_CHARS
        ):
            raise web.HTTPBadRequest(text="Предпочтения слишком длинные")
        boundaries = payload.get("roleplay_boundaries")
        if boundaries is not None and (
            not isinstance(boundaries, str)
            or len(boundaries) > _MAX_PROFILE_FIELD_CHARS
        ):
            raise web.HTTPBadRequest(text="Границы слишком длинные")

        async with self._user_states.use(user.id) as state:
            if content_mode == "adult" and state.age_restricted:
                raise web.HTTPForbidden(
                    text="Ты сообщил, что тебе нет 18. Доступен обычный режим общения."
                )
            if character is not None and (
                (
                    expected_character is not None
                    and expected_character != state.roleplay_character
                )
                or (state.roleplay_character_thumbnail and expected_character is None)
            ):
                raise web.HTTPConflict(
                    text="Персонаж уже изменился. Открой панель заново."
                )
            previous_mode = state.content_mode
            for key in ("user_gender", "roleplay_user_gender"):
                if key in payload:
                    setattr(state, key, payload[key])
            if allow_profanity is not None:
                state.roleplay_allow_profanity = allow_profanity
            if stopword is not None:
                state.roleplay_stopword = stopword
            if content_mode is not None:
                state.content_mode = cast(ContentMode, content_mode)
                if content_mode == "soft" and previous_mode != content_mode:
                    state.stop_roleplay()
            if roleplay_active is not None:
                if roleplay_active:
                    state.roleplay_active = True
                else:
                    state.stop_roleplay(keep_dialogue=True)
            if configuration is not None:
                state.roleplay_configuration = configuration
            if character is not None:
                state.roleplay_character = character.strip()
                if not state.roleplay_character:
                    state.roleplay_character_thumbnail = ""
                    state.roleplay_character_restricted = False
                elif reference_is_child(state.roleplay_character):
                    state.roleplay_character_restricted = True
                if state.roleplay_character_restricted or reference_is_child(
                    state.roleplay_character
                ):
                    state.stop_roleplay()
            if preferences is not None:
                state.roleplay_preferences = preferences.strip()
            if boundaries is not None:
                state.roleplay_boundaries = boundaries.strip()
            response = self._profile(state, user)
            mode = state.content_mode
        if mode != previous_mode and self._on_mode_change is not None:
            await self._on_mode_change(user.id, mode)
        return web.json_response(response, headers={"Cache-Control": "no-store"})

    async def _delete_roleplay_profile(self, request: web.Request) -> web.Response:
        """Удалить RP-профиль пользователя, сохранив прочую память и настройки."""
        user = self._authenticate(request)
        async with self._user_states.use(user.id) as state:
            state.stop_roleplay()
            state.roleplay_configuration = "male"
            state.roleplay_character = ""
            state.roleplay_user_gender = ""
            state.roleplay_character_thumbnail = ""
            state.roleplay_character_restricted = False
            state.roleplay_fetishes = ()
            state.roleplay_preferences = ""
            state.roleplay_boundaries = ""
            state.roleplay_allow_profanity = False
            state.emotions.arousal = 0.0
            response = self._profile(state, user)
        return web.json_response(response, headers={"Cache-Control": "no-store"})

    def _profile(self, state: UserState, user: MiniAppUser) -> dict[str, Any]:
        response = _profile(
            state, user, appearance_upload_enabled=self._response_engine is not None
        )
        response["calm_face"] = calm_face(
            state, user.id, self._user_states.wall_clock()
        )
        appearance_profile = cast(dict[str, str], response["delta_appearance_profile"])
        response["delta_appearance_topics"] = [
            {"key": key, "name": self._fetish_names.get(key, key)}
            for key in detect_fetishes(
                appearance_profile["fetishes"], self._fetish_triggers
            )
        ]
        return response

    async def _upload_character_appearance(self, request: web.Request) -> web.Response:
        return await self._upload_appearance(request, target="user")

    async def _upload_appearance(
        self, request: web.Request, *, target: Literal["delta", "user"] = "delta"
    ) -> web.Response:
        """Принять один файл только от подписанного владельца профиля."""
        user = self._authenticate(request)
        if self._input_operations is None:
            return await self._read_appearance_upload(request, user, target)
        async with self._input_operations.receive(user.id) as ticket:
            if not self._input_operations.start_memory(ticket):
                raise web.HTTPConflict(
                    text="Память была очищена; загрузи картинку заново."
                )
            try:
                return await self._read_appearance_upload(request, user, target)
            except asyncio.CancelledError:
                if not self._input_operations.is_current(ticket):
                    raise web.HTTPConflict(
                        text="Память была очищена; загрузи картинку заново."
                    ) from None
                raise

    async def _read_appearance_upload(
        self, request: web.Request, user: MiniAppUser, target: Literal["delta", "user"]
    ) -> web.Response:
        """Удерживать регистрацию у сброса с начала чтения до сохранения результата."""
        if self._response_engine is None:
            raise web.HTTPServiceUnavailable(text="Анализ облика сейчас недоступен.")
        options: dict[str, Any] = {}
        raw_options = request.headers.get("X-Appearance-Options", "")
        if raw_options:
            try:
                if len(raw_options) > 7000:
                    raise ValueError("Слишком длинные параметры облика.")
                options = json.loads(unquote(raw_options, errors="strict"))
                if not isinstance(options, dict) or set(options) - {
                    "species",
                    "update_existing",
                    "notes",
                }:
                    raise ValueError("Некорректные параметры облика.")
                if (
                    not isinstance(options.get("species", ""), str)
                    or type(options.get("update_existing", False)) is not bool
                ):
                    raise ValueError("Некорректные параметры облика.")
                options["species"] = validate_species_hint(options.get("species", ""))
                options["notes"] = validate_reference_notes(options.get("notes", ""))
            except (ValueError, UnicodeError, RecursionError) as error:
                raise web.HTTPBadRequest(
                    text="Проверь вид, комментарий (до 400 символов) и режим обновления."
                ) from error
        if (
            request.content_length is not None
            and request.content_length > MAX_APPEARANCE_BYTES
        ):
            raise web.HTTPRequestEntityTooLarge(
                max_size=MAX_APPEARANCE_BYTES,
                actual_size=request.content_length,
                text="Картинка должна быть до 20 МБ.",
            )
        if user.id in self._appearance_pending:
            raise web.HTTPConflict(text="Картинка уже обрабатывается. Подожди немного.")
        self._appearance_pending.add(user.id)
        acquired = False
        try:
            try:
                await asyncio.wait_for(self._appearance_slots.acquire(), timeout=0.1)
                acquired = True
            except TimeoutError as error:
                raise web.HTTPTooManyRequests(
                    text="Сейчас обрабатываю другие картинки. Попробуй чуть позже."
                ) from error
            async with asyncio.timeout(150):
                data = await request.clone(
                    client_max_size=MAX_APPEARANCE_BYTES + 1
                ).read()
                try:
                    image, thumbnail = await self._native_work.run(
                        prepare_appearance_upload, data
                    )
                except ValueError as error:
                    raise web.HTTPBadRequest(text=str(error)) from error
                if not self._appearance_limiter.allow(user.id):
                    raise web.HTTPTooManyRequests(
                        text="Подожди 10 секунд перед следующей картинкой.",
                        headers={"Retry-After": "10"},
                    )
                if target == "user":
                    await self._response_engine.set_roleplay_character_from_image(
                        user.id,
                        image,
                        thumbnail=thumbnail,
                        species_hint=options.get("species", ""),
                        reference_notes=options.get("notes", ""),
                    )
                elif options:
                    await self._response_engine.set_delta_appearance_from_image(
                        user.id,
                        image,
                        thumbnail=thumbnail,
                        species_hint=options.get("species", ""),
                        update_existing=options.get("update_existing", False),
                        reference_notes=options.get("notes", ""),
                    )
                else:
                    await self._response_engine.set_delta_appearance_from_image(
                        user.id, image, thumbnail=thumbnail
                    )
                async with self._user_states.use(user.id) as state:
                    payload = self._profile(state, user)
                return web.json_response(payload, headers={"Cache-Control": "no-store"})
        except ResponseBusyError as error:
            raise web.HTTPConflict(
                text="Бот ещё отвечает в чате. Дождись ответа и попробуй снова."
            ) from error
        except AppearanceAnalysisError as error:
            raise web.HTTPBadGateway(
                text="Не получилось разобрать облик. Прежний облик сохранён; попробуй ещё раз."
            ) from error
        except TimeoutError as error:
            raise web.HTTPGatewayTimeout(
                text="Обработка заняла слишком много времени. Обнови карточку облика и попробуй снова."
            ) from error
        finally:
            self._appearance_pending.discard(user.id)
            if acquired:
                self._appearance_slots.release()

    async def _reset_appearance(self, request: web.Request) -> web.Response:
        """Вернуть базовую внешность, сохранив сцену, персонажа и настройки."""
        user = self._authenticate(request)
        if user.id in self._appearance_pending:
            raise web.HTTPConflict(
                text="Дождись обработки картинки перед сбросом облика."
            )
        async with self._user_states.use(user.id) as state:
            state.delta_appearance = ""
            state.delta_species = ""
            state.delta_appearance_thumbnail = ""
            state.delta_appearance_profile = ""
            state.delta_reference_restricted = False
            payload = self._profile(state, user)
        return web.json_response(payload, headers={"Cache-Control": "no-store"})

    async def _set_text_appearance(self, request: web.Request) -> web.Response:
        """Применить описание или TXT/JSON только к собственному облику Дельты."""
        user = self._authenticate(request)
        if self._response_engine is None:
            raise web.HTTPServiceUnavailable(text="Смена облика сейчас недоступна.")
        if user.id in self._appearance_pending:
            raise web.HTTPConflict(text="Облик уже обрабатывается. Подожди немного.")
        self._appearance_pending.add(user.id)
        try:
            try:
                if request.method == "PATCH":
                    payload = await request.json()
                    if (
                        not isinstance(payload, dict)
                        or set(payload) != {"appearance", "expected_appearance"}
                        or not isinstance(payload["appearance"], str)
                        or not isinstance(payload["expected_appearance"], str)
                        or not payload["expected_appearance"]
                        or len(payload["expected_appearance"]) > 2000
                    ):
                        raise ValueError("Нужны описание и его исходная версия.")
                    description = payload["appearance"]
                elif request.content_type == "application/json":
                    description = parse_description_file(
                        await request.read(), json_file=True
                    )
                elif request.content_type == "text/plain":
                    description = parse_description_file(
                        await request.read(), json_file=False
                    )
                else:
                    raise ValueError("Нужен текст, TXT или JSON.")
                await self._response_engine.set_delta_appearance_from_text(
                    user.id,
                    description,
                    **(
                        {"expected_appearance": payload["expected_appearance"]}
                        if request.method == "PATCH"
                        else {}
                    ),
                )
            except ValueError as error:
                raise web.HTTPBadRequest(text=str(error)) from error
            except ResponseBusyError as error:
                raise web.HTTPConflict(
                    text="Бот ещё отвечает в чате. Попробуй после ответа."
                ) from error
            async with self._user_states.use(user.id) as state:
                payload = self._profile(state, user)
            return web.json_response(payload, headers={"Cache-Control": "no-store"})
        finally:
            self._appearance_pending.discard(user.id)

    async def _set_appearance_profile(self, request: web.Request) -> web.Response:
        user = self._authenticate(request)
        if self._response_engine is None:
            raise web.HTTPServiceUnavailable(text="Смена профиля сейчас недоступна.")
        if user.id in self._appearance_pending:
            raise web.HTTPConflict(text="Облик уже обрабатывается. Подожди немного.")
        self._appearance_pending.add(user.id)
        try:
            try:
                payload = await request.json()
                if (
                    not isinstance(payload, dict)
                    or set(payload)
                    != {"profile", "expected_appearance", "expected_profile"}
                    or not isinstance(payload["expected_appearance"], str)
                    or len(payload["expected_appearance"]) > 2000
                ):
                    raise ValueError("Нужны профиль и исходная версия облика.")
                await self._response_engine.set_delta_appearance_profile(
                    user.id,
                    AppearanceProfile.from_payload(payload["profile"]),
                    expected_appearance=payload["expected_appearance"],
                    expected_profile=AppearanceProfile.from_payload(
                        payload["expected_profile"]
                    ),
                )
            except (ValueError, RecursionError) as error:
                raise web.HTTPBadRequest(text=str(error)) from error
            except ResponseBusyError as error:
                raise web.HTTPConflict(
                    text="Бот ещё отвечает. Попробуй после ответа."
                ) from error
            async with self._user_states.use(user.id) as state:
                result = self._profile(state, user)
            return web.json_response(result, headers={"Cache-Control": "no-store"})
        finally:
            self._appearance_pending.discard(user.id)

    async def _set_appearance_species(self, request: web.Request) -> web.Response:
        """Применить вид к собственному сохранённому облику, без новой картинки."""
        user = self._authenticate(request)
        if self._response_engine is None:
            raise web.HTTPServiceUnavailable(text="Смена облика сейчас недоступна.")
        if user.id in self._appearance_pending:
            raise web.HTTPConflict(text="Облик уже обрабатывается. Подожди немного.")
        self._appearance_pending.add(user.id)
        try:
            try:
                payload = await request.json()
                if (
                    not isinstance(payload, dict)
                    or set(payload)
                    != {"species", "expected_appearance", "expected_species"}
                    or not isinstance(payload["expected_appearance"], str)
                    or not 1 <= len(payload["expected_appearance"]) <= 2000
                ):
                    raise ValueError("Нужны вид и исходная версия облика.")
                hint = validate_species_hint(payload["species"])
                expected = payload["expected_species"]
                previous = None
                if expected is not None:
                    if not isinstance(expected, dict):
                        raise ValueError("Некорректная исходная версия вида.")
                    previous = AppearanceSpecies.decode(json.dumps(expected))
                    if previous is None:
                        raise ValueError("Некорректная исходная версия вида.")
                await self._response_engine.set_delta_species(
                    user.id,
                    hint,
                    expected_appearance=payload["expected_appearance"],
                    expected_species=previous,
                )
            except (ValueError, RecursionError) as error:
                raise web.HTTPBadRequest(text=str(error)) from error
            except ResponseBusyError as error:
                raise web.HTTPConflict(
                    text="Бот ещё отвечает в чате. Попробуй после ответа."
                ) from error
            async with self._user_states.use(user.id) as state:
                result = self._profile(state, user)
            return web.json_response(result, headers={"Cache-Control": "no-store"})
        finally:
            self._appearance_pending.discard(user.id)
