"""Загрузка и анализ ZIP в Mini App."""

import asyncio
import json
from collections.abc import Callable
from urllib.parse import unquote

from aiohttp import web

from protogen_delta.core.input_operations import InputOperations
from protogen_delta.core.operation_metrics import (
    Measurement,
    OperationMetrics,
    OperationSnapshot,
)
from protogen_delta.core.rate_limiter import UserRateLimiter
from protogen_delta.core.sender import Sender, current_sender
from protogen_delta.miniapp.auth import MiniAppUser
from protogen_delta.services.archive_documents import MAX_ZIP_BYTES, extract_zip
from protogen_delta.services.blocking_work import WorkRunner
from protogen_delta.services.documents import DocumentError
from protogen_delta.services.native_work import NativeWorkError
from protogen_delta.services.response_engine import ResponseEngine


class ArchiveRoutes:
    def __init__(
        self,
        authenticate: Callable[[web.Request], MiniAppUser],
        native_work: WorkRunner,
        input_operations: InputOperations | None,
        response_engine: ResponseEngine | None,
    ) -> None:
        self._authenticate = authenticate
        self._native_work = native_work
        self._response_engine = response_engine
        self._input_operations = input_operations
        self._archive_pending: set[int] = set()
        self._archive_limiter = UserRateLimiter(cooldown_seconds=2)
        self._archive_slots = asyncio.Semaphore(2)
        self._archive_metrics = OperationMetrics(capacity=2)

    def snapshot(self) -> OperationSnapshot:
        return self._archive_metrics.snapshot()

    def routes(self) -> list[web.RouteDef]:
        return [
            web.post("/api/tools/archive", self._inspect_archive),
        ]

    async def _inspect_archive(self, request: web.Request) -> web.Response:
        user = self._authenticate(request)
        if user.id in self._archive_pending or not self._archive_limiter.allow(user.id):
            raise web.HTTPTooManyRequests(
                text="Архив уже обрабатывается или запросы идут слишком часто."
            )
        try:
            raw = request.headers.get("X-Archive-Options", "")
            if len(raw) > 7500:
                raise ValueError("Слишком длинные параметры архива.")
            options = json.loads(unquote(raw, errors="strict"))
            if not isinstance(options, dict) or set(options) != {
                "file_name",
                "question",
                "analyze",
            }:
                raise ValueError("Некорректные параметры архива.")
            name, question, analyze = (
                options["file_name"],
                options["question"],
                options["analyze"],
            )
            if (
                not isinstance(name, str)
                or not 1 <= len(name) <= 160
                or not name.lower().endswith(".zip")
                or not isinstance(question, str)
                or len(question) > 2000
                or type(analyze) is not bool
            ):
                raise ValueError("Нужен ZIP и вопрос до 2000 символов.")
            if analyze and self._response_engine is None:
                raise web.HTTPServiceUnavailable(
                    text="Разбор с Дельтой сейчас недоступен."
                )
        except (ValueError, UnicodeError, RecursionError) as error:
            raise web.HTTPBadRequest(text="Проверь ZIP и параметры запроса.") from error
        if (
            request.content_length is not None
            and request.content_length > MAX_ZIP_BYTES
        ):
            raise web.HTTPRequestEntityTooLarge(
                max_size=MAX_ZIP_BYTES,
                actual_size=request.content_length,
                text="ZIP должен быть до 50 МБ.",
            )
        self._archive_pending.add(user.id)
        try:
            with self._archive_metrics.measure(queued=True) as measurement:
                if analyze and self._input_operations is not None:
                    async with self._input_operations.receive(user.id) as ticket:
                        if not self._input_operations.start_memory(ticket):
                            raise web.HTTPConflict(
                                text="Память была очищена; загрузи архив заново."
                            )
                        return await self._read_archive(
                            request, user, name, question, analyze, measurement
                        )
                return await self._read_archive(
                    request, user, name, question, analyze, measurement
                )
        finally:
            self._archive_pending.discard(user.id)

    async def _read_archive(
        self,
        request: web.Request,
        user: MiniAppUser,
        name: str,
        question: str,
        analyze: bool,
        measurement: Measurement,
    ) -> web.Response:
        acquired = False
        try:
            try:
                await asyncio.wait_for(self._archive_slots.acquire(), 0.1)
                acquired = True
                measurement.start()
            except TimeoutError as error:
                raise web.HTTPTooManyRequests(
                    text="Обработка архивов занята. Попробуй немного позже."
                ) from error
            async with asyncio.timeout(90):
                data = await request.clone(client_max_size=MAX_ZIP_BYTES + 1).read()
            if len(data) > MAX_ZIP_BYTES:
                raise web.HTTPRequestEntityTooLarge(
                    max_size=MAX_ZIP_BYTES,
                    actual_size=len(data),
                    text="ZIP должен быть до 50 МБ.",
                )
            document = await self._native_work.run(extract_zip, data)
            reply = ""
            if analyze:
                assert self._response_engine is not None
                token = current_sender.set(
                    Sender(user.id, user.first_name, user.username or "")
                )
                try:
                    reply = await self._response_engine.respond(
                        user.id,
                        question.strip()
                        or "Покажи, что есть в архиве, и коротко разбери его содержимое.",
                        attachment_name=name,
                        attachment_text=document.text
                        + (
                            "\n[ZIP прочитан частично. Не считай пропущенные файлы прочитанными.]"
                            if document.truncated
                            else ""
                        ),
                    )
                finally:
                    current_sender.reset(token)
            return web.json_response(
                {
                    "text": document.text,
                    "reply": reply,
                    "truncated": document.truncated,
                },
                headers={"Cache-Control": "no-store"},
            )
        except (DocumentError, NativeWorkError) as error:
            raise web.HTTPBadRequest(text=str(error)) from error
        except TimeoutError as error:
            raise web.HTTPGatewayTimeout(
                text="Загрузка ZIP заняла слишком много времени."
            ) from error
        finally:
            if acquired:
                self._archive_slots.release()
