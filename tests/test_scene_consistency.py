"""Сохранение позы и сверка черновика без внешних запросов."""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.user_state import ConversationTurn, UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.scene_positions import DELTA, USER, Scene, prior_scene
from protogen_delta.services.scene_review import FACE_CONFLICT, variation_hint


def test_joint_roll_and_recovery() -> None:
    scene = Scene()
    scene.observe("Ты лежишь на животе на диване. Я сижу на полу.")
    scene.observe(
        "Обнимаю тебя и медленно отхожу — дыхание успокаивается.", assistant=True
    )
    assert scene.actors[DELTA]["контакт"]
    assert scene.actors[DELTA]["опора"] == "на животе"
    scene.observe("Повернулся на бок, лежим на боку с тобой, обнимаю тебя.")
    for facts in scene.actors.values():
        assert facts["поза"] == "лежит" and facts["опора"] == "на боку"
        assert "ориентация" not in facts
        assert "место" not in facts
    assert scene.actors[USER]["контакт"]
    assert scene.conflict("Лежу на спине.", "")
    assert not scene.conflict("Переворачиваюсь на спину.", "")
    scene.observe("Отхожу к окну.", assistant=True)
    assert scene.actors[DELTA] == {"место": "у окна"}
    assert "контакт" not in scene.actors[USER]


@pytest.mark.parametrize(
    "line",
    [
        "Если мы лежим на боку, то отдыхаем.",
        "Мы лежим на боку?",
        "На арте мы лежим на боку.",
        "«Лежим на боку»",
        "Мы с другом сидим на диване.",
        "Мы не лежим на боку.",
    ],
)
def test_not_a_joint_position(line: str) -> None:
    scene = Scene()
    scene.observe(line)
    assert scene.save() == Scene().save()


def test_joint_pose_is_not_the_models_choice() -> None:
    scene = Scene()
    scene.observe("Мы с тобой лежим на боку на диване.")
    assert (
        scene.actors[DELTA]
        == scene.actors[USER]
        == {"поза": "лежит", "опора": "на боку", "место": "на диване"}
    )
    assert scene.conflict("Мы встали.", "")
    assert not scene.conflict("Мы лежим на боку.", "")
    scene.observe("Мы сели.")
    assert all(
        facts["поза"] == "сидит" and "опора" not in facts
        for facts in scene.actors.values()
    )


def test_surface_support_and_explicit_props() -> None:
    scene = Scene()
    scene.observe("Перебираюсь на стол, усаживаясь на край.", assistant=True)
    scene.observe("Опускаюсь перед тобой на колени.")
    assert scene.actors[USER]["поза"] == "на коленях"
    assert scene.actors[DELTA]["поза"] == "сидит"
    scene.observe("Улёгся на живот и приподнимаюсь на локтях.", assistant=True)
    assert scene.actors[DELTA] == {
        "поза": "лежит",
        "место": "на столе",
        "опора": "на животе",
        "опора рук": "на локтях",
    }
    assert scene.conflict("Киваю на подушку рядом.", "")
    assert scene.conflict("Упираюсь ладонями в матрас.", "")
    assert not scene.conflict("Перебираюсь на кровать, упираюсь ладонями в матрас.", "")
    scene.observe("Кладу на стол подушку.")
    assert not Scene(scene.save()).conflict("Киваю на подушку рядом.", "")
    scene.observe("Убираю подушку со стола.")
    assert scene.conflict("Киваю на подушку рядом.", "")
    scene.observe("Переворачиваюсь на бок.", assistant=True)
    assert "опора рук" not in scene.actors[DELTA]


def test_one_hand_leaves_without_inventing_side() -> None:
    scene = Scene()
    scene.observe("Кладу тебе на спину руки, одной рукой беру фонарь.")
    assert scene.actors[USER] == {"одна рука": "на спине партнёра"}
    scene.observe("Отстраняюсь.")
    assert not scene.actors[USER]


def test_recovery_is_not_a_step_away() -> None:
    scene = Scene()
    scene.observe("Сижу на диване и обнимаю тебя.")
    scene.observe("Отхожу от шока.")
    assert scene.actors[USER]["контакт"]
    scene.observe("Отхожу от двери.")
    assert not scene.actors[USER]


