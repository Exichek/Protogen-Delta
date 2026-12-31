"""Переключения между сценой и разговором на границах разных обработчиков."""

import asyncio
from dataclasses import replace

import pytest
from aiohttp.test_utils import TestClient, TestServer
from test_miniapp import TOKEN, _signed_init_data
from test_response_engine import _create_engine

from protogen_delta.core.reaction_receipt import (
    reaction_receipt_scope,
    restrained_delivery,
)
from protogen_delta.core.reply_revision import ReplyRevision, current_revision
from protogen_delta.core.roleplay import split_roleplay_stop
from protogen_delta.core.user_state import ConversationTurn, UserStateStore
from protogen_delta.miniapp.server import MiniAppServer
from protogen_delta.services.scene_continuity import align_self_reference
from protogen_delta.services.scene_positions import Scene


@pytest.mark.parametrize(
    "line",
    [
        "Всё, стоп рп :3",
        "Стоп рп))",
        "стоп рп😂",
        "Я всё сказал, стоп рп",
        "Ладно стоп rp",
        "Давай завтра, стоп рп 😊",
        "Стоп рп :3",
        "красный",
    ],
)
def test_stop_suppresses_reactions(line: str) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_active = True
        state.roleplay_stopword = "красный"
        state.mood = "horny"
        state.emotions.arousal = 1
        flags = []

        async def deliver(reply: str) -> None:
            flags.append(restrained_delivery.get())

        await engine.respond(42, line, deliver=deliver)
        assert not state.roleplay_active and state.emotions.arousal == 0
        assert state.mood == "neutral" and flags == [True]
        model.chat.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize(
    "line",
    [
        "Он всё сказал, стоп рп",
        "Если я всё сказал, стоп рп",
        "Пример, стоп рп :3",
        "Я сказал, стоп рп",
        "Ладно, «стоп рп»",
        "*пишу, стоп рп*",
        "Переведи, стоп рп 😊",
    ],
)
def test_mentioned_stop_is_not_a_command(line: str) -> None:
    assert split_roleplay_stop(line) is None


def test_revise_after_stop_does_not_read_scene_or_later_turns() -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_active = True
        model.chat.return_value = "Слушаю."
        await engine.respond(42, "*Беру МАРКЕР_СЦЕНЫ*")
        state.history[-1] = replace(state.history[-1], source_key="scene")
        await engine.respond(42, "Стоп РП")
        await engine.respond(42, "Ты тут?")
        state.history[-1] = replace(state.history[-1], source_key="plain")
        await engine.respond(42, "МАРКЕР_БУДУЩЕГО")
        await engine.revise_reply(42, "Слышишь?", "Ты тут?", "", source_key="plain")
        assert "МАРКЕР" not in repr(model.chat.await_args.kwargs)
        state.roleplay_active = True
        model.chat.reset_mock()
        await engine.revise_reply(
            42, "Всё, стоп рп :3", "", "МАРКЕР_СЦЕНЫ", source_key="scene"
        )
        assert state.roleplay_active
        model.chat.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("allowed", [True, False])
def test_revision_keeps_scene_rules(allowed: bool) -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.content_mode = "adult"
        state.roleplay_active = True
        state.roleplay_boundaries = "Маркер границы 346"
        state.roleplay_preferences = "Маркер предпочтений"
        state.roleplay_fetishes = ("dirtytalk",)
        state.roleplay_allow_profanity = allowed
        state.roleplay_stopword = "янтарь"
        model.chat.return_value = "Хорошо."
        await engine.respond(42, "Устраиваюсь на стуле")
        await engine.revise_reply(42, "Устраиваюсь на полу", "", "", source_key="x")
        for call in model.chat.await_args_list:
            prompt = call.kwargs["system_prompt"]
            assert (
                state.roleplay_boundaries in prompt
                and state.roleplay_preferences in prompt
            )
            assert state.roleplay_stopword in prompt
            assert "Стиль речи в RP: мат разрешён" in prompt
            assert "Используй уместный мат" in prompt

    asyncio.run(run())


def test_stop_in_pending_edit_discards_scene_and_draft() -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_active = True
        state.emotions.arousal = 1
        state.mood = "horny"
        state.history.append(
            ConversationTurn("*Я сижу*", "МАРКЕР_СЦЕНЫ", scene_before=Scene().save())
        )
        edit = ReplyRevision(
            "pending", "Продолжай", "Стоп РП, как дела?", roleplay_before=True
        )
        model.chat.return_value = "Всё хорошо."
        with reaction_receipt_scope():
            token = current_revision.set(edit)
            try:
                await engine.revise_reply(
                    42,
                    edit.message,
                    edit.original,
                    "МАРКЕР_ЧЕРНОВИКА",
                    source_key=edit.key,
                )
                assert restrained_delivery.get()
            finally:
                current_revision.reset(token)
        assert not state.roleplay_active and state.emotions.arousal == 0
        assert state.history[-1].context_closed
        assert model.chat.await_args.kwargs["user_message"] == "как дела?"
        assert "МАРКЕР" not in repr(model.chat.await_args.kwargs)

    asyncio.run(run())


def test_same_soft_mode_keeps_active_scene() -> None:
    async def run() -> None:
        states = UserStateStore()
        state = states.get(42)
        state.content_mode = "soft"
        state.roleplay_active = True
        state.history.append(
            ConversationTurn("Я сижу", "Ладно", scene_before=Scene().save())
        )
        async with TestClient(
            TestServer(MiniAppServer(TOKEN, states).application())
        ) as client:
            response = await client.patch(
                "/api/profile",
                headers={"X-Telegram-Init-Data": _signed_init_data()},
                json={"content_mode": "soft", "roleplay_allow_profanity": True},
            )
            assert response.status == 200 and not state.roleplay_allow_profanity
            assert state.roleplay_active and not state.history[-1].context_closed

    asyncio.run(run())


def test_explicit_new_scene_closes_previous_episode() -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        state = engine._user_states.get(42)
        model.chat.return_value = "Слушаю."
        await engine.respond(42, "*Встаю у окна МАРКЕР_СЦЕНЫ*")
        await engine.respond(42, "А если начнём заново?")
        assert not state.history[0].context_closed
        await engine.respond(42, "Начнём заново, новая сцена. *Я вхожу в дом*")
        assert state.roleplay_active and state.history[0].context_closed
        assert "МАРКЕР_СЦЕНЫ" not in repr(model.chat.await_args.kwargs)

    asyncio.run(run())


def test_movement_and_hands() -> None:
    scene = Scene()
    scene.observe("Я стою у стены и обнимаю тебя")
    scene.observe("Я отхожу к окну")
    assert "у окна" in scene.save() and "у стены" not in scene.save()
    scene.observe("Я держу твою правую руку левой рукой")
    assert '"левая рука":"держит правую руку партнёра"' in scene.save()
    scene.observe("Я отхожу к стене")
    assert "партнёра" not in scene.save() and "у окна" not in scene.save()


def test_gender_chain() -> None:
    assert (
        align_self_reference(
            "Я повернулась, села и замерла. Ты устал.", "male", "female"
        )
        == "Я повернулся, сел и замер. Ты устала."
    )
    assert (
        align_self_reference("Я повернулась, села птица.", "male")
        == "Я повернулся, села птица."
    )
