"""Пространственная связность реплик и запоминание новых предметов."""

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


@pytest.mark.parametrize(
    "line",
    [
        "Я отхожу от тебя на три метра.",
        "Отступаю на 2 шага.",
        "Между нами несколько метров.",
        "Стою в другом конце комнаты.",
    ],
)
def test_distance_and_order(line: str) -> None:
    scene = Scene()
    scene.observe("Мы на кухне. Я обнимаю тебя.")
    scene.observe(line)
    scene = Scene(scene.save())
    assert "контакт" not in scene.save()
    assert scene.conflict("Обнимаю тебя и подхожу к тебе.", line)
    assert scene.conflict("Кладу руку на твоё плечо.", line)
    assert scene.conflict("Передаю тебе книгу.", line)
    assert scene.conflict("Ты подходишь ко мне.", line)
    assert not scene.conflict("Подхожу к тебе и обнимаю тебя.", line)
    assert "вне досягаемости" in scene.save()
    scene.observe("Подхожу к тебе.")
    assert not scene.conflict("Обнимаю тебя.", "")


def test_pose_before_walking_and_rooms() -> None:
    scene = Scene()
    scene.observe("Мы сидим на диване в гостиной. Я встаю и отхожу на три шага.")
    assert scene.conflict("Подхожу к тебе.", "")
    assert not scene.conflict("Встаю и подхожу к тебе.", "")
    scene.observe("Я ухожу на кухню.")
    assert scene.conflict("Подхожу к тебе.", "")
    assert scene.conflict("Смотрю тебе в глаза.", "")
    assert not scene.conflict(
        "Встаю. Перехожу на кухню. Подхожу к тебе и обнимаю тебя.", ""
    )


def test_head_turn_preserves_body_and_support() -> None:
    scene = Scene()
    scene.observe("Я сижу спиной к тебе. Опираюсь на левую ладонь.")
    assert scene.conflict("Ловлю твой взгляд.", "")
    scene.observe("Смотрю через плечо на тебя.")
    scene = Scene(scene.save())
    assert scene.actors[USER]["ориентация"] == "спиной к партнёру"
    assert scene.actors[USER]["опора рук"] == "на левой ладони"
    assert not scene.conflict("Ловлю твой взгляд.", "")
    scene.observe("Отвожу взгляд.")
    assert scene.conflict("Встречаюсь с тобой взглядом.", "")
    assert scene.conflict("Ты смотришь на меня.", "")
    scene.observe("Поворачиваюсь лицом к тебе. Закрываю глаза.")
    assert scene.conflict("Смотрю прямо тебе в глаза.", "")
    assert scene.conflict("Ты открываешь глаза и смотришь на меня.", "")
    scene.observe("Открываю глаза.")
    assert not scene.conflict("Смотрю прямо тебе в глаза.", "")
    scene.observe("Закрываю глаза.", assistant=True)
    assert scene.conflict("Смотрю на тебя.", "")
    assert not scene.conflict("Открываю глаза и смотрю на тебя.", "")


def test_joint_direction_and_behind() -> None:
    scene = Scene()
    scene.observe("Мы стоим спиной друг к другу.")
    assert scene.conflict("Стою лицом к тебе.", "")
    assert scene.conflict("Мы стоим лицом к лицу.", "")
    assert scene.conflict("Поворачиваюсь к тебе лицом и ловлю твой взгляд.", "")
    scene.observe("Поворачиваюсь к тебе лицом.")
    assert not scene.conflict("Поворачиваюсь к тебе лицом и ловлю твой взгляд.", "")
    scene.observe("Мы стоим лицом к лицу.")
    assert scene.conflict("Я у тебя за спиной.", "")
    scene.observe("Я подхожу к тебе сзади.")
    assert scene.actors[DELTA]["ориентация"] == "спиной к партнёру"
    assert scene.conflict("Смотрю тебе в глаза.", "")
    assert not scene.conflict("Поворачиваю голову к тебе и ловлю твой взгляд.", "")
    scene.observe("Начнём заново.")
    assert scene.save() == Scene().save()


@pytest.mark.parametrize(
    "line",
    [
        "Если я отойду на три шага.",
        "Ты закрываешь глаза?",
        "Не закрываю глаза.",
        "«Я стою за твоей спиной».",
        "На фото я смотрю на тебя.",
        "Отхожу от шока.",
        "Беру тебя за руку.",
        "Держу слово.",
        "Беру на себя ответственность.",
        "Держу темп.",
        "Беру что-то ещё.",
    ],
)
def test_ambiguous_clauses(line: str) -> None:
    scene = Scene()
    scene.observe(line)
    assert not scene.items and not scene.distance
    assert "взгляд" not in scene.save() and "ориентация" not in scene.save()


