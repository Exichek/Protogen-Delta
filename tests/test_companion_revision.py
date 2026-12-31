"""Проверки живой речи без обращений к внешней модели."""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from test_response_engine import _create_engine

from protogen_delta.core.recall_evidence import RecallEvidence
from protogen_delta.core.shared_memories import shared_context
from protogen_delta.core.user_state import ConversationTurn, UserState
from protogen_delta.repositories.dialogue_archive import (
    DialogueArchiveRepository,
    DialogueMessage,
)
from protogen_delta.services.conversation_precision import precision_context
from protogen_delta.services.deepseek import _forced_web_tool
from protogen_delta.services.dialogue_archive import (
    DialogueArchiveService,
    current_archive_message,
    episode_delivery,
)
from protogen_delta.services.prompt_composer import PromptComposer
from protogen_delta.services.reply_proofreading import proofread
from protogen_delta.services.scene_positions import Scene
from protogen_delta.services.scene_review import variation_hint


@pytest.mark.parametrize(
    "text",
    [
        "У меня для тебя хорошая новость. Помнишь, ты просил хранилище? Я тебе его уже установил.",
        "У меня новость!",
        "У меня хорошая новость про твою память!",
        "Как тебе новость?",
        "У меня для тебя плохие новости :(",
        "Что за новость?",
        "Какие у тебя новости?",
        "Ты помнишь нашу шутку?",
        "Я тебя обновил!",
        "Я образно назвал это видосами.",
    ],
)
def test_local_update(text: str) -> None:
    tools = {"web_search", "fetch_web_page"}
    history = [ConversationTurn("Свежие новости Python", "Какой вариант?")]
    assert not _forced_web_tool(text, tools)
    assert not tools.intersection(
        PromptComposer.select_tools(text, history, allow_web_fallback=True)
    )


@pytest.mark.parametrize(
    "text",
    [
        "Какие новости про Python?",
        "У меня хорошая новость! А теперь проверь новости об игре.",
        "Посмотри последние новости",
        "Что за новость о релизе?",
        "У меня новость. Поищи в интернете текущий курс.",
        "Проверь цену последней версии",
    ],
)
def test_external(text: str) -> None:
    assert (
        _forced_web_tool(text, set(PromptComposer.select_tools(text))) == "web_search"
    )


@pytest.mark.parametrize(
    ("draft", "expected"),
    [
        (
            "*Тихо прижимаюсь лбом к твоему лбу.* Бля, ну ты и хитрец :3",
            "*Тихо прижимаюсь визором к твоему лбу.* Бля, ну ты и хитрец :3",
        ),
        ("Утыкаюсь лбом тебе в плечо.", "Утыкаюсь визором тебе в плечо."),
        ("Касаюсь своим лбом твоего.", "Касаюсь своим визором твоего."),
        ("Ты провёл рукой по моему лбу.", "Ты провёл рукой по моему визору."),
        ("У меня на лбу знак.", "У меня на визоре знак."),
        ("Мой лоб светится.", "Мой визор светится."),
        ("Лбом упираюсь в подушку.", "Визором упираюсь в подушку."),
        ("Прикладываю ладонь ко лбу.", "Прикладываю ладонь к визору."),
        ("Ты касаешься моего лба.", "Ты касаешься моего визора."),
    ],
)
def test_only_own_visor(draft: str, expected: str) -> None:
    assert Scene().conflict(draft, "")
    assert proofread(draft, base_appearance=True) == expected
    assert proofread(expected, base_appearance=True) == expected
    assert proofread(draft, base_appearance=False) == draft


def test_preserve_words_and_format() -> None:
    unchanged = """*Касаюсь твоего лба.* Целую тебя в лоб.
Ты прижимаешься лбом к моему визору. У меня нет лба.
Я прямо в лоб спросил. Да-да-да! Ахаха, бля :3
«Упираюсь лбом в подушку» — цитата. `чуствую` https://example.com/пожалуста
> Чуствую, что ты шутишь.
"""
    assert proofread(unchanged, base_appearance=True) == unchanged
    assert (
        proofread(unchanged + "Чуствую! :3", base_appearance=True)
        == unchanged + "Чувствую! :3"
    )


def test_final_delivery_history_and_retry() -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        state = engine._user_states.get(42)
        state.roleplay_active = True
        sent = []

        async def deliver(reply: str) -> None:
            sent.append(reply)

        api.chat.return_value = "*Упираюсь лбом в твоё плечо.*\nНу ты и хитрец, бля :3"
        await engine.respond_and_deliver(42, "Улыбаюсь.", deliver)
        assert sent == [api.chat.return_value.replace("лбом", "визором")]
        assert state.history[-1].assistant_message == sent[0]
        assert api.chat.await_count == 1
        state.history[-1] = replace(state.history[-1], source_key="k")
        assert (
            await engine.revise_reply(42, "Машу рукой.", "", "", source_key="k")
            == sent[0]
        )
        api.chat.side_effect = [
            "*Поднимаю бровь.*\nАга, хитрец :)",
            "*Улыбаюсь.* Да, конечно.",
        ]
        result = await engine.respond(42, "Ну и как?")
        assert result == "*Улыбаюсь.*\nАга, хитрец :)"
        api.chat.side_effect = [
            "Ну здрасьте! Поднимаю бровь.\nАга, хитрец :3",
            "Улыбаюсь. Всё иначе.",
        ]
        assert (
            await engine.respond(42, "Мм?") == "Ну здрасьте! Улыбаюсь.\nАга, хитрец :3"
        )

    asyncio.run(run())


