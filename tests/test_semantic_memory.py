"""Проверки смыслового поиска и естественных отсылок без сети и платных вызовов."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
import pytest
from test_response_engine import TEST_USER_ID, _create_engine

from protogen_delta.core.reply_capture import ReplySource, current_reply_sources
from protogen_delta.core.shared_memories import shared_context
from protogen_delta.core.speech_style import familiar_words
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.semantic_memory import (
    DIRECTORY,
    FILES,
    SemanticMemory,
    Vector,
    _Encoder,
    eligible_query,
    filename,
    verified,
)

QUERY = "Удалось ли восстановить потерянные фотографии?"
PHOTO = "Весь вечер пытался вернуть удалённые снимки"
DOG = "Мой пёс боится грозы, прячется под кровать"


def fake_model(folder: Path) -> SemanticMemory:
    def encode(texts: list[str], *, passage: bool = False) -> Vector:
        return np.asarray(
            [[1, 0] if "снимки" in text or text == QUERY else [0, 1] for text in texts],
            dtype=np.float32,
        )

    model = SemanticMemory(folder)
    encoder = Mock()
    encoder.encode.side_effect = encode
    model._encoder = encoder
    return model


def test_gate_and_local_assets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert not eligible_query("Привет!")
    assert not eligible_query("Ты перепутал потерянные фотографии")
    assert eligible_query(QUERY)
    monkeypatch.delenv("HF_HOME", raising=False)
    assert SemanticMemory.installed() is None
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    assert SemanticMemory.installed() is None
    root = tmp_path / DIRECTORY
    root.mkdir()
    for path, digest in FILES.items():
        dest = root / filename(path)
        dest.write_text("test", encoding="utf-8")
        assert not verified(dest, digest)
    assert SemanticMemory.installed() is None
    with patch("protogen_delta.services.semantic_memory._Encoder") as factory:
        loaded = SemanticMemory.installed()
        assert loaded is not None and loaded._encoder is factory.return_value
        factory.assert_called_once_with(root)
    service = SemanticMemory(root)
    assert asyncio.run(service.best(1, QUERY, [PHOTO])) is None
    assert service._disabled


def test_mask_and_normalization(tmp_path: Path) -> None:
    ort, tokens = Mock(), Mock()
    ort.InferenceSession.return_value.run.return_value = [
        np.asarray([[[3.0, 4.0], [90.0, 5.0]]])
    ]
    batch = tokens.Tokenizer.from_file.return_value.encode_batch
    batch.return_value = [Mock(attention_mask=[1, 0], ids=[3, 1])]
    module = "protogen_delta.services.semantic_memory"
    with (
        patch(module + ".verified", return_value=True),
        patch(module + ".import_module", side_effect=[ort, tokens]),
    ):
        encoder = _Encoder(tmp_path)
        assert np.allclose(encoder.encode([PHOTO]), [[0.6, 0.8]])
        batch.assert_called_once_with(["query: " + PHOTO])
        encoder.encode([PHOTO], passage=True)
        batch.assert_called_with(["passage: " + PHOTO])


def test_margin_owner_and_deletion(tmp_path: Path) -> None:
    async def run() -> None:
        semantic = fake_model(tmp_path)
        assert await semantic.best(1, QUERY, []) is None
        assert await semantic.best(1, QUERY, [DOG]) is None
        assert await semantic.best(1, QUERY, [DOG, PHOTO]) == 1
        assert await semantic.best(1, QUERY, [PHOTO, PHOTO + " вчера"]) is None
        assert await semantic.best(2, QUERY, [PHOTO]) == 0
        assert {k[0] for k in semantic._cache} == {1, 2}
        await semantic.forget(1)
        assert {k[0] for k in semantic._cache} == {2}
        with semantic._lock:
            assert await semantic.best(2, QUERY, [PHOTO]) is None
        with patch.object(semantic, "_best", side_effect=TimeoutError):
            assert await semantic.best(2, QUERY, [PHOTO]) is None
        assert not semantic._disabled

    asyncio.run(run())


def test_legacy_and_deleted_episodes_are_not_candidates(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        memory = MemoryService(repo, semantic=fake_model(tmp_path))
        await repo.remember(7, "topic", PHOTO, 1)
        await repo.remember(7, "grievance", "обидные снимки", 1, ordinary=True)
        await repo.remember(8, "topic", PHOTO, 2, ordinary=True)
        await repo.remember(7, "topic", DOG, 3, ordinary=True)
        assert not await memory.context(7, QUERY, ordinary=True)
        await memory.note_message(
            7, PHOTO, ordinary=True, insult_type="none", mood="neutral"
        )
        context = await memory.context(7, QUERY, ordinary=True)
        assert (
            PHOTO in str(context)
            and DOG not in str(context)
            and "по смыслу" in str(context)
        )
        await repo.forget_sources(7, (PHOTO,))
        assert not await memory.context(7, QUERY, ordinary=True)
        assert PHOTO in str(await memory.context(8, QUERY, ordinary=True))
        await memory.delete_user(8)
        assert not await memory.context(8, QUERY, ordinary=True)

    asyncio.run(run())


def test_hidden_notes_never_return_by_similarity(tmp_path: Path) -> None:
    async def run() -> None:
        repo = DeltaNotesRepository(tmp_path)
        notes = DeltaNotesService(repo, semantic=fake_model(tmp_path))
        note = await repo.save(7, "Вчера", PHOTO, "conversation", "", 12, 0)
        assert not await notes.context(7, QUERY)
        assert PHOTO in await notes.context(7, QUERY, ordinary=True)
        assert not await notes.context(9, QUERY, ordinary=True)
        await repo.set_hidden(7, note.id, True)
        assert not await notes.context(7, QUERY, ordinary=True)
        await repo.set_hidden(7, note.id, False)

        async def hide(*args: object) -> int:
            await repo.set_hidden(7, note.id, True)
            return 0

        assert notes.semantic is not None
        with patch.object(notes.semantic, "best", new=AsyncMock(side_effect=hide)):
            assert not await notes.context(7, QUERY, ordinary=True)

    asyncio.run(run())


def test_joke_needs_details_and_timing() -> None:
    values = {"joke": "Чайник в космосе"}
    assert "Чайник" in shared_context("Опять чайник улетел в космос", values)
    for query in [
        "Включил чайник",
        "Мне плохо, чайник в космосе",
        "«Чайник в космосе»",
        "Хватит про чайник в космосе",
    ]:
        assert "Чайник" not in shared_context(query, values)
    prior = ["воть и я", "воть так", "воть оно", "дома", "привет"]
    assert "воть" in familiar_words("Как погодка?", prior, [])
    for query in ["воть", "серьёзно, послушай", "мне грустно"]:
        assert not familiar_words(query, prior, [])
    assert not familiar_words("что нового?", prior, ["воть"])
    assert not familiar_words("что нового?", ["воть так"] * 6, [])
    assert not familiar_words(
        "что нового?", ["«воть»", "воть 1", "воть 2", "вчера", "сегодня"], []
    )


def test_real_reply_path_and_style_opt_out(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        repo = MemoriesRepository(tmp_path)
        memory = MemoryService(repo, semantic=fake_model(tmp_path))
        engine._memory = memory
        for message in [PHOTO, DOG, "воть и я", "воть оно", "воть так"]:
            await engine.respond(TEST_USER_ID, message)
        token = current_reply_sources.set(
            (ReplySource("Это переслали", "Это переслали", False, False),)
        )
        try:
            await engine.respond(TEST_USER_ID, "Это переслали")
        finally:
            current_reply_sources.reset(token)
        assert len(await repo.ordinary(TEST_USER_ID)) == 5
        await engine.respond(TEST_USER_ID, QUERY)
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert "сходство по смыслу" in prompt
        assert "говорит «воть»" in prompt
        await engine.respond(TEST_USER_ID, "Не копируй мою речь")
        await engine.respond(TEST_USER_ID, "Пойдём гулять?")
        prompt = api.chat.await_args.kwargs["system_prompt"]
        assert "говорит «воть»" not in prompt and "не копировать" in prompt

    asyncio.run(run())


def test_generic_requests_do_not_pull_a_thematic_guess() -> None:
    assert not eligible_query("Нужен хороший рецепт мороженого")
    assert not eligible_query("Составь план поездки в горы")
    assert eligible_query("Напомни, какой рецепт мы тогда обсуждали?")
    assert eligible_query("Подскажи, как зовут моего любимого пса?")


def test_common_stems_do_not_resurface_unrelated_episodes(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        await repo.remember(
            1, "topic", "В субботу иду на концерт любимой группы", 1, ordinary=True
        )
        await repo.remember(
            1,
            "topic",
            "Ночью опять не мог уснуть из-за шума у соседей",
            2,
            ordinary=True,
        )
        for semantic in [None, fake_model(tmp_path)]:
            memory = MemoryService(repo, semantic=semantic)
            for question in (
                "Есть идеи для рисунка?",
                "Что я теперь могу испечь без духовки?",
            ):
                assert not await memory.context(1, question, ordinary=True)
            assert "концерт" in str(
                await memory.context(1, "На какой концерт я иду?", ordinary=True)
            )
            assert "уснуть" in str(
                await memory.context(
                    1, "Напомни, что я говорил про соседей?", ordinary=True
                )
            )
        await repo.remember(1, "topic", "Собираю новый ПК", 3, ordinary=True)
        assert await repo.search(1, "ПК", ordinary=True)

    asyncio.run(run())


@pytest.mark.parametrize(
    ("question", "irrelevant"),
    [
        ("Как зовут моего попугая?", "Моего кота зовут Пончик"),
        ("Как зовут мою собаку?", "У пса аллергия на молоко"),
        ("Как зовут мою собаку?", "У друга пёс Рекс, тоже любит гулять"),
        ("Какой у меня любимый чай?", "Мой любимый кофе — капучино"),
        ("Когда мы поедем в Японию?", "Завтра поедем в Казань на поезде"),
        ("Что в ящике 9?", "В ящике 8 лежит блокнот"),
        ("Что хотели посмотреть на сб?", "В пятницу хотели посмотреть фильм"),
    ],
)
def test_wrong_subject_cannot_win_by_similarity(
    question: str, irrelevant: str, tmp_path: Path
) -> None:
    from protogen_delta.core.semantic_match import association, same_subject

    assert not same_subject(question, irrelevant)
    assert association(question, [irrelevant], [0.99]) is None

    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        await repo.remember(1, "topic", irrelevant, 100, ordinary=True)
        service = MemoryService(repo, semantic=fake_model(tmp_path))
        assert not await service.context(1, question, ordinary=True)
        notes = DeltaNotesRepository(tmp_path)
        await notes.save(1, "Вчера", irrelevant, "conversation", "", 12, 0)
        assert not await DeltaNotesService(notes, semantic=service.semantic).context(
            1, question, ordinary=True
        )

    asyncio.run(run())


def test_topic_break_and_close_scores() -> None:
    from protogen_delta.core.semantic_match import association, same_subject

    assert same_subject("Как зовут моего пса?", "Мою собаку зовут Лайма")
    assert same_subject("Как зовут моего кота? :3", "Мой кот Тимофей")
    assert not eligible_query("Помнишь нашу прошлую сцену?")
    assert not eligible_query("Мне грустно, никаких подколов")
    assert not eligible_query("Не напоминай мне про неудачный поход")
    docs = ["У костра на даче мы пели песни", "У костра у озера было очень тихо"]
    query = "А что тогда было у костра?"
    assert association(query, docs, [0.84, 0.835]) is None
    assert association(query, docs, [0.84, 0.835], "Я про дачу") == 0
    assert association(query, docs, [0.71, 0.69], "Я про дачу") is None
    assert association("А ты как сейчас?", docs, [0.99, 0.5]) is None


def test_recalled_episode_respects_correction_and_cancellation(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        service = MemoryService(repo, semantic=fake_model(tmp_path))
        original = PHOTO + " в среду"
        await repo.remember(1, "topic", original, 100, ordinary=True)
        await repo.remember(1, "topic", "Не в среду, а в четверг", 102, ordinary=True)
        context = await service.context(1, QUERY, ordinary=True)
        assert "в четверг" in str(context) and "Поправка" in str(context)
        assert not await service.context(1, QUERY, ordinary=True, char_limit=260)
        assert not await service.context(1, QUERY, ordinary=True, trace_changes=False)
        await repo.remember(1, "topic", "Отмена", 103, ordinary=True)
        assert not await service.context(1, QUERY, ordinary=True)

    asyncio.run(run())


def test_no_repeat_and_no_retrieval_after_removal(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        semantic = fake_model(tmp_path)
        service = MemoryService(repo, semantic=semantic)
        await repo.remember(1, "topic", PHOTO, 100, ordinary=True)
        assert not await service.context(
            1, QUERY, ordinary=True, recent_replies=(PHOTO,)
        )
        assert not await service.context(1, QUERY, ordinary=True, allow_semantic=False)

        async def remove(*args: object, **kwargs: object) -> int:
            await repo.forget_sources(1, (PHOTO,))
            return 0

        with patch.object(semantic, "best", side_effect=remove):
            assert not await service.context(1, QUERY, ordinary=True)

    asyncio.run(run())


def test_decline_skips_automatic_lexical_and_vector_recall(tmp_path: Path) -> None:
    from protogen_delta.repositories.dialogue_archive import (
        DialogueArchiveRepository,
        DialogueMessage,
    )
    from protogen_delta.services.dialogue_archive import DialogueArchiveService

    async def run() -> None:
        repo = MemoriesRepository(tmp_path)
        notes = DeltaNotesRepository(tmp_path)
        archive = DialogueArchiveService(
            DialogueArchiveRepository(tmp_path), frozenset({1}), tmp_path
        )
        model = fake_model(tmp_path)
        await archive.record(1, DialogueMessage("a", "user", PHOTO, 100), 0)
        await repo.remember(1, "topic", PHOTO, 100, ordinary=True)
        await notes.save(1, "Снимки", PHOTO, "conversation", "", 12, 0)
        question = "Не напоминай мне про удалённые снимки"
        service = MemoryService(repo, semantic=model)
        assert not await service.context(1, question, ordinary=True)
        assert not await archive.context(1, question)
        assert not await DeltaNotesService(notes, semantic=model).context(
            1, question, ordinary=True
        )
        assert not model._cache
        assert PHOTO in str(await service.context(1, QUERY, ordinary=True))

    asyncio.run(run())


def test_weekday_is_a_constraint_on_semantic_recall() -> None:
    from protogen_delta.core.semantic_match import association, expand_weekdays

    assert expand_weekdays("На ПТ и в сб") == "На пятницу и в субботу"
    assert expand_weekdays("Ср. значение") == "Ср. значение"
    query = "А что в пт собирались глянуть?"
    assert association(query, ["Мы собрались смотреть кино"], [0.98]) is None
    assert (
        association(
            query, ["В субботу смотрим кино", "В пятницу посмотрим фильм"], [0.94, 0.85]
        )
        == 1
    )


def test_irregular_plural_disambiguates_without_lowering_threshold() -> None:
    from protogen_delta.core.semantic_match import association

    docs = ["Я отложил кисточки для акварели", PHOTO]
    assert association(QUERY, docs, [0.838, 0.862]) == 1
    assert association(QUERY, docs, [0.845, 0.844]) is None


def test_scene_without_match_does_not_import_recent_episodes(tmp_path: Path) -> None:
    async def run() -> None:
        engine, _, api, *_ = _create_engine()
        repo = MemoriesRepository(tmp_path)
        model = fake_model(tmp_path)
        service = MemoryService(repo, semantic=model)
        engine._memory = service
        await repo.remember(TEST_USER_ID, "topic", PHOTO, 100, ordinary=True)
        engine._user_states.get(TEST_USER_ID).roleplay_active = True
        api.chat.return_value = "Смотри, как светится вода."
        await engine.respond(
            TEST_USER_ID, "*Иду вдоль берега, любуюсь закатом* Как красиво тут!"
        )
        assert PHOTO not in api.chat.await_args.kwargs["system_prompt"]
        assert not model._cache
        assert PHOTO in str(
            await service.context(TEST_USER_ID, "Помнишь снимки?", allow_recent=False)
        )

    asyncio.run(run())
