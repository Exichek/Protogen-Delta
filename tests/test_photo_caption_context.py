"""Подпись и фото через Telegram и движок без отправки во внешние сервисы."""

import asyncio
import io
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_input_batches import Harness, message
from test_media_handler import JPEG_DATA
from test_message_reactions import _service
from test_response_engine import _create_engine

from protogen_delta.core.reply_capture import ReplySource, current_reply_sources
from protogen_delta.handlers.media import create_media_router
from protogen_delta.services.deepseek import ImageInput
from protogen_delta.services.scene_positions import (
    USER,
    Scene,
    describes_action,
    prior_scene,
)

PHOTO = ImageInput(JPEG_DATA, "image/jpeg", "фотографию")
CAPTION = "Конечно да, кладу тебе на спину руки, прижимаюсь к тебе."


def test_stopped_scene_stays_closed_on_photo_caption() -> None:
    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_active = True
        await engine.respond(42, "Стоп рп))")
        model.chat.side_effect = [
            "*Сажусь рядом.* Смотри! *Обнимаю тебя.*",
            "Ха, прямо мы с тобой в походе!",
        ]
        result = await engine.respond(
            42, "Это мы с тобой на привале :3", images=(PHOTO,)
        )
        assert "походе" in result and not state.roleplay_active
        assert model.chat.await_count == 2
        assert model.chat.await_args.kwargs["images"] == (PHOTO,)
        assert model.chat.await_args.kwargs["tool_names"] == ()
        assert "Сажусь" not in state.history[-1].assistant_message

    asyncio.run(run())


def test_telegram_photo_and_caption_are_one_scene_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        h = Harness(tmp_path, monkeypatch)

        async def download(file_id: str, *, destination: io.BytesIO) -> None:
            assert file_id == "large"
            destination.write(JPEG_DATA)

        monkeypatch.setattr(h.bot, "download", AsyncMock(side_effect=download))
        h.routers(create_media_router(h.engine, h.bot))
        state = h.engine._user_states.get(123456)
        state.roleplay_active = True
        h.model.chat.return_value = "*Тихо улыбаюсь*"
        try:
            await h.feed(
                message(
                    1,
                    caption=CAPTION,
                    photo=[
                        {
                            "file_id": key,
                            "file_unique_id": key,
                            "width": size,
                            "height": size,
                            "file_size": len(JPEG_DATA),
                        }
                        for key, size in (("small", 40), ("large", 640))
                    ],
                )
            )
            await h.drain()
            assert h.model.chat.await_count == h.answer.await_count == 1
            call = h.model.chat.await_args.kwargs
            assert (
                call["user_message"] == CAPTION and call["images"][0].data == JPEG_DATA
            )
            assert "Подпись к фото" in call["system_prompt"]
            assert state.history[-1].user_message == CAPTION
            facts = prior_scene(tuple(state.history)).actors[USER]
            assert facts["левая рука"] == facts["правая рука"] == "на спине партнёра"
        finally:
            await h.close()

    asyncio.run(run())


@pytest.mark.parametrize("with_photo", [False, True])
def test_same_action_same_reaction(with_photo: bool) -> None:
    e, _, model, _, mood, _ = _create_engine()
    state = e._user_states.get(42)
    state.roleplay_active = True
    state.content_mode = "adult"
    state.emotions.arousal = 0.80
    mood.classify.return_value = "horny"
    asyncio.run(e.respond(42, CAPTION, images=(PHOTO,) if with_photo else ()))
    prompt = model.chat.await_args.kwargs["system_prompt"]
    assert "Дельта уже распалён" in prompt
    assert "явно эротическое" not in prompt
    assert state.emotions.arousal == pytest.approx(0.90)
    assert not state.history[-1].outside_roleplay


@pytest.mark.parametrize(
    "line",
    [
        "Как тебе фото?",
        "Что на этом фото?",
        "Оцени снимок",
        "Разбери арт",
        "Как тебе?",
        "Фото не для нашей сцены, оцени отдельно.",
        "Оцени фото вне RP",
    ],
)
def test_photo_question_is_a_detour_not_a_new_pose(line: str) -> None:
    async def run() -> None:
        e, _, model, _, mood, _ = _create_engine()
        state = e._user_states.get(42)
        state.roleplay_active = True
        state.content_mode = "adult"
        state.emotions.arousal = 0.85
        await e.respond(42, "Я лежу на диване")
        mood.classify.return_value = "horny"
        model.chat.return_value = "На фото ты стоишь у окна."
        await e.respond(42, line, images=(PHOTO,))
        call = model.chat.await_args.kwargs
        assert call["user_message"] == line and call["images"] == (PHOTO,)
        assert "Дельта уже распалён" not in call["system_prompt"]
        assert state.roleplay_active and state.history[-1].outside_roleplay
        assert state.emotions.arousal == 0.85
        assert prior_scene(tuple(state.history)).actors[USER]["поза"] == "лежит"
        model.chat.return_value = "Слушаю."
        mood.classify.return_value = "neutral"
        await e.respond(42, "Я всё ещё лежу")
        assert not state.history[-1].outside_roleplay
        assert "на диване" in model.chat.await_args.kwargs["system_prompt"]

    asyncio.run(run())


