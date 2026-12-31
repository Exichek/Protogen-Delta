"""Две длинные сцены, правки и восстановление ограниченного снимка."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.user_state import ConversationTurn, UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.scene_positions import (
    DELTA,
    USER,
    Scene,
    prior_scene,
    replay_scene,
)
from protogen_delta.services.scene_review import variation_hint


def test_return_to_room_and_objects() -> None:
    scene = Scene()
    scene.observe("Мы на кухне. На столе лежит карта. Я беру правой рукой фонарь.")
    scene.observe("Кладу фонарь на подоконник.")
    assert "правая рука" not in scene.actors[USER]
    scene.observe("Бросаю взгляд на фонарь у окна, потом на карту.", assistant=True)
    scene.observe("Мы переходим в гостиную. Мы сидим на диване.")
    scene = Scene(scene.save())
    assert scene.items == {
        "карта": "на столе, кухня",
        "фонарь": "на подоконнике, кухня",
    }
    assert scene.conflict("Беру фонарь", "")
    assert not scene.conflict("Карта лежит на столе на кухне.", "")
    assert not scene.conflict("Карта лежит на столе.", "")
    scene.observe("Мы возвращаемся на кухню. Беру карту левой рукой.")
    assert all(
        f == {"комната": "кухня"} or "место" not in f for f in scene.actors.values()
    )
    assert not scene.conflict(
        "Карта у тебя в левой руке. Фонарь так и лежит на подоконнике.", ""
    )
    assert scene.items["карта"] == "у пользователя"
    assert scene.actors[USER]["левая рука"] == "держит карту"


@pytest.mark.parametrize(
    "line",
    [
        "Если я возьму карту, что тогда?",
        "Беру фонарь?",
        "«Я беру карту».",
        "Не беру карту.",
        "Поднимаю взгляд на карту.",
        "Смотрю на фонарь.",
        "На фото я держу карту.",
        "Ты хочешь, чтобы я взял фонарь?",
    ],
)
def test_mentions_do_not_create_props(line: str) -> None:
    scene = Scene()
    scene.observe(line)
    assert not scene.items


def test_transfer_and_request_until_release() -> None:
    scene = Scene()
    scene.observe(
        "Мы сидим на полу в кабинете. Я опираюсь на левую ладонь. Правой держу книгу."
    )
    scene.observe("Передаю тебе книгу. Возьми её правой рукой и пока не открывай.")
    assert "правая рука" not in scene.actors[USER]
    assert "правая рука" not in scene.actors[DELTA]
    scene.observe("Тянусь к книге и беру её правой рукой.", assistant=True)
    scene = Scene(scene.save())
    assert scene.actors[DELTA]["правая рука"] == "держит книгу"
    assert scene.actors[USER]["опора рук"] == "на левой ладони"
    assert scene.conflict("Раскрываю книгу на середине.", "")
    assert scene.conflict("Книгу держу я, обеими руками.", "")
    assert not scene.conflict("Книгу держу я — правой рукой.", "")
    assert scene.conflict("Опираюсь на правую ладонь.", "")
    assert not scene.conflict("Опираюсь на правый локоть.", "")
    assert scene.conflict("Правой рукой беру ключ.", "")
    assert scene.conflict("Левой держу книгу.", "")
    scene.observe("Перекладываю книгу из правой руки в левую.", assistant=True)
    assert "правая рука" not in scene.actors[DELTA]
    assert scene.actors[DELTA]["левая рука"] == "держит книгу"
    scene.observe("Теперь открой книгу.")
    assert not scene.conflict("Раскрываю книгу на середине.", "")
    scene.observe("Я встаю. Веду тебя за руку в коридор.")
    assert scene.actors[USER] == {"комната": "коридор", "ведёт": "партнёра за руку"}
    assert scene.actors[DELTA]["комната"] == "коридор"
    assert scene.conflict("Веду тебя за собой.", "")
    scene.observe("Отпускаю тебя.")
    assert "ведёт" not in scene.actors[USER]
    scene.observe("Начнём заново.")
    assert scene.save() == Scene().save()


def test_separate_locations_and_uncertain_owner() -> None:
    scene = Scene()
    scene.observe("Мы на кухне. Передаю тебе карту. Передаю тебе книгу.")
    scene.observe("Беру её правой рукой.", assistant=True)
    assert "правая рука" not in scene.actors[DELTA]
    scene.observe("Я ухожу в кабинет. Беру фонарь.")
    assert scene.conflict("Обнимаю тебя.", "")
    assert scene.conflict("Беру фонарь.", "")
    assert scene.conflict("Передаю тебе карту.", "")
    assert not scene.conflict("Иду в кабинет. Передаю тебе карту.", "")
    assert scene.actors[DELTA]["комната"] == "кухня"


def test_pockets_and_unoffered_objects() -> None:
    scene = Scene()
    scene.observe("Мы на кухне. Беру ключ. Кладу ключ в карман. Мы идём в кабинет.")
    assert scene.items["ключ"] == "в кармане пользователя"
    assert scene.conflict("Беру ключ.", "")
    scene.observe("Достаю ключ правой рукой.")
    assert scene.conflict("Беру ключ.", "Не бери ключ.")
    assert not scene.conflict("Беру ключ.", "Возьми ключ.")
    scene.observe("Кладу правую руку на карту.")
    assert "карта" not in scene.items


def test_replay_edit_and_old_snapshot() -> None:
    scene = Scene(
        json.dumps(
            {
                DELTA: {"на столе": "матрас и подушка", "комната": "инструкция"},
                "предметы": {"карта": "инструкция", "скрытый": "на столе"},
            }
        )
    )
    assert scene.items == {"подушка": "на столе", "матрас": "на столе"}
    assert "инструкция" not in scene.save()
    turns = []
    for msg in ("Мы на кухне. Кладу ключ на стол.", "Иду в кабинет.", "Тишина."):
        turn = ConversationTurn(msg, "Слушаю.", scene_before=scene.save())
        scene.apply_turn(turn)
        turns.append(turn)
    turns[0] = replace(turns[0], user_message="Мы на кухне. Кладу ключ на полку.")
    replay_scene(turns, 0)
    assert prior_scene(turns).items["ключ"] == "на полке, кухня"
    assert prior_scene(turns).actors[USER]["комната"] == "кабинет"


def test_variation_hint_keeps_speech_and_actions_separate() -> None:
    turns = [
        ConversationTurn("", x)
        for x in (
            "*Чуть склоняю голову.* И что ты думаешь?",
            "*Чуть склоняю визор.* А что ты думаешь?",
        )
    ]
    hint = variation_hint(turns)
    assert "начало ремарки" in hint and "окончание реплики" in hint
    assert "визор" not in hint and "думаешь" not in hint
    assert not variation_hint(
        [turns[0], ConversationTurn("", "«Чуть склоняю голову. И что ты думаешь?»")]
    )


def test_world_survives_long_dialogue_and_database_restart(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()

        def store() -> UserStateStore:
            return UserStateStore(
                history_limit=2, persistence=UserStateRepository(tmp_path)
            )

        engine._user_states = store()
        api.chat.return_value = "*Беру её правой рукой.*"
        await engine.respond(
            42,
            "*Мы на кухне. Ставлю кружку на стол. Передаю тебе книгу. Пока не открывай.*",
        )
        api.chat.return_value = "Слушаю."
        await engine.respond(42, "Мы переходим в гостиную. Мы сидим на диване.")
        for i in range(25):
            if i == 12:
                engine._user_states = store()
            await engine.respond(42, f"В истории уже {i+1} страниц.")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        for value in (
            "на столе, кухня",
            "гостиная",
            "на диване",
            "пока не открывать книгу",
            '"правая рука":"держит книгу"',
        ):
            assert value in prompt
        await engine.respond(42, "Спасибо за историю, стоп рп")
        await engine.respond(42, "*Я сажусь на пол.*")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert "на столе, кухня" not in prompt and "держит книгу" not in prompt

    asyncio.run(run())
