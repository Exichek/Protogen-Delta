"""Проверка фактов и совпадения промптов установленного пакета с копией исходников."""

import hashlib
import json
import re
from pathlib import Path

from protogen_delta.config.prompt_loader import PROMPTS_DIR
from protogen_delta.services.body_profile import body_details


def verify(prompts: Path, snapshot: Path | None = None) -> str:
    texts = {
        p.relative_to(prompts).as_posix(): p.read_text("utf-8")
        for p in sorted(prompts.rglob("*.txt"))
    }
    body = texts["personality/body.txt"]
    lore = texts["personality/protogen_lore.txt"]
    if "Рост около 180 см, масса около 70 кг." not in body or "40–200 кг" not in lore:
        raise ValueError("Проверьте параметры базового тела и диапазон вида")
    for name, s in texts.items():
        if not name.startswith("personality/"):
            continue
        heights = re.findall(r"\b\d+\s*см\b", s, re.I)
        if name in {
            "personality/body.txt",
            "personality/body_female.txt",
            "personality/protogen_lore.txt",
        } and heights != ["180 см"]:
            raise ValueError("Проверьте значения роста в " + name)
        weights = re.findall(r"\b\d+(?:[.,]\d+)?\s*(?:кг|kg|килограмм\w*)\b", s, re.I)
        expected = {
            "personality/body.txt": ["70 кг"],
            "personality/protogen_lore.txt": ["200 кг"],
        }.get(name, [])
        if weights != expected:
            raise ValueError("Проверьте дополнительные значения веса в " + name)
    if "70 кг" not in body_details("Сколько ты весишь?", body):
        raise ValueError("Не удалось собрать сведения о весе")
    for name in (
        "appearance_observation",
        "appearance_verification",
        "conversation_visual",
        "furry_species_reference",
        "personality/protogen_lore",
    ):
        s = texts[name + ".txt"]
        if not all(
            token in s for token in ("протоген", "404", "боковой дисплей визора")
        ):
            raise ValueError("Проверьте описание дисплея в " + name)
    hashes = {
        name: hashlib.sha256(text.encode()).hexdigest() for name, text in texts.items()
    }
    if snapshot is not None:
        version = json.loads((snapshot / "VERSION.json").read_text("utf-8"))
        prefix = "src/protogen_delta/config/prompts/"
        known = {
            row["path"].removeprefix(prefix): row["sha256"]
            for row in version["files"]
            if row["path"].startswith(prefix) and row["path"].endswith(".txt")
        }
        if hashes != known or any(
            (snapshot / prefix / name).read_text("utf-8") != s
            for name, s in texts.items()
        ):
            raise ValueError(
                "Промпты в читаемой копии расходятся с установленным пакетом"
            )
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


if __name__ == "__main__":
    print(
        "Сверены промпты Дельты",
        verify(PROMPTS_DIR, Path(__file__).resolve().parents[1]),
    )
