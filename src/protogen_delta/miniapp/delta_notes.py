"""Показать владельцу собственные заметки Дельты и позволить удалить их."""

from collections.abc import Callable

from aiohttp import web

from protogen_delta.miniapp.auth import MiniAppUser
from protogen_delta.services.delta_notes import DeltaNotesService


class DeltaNotesRoutes:
    def __init__(
        self,
        authenticate: Callable[[web.Request], MiniAppUser],
        service: DeltaNotesService | None,
    ) -> None:
        self.authenticate, self.service = authenticate, service

    def routes(self) -> list[web.RouteDef]:
        return [
            web.get("/api/delta-notes", self.handle),
            web.delete("/api/delta-notes", self.handle),
            web.delete("/api/delta-notes/{id}", self.handle),
            web.put("/api/delta-notes/{id}/{mode:hide|show}", self.handle),
        ]

    async def handle(self, request: web.Request) -> web.Response:
        user = self.authenticate(request)
        if self.service is None:
            raise web.HTTPServiceUnavailable(text="Записная книжка пока недоступна.")
        if request.method == "PUT":
            await self.service.repository.set_hidden(
                user.id, request.match_info["id"], request.match_info["mode"] == "hide"
            )
        if request.method == "DELETE":
            await self.service.repository.delete(user.id, request.match_info.get("id"))
        if request.method in {"PUT", "DELETE"}:
            await self.service.invalidate_similarity(user.id)
        return web.json_response(
            await self.service.catalog(user.id), headers={"Cache-Control": "no-store"}
        )
