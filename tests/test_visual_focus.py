"""Фрагменты сохраняют связь с исходным кадром и ограничивают размер."""

from io import BytesIO

from PIL import Image

from protogen_delta.services.deepseek import ImageInput
from protogen_delta.services.visual_focus import visual_focus


def test_two_bounded_fragments_and_bad_coordinates() -> None:
    data = BytesIO()
    Image.new("RGB", (800, 600), (140, 0, 180)).save(data, "PNG")
    original = ImageInput(data.getvalue(), "image/png")
    crops = visual_focus(
        (original,),
        [
            {"image_index": 1, "box": [0.1, 0.1, 0.5, 0.5]},
            {"image_index": 1, "box": [0.5, 0.1, 0.9, 0.5]},
            {"image_index": 1, "box": [0, 0, 0.4, 0.4]},
        ],
    )
    assert len(crops) == 2
    for crop in crops:
        assert crop.detail == "high"
        assert crop.image_url()["detail"] == "high"
        assert "исходного изображения 1" in crop.label
        with Image.open(BytesIO(crop.data)) as image:
            assert image.size == (320, 240)
    for box in (
        [0, 0, 1, 1],
        [0, 0, float("nan"), 0.5],
        [-1, 0, 0.5, 0.5],
        [0.5, 0.5, 0.1, 0.1],
        [True, 0, 0.5, 0.5],
    ):
        assert not visual_focus((original,), [{"image_index": 1, "box": box}])
    assert not visual_focus((original,), [{"image_index": 2, "box": [0, 0, 0.5, 0.5]}])
    assert original.image_url() == {"url": original.data_url()}


def test_invalid_focus_data_keeps_original_available() -> None:
    original = ImageInput(b"invalid", "image/png")
    boxes: object
    for boxes in (
        None,
        "text",
        {},
        [None],
        [{"image_index": True, "box": [0, 0, 0.5, 0.5]}],
    ):
        assert visual_focus((original,), boxes) == ()
    assert (
        visual_focus((original,), [{"image_index": 1, "box": [0, 0, 0.5, 0.5]}]) == ()
    )
