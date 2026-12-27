"""Явная просьба прекратить подколы сохраняется между репликами."""

import asyncio
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.user_state import UserStateStore
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.relationship import teasing_preference


@pytest.mark.parametrize(
    "text",
    [
        "Ладно, спорить можно) Только давай без подколов сейчас.",
        "Давай без подколов!",
        "Перестань меня подкалывать.",
        "Хватит подкалывать",
    ],
)
def test_request_survives_other_topics_and_restart(tmp_path: Path, text: str) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()

        def store() -> UserStateStore:
            return UserStateStore(
                wall_clock=lambda: 1700000000, persistence=UserStateRepository(tmp_path)
            )

        engine._user_states = store()
        await engine.respond(7, text)
        assert not engine._user_states.get(7).relationship.habits.teasing
        engine._user_states = store()
        for message in ["А если выберу другое?", "Давай про кино", "Пошути о погоде"]:
            await engine.respond(7, message)
            prompt = api.chat.await_args.kwargs["system_prompt"]
            assert "Не добавляй адресный подкол" in prompt
            assert not engine._user_states.get(7).relationship.habits.teasing
        await engine.respond(7, "Можно снова шутить")
        assert not engine._user_states.get(7).relationship.habits.teasing
        await engine.respond(7, "Можешь снова подкалывать меня")
        assert engine._user_states.get(7).relationship.habits.teasing
        await engine.respond(8, "Привет")
        assert engine._user_states.get(8).relationship.habits.teasing

    asyncio.run(run())


@pytest.mark.parametrize(
    "text",
    [
        "«Давай без подколов»",
        "Если я скажу давай без подколов",
        "Он попросил не подкалывай меня",
        "Может, давай без подколов?",
        "Не надо переставать подкалывать",
        "Пошути",
        "Можно снова шутить",
    ],
)
def test_indirect_words_do_not_change_preference(text: str) -> None:
    assert teasing_preference(text) is None