def test_new_prop_hand_owner_and_room() -> None:
    scene = Scene()
    scene.observe("Мы в мастерской. На столе лежит компас.")
    assert scene.items == {"вещь: компас": "на столе, мастерская"}
    scene.observe("Левой рукой беру компас.")
    assert scene.conflict("Беру компас.", "")
    assert not scene.conflict("Беру компас.", "Возьми компас.")
    scene.observe("Передаю тебе компас.")
    scene.observe("Беру компас правой рукой.", assistant=True)
    scene = Scene(scene.save())
    assert "левая рука" not in scene.actors[USER]
    assert "компас" in scene.actors[DELTA]["правая рука"]
    assert scene.conflict("Опираюсь на правую ладонь.", "")
    assert scene.conflict("Правой рукой беру книгу.", "")
    assert not scene.conflict(
        "Перекладываю компас в левую руку. Правой рукой беру книгу.", ""
    )
    scene.observe("Кладу компас на полку.", assistant=True)
    scene.observe("Мы переходим в кабинет.")
    assert "правая рука" not in scene.actors[DELTA]
    assert scene.conflict("Беру компас.", "")
    assert scene.items == {"вещь: компас": "на полке, мастерская"}


def test_restricted_names_and_snapshot_size() -> None:
    scene = Scene(
        json.dumps(
            {
                "дистанция": "опасный текст",
                "предметы": {
                    "вещь: текст с пробелами": "на столе",
                    "вещь: ключ": "на столе",
                    "вещь: нож": "неизвестно",
                },
                DELTA: {"правая рука": "держит вещь: нож"},
            }
        )
    )
    assert scene.save() == Scene().save()
    scene.observe("Беру глобус.", assistant=True)
    assert not scene.items
    for word in ("блокнот", "карандаш", "компас", "молоток", "билет", "рюкзачок"):
        scene.observe(f"Кладу {word} на стол.")
    assert len(scene.items) == 5
    assert "рюкзачок" not in scene.save()
    scene.observe("Беру билет правой рукой.")
    assert scene.items["вещь: билет"] == "у пользователя"
    assert Scene(scene.save()).items == scene.items


def test_no_third_hand() -> None:
    scene = Scene()
    scene.observe("Левой рукой беру ключ. Правой рукой беру книгу.", assistant=True)
    for reply in ("Беру тебя за руку.", "Беру фонарь.", "Держу тебя обеими руками."):
        assert scene.conflict(reply, "")
    assert not scene.conflict("Кладу книгу на стол и беру тебя за руку.", "")
    assert scene.conflict("Кладу книгу на стол и левой рукой беру тебя за руку.", "")


def test_edit_prior_distance() -> None:
    turns = []
    scene = Scene()
    for msg in (
        "Отхожу на несколько метров. Беру компас.",
        "Смотрю на тебя.",
        "Молчу.",
    ):
        turn = ConversationTurn(msg, "Слушаю.", scene_before=scene.save())
        turns.append(turn)
        scene.apply_turn(turn)
    assert prior_scene(turns).conflict("Обнимаю тебя.", "")
    turns[0] = replace(turns[0], user_message="Подхожу к тебе. Беру бинокль.")
    replay_scene(turns, 0)
    current = prior_scene(turns)
    assert not current.conflict("Обнимаю тебя.", "")
    assert "компас" not in current.save() and "бинокль" in current.save()


def test_retry_after_database_restart(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()

        def store() -> UserStateStore:
            return UserStateStore(
                history_limit=2, persistence=UserStateRepository(tmp_path)
            )

        engine._user_states = store()
        api.chat.return_value = "Слушаю."
        await engine.respond(
            42,
            "*Беру компас левой рукой. Отхожу от тебя на три метра. Закрываю глаза.*",
        )
        for i in range(8):
            await engine.respond(42, f"Глава {i}.")
        engine._user_states = store()
        api.chat.side_effect = ["*Обнимаю тебя.*", "*Подхожу к тебе и обнимаю тебя.*"]
        response = await engine.respond(42, "Я молчу.")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert all(w in prompt for w in ("компас", "вне досягаемости", "глаза закрыты"))
        assert response == "*Подхожу к тебе и обнимаю тебя.*"
        assert not api.chat.await_args.kwargs["tool_names"]

    asyncio.run(run())