def test_figures_and_repetitions() -> None:
    turns = [
        ConversationTurn(
            "Запись от первого лица",
            "*Хмыкаю. Ухо дёрнулось. Хвост качнулся. Прищуриваюсь.*",
        )
    ] * 2
    hint = variation_hint(turns)
    for name in ("хмыканье", "движение ушей", "движение хвоста", "прищур"):
        assert name in hint
    assert "игровым жестом" in precision_context("Показал тебе видосы", turns)
    assert "игровым жестом" not in precision_context(
        "Показал тебе видосы", [replace(turns[0], context_closed=True)]
    )
    assert "шутку или сравнение" in precision_context("Это я образно", [])
    assert "только визор" not in precision_context("Привет", [], custom=True)
    evidence = RecallEvidence(42, "Помнишь ту игру?")
    assert (
        evidence.check("Нет, этого не было.\n\nНу ты даёшь :3")
        == "Не могу сейчас точно вспомнить этот момент.\n\nНу ты даёшь :3"
    )
    assert evidence.check("«Этого не было.»") == "«Этого не было.»"
    assert "сохранённому" in shared_context(
        "Опять прикол про маяк!", {"moment:1": "Шутка про маяк"}
    )
    assert not shared_context("Опять прикол про маяк!", {"moment:1": "Шутка про чай"})


def test_physically_possible_contact_and_items() -> None:
    scene = Scene()
    scene.observe("Я отхожу от тебя на три метра.")
    assert scene.conflict("Прижимаюсь визором к твоему лбу.", "")
    assert scene.conflict("Беру полотенце с тумбочки.", "")
    scene.observe("На полке лежит полотенце.")
    scene = Scene(scene.save())
    assert scene.conflict("Беру полотенце с тумбочки.", "")
    assert not scene.conflict("Беру полотенце с полки.", "")


def test_week_apart_multiple_scenes_and_addresses(tmp_path: Path) -> None:
    async def run() -> None:
        a = DialogueArchiveService(
            DialogueArchiveRepository(tmp_path), frozenset({42, 43}), tmp_path
        )
        now = 1780311600.0

        async def pair(i: int, u: str, b: str, scene: str, ago: int = 7) -> None:
            when = now - ago * 86400 + i * 60
            key = f"u{i}"
            await a.record(42, DialogueMessage(key, "user", u, when), 0)
            token = current_archive_message.set(key)
            try:
                with episode_delivery(42, scene * 32):
                    await a.record(
                        42, DialogueMessage(f"b{i}", "assistant", b, when + 1), 0
                    )
            finally:
                current_archive_message.reset(token)

        await pair(1, "Привет, искорка :3", "Искорка? Мне нравится это прозвище!", "a")
        await pair(2, "Вижу маяк.", "Я решил остаться у маяка.", "a")
        for i in range(3, 25):
            await pair(i, "Иду дальше.", "Смотрю на воду.", "a")
        await pair(25, "Наконец берег!", "Я передумал из-за тумана.", "a")
        await pair(26, "Захожу в кабинет.", "Включаю лампу.", "b", ago=1)
        a = DialogueArchiveService(
            DialogueArchiveRepository(tmp_path), frozenset({42, 43}), tmp_path
        )
        notes = await a.episode_context(42, "Помнишь прошлую сцену с маяком?", now=now)
        assert (
            "решил остаться" in notes and "передумал" in notes and "лампу" not in notes
        )
        assert "решил остаться" in await a.episode_context(
            42, "Помнишь сцену неделю назад с маяком?", now=now
        )
        assert "решил остаться" not in await a.episode_context(
            42, "Помнишь вчера сцену с маяком?", now=now
        )
        assert "не найден" in await a.episode_context(
            42, "Помнишь прошлую сцену про марсиан?", now=now
        )
        assert "Искорка" in await a.episode_context(
            42, "Напомни прошлую сцену про кличку", now=now
        )
        comparison = await a.episode_context(42, "Сравни две наши сцены RP", now=now)
        assert comparison.count("Отдельная сцена") == 2
        assert comparison.index("маяк") < comparison.index("лампу")
        assert not await a.episode_context(42, "Сравни две сцены из фильма", now=now)
        question = "Как ты, искорка?"
        state = UserState()
        assert (
            "не считай"
            in (await a.address_context(42, question, state, now=now)).lower()
        )
        state.relationship.affection = state.relationship.trust = 0.6
        hint = await a.address_context(42, question, state, now=now)
        assert "тепло" in hint and "маяк" not in hint and "берег" not in hint
        assert not await a.context(42, question)
        assert not await a.address_context(43, question, state, now=now)
        state.relationship.resentment = 0.4
        assert not await a.address_context(42, question, state, now=now)
        state.relationship.resentment = 0
        state.relationship.habits.teasing = False
        assert not await a.address_context(42, question, state, now=now)
        state.relationship.habits.teasing = True
        await a.delete_user(42)
        assert not await a.address_context(42, question, state, now=now)

    asyncio.run(run())
