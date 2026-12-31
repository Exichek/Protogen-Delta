"""Фрагменты для разборчивости. Оригинал остаётся в том же запросе один раз."""

import re
from io import BytesIO

from PIL import Image, ImageOps

_DETAIL = re.compile(
    r"\b(?:проч[ие]т\w*|прочти|разбер\w*|рассмотр\w*|разгляд\w*|приблиз\w*|"
    r"опиши|сравни|сверь|различ\w*|детал\w*|мелк\w*|подробн\w*|"
    r"надпис\w*|написан\w*|скрин\w*|номер\w*|цифр\w*|символ\w*|текст\w*|код\w*|"
    r"какого цвета|что видно|что надето|ocr|read|zoom)\b",
    re.I,
)
_MAX_EXTRA = 5 * 1024 * 1024


def detail_requested(query: str) -> bool:
    return bool(_DETAIL.search(query))


def _regions(width: int, height: int) -> list[tuple[str, tuple[int, int, int, int]]]:
    w, h = width, height
    if w * h < 2_000_000 and (
        min(w, h) < 350 or max(w, h) < 720 or max(w, h) / min(w, h) < 1.4
    ):
        return []
    # Перекрытие сохраняет слова и контуры, попавшие на стык двух областей.
    xs = [("слева", 0, w * 56 // 100), ("справа", w * 44 // 100, w)]
    ys = [("сверху", 0, h * 56 // 100), ("снизу", h * 44 // 100, h)]
    if w * h >= 3_600_000 and max(w, h) / min(w, h) < 2:
        return [
            (y + " " + x, (left, top, right, bottom))
            for y, top, bottom in ys
            for x, left, right in xs
        ]
    if w > h:
        return [(x, (left, 0, right, h)) for x, left, right in xs]
    return [(y, (0, top, w, bottom)) for y, top, bottom in ys]


def detail_views(data: bytes) -> list[tuple[str, bytes]]:
    """Ограничить декодирование и общий объём. Сбой не мешает передаче целого кадра."""
    if len(data) > 20 * 1024 * 1024:
        return []
    try:
        with Image.open(BytesIO(data)) as source:
            if (
                source.format not in {"JPEG", "PNG", "WEBP"}
                or source.width * source.height > 12_000_000
                or getattr(source, "is_animated", False)
                or not _regions(*source.size)
            ):
                return []
            frame = ImageOps.exif_transpose(source)
            views = []
            remaining = _MAX_EXTRA
            for label, box in _regions(*frame.size):
                tile = frame.crop(box)
                tile.thumbnail((1728, 1728), Image.Resampling.LANCZOS)
                if "A" in tile.getbands() or "transparency" in tile.info:
                    rgba = tile.convert("RGBA")
                    tile = Image.new("RGB", tile.size, "white")
                    tile.paste(rgba, mask=rgba)
                out = BytesIO()
                tile.convert("RGB").save(out, "JPEG", quality=94, subsampling=0)
                remaining -= out.tell()
                if remaining < 0:
                    return []
                views.append((label, out.getvalue()))
            return views
    except OSError, ValueError, SyntaxError, Image.DecompressionBombError:
        return []
