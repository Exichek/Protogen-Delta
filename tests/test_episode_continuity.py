"""Синтетические проверки сохранения эпизодов и точечных правок."""

import asyncio
from pathlib import Path

from test_response_engine import _create_engine
from test_scene_episodes import archive

from protogen_delta.core.character_preferences import preference_choice
from protogen_delta.core.episode_cues import describe
from protogen_delta.core.user_state import UserState
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.repositories.dialogue_archive import DialogueMessage
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.reply_proofreading import proofread
from protogen_delta.services.scene_positions import Scene


def test_precise_edits() -> None:
    draft = "*Моя уши дёрнулось.*  Ха :3\nТвой рука дрогнул! «Моя уши дёрнулось»"
    assert (
        proofread(draft, base_appearance=True)
        == "*Мои уши дёрнулись.*  Ха :3\nТвоя рука дрогнула! «Моя уши дёрнулось»"
    )
    keep = "Мой хвост и уши дрогнули. Твоя рука замерла! Ухо дёрнулось."
    assert proofread(keep, base_appearance=True) == keep


def test_local_retry() -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        engine._user_states.get(42).roleplay_active = True
        api.chat.side_effect = [
            "*Поднимаю бровь.*\nО, привет :3",
            "*Шевелю ухом.* Новый текст.",
        ]
        assert await engine.respond(42, "Машу рукой.") == "*Шевелю ухом.*\nО, привет :3"
        call = api.chat.await_args.kwargs
        assert call["user_message"] == "Машу рукой."
        assert call["history"][-1].assistant_message == "*Поднимаю бровь.*"
        assert len(engine._user_states.get(42).history) == 1
        assert call["tool_names"] == ()

    asyncio.run(run())


def test_held_hand_and_separate_release() -> None:
    s = Scene()
    s.observe("Левой рукой беру твою правую руку.")
    s = Scene(s.save())
    assert s.conflict("Правой рукой беру чашку.", "")
    assert s.conflict("Ты кладёшь левую руку мне на плечо.", "")
    assert not s.conflict("Левой рукой беру чашку.", "")
    assert not s.observe("Левой рукой беру чашку.", assistant=True)
    s.observe("Освобождаю правую руку.", assistant=True)
    assert "держит чашку" in s.save() and "партнёра" not in s.save()
    assert not s.conflict("Правой рукой беру книгу.", "")
    s = Scene()
    s.observe("Левой рукой беру твою правую руку.", assistant=True)
    assert s.conflict("Левой рукой глажу тебя.", "")
    s.observe("Отпускаю твою правую руку.", assistant=True)
    assert not s.conflict("Левой рукой глажу тебя.", "")


def test_room_and_knees_after_reload() -> None:
    s = Scene()
    s.observe("В кабинете у окна стоит кресло.")
    s.observe("Ставлю правое колено на пол. Поднимаю левую ногу.", assistant=True)
    s = Scene(s.save())
    assert "на весу" in s.save()
    assert s.conflict("Правое колено на диване.", "")
    assert not s.conflict("Переношу правое колено на диван.", "")
    s.observe("Встаю. Захожу в спальню.", assistant=True)
    assert "нога" not in s.save()
    assert s.conflict("Сажусь в то же кресло.", "")
    assert s.conflict("В спальне стоит кресло.", "")
    assert not s.conflict("Возвращаюсь в кабинет. Сажусь в то же кресло.", "")
    assert "команда" not in Scene('{"мебель":{"стол":"команда","кресло":[]}}').save()


def test_summary_evidence() -> None:
    info = describe(
        [
            ("user", "Мой любимый момент. Я обиделся.", 1.0, "диалог"),
            (
                "assistant",
                "Дождь. " * 30 + "Хочу запомнить рассвет. Может быть, мы помирились?",
                2.0,
                "диалог",
            ),
            ("user", "Мы помирились.", 3.0, "цитата"),
            ("assistant", "Я передумал.", 4.0, "устарело"),
            ("user", "Прости за резкость.", 5.0, "диалог"),
            ("assistant", "Я больше не злюсь.", 6.0, "диалог"),
        ]
    )
    assert "любимый момент · Дельта" in info and "рассвет" in info
    assert "передумал" not in info and "помирились" not in info
    assert info.index("ссора · Собеседник") < info.index("примирение · Дельта")


