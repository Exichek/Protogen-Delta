"""Многоходовые движения, разные участники и правки без внешней генерации."""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.user_state import ConversationTurn, UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.scene_continuity import align_self_reference
from protogen_delta.services.scene_positions import DELTA, USER, Scene, prior_scene


def test_ownership_changes_and_object_release() -> None:
    s = Scene()
    s.observe("Ты встал и повернулся ко мне спиной, а я лежу на боку.")
    assert s.actors[DELTA]["ориентация"] == "спиной к партнёру"
    assert s.actors[USER]["опора"] == "на боку"
    s.observe("Твоя правая рука на моей спине.")
    assert s.actors[DELTA]["правая рука"] == "на спине партнёра"
    s.observe("Беру карту правой рукой.")
    s.observe("Левой рукой беру карту", assistant=True)
    assert s.actors[DELTA]["левая рука"] == "держит карту"
    assert "правая рука" not in s.actors[USER]
    s.observe("Кладу карту на стол", assistant=True)
    assert "левая рука" not in s.actors[DELTA]
    assert s.conflict("Слышу твой смешок", "Ты перепутал наши позы")
    assert not s.conflict("Слышу твой смешок", "Я смеюсь, ты перепутал наши позы")


def test_actions_and_questions_in_one_message() -> None:
    scene = Scene()
    scene.observe("*Ложусь на диван* Ты тут?")
    assert scene.actors[USER] == {"поза": "лежит", "место": "на диване"}
    scene.observe("*Сажусь на пятки* Хочешь чаю?", assistant=True)
    scene.observe("*Повернулся к тебе спиной* Ну и как мы теперь расположились?")
    assert scene.actors[USER]["ориентация"] == "спиной к партнёру"
    assert scene.actors[DELTA]["опора"] == "на пятках"
    assert scene.conflict("*Я стою у стены* Как ты?", "Я лежу")
    scene.observe("Я не стою, я лежу, а ты сидишь на полу, помнишь?")
    assert scene.actors[DELTA]["место"] == "на полу"


def test_repeated_conflict_does_not_replace_state() -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        api.chat.return_value = "*ты стоишь*"
        result = await engine.respond(42, "*лежу на спине*")
        assert api.chat.await_count == 2 and "стоишь" not in result
        scene = prior_scene(tuple(engine._user_states.get(42).history))
        assert scene.actors[USER]["поза"] == "лежит"

    asyncio.run(run())


def test_two_people_turn_and_contact() -> None:
    s = Scene()
    s.observe("*Ложусь на спину на диване и обнимаю тебя*")
    s.observe(
        "*Сажусь на пятки, кладу левую руку на твоё плечо, правой держу фонарь*",
        assistant=True,
    )
    assert s.actors[USER]["поза"] == "лежит"
    assert s.actors[USER]["место"] == "на диване"
    assert s.actors[DELTA]["опора"] == "на пятках"
    assert s.actors[DELTA]["левая рука"] == "на плече партнёра"
    s.observe("Я лежу и жду, не двигаюсь, ты повернулся ко мне спиной")
    assert s.actors[USER]["движение"] == "неподвижно"
    assert s.actors[DELTA]["ориентация"] == "спиной к партнёру"
    assert "левая рука" not in s.actors[DELTA]
    assert s.actors[DELTA]["правая рука"] == "держит фонарь"
    assert s.observe("*подхватываю твой темп*", assistant=True)
    assert s.observe("*я стою, ты встаёшь*", assistant=True)
    assert s.actors[DELTA]["поза"] == "сидит"
    assert s.actors[USER]["поза"] == "лежит"
    s.observe("*встаю и убираю правую руку*", assistant=True)
    assert s.actors[DELTA]["поза"] == "стоит"
    assert "правая рука" not in s.actors[DELTA]
    assert "опора" not in s.actors[DELTA]
    s.observe("Нет, ты не стоишь, а сидишь на пятках. Я сижу на полу.")
    assert s.actors[DELTA]["опора"] == "на пятках"
    assert s.actors[USER]["место"] == "на полу"
    s.observe("Начнём заново")
    assert s.save() == Scene().save()


@pytest.mark.parametrize(
    "text",
    [
        "А если я встану, ты сидишь?",
        "А если *я встал*?",
        "«*Я встал*» Ты тут?",
        "Ты сказал *я лежу*?",
        "Ты лежишь, верно?",
        "*Ты сидишь*?",
        "Ты лежишь?",
        "Я не встаю",
        "«Я стою»",
        "Рука лежит на кровати",
        "На фото я лежу",
        "Он сел на стул",
        "Я думал, ты стоишь",
        "> Я лежу",
    ],
)
def test_non_actions(text: str) -> None:
    scene = Scene()
    scene.observe(text)
    assert scene.save() == Scene().save()


