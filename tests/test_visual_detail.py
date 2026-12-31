"""В запросе остаются оригинал, нумерация и ограниченные по размеру фрагменты."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image

from protogen_delta.services import visual_detail
from protogen_delta.services.deepseek import ImageInput, detailed_images, visual_content
from protogen_delta.services.visual_focus import visual_focus


def picture(size: tuple[int, int]) -> bytes:
    out = BytesIO()
    Image.new("RGBA", size, (0, 0, 0, 0)).save(out, "PNG")
    return out.getvalue()


def test_detail_only_for_specific_requests() -> None:
    single = ImageInput(picture((800, 1550)), "image/png", "фотографию", "high")
    for images, text in [
        ((single,), "Как тебе?"),
        ((single, single), "Сравни детали."),
        ((ImageInput(single.data, "image/png", "стикер"),), "Прочти надпись."),
        ((ImageInput(single.data, "image/png", detail="low"),), "Прочти надпись."),
    ]:
        assert asyncio.run(detailed_images(text, images)) == images
    result = asyncio.run(detailed_images("Рассмотри внимательно", (single,)))
    assert len(result) == 3 and result[0] == single
    packed = visual_content("вопрос", result)
    assert packed[0]["text"] == "вопрос"
    assert "сверху" in packed[3]["text"] and "снизу" in packed[5]["text"]
    assert all(packed[i]["image_url"]["detail"] == "high" for i in [2, 4, 6])
    with Image.open(BytesIO(result[1].data)) as crop:
        assert crop.getpixel((0, 0)) == (255, 255, 255)


def test_limited_regions(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not visual_detail.detail_views(b"invalid")
    assert not visual_detail.detail_views(picture((240, 200)))
    assert not visual_detail.detail_views(picture((4000, 3100)))
    assert not visual_detail.detail_views(b"x" * (21 * 1024 * 1024))
    assert len(visual_detail.detail_views(picture((2100, 1800)))) == 4
    wide = picture((1800, 650))
    assert len(visual_detail.detail_views(wide)) == 2
    monkeypatch.setattr(visual_detail, "_MAX_EXTRA", 10)
    assert not visual_detail.detail_views(wide)


def test_focus_number_is_sent_with_pixels() -> None:
    original = ImageInput(picture((600, 750)), "image/png")
    crops = visual_focus(
        (original, original),
        [None, {}, {"image_index": 2, "box": [0.1, 0.2, 0.8, 0.7]}],
    )
    assert len(crops) == 1
    content = visual_content("Проверь", (original, original, *crops))
    assert "исходного изображения 2" in content[-2]["text"]
    assert content[-1]["image_url"] == crops[0].image_url()
    with Image.open(BytesIO(crops[0].data)) as crop:
        assert crop.getpixel((0, 0)) == (255, 255, 255)


def test_precision_in_real_photo_context_only() -> None:
    from test_response_engine import _create_engine

    from protogen_delta.services.visual_reply_context import VISUAL_PRECISION

    async def run() -> None:
        engine, _, model, *_ = _create_engine()
        model.chat.return_value = "Смотрю."
        photo = ImageInput(picture((300, 240)), "image/png")
        for images in ((photo,), ()):
            await engine.respond(42, "Как тебе?", images=images)
            prompt = model.chat.await_args.kwargs["system_prompt"]
            assert prompt.count(VISUAL_PRECISION) == len(images)

    asyncio.run(run())
