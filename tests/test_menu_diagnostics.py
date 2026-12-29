"""В журнал и диагностику попадают только фиксированные категории ответа."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)
from aiogram.methods import SetMyCommands

from protogen_delta.core.runtime_health import RuntimeHealth
from protogen_delta.core.telegram_commands import commands_for_mode, set_user_commands


def test_menu_diagnostics_without_user_data(caplog: pytest.LogCaptureFixture) -> None:
    async def run() -> None:
        bot = AsyncMock(spec=Bot)
        method = SetMyCommands(commands=commands_for_mode())
        message = "private-text-1847"
        results: dict[str, int] = {}
        health = RuntimeHealth()
        health.add_diagnostics("menus", lambda: dict(results))
        for error, reason in [
            (None, "updated"),
            (TelegramBadRequest(method, "chat not found " + message), "chat_not_found"),
            (TelegramBadRequest(method, message), "bad_request"),
            (TelegramForbiddenError(method, message), "forbidden"),
            (TelegramRetryAfter(method, message, 1), "rate_limited"),
            (TelegramNetworkError(method, message), "network"),
        ]:
            bot.set_my_commands.side_effect = error
            result = await set_user_commands(bot, 91827564, "soft")
            assert result == reason
            results[result] = 1
        assert health.snapshot()["diagnostics"]["menus"] == results
        assert "chat_not_found" in caplog.text
        assert message not in caplog.text and "91827564" not in caplog.text

    asyncio.run(run())
