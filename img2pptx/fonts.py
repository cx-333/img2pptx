"""字体度量与 auto_fit（含 B1：5% 宽度余量 + 10pt 下限）。

交付字体写进 pptx；本地度量优先用系统真实字体，缺失时退化为
CJK/ASCII 宽度启发式，保证跨平台不崩。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Tuple

from .config import get_settings

# 交付字体 → 常见字体文件名（Windows 优先，其次 Linux 开源替身）
FONT_FILES = {
    "微软雅黑": ["msyh.ttc", "msyh.ttf"],
    "microsoft yahei": ["msyh.ttc", "msyh.ttf"],
    "microsoft yahei ui": ["msyh.ttc", "msyh.ttf"],
    "黑体": ["simhei.ttf"],
    "simhei": ["simhei.ttf"],
    "宋体": ["simsun.ttc", "simsun.ttf"],
    "simsun": ["simsun.ttc", "simsun.ttf"],
    "arial": ["arial.ttf", "LiberationSans-Regular.ttf"],
    "calibri": ["calibri.ttf", "Carlito-Regular.ttf"],
    "times new roman": ["times.ttf", "LiberationSerif-Regular.ttf"],
    "noto sans sc": ["NotoSansCJK-Regular.ttc", "NotoSansSC-Regular.otf"],
    "noto serif sc": ["NotoSerifCJK-Regular.ttc", "NotoSerifSC-Regular.otf"],
}

FONT_DIRS = [
    Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
    Path.home() / ".fonts",
    Path.home() / "Library/Fonts",
]

_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_@.\-+/:%#]+|\s+|.", re.S)


@lru_cache(maxsize=128)
def find_font_file(family: str) -> Optional[str]:
    if not family:
        return None
    key = family.strip().lower()
    candidates = list(FONT_FILES.get(key, [])) + list(FONT_FILES.get(family.strip(), []))
    for directory in FONT_DIRS:
        if not directory.exists():
            continue
        for name in candidates:
            direct = directory / name
            if direct.exists():
                return str(direct)
        # Linux 字体目录是嵌套的，做一次浅层递归匹配
        for name in candidates:
            for hit in directory.rglob(name):
                return str(hit)
    for directory in FONT_DIRS:
        if directory.exists():
            for hit in directory.rglob(f"{family}*.tt[fc]"):
                return str(hit)
    return None


@lru_cache(maxsize=256)
def _load_font(path: str, size_px: int):
    from PIL import ImageFont

    try:
        return ImageFont.truetype(path, size_px)
    except Exception:
        try:
            return ImageFont.truetype(path, size_px, index=0)
        except Exception:
            return None


_BOLD_VARIANTS = {
    "msyh.ttc": "msyhbd.ttc",
    "msyh.ttf": "msyhbd.ttf",
    "arial.ttf": "arialbd.ttf",
    "calibri.ttf": "calibrib.ttf",
    "times.ttf": "timesbd.ttf",
    "LiberationSans-Regular.ttf": "LiberationSans-Bold.ttf",
    "LiberationSerif-Regular.ttf": "LiberationSerif-Bold.ttf",
    "NotoSansCJK-Regular.ttc": "NotoSansCJK-Bold.ttc",
    "NotoSansSC-Regular.otf": "NotoSansSC-Bold.otf",
    "NotoSerifCJK-Regular.ttc": "NotoSerifCJK-Bold.ttc",
}


@lru_cache(maxsize=128)
def _bold_font_file(path: str) -> str:
    p = Path(path)
    alt = _BOLD_VARIANTS.get(p.name)
    if alt:
        candidate = p.parent / alt
        if candidate.exists():
            return str(candidate)
    for name in (f"{p.stem}-Bold{p.suffix}", f"{p.stem.replace('Regular', 'Bold')}{p.suffix}"):
        candidate = p.parent / name
        if candidate.exists():
            return str(candidate)
    return path


def measure_width_px(text: str, size_pt: float, family: str, bold: bool = False) -> float:
    """返回文字在给定字号下的像素宽度（96 DPI）。"""
    if not text:
        return 0.0
    size_px = max(1, int(round(size_pt * 96.0 / 72.0)))
    path = find_font_file(family)
    if path and bold:
        path = _bold_font_file(path)
    font = _load_font(path, size_px) if path else None
    if font is not None:
        try:
            return float(font.getlength(text))
        except AttributeError:
            try:
                return float(font.getsize(text)[0])
            except Exception:
                pass
    return _heuristic_width_px(text, size_pt, bold)


def _heuristic_width_px(text: str, size_pt: float, bold: bool = False) -> float:
    em = size_pt * 96.0 / 72.0
    width = 0.0
    for ch in text:
        if _CJK_RE.match(ch):
            width += em
        elif ch == " ":
            width += em * 0.30
        elif ch in "iljI.,;:'!|":
            width += em * 0.28
        elif ch.isupper() or ch.isdigit():
            width += em * 0.62
        else:
            width += em * 0.52
    return width * (1.04 if bold else 1.0)


def tokenize(text: str) -> List[str]:
    return [t for t in _TOKEN_RE.findall(text) if t]


def wrap_text(
    text: str,
    size_pt: float,
    family: str,
    bold: bool,
    max_width_px: float,
    *,
    vertical: bool = False,
) -> List[str]:
    """贪心换行：ASCII 词不拆、CJK 逐字可断；保留显式换行。"""
    lines: List[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for token in tokenize(paragraph):
            if token.isspace():
                if not current:
                    continue
                if measure_width_px(current + " ", size_pt, family, bold) <= max_width_px:
                    current += " "
                else:
                    lines.append(current)
                    current = ""
                continue
            candidate = current + token
            if measure_width_px(candidate, size_pt, family, bold) <= max_width_px or not current:
                if measure_width_px(candidate, size_pt, family, bold) > max_width_px and not current:
                    # 单 token 超宽：逐字符硬断
                    chunk = ""
                    for ch in token:
                        if measure_width_px(chunk + ch, size_pt, family, bold) > max_width_px and chunk:
                            lines.append(chunk)
                            chunk = ch
                        else:
                            chunk += ch
                    current = chunk
                else:
                    current = candidate
            else:
                lines.append(current.rstrip())
                current = token.lstrip() if token.isspace() else token
        if current or not lines:
            lines.append(current.rstrip())
    return lines or [""]


@dataclass
class FitResult:
    size_pt: float
    lines: List[str]
    overflow: bool
    requested_pt: float
    reason: str = ""

    @property
    def line_count(self) -> int:
        return len(self.lines)


DEFAULT_INSETS_IN = (0.05, 0.05, 0.03, 0.03)  # left, right, top, bottom

# 上下标由渲染器自动缩小，宽度按缩放后字号估算
_SCRIPT_FACTOR = 0.65


def runs_width_px(runs: List[dict], size_pt: float, family: str, bold: bool = False) -> float:
    """按 runs 的实际样式（上下标缩放）估算一行宽度（96 DPI 像素）。"""
    total = 0.0
    for run in runs:
        text = str(run.get("text", ""))
        if not text:
            continue
        run_pt = size_pt * (
            _SCRIPT_FACTOR if run.get("baseline") in ("subscript", "superscript") else 1.0
        )
        total += measure_width_px(text, run_pt, family, bold or bool(run.get("bold", False)))
    return total


def split_runs_into_lines(runs: List[dict]) -> List[List[dict]]:
    """run 文本中的显式 \n 视为硬换行。"""
    lines: List[List[dict]] = [[]]
    for run in runs:
        parts = str(run.get("text", "")).split("\n")
        for i, part in enumerate(parts):
            if i:
                lines.append([])
            if part:
                piece = dict(run)
                piece["text"] = part
                lines[-1].append(piece)
    return [line for line in lines if line] or [[]]


def fit_text(
    text: str,
    box_w_in: float,
    box_h_in: float,
    family: str = "微软雅黑",
    requested_pt: float = 14.0,
    *,
    min_pt: Optional[float] = None,
    width_margin: Optional[float] = None,
    bold: bool = False,
    vertical: bool = False,
    insets_in: Tuple[float, float, float, float] = DEFAULT_INSETS_IN,
    runs: Optional[List[dict]] = None,
    preserve_lines: bool = False,
) -> FitResult:
    """从请求字号向下收缩，直到文字装入文本框；不低于 min_pt（默认 10pt）。

    B1：可用宽度额外扣除 width_margin（默认 5%），抵消校验替身字体度量偏差。
    runs 非空时按 runs 实际样式（上下标缩放）估算宽度；preserve_lines 时
    只按显式 \n 断行、不自动换行（auto_fit 仅缩字号，不改断行）。
    """
    settings = get_settings()
    min_pt = settings.min_font_pt if min_pt is None else float(min_pt)
    width_margin = (
        settings.autofit_width_margin if width_margin is None else float(width_margin)
    )
    if not text:
        return FitResult(min(float(requested_pt), 400.0), [""], False, requested_pt)

    left, right, top, bottom = insets_in
    avail_w_in = max(0.01, box_w_in - left - right) * (1.0 - width_margin)
    avail_h_in = max(0.01, box_h_in - top - bottom)
    # 竖排：文字沿高度方向排列，列沿宽度方向推进，用交换后的盒子度量
    if vertical:
        avail_w_in, avail_h_in = avail_h_in, avail_w_in

    max_width_px = avail_w_in * 96.0
    max_height_pt = avail_h_in * 72.0
    requested = max(min_pt, min(float(requested_pt), 400.0))

    if runs:
        lines_runs = split_runs_into_lines(runs)
        plain_lines = ["".join(r["text"] for r in line) for line in lines_runs]
        size = requested
        while size >= min_pt - 1e-6:
            width_ok = all(
                runs_width_px(line, size, family, bold) <= max_width_px + 1e-6
                for line in lines_runs
            )
            height_ok = len(lines_runs) * size * 1.2 <= max_height_pt + 1e-6
            if width_ok and height_ok:
                return FitResult(size, plain_lines, False, requested_pt)
            size -= 0.5
        return FitResult(
            min_pt,
            plain_lines,
            True,
            requested_pt,
            reason=f"文字在 {min_pt:g}pt 仍溢出，已触下限（需人工确认）",
        )

    def _lines_at(size: float) -> List[str]:
        if preserve_lines:
            return text.split("\n")
        return wrap_text(text, size, family, bold, max_width_px, vertical=vertical)

    size = requested
    while size >= min_pt - 1e-6:
        lines = _lines_at(size)
        width_ok = (
            not preserve_lines
            or all(
                measure_width_px(line, size, family, bold) <= max_width_px + 1e-6
                for line in lines
            )
        )
        needed_pt = len(lines) * size * 1.2
        if width_ok and needed_pt <= max_height_pt + 1e-6:
            return FitResult(size, lines, False, requested_pt)
        size -= 0.5

    lines = _lines_at(min_pt)
    return FitResult(
        min_pt,
        lines,
        True,
        requested_pt,
        reason=f"文字在 {min_pt:g}pt 仍溢出，已触下限（需人工确认）",
    )


def substitutions_for(families: List[str]) -> dict:
    settings = get_settings()
    out = {}
    for family in families:
        sub = settings.font_substitutes.get(family)
        if sub:
            out[family] = sub
    return out
