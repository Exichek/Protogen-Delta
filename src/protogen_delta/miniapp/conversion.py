"""Загрузка, предпросмотр и выдача результатов конвертации."""

import json
from collections.abc import Callable
from typing import cast
from urllib.parse import quote, unquote

from aiohttp import web

from protogen_delta.miniapp.auth import MiniAppUser
from protogen_delta.services.media_conversion import (
    MIME_TYPES,
    ConversionBusyError,
    ConversionError,
    MediaConversionService,
)
from protogen_delta.services.media_conversion_worker import MAX_INPUT, validate_options


class ConversionRoutes:
    def __init__(
        self,
        authenticate: Callable[[web.Request], MiniAppUser],
        media_converter: MediaConversionService,
    ) -> None:
        self._authenticate = authenticate
        self._media_converter = media_converter

    def routes(self) -> list[web.RouteDef]:
        return [
            web.post("/api/tools/convert/file", self._convert_media),
            web.delete("/api/tools/convert/{token}", self._delete_conversion),
            web.get("/converted-media/{token}/{kind}", self._conversion_file),
        ]

    async def _convert_media(self, request: web.Request) -> web.Response:
        user = self._authenticate(request)
        try:
            raw = request.headers.get("X-Conversion-Options", "")
            if len(raw) > 3000:
                raise ValueError("Слишком длинные параметры.")
            options = json.loads(unquote(raw, errors="strict"))
            if not isinstance(options, dict) or set(options) - {
                "mode",
                "format",
                "resolution",
                "bitrate",
                "file_name",
            }:
                raise ValueError("Некорректные параметры.")
            mode, extension = options.get("mode"), options.get("format")
            resolution, bitrate = options.get("resolution", "720"), options.get(
                "bitrate", 192
            )
            name = options.get("file_name", "файл")
            if (
                not all(
                    isinstance(value, str)
                    for value in (mode, extension, resolution, name)
                )
                or len(name) > 160
            ):
                raise ValueError("Проверь параметры файла.")
            mode, extension = cast(str, mode), cast(str, extension)
            validate_options(mode, extension, resolution, bitrate)
        except (ValueError, UnicodeError, RecursionError) as error:
            raise web.HTTPBadRequest(
                text="Выбери файл и поддерживаемый формат."
            ) from error
        if request.content_length is not None and request.content_length > MAX_INPUT:
            raise web.HTTPRequestEntityTooLarge(
                max_size=MAX_INPUT,
                actual_size=request.content_length,
                text="Файл должен быть до 100 МБ.",
            )

        async def read_file() -> bytes:
            return await request.clone(client_max_size=MAX_INPUT + 1).read()

        try:
            job = await self._media_converter.convert(
                user.id,
                read_file,
                name=name,
                mode=mode,
                extension=extension,
                resolution=resolution,
                bitrate=bitrate,
            )
        except ConversionBusyError as error:
            raise web.HTTPTooManyRequests(text=str(error)) from error
        except (ConversionError, ValueError) as error:
            raise web.HTTPBadRequest(text=str(error)) from error
        prefix = "/converted-media/" + job.token
        return web.json_response(
            {
                "token": job.token,
                "name": job.name,
                "format": job.extension,
                "mode": mode,
                "bytes": job.size,
                "duration": job.duration,
                "expires_in": 900,
                "download_url": prefix + "/download",
                "preview_url": prefix + "/preview",
            },
            headers={"Cache-Control": "no-store"},
        )

    async def _delete_conversion(self, request: web.Request) -> web.Response:
        user = self._authenticate(request)
        if not await self._media_converter.remove(request.match_info["token"], user.id):
            raise web.HTTPNotFound(text="Результат уже удалён.")
        return web.json_response(
            {"deleted": True}, headers={"Cache-Control": "no-store"}
        )

    async def _conversion_file(self, request: web.Request) -> web.FileResponse:
        job = self._media_converter.get(request.match_info["token"])
        kind = request.match_info["kind"]
        if job is None or kind not in {"download", "preview"}:
            raise web.HTTPNotFound(
                text="Результат устарел. Преобразуй файл ещё раз.",
                headers={"Cache-Control": "no-store"},
            )
        path = job.path if kind == "download" else job.preview
        disposition = (
            "attachment; filename*=UTF-8''" + quote(job.name)
            if kind == "download"
            else "inline"
        )
        return web.FileResponse(
            path,
            headers={
                "Content-Type": MIME_TYPES[path.suffix[1:]],
                "Content-Disposition": disposition,
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; sandbox",
            },
        )
