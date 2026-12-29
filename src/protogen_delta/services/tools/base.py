"""Контракты, реестр и исполнитель внешних инструментов."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from protogen_delta.repositories.web_api_usage import WebApiLimitError

logger = logging.getLogger(__name__)
ToolHandler = Callable[[dict[str, str]], Awaitable[dict[str, Any]]]


def _argument_limit(name: str, key: str) -> int:
    if name in {"save_delta_note", "review_delta_interest"}:
        if key == "text":
            return 2000
        if key == "basis":
            return 400
    if name == "read_source_files" and key == "paths":
        return 800
    if name == "save_keepsake_note" and key == "text":
        return 8000
    if name == "save_keepsake_attachment" and key == "description":
        return 600
    if key == "url" and (
        name in {"fetch_web_page", "send_web_image"} or name.startswith("github_")
    ):
        return 2048
    return 200


@dataclass(frozen=True)
class Tool:
    """Описывать один разрешённый модели внешний инструмент."""

    name: str
    description: str
    parameters: dict[str, str]
    required: tuple[str, ...]
    handler: ToolHandler
    timeout: float | None = None


class ToolRegistry:
    """Хранить только явно зарегистрированные функции, без eval или shell."""

    def __init__(self, tools: list[Tool]) -> None:
        self.tools = {tool.name: tool for tool in tools}
        if len(self.tools) != len(tools):
            raise ValueError("Повтор имени инструмента")

    def schemas(self, names: Collection[str] | None = None) -> list[dict[str, Any]]:
        """Преобразовать инструменты в JSON Schema для DeepSeek."""
        allowed = set(names) if names is not None else None
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": {
                        "type": "object",
                        "properties": {
                            name: {"type": "string", "description": description}
                            for name, description in tool.parameters.items()
                        },
                        "required": list(tool.required),
                        "additionalProperties": False,
                    },
                },
            }
            for tool in self.tools.values()
            if allowed is None or tool.name in allowed
        ]


class ToolExecutor:
    """Проверять аргументы, ограничивать время и размер результата."""

    def __init__(self, registry: ToolRegistry, timeout: float = 12.0) -> None:
        self.registry = registry
        self.timeout = timeout

    async def execute(self, name: str, raw_arguments: str) -> str:
        """Безопасно выполнить зарегистрированный инструмент."""
        started = perf_counter()
        outcome = "error"
        try:
            if name not in self.registry.tools or len(raw_arguments) > (
                60000
                if name == "save_keepsake_note"
                else (
                    20000
                    if name in {"save_delta_note", "review_delta_interest"}
                    else 4096
                )
            ):
                raise ValueError("Неизвестный инструмент или слишком большие аргументы")
            tool = self.registry.tools[name]
            args = json.loads(raw_arguments)
            if (
                not isinstance(args, dict)
                or set(args) - set(tool.parameters)
                or set(tool.required) - set(args)
                or any(
                    not isinstance(value, str)
                    or len(value) > _argument_limit(name, key)
                    for key, value in args.items()
                )
            ):
                raise ValueError("Некорректные аргументы инструмента")
            result = await asyncio.wait_for(
                tool.handler(args),
                tool.timeout if tool.timeout is not None else self.timeout,
            )
            output = json.dumps({"ok": True, "data": result}, ensure_ascii=False)
            if len(output) > 16000:
                raise ValueError("Ответ источника слишком большой")
            outcome = "ok"
            return output
        except WebApiLimitError:
            return json.dumps({"ok": False, "error": "web_api_limit_exceeded"})
        except ValueError, KeyError, TypeError:
            return json.dumps({"ok": False, "error": "invalid_arguments_or_data"})
        except Exception:
            # Не передаём модели исключения с URL, ключами или содержимым запросов.
            return json.dumps({"ok": False, "error": "source_unavailable"})
        finally:
            logger.info(
                "Tool name=%s outcome=%s duration=%.3fs",
                name if name in self.registry.tools else "unknown",
                outcome,
                perf_counter() - started,
            )
