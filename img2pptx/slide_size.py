"""Parse explicit output dimensions independently of the source canvas."""
from __future__ import annotations

import math
import re
from decimal import Decimal

from .config import get_settings

_UNITS = {"in": 1, "英寸": 1, "cm": 2.54, "厘米": 2.54, "mm": 25.4, "毫米": 25.4,
          "px": 96, "像素": 96}
_UNIT = "|".join(_UNITS)
_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
_PAIR = (
    rf"(?P<width>{_NUMBER})\s*(?P<width_unit>{_UNIT})?\s*[x×*]\s*"
    rf"(?P<height>{_NUMBER})\s*(?P<height_unit>{_UNIT})?"
)
_SIZE = re.compile(_PAIR, re.I)
_RESIZE_PREFIX = (
    r"(?:(?:请\s*)?(?:把|将)?\s*(?:强制\s*)?(?:(?:设置|调整|指定|输出|导出)\s*)?"
    r"(?:pptx|powerpoint|幻灯片|页面|画布|输出|导出)\s*(?:的)?\s*(?:页面|画布)?\s*"
    r"(?:尺寸|大小|宽高|长宽)?\s*(?:强制\s*)?(?:修改|改|设置|设|调整|指定)?\s*(?:为|成|到)?\s*[:：]?\s*"
    r"|(?:resize|set)\s+(?:the\s+)?(?:pptx|powerpoint|slide|page|canvas)\s*(?:size)?\s*(?:to)?\s*[:：]?\s*)?"
)
_RESIZE = re.compile(rf"{_RESIZE_PREFIX}{_PAIR}\s*[。.!]?", re.I)
_RESIZE_AXES = re.compile(
    rf"{_RESIZE_PREFIX}(?:页宽|宽度|宽)\s*(?:设置为|设为|为|[:：])?\s*"
    rf"(?P<width>{_NUMBER})\s*(?P<width_unit>{_UNIT})?\s*[,，、和]\s*"
    rf"(?:页高|高度|高)\s*(?:设置为|设为|为|[:：])?\s*"
    rf"(?P<height>{_NUMBER})\s*(?P<height_unit>{_UNIT})?\s*[。.!]?",
    re.I,
)
_EXAMPLE = "请提供 PPTX 的宽 × 高及单位，例如 297x210mm、29.7x21cm 或 10x7.5in"


def validate_slide_size(size: dict, min_in: float, max_in: float) -> tuple[float, float]:
    if not isinstance(size, dict) or set(size) != {"width_in", "height_in"}:
        raise ValueError("canvas.slide_size 需要同时提供 width_in 和 height_in")
    min_in, max_in = max(1.0, min_in), min(56.0, max_in)
    width, height = size["width_in"], size["height_in"]
    if any(
        type(value) not in (int, float) or not min_in <= value <= max_in or not math.isfinite(value)
        for value in (width, height)
    ):
        raise ValueError(f"PPTX 宽、高均须为 {min_in:g}–{max_in:g} 英寸之间的有限数值")
    return float(width), float(height)


def _size_from_match(match: re.Match) -> dict:
    width_unit = match["width_unit"] or match["height_unit"]
    height_unit = match["height_unit"] or width_unit
    if width_unit is None:
        raise ValueError(_EXAMPLE)
    if max(len(match["width"]), len(match["height"])) > 32:
        raise ValueError(_EXAMPLE)
    size = {
        "width_in": float(Decimal(match["width"]) / Decimal(str(_UNITS[width_unit.lower()]))),
        "height_in": float(Decimal(match["height"]) / Decimal(str(_UNITS[height_unit.lower()]))),
    }
    settings = get_settings()
    validate_slide_size(size, settings.min_slide_in, settings.max_slide_in)
    return size


def parse_slide_size(value: str | None) -> dict | None:
    if value is None:
        return None
    match = _SIZE.fullmatch(value.strip()) if isinstance(value, str) else None
    if match is None:
        raise ValueError(_EXAMPLE)
    return _size_from_match(match)


def slide_size_from_instruction(instruction: str) -> dict | None:
    match = _RESIZE.fullmatch(instruction) or _RESIZE_AXES.fullmatch(instruction)
    return _size_from_match(match) if match else None


def with_slide_size(spec: dict, size: dict | None) -> dict:
    if size is None:
        return spec
    return {**spec, "canvas": {**spec["canvas"], "slide_size": size}}
