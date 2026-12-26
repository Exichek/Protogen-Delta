"""Проверки явных границ между разговором и сценой."""

import pytest

from protogen_delta.core.roleplay import (
    has_roleplay_intent,
    scene_character,
    scene_configuration,
    split_roleplay_stop,
)
from protogen_delta.services.response_engine import ResponseEngine


@pytest.mark.parametrize("text", ["стоп рп?", "стоп рп…", "Стоп RP?!", "хватит рп..."])
def test_stop_accepts_final_punctuation(text: str) -> None:
    assert split_roleplay_stop(text) == ""


@pytest.mark.parametrize(
    "text",
    [
        "2 * 3 * 4",
        "a * b * c",
        "**важно**",
        "`*пример*`",
        "```python\n*пример*\n```",
        "*.py",
        "*2 + x*",
    ],
)
def test_math_code_and_bold_do_not_start_a_scene(text: str) -> None:
    assert ResponseEngine._is_rp(text) is False


@pytest.mark.parametrize(
    "text",
    ["Привет! *машу рукой*", "* улыбаюсь *", "*waves hello*", "*помахал лапкой*"],
)
def test_greeting_gestures_keep_the_conversation_mode(text: str) -> None:
    assert ResponseEngine._is_rp(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "*подхожу*",
        "* открываю дверь *",
        "Привет! *машу рукой и достаю меч*",
        "*waves a sword*",
    ],
)
def test_text_actions_still_start_a_scene(text: str) -> None:
    assert ResponseEngine._is_rp(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "Давай RP",
        "Хочу начать рп",
        "Давай ролку про космос",
        "Сыграем сцену знакомства?",
        "Отыграем роли охотника и беглеца",
    ],
)
def test_explicit_roleplay_proposal_starts_a_scene(text: str) -> None:
    """Явное предложение RP должно работать без звёздочек."""
    assert has_roleplay_intent(text) is True
    assert ResponseEngine._is_rp(text) is True


@pytest.mark.parametrize(
    "text",
    ["Что такое RP?", "Мне нравится этот сюжет", "Расскажи о ролевых играх"],
)
def test_roleplay_discussion_does_not_start_a_scene(text: str) -> None:
    """Обсуждение RP не должно случайно включать сцену."""
    assert has_roleplay_intent(text) is False


@pytest.mark.parametrize("text", ["Стоп RP!", "  хватит   рп  ", "закончим RP"])
def test_stop_without_question(text: str) -> None:
    assert split_roleplay_stop(text) == ""


def test_stop_keeps_follow_up_question() -> None:
    assert split_roleplay_stop("Стоп RP, теперь просто поговорим. Что такое TCP?") == (
        "теперь просто поговорим. Что такое TCP?"
    )


@pytest.mark.parametrize(
    "text",
    ["не останавливай RP", "Он сказал: «стоп RP»", "стоп rpg", "Что значит стоп RP?"],
)
def test_quoted_or_unrelated_stop_is_not_a_command(text: str) -> None:
    assert split_roleplay_stop(text) is None


def test_configuration_requires_explicit_assignment() -> None:
    assert (
        scene_configuration("Давай в этой сцене ты в женской конфигурации.") == "female"
    )
    assert scene_configuration("Ты в мужской конфигурации") == "male"
    assert scene_configuration("Я в женской конфигурации") is None
    assert scene_configuration("Не будь в женской конфигурации") is None
    assert scene_configuration("Она подошла ближе") is None


def test_character_is_only_taken_from_explicit_description() -> None:
    assert scene_character("Мой персонаж: человек в пальто") == "человек в пальто"
    assert scene_character("У тебя визор") is None
    assert scene_character("Мой персонаж: " + "x" * 501) is None