@pytest.mark.parametrize(
    "line",
    [
        "Кладу тебе на спину руки, как тебе фото?",
        "Протягиваю тебе карту. Что на этом фото?",
        "Как тебе этот арт для нашей сцены?",
        "*Сажусь рядом* Как тебе картинка?",
        "Оцени фото и продолжи сцену.",
    ],
)
def test_joint_review_and_action_in_a_single_turn(line: str) -> None:
    e, _, model, *_ = _create_engine()
    state = e._user_states.get(42)
    state.roleplay_active = True
    asyncio.run(e.respond(42, line, images=(PHOTO,)))
    call = model.chat.await_args.kwargs
    assert model.chat.await_count == 1 and len(state.history) == 1
    assert not state.history[-1].outside_roleplay
    assert call["user_message"] == line and call["images"] == (PHOTO,)
    assert "продолжи сцену в одной реплике" in call["system_prompt"]
    assert "Не выдумывай связь" in call["system_prompt"]
    if "спину" in line:
        assert (
            prior_scene(tuple(state.history)).actors[USER]["левая рука"]
            == "на спине партнёра"
        )


def test_retry_keeps_image_and_discards_an_invented_move() -> None:
    e, _, model, *_ = _create_engine()
    s = e._user_states.get(42)
    s.roleplay_active = True
    model.chat.side_effect = ["*Ты встаёшь*", "*Я кивнул*"]
    line = "Я лежу и жду"
    answer = asyncio.run(e.respond(42, line, images=(PHOTO,)))
    assert answer == "*Я кивнул*" and len(s.history) == 1
    assert (
        model.chat.await_count == 2 and model.chat.await_args.kwargs["tool_names"] == ()
    )
    for call in model.chat.await_args_list:
        assert call.kwargs["images"] == (PHOTO,) and call.kwargs["user_message"] == line
    assert prior_scene(tuple(s.history)).actors[USER]["поза"] == "лежит"


@pytest.mark.parametrize(
    "line",
    [
        "На этом фото я лежу",
        "«Кладу руки тебе на спину»",
        "Если я кладу руки на твою спину?",
        "[Пользователь отправил фотографию без подписи]",
        "Смотри какой кот!",
    ],
)
def test_an_image_does_not_imply_a_live_action(line: str) -> None:
    assert not describes_action(line)
    e, _, model, _, mood, _ = _create_engine()
    s = e._user_states.get(42)
    s.roleplay_active = True
    s.content_mode = "adult"
    mood.classify.return_value = "horny"
    asyncio.run(e.respond(42, line, images=(PHOTO,)))
    assert s.emotions.arousal == 0
    assert "Подпись к фото" not in model.chat.await_args.kwargs["system_prompt"]


def test_photo_does_not_start_scene_or_bypass_soft_mode_or_stop() -> None:
    async def run() -> None:
        e, _, model, _, mood, _ = _create_engine()
        s = e._user_states.get(42)
        mood.classify.return_value = "horny"
        s.content_mode = "adult"
        await e.respond(42, CAPTION, images=(PHOTO,))
        assert not s.roleplay_active and s.emotions.arousal == 0
        s.roleplay_active = True
        s.content_mode = "soft"
        await e.respond(42, CAPTION, images=(PHOTO,))
        assert s.emotions.arousal == 0
        assert "действует мягкий режим" in model.chat.await_args.kwargs["system_prompt"]
        await e.respond(42, "Всё, стоп рп", images=(PHOTO,))
        assert not s.roleplay_active and model.chat.await_count == 2

    asyncio.run(run())


def test_caption_and_scene_survive_a_small_dynamic_budget() -> None:
    e, _, model, *_ = _create_engine()
    e._config = replace(e._config, dynamic_state_chars=100)
    state = e._user_states.get(42)
    state.roleplay_active = True
    state.delta_appearance = "Светлая шерсть. " * 90
    asyncio.run(e.respond(42, CAPTION + " Как тебе фото?", images=(PHOTO,)))
    prompt = model.chat.await_args.kwargs["system_prompt"]
    assert "ответь на вопрос в подписи" in prompt
    assert "продолжи сцену в одной реплике" in prompt
    assert state.delta_appearance in prompt


def test_forwarded_caption_is_not_a_move() -> None:
    e, _, model, _, mood, _ = _create_engine()
    s = e._user_states.get(42)
    s.roleplay_active = True
    s.content_mode = "adult"
    mood.classify.return_value = "horny"
    token = current_reply_sources.set((ReplySource(CAPTION, CAPTION, False, False),))
    try:
        asyncio.run(e.respond(42, CAPTION, images=(PHOTO,)))
    finally:
        current_reply_sources.reset(token)
    assert "Подпись к фото" not in model.chat.await_args.kwargs["system_prompt"]
    assert not prior_scene(tuple(s.history)).actors[USER] and s.emotions.arousal == 0


def test_native_reaction_uses_caption_once() -> None:
    async def run() -> None:
        service, bot = _service(chance=1, clock=lambda: 1000)
        event = message(
            17,
            user=42,
            caption="Ахаха, вот это номер!",
            photo=[
                {
                    "file_id": "photo",
                    "file_unique_id": "photo",
                    "width": 10,
                    "height": 10,
                }
            ],
        )
        assert await service.maybe_react(event, "Ахаха, да!", 42) == "🤣"
        assert await service.maybe_react(event, "Ахаха, да!", 42) is None
        assert bot.set_message_reaction.await_count == 1

    asyncio.run(run())


def test_both_hands_release_and_one_hand_is_not_both() -> None:
    s = Scene()
    facts = s.actors[USER]
    s.observe("Кладу руку тебе на спину")
    assert "левая рука" not in facts and "правая рука" not in facts
    s.observe("Кладу обе ладони на твою спину")
    assert facts["левая рука"] == facts["правая рука"] == "на спине партнёра"
    s.observe("Убираю руки")
    assert "левая рука" not in facts and "правая рука" not in facts
