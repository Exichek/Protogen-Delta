"""Настройки и краткий журнал реальных фоновых занятий владельца."""

from collections.abc import Callable

from aiohttp import web

from protogen_delta.miniapp.auth import MiniAppUser
from protogen_delta.services.companion_activity import CompanionActivityService


class CompanionActivityRoutes:
    def __init__(
        self,
        authenticate: Callable[[web.Request], MiniAppUser],
        service: CompanionActivityService | None,
    ) -> None:
        self.authenticate, self.service = authenticate, service

    def routes(self) -> list[web.RouteDef]:
        return [
            web.get("/api/activity", self.handle),
            web.put("/api/activity", self.handle),
            web.delete("/api/activity", self.handle),
        ]

    async def handle(self, request: web.Request) -> web.Response:
        user = self.authenticate(request)
        if self.service is None:
            raise web.HTTPServiceUnavailable(text="Фоновые занятия пока недоступны.")
        if request.method == "PUT":
            try:
                payload = await request.json()
                if (
                    not isinstance(payload, dict)
                    or set(payload) != {"enabled"}
                    or type(payload["enabled"]) is not bool
                ):
                    raise ValueError()
            except ValueError as error:
                raise web.HTTPBadRequest(
                    text="Нужно указать включение или отключение занятий."
                ) from error
            await self.service.repository.set_enabled(
                user.id, payload["enabled"], self.service.clock()
            )
        elif request.method == "DELETE":
            await self.service.repository.clear(user.id, self.service.clock())
        return web.json_response(
            await self.service.repository.status(user.id, self.service.clock()),
            headers={"Cache-Control": "no-store"},
        )