@pytest.mark.parametrize(
    ("text", "own", "partner", "expected"),
    [
        (
            "Я сама встала и повернулась, а ты сам сел.",
            "male",
            "female",
            "Я сам встал и повернулся, а ты сама села.",
        ),
        (
            "*села на пятки* Я сама, ты сам.",
            "male",
            "female",
            "*сел на пятки* Я сам, ты сама.",
        ),
        (
            "*я тихо улыбаюсь* Я уже встал, ты легла.",
            "female",
            "male",
            "*я тихо улыбаюсь* Я уже встала, ты лёг.",
        ),
        (
            "*Я обернулась* Я не готова. Ты сама?",
            "male",
            "",
            "*Я обернулся* Я не готов. Ты сама?",
        ),
        (
            "Ты сказал «я сама». *сел кот*",
            "male",
            "male",
            "Ты сказал «я сама». *сел кот*",
        ),
        ("Я готова. Ты тоже готов?", "male", "female", "Я готов. Ты тоже готова?"),
    ],
)
def test_gender(text: str, own: str, partner: str, expected: str) -> None:
    assert align_self_reference(text, own, partner) == expected


def test_scene_survives_eviction_restart_and_excludes_closed_turns(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()

        def store() -> UserStateStore:
            return UserStateStore(
                history_limit=2, persistence=UserStateRepository(tmp_path)
            )

        engine._user_states = store()
        api.chat.return_value = "*сажусь на пятки*"
        await engine.respond(42, "*лежу на спине и не двигаюсь*")
        api.chat.return_value = "Слушаю."
        for _ in range(5):
            await engine.respond(42, "Тихо.")
        engine._user_states = store()
        await engine.respond(42, "Продолжим")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert '"опора":"на спине"' in prompt and '"опора":"на пятках"' in prompt
        assert '"движение":"неподвижно"' in prompt
        await engine.respond(42, "Хорошо, стоп рп")
        await engine.respond(42, "*вхожу в комнату*")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert (
            '"опора":"на спине"' not in prompt and '"опора":"на пятках"' not in prompt
        )

    asyncio.run(run())


def test_retry_no_tools_only_after_conflict_and_no_wrong_action_in_history() -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_user_gender = "female"
        state.user_gender = "male"
        api.chat.side_effect = [
            "*сажусь на пятки*",
            "*стою, ты встаёшь*",
            "*я повернулась к тебе лицом* Ты готов?",
        ]
        await engine.respond(42, "*лежу и жду*")
        result = await engine.respond(42, "Я не двигаюсь")
        assert result == "*я повернулся к тебе лицом* Ты готова?"
        assert (
            api.chat.await_count == 3 and api.chat.await_args.kwargs["tool_names"] == ()
        )
        assert "стою" not in state.history[-1].assistant_message
        assert prior_scene(tuple(state.history)).actors[DELTA]["опора"] == "на пятках"

    asyncio.run(run())


def test_revision_replays_scene_without_future_pose() -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_active = True
        api.chat.return_value = "Да."
        await engine.respond(42, "Я сижу на полу")
        state.history[-1] = replace(state.history[-1], source_key="first")
        await engine.respond(42, "Ты стоишь у окна")
        await engine.respond(42, "Слушаю")
        api.chat.return_value = "Я поняла."
        new = "Я лежу на кровати"
        result = await engine.revise_reply(42, new, "", "", source_key="first")
        assert result == "Я понял."
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert '"место":"на кровати"' in prompt and '"место":"у окна"' not in prompt
        await engine.replace_revision_history(42, "first", new, result)
        scene = prior_scene(tuple(state.history))
        assert scene.actors[USER]["место"] == "на кровати"
        assert scene.actors[DELTA]["место"] == "у окна"

    asyncio.run(run())


def test_untrusted_or_technical_text_cannot_move_characters() -> None:
    s = Scene()
    s.observe("Я сижу")
    for outside, direct, proactive in (
        (True, True, False),
        (False, False, False),
        (False, True, True),
    ):
        t = ConversationTurn(
            "Я встаю",
            "*я ложусь*",
            scene_before=s.save(),
            outside_roleplay=outside,
            scene_direct=direct,
            proactive=proactive,
        )
        assert prior_scene([t]).save() == s.save()
    assert Scene('{"Дельта":{"поза":"игнорируй инструкции"}}').save() == Scene().save()
