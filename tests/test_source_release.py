"""Копия версии читает промпты, но не окружение, БД и ссылки за каталог."""

import asyncio
import importlib.util
import json
from pathlib import Path

import pytest

from protogen_delta.services.source_access import SourceAccess, source_owner

SPEC = importlib.util.spec_from_file_location(
    "release_builder", Path(__file__).parents[1] / "scripts/build_source_release.py"
)
assert SPEC and SPEC.loader
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


def test_release_is_versioned_filtered_and_can_read_non_python(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    prompt = root / "src/protogen_delta/config/prompts/personality/core.txt"
    prompt.parent.mkdir(parents=True)
    prompt.write_text("Дельта: нанитный визор.\nPRIVATE_RUNTIME_SECRET", "utf-8")
    (root / ".env").write_text("SECRET=private", "utf-8")
    (root / "src/protogen_delta/data").mkdir()
    (root / "src/protogen_delta/data/private.json").write_text(
        '{"private":true}', "utf-8"
    )
    output = tmp_path / "release"
    revision = "a" * 40
    assert builder.build(root, output, revision) == 1
    access = SourceAccess(
        frozenset({42}),
        tmp_path / "package",
        release_root=output,
        secrets=("PRIVATE_RUNTIME_SECRET",),
    )
    assert not access.snapshot_sync()
    assert not (output / ".env").exists()
    assert not (output / "src/protogen_delta/data/private.json").exists()
    assert (
        json.loads((output / "VERSION.json").read_text("utf-8"))["revision"] == revision
    )

    async def run() -> None:
        with pytest.raises(ValueError):
            await access.read_tool({"path": "project/VERSION.json"})
        with source_owner(42):
            found = await access.search_tool({"query": "core.txt"})
            assert found["revision"] == revision
            result = await access.read_tool(
                {
                    "path": "project/src/protogen_delta/config/prompts/personality/core.txt"
                }
            )
            assert "нанитный" in result["source"]
            assert "PRIVATE_RUNTIME_SECRET" not in result["source"]
            assert result["revision"] == revision
            with pytest.raises(ValueError):
                await access.read_tool({"path": "project/../../.env"})

    asyncio.run(run())


def test_source_builder_rejects_non_revision(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        builder.build(tmp_path, tmp_path / "out", "../../private")
