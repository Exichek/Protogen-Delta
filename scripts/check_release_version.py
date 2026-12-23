"""Проверка версии пакета для релизного PR и тега."""

import os
import re
import subprocess
import tomllib
from pathlib import Path


def version(source: str) -> str:
    value = tomllib.loads(source)["project"]["version"]
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", value
    ):
        raise ValueError("Ожидается номер выпуска MAJOR.MINOR.PATCH")
    return value


def main() -> None:
    current = version(Path("pyproject.toml").read_text("utf-8"))
    base = os.environ.get("RELEASE_BASE_SHA")
    if base:
        previous = version(
            subprocess.check_output(
                ["git", "show", f"{base}:pyproject.toml"], encoding="utf-8"
            )
        )
        if tuple(map(int, current.split("."))) <= tuple(map(int, previous.split("."))):
            raise SystemExit(f"Номер выпуска {current} должен быть больше {previous}")
    tag = os.environ.get("RELEASE_TAG")
    if tag and tag != f"v{current}":
        raise SystemExit(f"Тег {tag} расходится с версией пакета v{current}")
    print(f"Версия пакета {current}")


if __name__ == "__main__":
    main()
