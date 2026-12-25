"""Встроенный HTTP-сервер панели настроек Telegram Mini App."""

from collections.abc import Awaitable, Callable
from importlib.resources import files
from pathlib import Path

from aiohttp import web

from protogen_delta.core.input_operations import InputOperations
from protogen_delta.core.llm_budget import LlmBudgetError, llm_user
from protogen_delta.core.runtime_health import RuntimeHealth
from protogen_delta.core.telegram_commands import ModeChange
from protogen_delta.core.user_state import UserStateStore
from protogen_delta.miniapp.archives import ArchiveRoutes
from protogen_delta.miniapp.auth import (
    MiniAppAuthError,
    MiniAppUser,
    validate_init_data,
)
from protogen_delta.miniapp.companion_activity import CompanionActivityRoutes
from protogen_delta.miniapp.conversion import ConversionRoutes
from protogen_delta.miniapp.delta_notes import DeltaNotesRoutes
from protogen_delta.miniapp.keepsakes import KeepsakeRoutes
from protogen_delta.miniapp.lightning import LightningRoutes
from protogen_delta.miniapp.markets import MarketRoutes
from protogen_delta.miniapp.profiles import ProfileRoutes
from protogen_delta.miniapp.tool_routes import ToolRoutes
from protogen_delta.miniapp.tools import MiniAppTools
from protogen_delta.miniapp.weather import WeatherRoutes
from protogen_delta.repositories.llm_usage import LlmUsageRepository
from protogen_delta.services.blocking_work import WorkRunner
from protogen_delta.services.companion_activity import CompanionActivityService
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.fetishes import FetishTriggers
from protogen_delta.services.keepsakes import KeepsakeService
from protogen_delta.services.market_advisor import MarketAdvisor
from protogen_delta.services.media_conversion import MediaConversionService
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.native_work import NativeWorkPool
from protogen_delta.services.response_engine import ResponseEngine