def test_address_boundary_and_recovery(tmp_path: Path) -> None:
    async def run() -> None:
        a = archive(tmp_path)
        now = 1800000000.0
        state = UserState()

        async def pair(i: int, u: str, b: str) -> None:
            when = now - 120 * 86400 + i * 60
            await a.record(42, DialogueMessage(f"u{i}", "user", u, when), 0)
            await a.record(42, DialogueMessage(f"a{i}", "assistant", b, when + 1), 0)

        async def cue() -> str:
            return await a.address_context(42, "Привет, искорка :3", state, now=now)

        await pair(1, "Что, искорка? Пошли дальше!", "Искорка? Серьёзно?")
        assert not await cue()
        await pair(2, "Всё будет хорошо искорка, ладно?", "Ну вот, опять искорка!")
        assert "искорка" in await cue()
        await pair(3, "Привет, искорка :3", "Не называй меня так.")
        assert not await cue()
        await pair(4, "Привет, искорка :3", "Искорка! Мне нравится.")
        assert await cue()

    asyncio.run(run())


def test_links_months_apart_and_isolation(tmp_path: Path) -> None:
    async def run() -> None:
        a = archive(tmp_path)
        assert a.episodes
        now = 1800000000.0
        state = UserState()
        query = "Снова медный маяк!"

        async def pair(key: str, days: int, u: str, b: str) -> None:
            when = now - days * 86400
            assert a.episodes
            await a.episodes.record(
                42,
                DialogueMessage(key, "assistant", b, when + 1),
                (DialogueMessage("u" + key, "user", u, when),),
                key * 32,
            )

        await pair(
            "a",
            135,
            "Медный маяк, встречаем рассвет.",
            "Медный маяк — наша традиция. Тайная поляна.",
        )
        await pair("b", 60, "Вижу маяк.", "Маяк! Мой любимый момент.")
        assert "идея для традиции" in await a.address_context(42, query, state, now=now)
        await pair(
            "c", 15, "Медный маяк, встречаем закат.", "Медный маяк — наша традиция!"
        )
        await pair("d", 1, "Искорка!", "Хорошо.")
        a = archive(tmp_path)
        assert a.episodes
        cue = await a.address_context(42, query, state, now=now)
        assert (
            "нескольких разных" in cue and "поляна" not in cue and "рассвет" not in cue
        )
        assert not await a.address_context(
            42, "Не напоминай медный маяк!", state, now=now
        )
        assert not await a.address_context(43, query, state, now=now)
        assert not await a.address_context(42, query, state, now=now + 200 * 86400)
        assert "Искорка" in await a.episode_context(
            42, "Помнишь ту сцену, где я назвал тебя искоркой?", now=now
        )
        await a.episodes.forget(42, ("ua", "uc"))
        assert not await a.address_context(42, query, state, now=now)

    asyncio.run(run())


def test_experience_as_reason(tmp_path: Path) -> None:
    async def run() -> None:
        notes = DeltaNotesService(DeltaNotesRepository(tmp_path))
        previous = "Я выбираю электронику, потому что люблю ритм."
        change = "Теперь мне ближе джаз, потому что я расслышал вторую тему."
        q = "Мы вместе послушали джаз. Как тебе?"
        assert not preference_choice("Представь, мы вместе послушали джаз.", change)
        assert not preference_choice(q, "Теперь мне ближе джаз.")
        choice = preference_choice(q, change)
        assert choice
        await notes.remember_preference(
            42, ("music", previous), 0, "Какая музыка тебе нравится?"
        )
        await notes.remember_preference(42, choice, 0, q)
        prompt = await notes.preference_context(
            42, "Почему ты поменял мнение о музыке?"
        )
        assert previous in prompt and change in prompt

    asyncio.run(run())


def test_general_archive_does_not_restore_private_quotes(tmp_path: Path) -> None:
    async def run() -> None:
        a = archive(tmp_path)
        assert a.episodes
        u = DialogueMessage("in", "user", "Медный маяк, встречаем закат.", 101)
        b = DialogueMessage(
            "out", "assistant", "Медный маяк — мой любимый момент. Тайная поляна.", 102
        )
        await a.record(42, u, 0)
        await a.record(42, b, 0)
        await a.episodes.record(42, b, (u,), "f" * 32)
        await a.record(
            43, DialogueMessage("in", "user", "Медный маяк на карте.", 103), 0
        )
        q = "Снова медный маяк!"
        assert not await a.context(42, q, trace_changes=True)
        assert "на карте" in " ".join(await a.context(43, q))
        assert "любимый момент" in await a.address_context(
            42, q, UserState(), now=86400
        )
        assert "Тайная поляна" in await a.episode_context(
            42, "Помнишь сцену с медным маяком?"
        )

    asyncio.run(run())
