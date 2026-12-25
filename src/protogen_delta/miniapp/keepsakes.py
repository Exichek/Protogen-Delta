"""Личный каталог и загрузка в Telegram без сохранения оригиналов на диске."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from urllib.parse import unquote

from aiogram.exceptions import TelegramAPIError
from aiohttp import web

from protogen_delta.core.keepsakes import keepsake_scope
from protogen_delta.core.rate_limiter import UserRateLimiter
from protogen_delta.miniapp.auth import MiniAppUser
from protogen_delta.services.keepsakes import MAX_KEEPSAKE_BYTES, KeepsakeService


class KeepsakeRoutes:
    def __init__(
        self,
        authenticate: Callable[[web.Request], MiniAppUser],
        service: KeepsakeService | None,
    ) -> None:
        self.authenticate, self.service = authenticate, service
        self._limiter = UserRateLimiter(cooldown_seconds=2)
        self._uploads = asyncio.Semaphore(2)

    def routes(self) -> list[web.RouteDef]:
        return [
            web.get("/api/keepsakes", self.catalog),
            web.post("/api/keepsakes/file", self.upload),
            web.post("/api/keepsakes/note", self.note),
            web.post("/api/keepsakes/{id}/read", self.read),
            web.post("/api/keepsakes/{id}/send", self.send),
            web.delete("/api/keepsakes/{id}", self.delete),
            web.delete("/api/keepsakes", self.delete),
        ]

    async def _run(
        self,
        request: web.Request,
        action: Callable[[int, KeepsakeService], Awaitable[dict[str, object] | None]],
    ) -> web.Response:
        user = self.authenticate(request)
        if self.service is None:
            raise web.HTTPServiceUnavailable(text="Шкатулка пока недоступна.")
        if request.method == "POST" and not self._limiter.allow(user.id):
            raise web.HTTPTooManyRequests(
                text="Подожди пару секунд перед следующим действием."
            )
        try:
            result = await action(user.id, self.service)
            return web.json_response(
                result or {"ok": True}, headers={"Cache-Control": "no-store"}
            )
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error)) from error
        except (TelegramAPIError, TimeoutError) as error:
            raise web.HTTPBadGateway(
                text="Telegram временно не отвечает. Проверь список перед повторной загрузкой."
            ) from error

    async def catalog(self, request: web.Request) -> web.Response:
        return await self._run(request, lambda user, service: service.catalog(user))

    async def upload(self, request: web.Request) -> web.Response:
        async def action(user: int, service: KeepsakeService) -> dict[str, object]:
            try:
                options = json.loads(
                    unquote(
                        request.headers.get("X-Keepsake-Options", ""), errors="strict"
                    )
                )
                if (
                    not isinstance(options, dict)
                    or set(options) != {"name", "description", "generation"}
                    or type(options["generation"]) is not int
                    or options["generation"] < 0
                    or not isinstance(options["name"], str)
                    or not 1 <= len(options["name"]) <= 160
                    or not isinstance(options["description"], str)
                    or len(options["description"]) > 600
                ):
                    raise ValueError("Некорректные параметры файла.")
            except (ValueError, UnicodeError, RecursionError) as error:
                raise ValueError("Обнови список и выбери файл заново.") from error
            if (
                request.content_length is not None
                and request.content_length > MAX_KEEPSAKE_BYTES
            ):
                raise web.HTTPRequestEntityTooLarge(
                    max_size=MAX_KEEPSAKE_BYTES,
                    actual_size=request.content_length,
                    text="Файл должен быть до 20 МБ.",
                )
            async with self._uploads:
                data = bytearray()
                async with asyncio.timeout(45):
                    async for chunk in request.content.iter_chunked(65536):
                        data.extend(chunk)
                        if len(data) > MAX_KEEPSAKE_BYTES:
                            raise web.HTTPRequestEntityTooLarge(
                                max_size=MAX_KEEPSAKE_BYTES,
                                actual_size=len(data),
                                text="Файл должен быть до 20 МБ.",
                            )
                entry = await service.upload(
                    user,
                    bytes(data),
                    options["name"],
                    request.content_type,
                    options["description"],
                    options["generation"],
                )
                return {"entry": entry.public()}

        return await self._run(request, action)

    async def note(self, request: web.Request) -> web.Response:
        async def action(user: int, service: KeepsakeService) -> dict[str, object]:
            payload = await request.json()
            if (
                not isinstance(payload, dict)
                or set(payload) != {"title", "text", "generation"}
                or type(payload["generation"]) is not int
                or payload["generation"] < 0
                or not isinstance(payload["title"], str)
                or not 1 <= len(payload["title"]) <= 150
                or not isinstance(payload["text"], str)
                or not 1 <= len(payload["text"].strip()) <= 8000
            ):
                raise ValueError("Укажи название и текст заметки до 8000 символов.")
            text = payload["text"].strip()
            entry = await service.upload(
                user,
                text.encode("utf-8"),
                payload["title"] + ".txt",
                "text/plain",
                text[:300],
                payload["generation"],
            )
            return {"entry": entry.public()}

        return await self._run(request, action)

    async def read(self, request: web.Request) -> web.Response:
        async def action(user: int, service: KeepsakeService) -> dict[str, object]:
            with keepsake_scope(user):
                return await service.read_tool({"id": request.match_info["id"]})

        return await self._run(request, action)

    async def send(self, request: web.Request) -> web.Response:
        async def action(user: int, service: KeepsakeService) -> None:
            await service.send(user, request.match_info["id"])

        return await self._run(request, action)

    async def delete(self, request: web.Request) -> web.Response:
        async def action(user: int, service: KeepsakeService) -> None:
            await service.repository.delete(user, request.match_info.get("id"))

        return await self._run(request, action)