class MiniAppServer:
    """Обслуживать статическую панель и API только с проверенным initData."""

    def __init__(
        self,
        bot_token: str,
        user_states: UserStateStore,
        *,
        host: str = "127.0.0.1",
        port: int = 8080,
        auth_max_age_seconds: int = 3600,
        memory: MemoryService | None = None,
        response_engine: ResponseEngine | None = None,
        input_operations: InputOperations | None = None,
        on_mode_change: ModeChange | None = None,
        tools: MiniAppTools | None = None,
        native_work: WorkRunner | None = None,
        llm_usage: LlmUsageRepository | None = None,
        runtime_health: RuntimeHealth | None = None,
        fetish_triggers: FetishTriggers | None = None,
        fetish_names: dict[str, str] | None = None,
        media_converter: MediaConversionService | None = None,
        market_advisor: MarketAdvisor | None = None,
        weather_proxy_url: str | None = None,
        foreca_api_key: str | None = None,
        keepsakes: KeepsakeService | None = None,
        companion_activity: CompanionActivityService | None = None,
        delta_notes: DeltaNotesService | None = None,
    ) -> None:
        if not host.strip():
            raise ValueError("host не может быть пустым")
        if not 1 <= port <= 65535:
            raise ValueError("port должен быть от 1 до 65535")
        if auth_max_age_seconds <= 0:
            raise ValueError("auth_max_age_seconds должен быть больше нуля")
        self._bot_token = bot_token
        self._host = host
        self._port = port
        self._auth_max_age_seconds = auth_max_age_seconds
        self._runtime_health = runtime_health
        self._llm_usage = llm_usage
        self._runner: web.AppRunner | None = None
        self._media_converter = media_converter or MediaConversionService()
        self._market_advisor = market_advisor
        self._weather_routes = WeatherRoutes(self._authenticate, weather_proxy_url)
        self._lightning_routes = LightningRoutes(
            self._authenticate, foreca_api_key, weather_proxy_url
        )
        worker = native_work or NativeWorkPool(2)
        self._profiles = ProfileRoutes(
            self._authenticate,
            user_states,
            worker,
            memory=memory,
            response_engine=response_engine,
            input_operations=input_operations,
            on_mode_change=on_mode_change,
            fetish_triggers=fetish_triggers,
            fetish_names=fetish_names,
        )
        self._archives = ArchiveRoutes(
            self._authenticate, worker, input_operations, response_engine
        )
        self._tool_routes = ToolRoutes(self._authenticate, tools, worker)
        self._conversion = ConversionRoutes(self._authenticate, self._media_converter)
        self._keepsakes = KeepsakeRoutes(self._authenticate, keepsakes)
        self._companion_activity = CompanionActivityRoutes(
            self._authenticate, companion_activity
        )
        self._delta_notes = DeltaNotesRoutes(self._authenticate, delta_notes)
        if self._runtime_health is not None:
            self._runtime_health.add_diagnostics(
                "converter", self._media_converter.snapshot
            )
            self._runtime_health.add_diagnostics("archives", self._archives.snapshot)

    def application(self) -> web.Application:
        """Создать aiohttp-приложение для запуска и тестирования."""
        application = web.Application(
            client_max_size=64 * 1024, middlewares=[self._llm_scope]
        )
        application.add_routes(
            [
                web.get("/", self._index),
                web.get("/static/delta-hello.mp3", self._voice_greeting),
                web.get("/static/app.js", self._javascript),
                web.get(
                    r"/static/{face_asset:delta-face(?:\.js|\.css|-head\.webp|-paws\.webp)}",
                    self._face_asset,
                ),
                web.get("/static/markets.js", self._market_javascript),
                web.get("/static/keepsakes.js", self._keepsake_javascript),
                web.get("/static/companion-activity.js", self._activity_javascript),
                web.get("/static/delta-notes.js", self._notes_javascript),
                web.get("/api/usage", self._get_usage),
                web.get("/health", self._health),
            ]
        )
        application.add_routes(self._profiles.routes())
        application.add_routes(self._tool_routes.routes())
        application.add_routes(self._archives.routes())
        application.add_routes(self._conversion.routes())
        application.add_routes(self._keepsakes.routes())
        application.add_routes(self._companion_activity.routes())
        application.add_routes(self._delta_notes.routes())
        application.add_routes(
            MarketRoutes(self._authenticate, self._market_advisor).routes()
        )
        application.add_routes(self._weather_routes.routes())
        application.add_routes(self._lightning_routes.routes())
        application.on_startup.append(self._start_converter)
        application.on_cleanup.append(self._close_converter)
        return application

    async def _start_converter(self, application: web.Application) -> None:
        await self._media_converter.start()

    async def _close_converter(self, application: web.Application) -> None:
        await self._media_converter.close()
        if self._market_advisor is not None:
            await self._market_advisor.close()

    @web.middleware
    async def _llm_scope(
        self,
        request: web.Request,
        handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
    ) -> web.StreamResponse:
        user_id = (
            self._authenticate(request).id if request.path.startswith("/api/") else None
        )
        with llm_user(user_id):
            try:
                return await handler(request)
            except LlmBudgetError as error:
                raise web.HTTPTooManyRequests(
                    text=str(error), headers={"Cache-Control": "no-store"}
                ) from error

    async def _get_usage(self, request: web.Request) -> web.Response:
        user = self._authenticate(request)
        if self._llm_usage is None:
            raise web.HTTPServiceUnavailable(text="Учёт запросов сейчас недоступен")
        return web.json_response(
            await self._llm_usage.get(user.id), headers={"Cache-Control": "no-store"}
        )

    async def start(self) -> None:
        """Запустить HTTP-сервер."""
        if self._runner is not None:
            return
        runner = web.AppRunner(self.application(), access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, self._host, self._port)
        try:
            await site.start()
        except BaseException:
            await runner.cleanup()
            raise
        self._runner = runner

    async def close(self) -> None:
        """Остановить HTTP-сервер и освободить порт."""
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    async def _index(self, request: web.Request) -> web.Response:
        del request
        html = (
            files("protogen_delta.miniapp.static")
            .joinpath("index.html")
            .read_text(encoding="utf-8")
        )
        return web.Response(
            text=html,
            content_type="text/html",
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": (
                    "default-src 'self'; script-src 'self' https://telegram.org; "
                    "style-src 'self' 'unsafe-inline'; "
                    "connect-src 'self' https://tiles.openfreemap.org "
                    "https://weathermaps.weatherapi.com; img-src 'self' data: blob: https:; "
                    "worker-src 'self' blob:; frame-src 'none'; object-src 'none'; base-uri 'none'"
                ),
            },
        )

    async def _voice_greeting(self, request: web.Request) -> web.StreamResponse:
        clip = files("protogen_delta.miniapp.static").joinpath("delta-hello.mp3")
        return web.FileResponse(Path(str(clip)), headers={"Content-Type": "audio/mpeg"})

    async def _javascript(self, request: web.Request) -> web.Response:
        del request
        return web.Response(
            text=files("protogen_delta.miniapp.static")
            .joinpath("app.js")
            .read_text(encoding="utf-8"),
            content_type="application/javascript",
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    async def _keepsake_javascript(self, request: web.Request) -> web.Response:
        del request
        return web.Response(
            text=files("protogen_delta.miniapp.static")
            .joinpath("keepsakes.js")
            .read_text("utf-8"),
            content_type="application/javascript",
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    async def _activity_javascript(self, request: web.Request) -> web.Response:
        del request
        return web.Response(
            text=files("protogen_delta.miniapp.static")
            .joinpath("companion-activity.js")
            .read_text("utf-8"),
            content_type="application/javascript",
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    async def _notes_javascript(self, request: web.Request) -> web.Response:
        del request
        return web.Response(
            text=files("protogen_delta.miniapp.static")
            .joinpath("delta-notes.js")
            .read_text("utf-8"),
            content_type="application/javascript",
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    async def _face_asset(self, request: web.Request) -> web.Response:
        """Отдать только известные ресурсы анимированной головы."""
        content_types = {
            "delta-face.js": "application/javascript",
            "delta-face.css": "text/css",
            "delta-face-head.webp": "image/webp",
            "delta-face-paws.webp": "image/webp",
        }
        name = request.match_info["face_asset"]
        if name not in content_types:
            raise web.HTTPNotFound()
        resource = files("protogen_delta.miniapp.static").joinpath(name)
        return web.Response(
            body=resource.read_bytes(),
            content_type=content_types[name],
            headers={
                "Cache-Control": (
                    "public, max-age=3600" if name.endswith(".webp") else "no-cache"
                ),
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def _health(self, request: web.Request) -> web.Response:
        del request
        if self._runtime_health is None:
            return web.json_response({"ok": True})
        state = self._runtime_health.snapshot()
        return web.json_response(state, status=200 if state["ok"] else 503)

    async def _market_javascript(self, request: web.Request) -> web.Response:
        """Отдать собственный скрипт без ключей и внешних библиотек графика."""
        return web.Response(
            text=files("protogen_delta.miniapp.static")
            .joinpath("markets.js")
            .read_text(encoding="utf-8"),
            content_type="application/javascript",
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    def _authenticate(self, request: web.Request) -> MiniAppUser:
        init_data = request.headers.get("X-Telegram-Init-Data", "")
        try:
            return validate_init_data(
                init_data,
                self._bot_token,
                max_age_seconds=self._auth_max_age_seconds,
            )
        except MiniAppAuthError as error:
            raise web.HTTPUnauthorized(
                text=str(error),
                headers={"Cache-Control": "no-store"},
            ) from error
