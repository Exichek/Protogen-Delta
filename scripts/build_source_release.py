"""Собрать отдельную читаемую копию версии без Git, окружения и баз данных."""

import argparse
import hashlib
import json
import re
from pathlib import Path

SUFFIXES = {
    ".py",
    ".txt",
    ".md",
    ".html",
    ".css",
    ".js",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".lock",
    ".sh",
}
DENIED = {
    "data",
    "backups",
    "private",
    "secrets",
    "credentials",
    "__pycache__",
    "node_modules",
}
DENIED_FILES = {"secrets.py", "credentials.py", "keys.py", "tokens.py", "env.py"}
ROOT_FILES = {
    "README.md",
    "pyproject.toml",
    "poetry.lock",
    "Dockerfile",
    "compose.yaml",
    "AGENTS.md",
}
ROOT_DIRS = {"src", "docs", "tests", "scripts"}


def build(root: Path, destination: Path, revision: str) -> int:
    if not re.fullmatch(r"[0-9a-f]{40}|unknown", revision):
        raise ValueError("Некорректная ревизия исходников")
    root = root.resolve()
    if destination.resolve().is_relative_to(root):
        raise ValueError("Каталог копии должен находиться вне исходного дерева")
    destination.mkdir(parents=True, exist_ok=True)
    files = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if relative.as_posix() not in ROOT_FILES and relative.parts[0] not in ROOT_DIRS:
            continue
        if (
            any(
                part.startswith(".")
                or (
                    part.casefold() in DENIED
                    and not (
                        part == "data"
                        and relative.parts[:4]
                        == ("src", "protogen_delta", "config", "data")
                    )
                )
                for part in relative.parts
            )
            or relative.name.casefold() in DENIED_FILES
            or path.is_symlink()
            or not path.is_file()
            or path.resolve() != path
            or path.stat().st_size > 512000
            or path.suffix not in SUFFIXES
            and relative.as_posix() not in ROOT_FILES
        ):
            continue
        try:
            text = path.read_text("utf-8")
        except UnicodeError:
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, "utf-8")
        files.append(
            {
                "path": relative.as_posix(),
                "sha256": hashlib.sha256(text.encode()).hexdigest(),
            }
        )
    (destination / "VERSION.json").write_text(
        json.dumps({"revision": revision, "files": files}, ensure_ascii=False, indent=2)
        + "\n",
        "utf-8",
    )
    return len(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--revision", default="unknown")
    args = parser.parse_args()
    print(
        "Опубликовано файлов исходников:", build(args.root, args.output, args.revision)
    )
