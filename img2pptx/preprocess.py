"""图像预处理：长边压缩、可选截图边框裁除、区域裁剪。

冻结签名：
    preprocess_image(image_path, max_long_edge=2048) -> str
    crop_region(image_path, bbox, out_path) -> str
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import numpy as np
from PIL import Image

from .config import get_settings
from .geometry import BBox


@dataclass
class PreprocessResult:
    path: str
    width: int
    height: int
    scale: float = 1.0
    trimmed: int = 0
    warnings: List[str] = field(default_factory=list)


def _cache_dir() -> Path:
    out = get_settings().output_dir / "preprocessed"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _cache_key(path: Path, max_long_edge: int, trim: bool) -> str:
    stat = path.stat()
    raw = f"{path.resolve()}|{stat.st_mtime_ns}|{max_long_edge}|{trim}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _uniform_line(line: np.ndarray, tol: float = 2.5) -> bool:
    if line.size == 0:
        return False
    if line.ndim == 3:
        return bool(np.max(np.std(line.reshape(-1, line.shape[-1]), axis=0)) <= tol)
    return bool(np.std(line) <= tol)


def _trim_uniform_border(arr: np.ndarray, max_ratio: float = 0.06) -> tuple:
    """从四边裁掉连续的单色行/列（截图状态栏/边框），最多各边 6%。"""
    h, w = arr.shape[:2]
    max_trim_y = int(h * max_ratio)
    max_trim_x = int(w * max_ratio)
    top = bottom = left = right = 0
    while top < max_trim_y and _uniform_line(arr[top]):
        top += 1
    while bottom < max_trim_y and _uniform_line(arr[h - 1 - bottom]):
        bottom += 1
    while left < max_trim_x and _uniform_line(arr[:, left]):
        left += 1
    while right < max_trim_x and _uniform_line(arr[:, w - 1 - right]):
        right += 1
    new_h = h - top - bottom
    new_w = w - left - right
    if new_h < h * 0.5 or new_w < w * 0.5:
        return arr, 0, (0, 0, 0, 0)
    if top == bottom == left == right == 0:
        return arr, 0, (0, 0, 0, 0)
    return arr[top : top + new_h, left : left + new_w], top + bottom + left + right, (left, top, right, bottom)


def preprocess_image_detailed(
    image_path: str | Path,
    max_long_edge: Optional[int] = None,
    *,
    trim_borders: bool = False,
) -> PreprocessResult:
    settings = get_settings()
    max_long_edge = max_long_edge or settings.preprocess_max_long_edge
    path = Path(image_path)
    with Image.open(path) as im:
        im = im.convert("RGB")
        width, height = im.size
        arr = np.array(im)
        warnings: List[str] = []
        trimmed_px = 0
        if trim_borders:
            arr, trimmed_px, _ = _trim_uniform_border(arr)
            im = Image.fromarray(arr)
            width, height = im.size
            if trimmed_px:
                warnings.append(f"已裁除截图边框 {trimmed_px} 行/列像素")

        long_edge = max(width, height)
        scale = min(1.0, max_long_edge / float(long_edge)) if long_edge else 1.0
        if scale < 1.0:
            new_size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
            im = im.resize(new_size, getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC))
            width, height = im.size
            warnings.append(
                f"长边 {long_edge}px 超过 {max_long_edge}px，已压缩至 {width}×{height}"
            )
        if trimmed_px == 0 and scale >= 1.0:
            return PreprocessResult(str(path), width, height, scale, 0, warnings)

        out = _cache_dir() / f"{path.stem}_{_cache_key(path, max_long_edge, trim_borders)}.png"
        im.save(out)
        return PreprocessResult(str(out), width, height, scale, trimmed_px, warnings)


def preprocess_image(image_path: str, max_long_edge: int = 2048) -> str:
    """冻结签名：返回可用于后续解析的图像路径（必要时生成压缩副本）。"""
    return preprocess_image_detailed(image_path, max_long_edge).path


def crop_region(image_path: str, bbox: BBox, out_path: str) -> str:
    """冻结签名：按像素 bbox 裁剪区域并保存。"""
    path = Path(image_path)
    with Image.open(path) as im:
        im = im.convert("RGB")
        w, h = im.size
        x0 = max(0, min(w - 1, int(round(bbox.x))))
        y0 = max(0, min(h - 1, int(round(bbox.y))))
        x1 = max(x0 + 1, min(w, int(round(bbox.right))))
        y1 = max(y0 + 1, min(h, int(round(bbox.bottom))))
        crop = im.crop((x0, y0, x1, y1))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    crop.save(out)
    return str(out)


def estimate_background(image_path: str) -> str:
    """从四角采样估计画布背景色，返回 #RRGGBB。"""
    with Image.open(image_path) as im:
        im = im.convert("RGB")
        w, h = im.size
        pad_x = max(1, min(12, w // 20))
        pad_y = max(1, min(12, h // 20))
        patches = [
            im.crop((0, 0, pad_x, pad_y)),
            im.crop((w - pad_x, 0, w, pad_y)),
            im.crop((0, h - pad_y, pad_x, h)),
            im.crop((w - pad_x, h - pad_y, w, h)),
        ]
        pixels = np.concatenate([np.array(p).reshape(-1, 3) for p in patches], axis=0)
    # 取中位数色，抗单个角被内容占用
    color = np.median(pixels, axis=0).astype(int)
    return "#{:02X}{:02X}{:02X}".format(*color)


def crop_and_label(image_path: str, bbox: BBox, label: str, out_path: str) -> str:
    """调试辅助：裁剪并在左上角写 ID。"""
    from PIL import ImageDraw, ImageFont

    from .fonts import find_font_file

    crop_region(image_path, bbox, out_path)
    im = Image.open(out_path).convert("RGB")
    draw = ImageDraw.Draw(im)
    font_path = find_font_file("微软雅黑")
    font = ImageFont.truetype(font_path, 20) if font_path else ImageFont.load_default()
    draw.rectangle([0, 0, 60, 26], fill=(255, 255, 255))
    draw.text((4, 2), label, fill=(200, 30, 20), font=font)
    im.save(out_path)
    return out_path
