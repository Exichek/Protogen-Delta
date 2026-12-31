"""Явная установка проверенных весов в общий том моделей Дельты."""

import os
import shutil
import tempfile
from pathlib import Path
from urllib.request import urlopen

from protogen_delta.services.semantic_memory import (
    DIRECTORY,
    FILES,
    REVISION,
    filename,
    verified,
)


def install() -> None:
    root = Path(os.environ["HF_HOME"]) / DIRECTORY
    root.mkdir(exist_ok=True, parents=True)
    for name, digest in FILES.items():
        dest = root / filename(name)
        if dest.exists() and verified(dest, digest):
            continue
        url = f"https://huggingface.co/intfloat/multilingual-e5-base/resolve/{REVISION}/{name}"
        with tempfile.TemporaryDirectory(dir=root) as folder:
            temp = Path(folder) / "download"
            with urlopen(url, timeout=120) as source, temp.open("wb") as target:
                shutil.copyfileobj(source, target)
            if not verified(temp, digest):
                raise ValueError(f"Контрольная сумма {name} не совпала")
            temp.replace(dest)


if __name__ == "__main__":
    install()
