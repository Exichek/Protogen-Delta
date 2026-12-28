"""Параметры базового тела и целостность читаемой Дельтой копии."""

import hashlib
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

from protogen_delta.config.prompt_loader import PROMPTS_DIR, load_prompt
from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.services.body_profile import body_details
from protogen_delta.services.prompt_composer import PromptComposer

SPEC = importlib.util.spec_from_file_location(
    "check_body_profile", Path(__file__).parents[1] / "scripts/check_body_profile.py"
)
assert SPEC and SPEC.loader
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)
BODY = load_prompt("personality/body")


@pytest.mark.parametrize(
    "prior",
    [
        ConversationTurn("Кто ты?", "Я Дельта", sender_id=8),
        ConversationTurn("Кто ты?", "", context_closed=True),
        ConversationTurn("Как ты выглядишь?", "", proactive=True),
        ConversationTurn("Как ты выглядишь?", "", outgoing_id=1),
        ConversationTurn("Как ты выглядишь?", "", outside_roleplay=True),
        ConversationTurn("«Сколько ты весишь?»", ""),
        ConversationTurn("Я вешу 92 кг", ""),
        ConversationTurn("Тема другая", "Сколько ты весишь?"),
    ],
)
def test_followup_cannot_jump_barrier(prior: ConversationTurn) -> None:
    assert not body_details(
        "А вес?", BODY, [ConversationTurn("Как ты выглядишь?", ""), prior], 7
    )


def test_source_and_web_scope() -> None:
    for text in ("Сколько ты весишь?", "Твой рост?", "Какого ты роста?"):
        assert "web_search" not in PromptComposer.select_tools(
            text, allow_web_fallback=True
        )
    for text in ("Поищи в интернете, сколько ты весишь", "Сколько весит слон?"):
        assert "web_search" in PromptComposer.select_tools(
            text, allow_web_fallback=True
        )
    changed = BODY.replace("70 кг", "71 кг")
    assert "71 кг" in body_details(
        "А ты?", changed, [ConversationTurn("У меня рост 187 см", "")], 7
    )
    assert "71 кг" in body_details(
        "А ты?", changed, [ConversationTurn("Какой вес у протогенов?", "")], 7
    )
    assert "70 кг" not in body_details("Ты весишь 70 кг?", changed)
    assert "Масса отдельной" in body_details("Сколько весит твой хвост?", BODY)
    assert not body_details(
        "А ты?", BODY, [ConversationTurn("Мой кот весит 4 кг", "")], 7
    )
    assert not body_details(
        "А вес?",
        BODY,
        [ConversationTurn("Как ты выглядишь?", "")]
        + [ConversationTurn("А рост?", "")] * 4,
        7,
    )
    assert "70 кг" in body_details(
        "А в метрах?", BODY, [ConversationTurn("Твой рост?", "Не помню")], 7
    )


def test_release_guard(tmp_path: Path) -> None:
    prompts = tmp_path / "package"
    shutil.copytree(PROMPTS_DIR, prompts)
    copy = tmp_path / "src/protogen_delta/config/prompts"
    shutil.copytree(prompts, copy)
    manifest = {
        "files": [
            {
                "path": p.relative_to(tmp_path).as_posix(),
                "sha256": hashlib.sha256(p.read_text("utf-8").encode()).hexdigest(),
            }
            for p in copy.rglob("*.txt")
        ]
    }
    (tmp_path / "VERSION.json").write_text(json.dumps(manifest), "utf-8")
    assert checker.verify(prompts, tmp_path) == checker.verify(prompts)
    (copy / "personality/body.txt").write_text("Другая копия", "utf-8")
    with pytest.raises(ValueError, match="копии"):
        checker.verify(prompts, tmp_path)
    lore = prompts / "personality/protogen_lore.txt"
    lore.write_text(lore.read_text("utf-8") + "\nМасса Дельты около 65 кг.", "utf-8")
    with pytest.raises(ValueError, match="веса"):
        checker.verify(prompts)
