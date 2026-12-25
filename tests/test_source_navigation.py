"""Каталог и курсор позволяют читать длинные строки без пропусков."""

import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest

from protogen_delta.services.source_access import SourceAccess, source_owner


def test_long_prompt_is_complete_only_after_all_offsets(tmp_path: Path) -> None:
    package = tmp_path / "package"
    release = tmp_path / "release"
    folder = release / "src/protogen_delta/config/prompts"
    folder.mkdir(parents=True)
    original = "абвгд" * 2200 + "\nПоследняя строка."
    (folder / "long.txt").write_text(original, "utf-8")
    (folder / "short.txt").write_text("Короткий документ.", "utf-8")
    source = SourceAccess(frozenset({42}), package, release_root=release)

    async def run() -> None:
        with pytest.raises(ValueError):
            await source.list_tool({})
        with source_owner(42):
            listing = await source.list_tool(
                {"prefix": "project/src/protogen_delta/config/prompts/"}
            )
            assert listing["total"] == 2
            batch = await source.batch_tool(
                {
                    "paths": "project/src/protogen_delta/config/prompts/long.txt\n"
                    "project/src/protogen_delta/config/prompts/short.txt"
                }
            )
            assert not batch["files"][0]["complete"] and batch["files"][1]["complete"]
            path = batch["files"][0]["path"]
            first = await source.read_tool({"path": path})
            assert not first["complete"] and first["next_offset"] == 7000
            last = await source.read_tool(
                {"path": path, "offset": str(first["next_offset"])}
            )
            assert last["complete"] and last["next_offset"] is None
            assert last["source"].endswith("Последняя строка.")
            with pytest.raises(ValueError):
                await source.batch_tool({"paths": "project/.env"})

    asyncio.run(run())


def test_installed_copy_builds_one_index_for_concurrent_reads(tmp_path: Path) -> None:
    (tmp_path / "services").mkdir()
    (tmp_path / "services/sample.py").write_text("value = 1", "utf-8")
    source = SourceAccess(frozenset({42}), tmp_path, cache_snapshot=True)

    async def run() -> None:
        with patch.object(source, "snapshot_sync", wraps=source.snapshot_sync) as build:
            with source_owner(42):
                results = await asyncio.gather(
                    source.read_tool({"path": "services/sample.py"}),
                    source.batch_tool({"paths": "services/sample.py"}),
                    source.list_tool({}),
                )
                assert results[0]["source"] == results[1]["files"][0]["source"]
                assert results[2]["total"] == 1
                build.assert_called_once_with(include_release=True)
                (tmp_path / "services/sample.py").write_text("value = 2", "utf-8")
                assert (
                    "value = 1"
                    in (await source.read_tool({"path": "services/sample.py"}))[
                        "source"
                    ]
                )
            refreshed = SourceAccess(frozenset({42}), tmp_path, cache_snapshot=True)
            with source_owner(42):
                assert (
                    "value = 2"
                    in (await refreshed.read_tool({"path": "services/sample.py"}))[
                        "source"
                    ]
                )

    asyncio.run(run())
