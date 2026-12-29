"""Вопросы о базовом визоре и уточнения без повторного названия детали."""

import asyncio

import pytest
from test_response_engine import _create_engine

from protogen_delta.config.prompt_loader import load_prompt
from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.services.prompt_composer import PromptComposer, PromptSections


def _composer() -> PromptComposer:
    return PromptComposer(
        PromptSections(
            core=load_prompt("personality/core.txt"),
            roleplay="RP",
            lore=load_prompt("personality/protogen_lore.txt"),
            body=load_prompt("personality/body.txt"),
        )
    )


_BASE = "Как выглядит твой визор?"
_TEXTURE = "А какой он на ощупь? Мягкий или твёрдый?"
_PANEL = "А для чего круг с 404 сбоку?"


def test_visor_across_short_followups() -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        engine._prompt_composer = _composer()

        async def prompt(text: str) -> str:
            await engine.respond(42, text)
            value: str = model.chat.await_args.kwargs["system_prompt"]
            return value

        direct = await prompt(_BASE)
        assert direct.count("Поверхность визора может") == 1
        texture = await prompt(_TEXTURE)
        assert "Глянец сам по себе" in texture and "Поверхность визора может" in texture
        assert load_prompt("personality/body.txt").strip() not in texture
        panel = await prompt(_PANEL)
        assert "щёчная панель" in panel and "не наушник" in panel
        assert load_prompt("personality/protogen_lore.txt").strip() not in panel
        assert not engine._user_states.get(42).roleplay_active
        engine._user_states.get(42).delta_appearance = "Рыжий лис без дисплеев"
        custom = await prompt("А что у тебя за круг с 404 сбоку?")
        assert "Рыжий лис без дисплеев" in custom and "щёчная панель" not in custom

    asyncio.run(run())


@pytest.mark.parametrize(
    "old",
    [
        ConversationTurn("А какой твой любимый фильм?", "Космос."),
        ConversationTurn(_BASE, "Да", context_closed=True),
        ConversationTurn(_BASE, "Да", sender_id=43),
        ConversationTurn("«Как выглядит твой визор?»", "Да"),
        ConversationTurn(_BASE, "Да", proactive=True),
        ConversationTurn(_BASE, "Да", outside_roleplay=True),
    ],
)
def test_followup_stops_at_boundary(old: ConversationTurn) -> None:
    composer = _composer()
    assert not composer.visor_followup(
        _TEXTURE, [ConversationTurn(_BASE, "Да"), old], 42
    )
    assert not composer.visor_followup(_PANEL, [old], 42)


def test_panel_is_not_http_error_or_another_character() -> None:
    composer = _composer()
    recent = [ConversationTurn(_BASE, "Да")]
    for query in [
        "Ошибка HTTP 404 в панели",
        "У тебя на сайте 404 сбоку",
        "Это его круг с 404?",
        "Код 404",
        "Какой у тебя значок на панели задач?",
        "На сайте у тебя что написано сбоку?",
        "Что у него за надпись у уха?",
        "«А для чего круг с 404 сбоку?»",
        "Этот шарф мягкий?",
    ]:
        assert not composer.visor_followup(query, recent, 42)
    assert "щёчная панель" in composer.visor_followup(
        "Что у тебя за круг с 404?", [], 42
    )
    assert "404" in composer.visor_followup("А что у тебя написано возле уха?", [], 42)
    assert "Глянец" in composer.visor_followup("Твой визор мягкий?", [], 42)
    assert "функциональный рот" in composer.visor_followup(
        "А как ты пьёшь чай?", recent, 42
    )
