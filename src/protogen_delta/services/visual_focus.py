"""До двух ограниченных фрагментов выбранного персонажа для второго прохода."""

import math
from collections.abc import Sequence
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from protogen_delta.services.deepseek import ImageInput


def visual_focus(images: Sequence[ImageInput], boxes: object) -> tuple[ImageInput, ...]:
    if not isinstance(boxes, list):
        return ()
    crops = []
    for item in boxes[:2]:
        if not isinstance(item, dict):
            continue
        index = item.get("image_index")
        box = item.get("box")
        if type(index) is not int or not 1 <= index <= len(images):
            continue
        if not isinstance(box, list) or len(box) != 4:
            continue
        if any(
            type(x) not in (int, float) or not math.isfinite(x) or not 0 <= x <= 1
            for x in box
        ):
            continue
        x0, y0, x1, y1 = box
        if x1 <= x0 or y1 <= y0 or (x1 - x0) * (y1 - y0) > 0.75:
            continue
        original = images[index - 1]
        if len(original.data) > 20 * 1024 * 1024:
            continue
        try:
            with Image.open(BytesIO(original.data)) as source:
                if source.width * source.height > 40_000_000:
                    continue
                source.load()
                oriented = ImageOps.exif_transpose(source)
                left, top, right, bottom = (
                    int(x0 * oriented.width),
                    int(y0 * oriented.height),
                    int(x1 * oriented.width),
                    int(y1 * oriented.height),
                )
                if right - left < 24 or bottom - top < 24:
                    continue
                crop = oriented.crop((left, top, right, bottom)).convert("RGB")
                crop.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                out = BytesIO()
                crop.save(out, "JPEG", quality=92)
                crops.append(
                    ImageInput(
                        out.getvalue(),
                        "image/jpeg",
                        f"Фрагмент исходного изображения {index}; тот же персонаж, не новый участник",
                        detail="high",
                    )
                )
        except (
            OSError,
            ValueError,
            UnidentifiedImageError,
            Image.DecompressionBombError,
        ):
            continue
    return tuple(crops)