@pytest.mark.parametrize(
    "line",
    [
        "Хвост качнулся и лёг рядом.",
        "Хвост качнулся и замер.",
        "Моя ладонь дрогнула и легла на ткань.",
        "Голова наклонилась, затем легла на подушку.",
    ],
)
def test_body_part_is_still_the_subject_after_conjunction(line: str) -> None:
    scene = Scene()
    scene.observe("Улёгся на живот и обнимаю тебя.", assistant=True)
    original = scene.save()
    assert not scene.observe(line, assistant=True)
    assert scene.save() == original
    scene.observe("Хвост качнулся, а я сел.", assistant=True)
    assert scene.actors[DELTA]["поза"] == "сидит"


def test_still_until_movement_resumes() -> None:
    scene = Scene()
    scene.observe("Пока сам не двигаюсь.")
    assert scene.conflict("Киваю в такт твоим движениям.", "")
    assert scene.conflict("Отзываюсь на каждый толчок.", "")
    scene.observe("Снова начинаю двигаться.")
    assert not scene.conflict("Киваю в такт твоим движениям.", "")


@pytest.mark.parametrize(
    "draft",
    [
        "Смахиваю пот со лба.",
        "Вытираю испарину со лба.",
        "Визор мутный от пота.",
        "Приподнимаю бровь.",
        "Облизываю пересохшие губы.",
        "Утыкаюсь лбом в подушку.",
    ],
)
def test_visor_only_in_default_appearance(draft: str) -> None:
    assert Scene().conflict(draft, "") == FACE_CONFLICT
    assert not Scene().conflict(draft, "", base_appearance=False)


@pytest.mark.parametrize(
    "draft",
    [
        "Вытираю пот с твоего лба.",
        "На визоре приподнимаю бровь.",
        "Улыбаюсь и пью чай.",
        "«Поднимаю бровь» — так было написано.",
        "Я не поднимаю бровь.",
        "Поворачиваюсь лицом к окну, затем разворачиваюсь спиной.",
        "Вечером, точнее, ближе к ночи.",
        "Визор отражает капли дождя.",
    ],
)
def test_keep_valid_dialogue(draft: str) -> None:
    assert not Scene().conflict(draft, "")


def test_variation_hint_uses_multiple_replies_and_only_known_labels() -> None:
    first = ConversationTurn("Поворачиваю голову", "Голос тихий. Голос дрогнул.")
    second = ConversationTurn("Поворачиваю голову", "Понижаю голос. Секрет.")
    assert not variation_hint([first])
    hint = variation_hint([second, first])
    assert "описание голоса" in hint and "головы" not in hint and "Секрет" not in hint


def test_review_does_not_save_rejected_versions(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()

        def reopen() -> UserStateStore:
            return UserStateStore(
                history_limit=2, persistence=UserStateRepository(tmp_path)
            )

        engine._user_states = reopen()
        api.chat.side_effect = [
            "*Оказываюсь к тебе лицом — точнее, затылком к плечу.*",
            "*Устраиваюсь поудобнее.* Угу.",
        ]
        result = await engine.respond(42, "*Мы лежим на боку на диване*")
        assert "точнее" not in result and "Угу" in result
        assert (
            api.chat.await_count == 2 and api.chat.await_args.kwargs["tool_names"] == ()
        )
        api.chat.side_effect = None
        api.chat.return_value = "Слушаю."
        for _ in range(5):
            await engine.respond(42, "Тихо.")
        engine._user_states = reopen()
        await engine.respond(42, "Ну как?")
        scene = prior_scene(tuple(engine._user_states.get(42).history))
        assert scene.actors[USER]["опора"] == scene.actors[DELTA]["опора"] == "на боку"
        assert "точнее" not in api.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


def test_revision_and_double_failure_keep_valid_speech() -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_active = True
        api.chat.return_value = "*Поднимаю бровь.* Вот хитрец!"
        result = await engine.respond(42, "*Сажусь на пол*")
        assert result == "Вот хитрец!" and api.chat.await_count == 2
        state.history[-1] = replace(state.history[-1], source_key="turn")
        api.chat.side_effect = ["*Смахиваю пот со лба.*", "*Улыбаюсь.*"]
        revised = await engine.revise_reply(
            42, "Ложусь на диван", "", "", source_key="turn"
        )
        assert revised == "*Улыбаюсь.*"
        state.delta_appearance = "Другой персонаж"
        api.chat.side_effect = ["*Поднимаю бровь.*"]
        assert "бровь" in await engine.respond(42, "Ну?")

    asyncio.run(run())
