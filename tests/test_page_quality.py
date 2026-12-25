"""Предупреждение браузера не становится прочитанным источником."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from protogen_delta.repositories.web_api_usage import WebApiUsageRepository
from protogen_delta.services import web_search as module
from protogen_delta.services.page_quality import page_is_placeholder
from protogen_delta.services.web_search import WebSearchService
from protogen_delta.services.web_verification import WebEvidence


def test_browser_warning_is_not_evidence_but_article_is() -> None:
    text = (
        "Your browser seems to be outdated. Please, update it or try a different one."
    )
    assert page_is_placeholder("GOG Forum", text)
    assert page_is_placeholder(
        "GOG Forum", "It seems that you're using an outdated browser. Please update it."
    )
    assert not page_is_placeholder(
        "JavaScript tutorial", "Detailed guide. " * 500 + "Please enable JavaScript"
    )
    evidence = WebEvidence()
    evidence.observe(
        "fetch_web_page",
        json.dumps({"url": "https://example.org"}),
        json.dumps({"ok": True, "data": {"title": "Forum", "text": text}}),
    )
    assert not evidence.pages
    request = json.loads(evidence.request("question", "draft", "Контекст приложения"))
    assert "Контекст приложения" in request["application_context"]


def test_warning_triggers_fetch_and_a_second_warning_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = WebSearchService(WebApiUsageRepository(tmp_path), deepseek_key="test")
    monkeypatch.setattr(module, "_validate_public_url", AsyncMock())
    monkeypatch.setattr(
        module,
        "fetch_web_page",
        AsyncMock(
            return_value={
                "title": "Forum",
                "text": "Your browser seems to be outdated.",
            }
        ),
    )
    post = AsyncMock(
        return_value={
            "title": "Actual forum",
            "content": "This is the actual forum discussion.",
        }
    )
    monkeypatch.setattr(service, "_post", post)

    async def run() -> None:
        result = await service.read({"url": "https://example.org/forum"})
        assert result["text"] == "This is the actual forum discussion."
        assert post.await_count == 1
        post.return_value = {
            "title": "Just a moment...",
            "content": "Checking your browser.",
        }
        with pytest.raises(RuntimeError):
            await service.read({"url": "https://example.org/blocked"})
        await service.close()

    asyncio.run(run())
