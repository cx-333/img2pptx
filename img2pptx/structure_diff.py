"""structure_diff：本地独立指标（方案 L1.5 层② / M3-A）。

流程：渲染图等比配准至原图尺寸（居中留白）→ 双方 Canny 边缘图 →
分块 SSIM。绝对值仅作参考，M3 将按图类别统计分布做相对异常检测。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np
from skimage.metrics import structural_similarity as skimage_ssim

from .geometry import BBox, layout_for_canvas

BLOCK_SIZE = 64
LOW_BLOCK_THRESHOLD = 0.60


@dataclass
class StructureDiff:
    edge_ssim: float = 0.0
    gray_ssim: float = 0.0
    block_mean: float = 0.0
    block_min: float = 0.0
    active_blocks: int = 0
    low_blocks: List[dict] = field(default_factory=list)
    source_size: Tuple[int, int] = (0, 0)
    render_size: Tuple[int, int] = (0, 0)
    alignment: str = "direct"

    def as_dict(self) -> dict:
        return {
            "edge_ssim": round(self.edge_ssim, 4),
            "gray_ssim": round(self.gray_ssim, 4),
            "block_mean": round(self.block_mean, 4),
            "block_min": round(self.block_min, 4),
            "active_blocks": self.active_blocks,
            "low_blocks": self.low_blocks,
            "source_size": list(self.source_size),
            "render_size": list(self.render_size),
            "alignment": self.alignment,
        }


def imread_unicode(path: str | Path) -> np.ndarray:
    """cv2.imread 在 Windows 下不支持中文路径，用 fromfile+imdecode 兜底。"""
    data = np.fromfile(str(path), dtype=np.uint8)
    if data.size == 0:
        raise ValueError(f"图片为空或不存在：{path}")
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法解码图片：{path}")
    return image


def register_to_source(render: np.ndarray, source_shape: Tuple[int, int]) -> Tuple[np.ndarray, str]:
    """等比缩放渲染图并居中留白到原图尺寸（letterbox 场景不拉伸）。"""
    sh, sw = source_shape
    rh, rw = render.shape[:2]
    if (rh, rw) == (sh, sw):
        return render, "direct"
    src_ratio = sw / float(sh)
    rnd_ratio = rw / float(rh)
    if abs(src_ratio - rnd_ratio) < 0.005:
        return cv2.resize(render, (sw, sh), interpolation=cv2.INTER_AREA), "direct"
    scale = min(sw / float(rw), sh / float(rh))
    new_w = max(1, int(round(rw * scale)))
    new_h = max(1, int(round(rh * scale)))
    resized = cv2.resize(render, (new_w, new_h), interpolation=cv2.INTER_AREA)
    canvas = np.full((sh, sw, 3), 255, dtype=np.uint8)
    ox = (sw - new_w) // 2
    oy = (sh - new_h) // 2
    canvas[oy : oy + new_h, ox : ox + new_w] = resized
    return canvas, "fit_pad"


def _edge_map(gray: np.ndarray) -> np.ndarray:
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    return cv2.Canny(gray, 50, 150)


def _safe_ssim(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape[0] < 7 or a.shape[1] < 7:
        return 1.0
    try:
        return float(skimage_ssim(a, b, data_range=255))
    except Exception:
        return 0.0


def structure_diff(source_image: str, render_png: str, *, spec: Optional[dict] = None) -> StructureDiff:
    src = imread_unicode(source_image)
    rnd = imread_unicode(render_png)
    canvas = (spec or {}).get("canvas", {})
    if "slide_size" in canvas:
        layout = layout_for_canvas(canvas)
        left, top, width, height = layout.rect_in(BBox(0, 0, canvas["width"], canvas["height"]))
        rh, rw = rnd.shape[:2]
        x0 = min(rw - 1, max(0, round(left * rw / layout.slide_w_in)))
        y0 = min(rh - 1, max(0, round(top * rh / layout.slide_h_in)))
        x1 = min(rw, max(x0 + 1, round((left + width) * rw / layout.slide_w_in)))
        y1 = min(rh, max(y0 + 1, round((top + height) * rh / layout.slide_h_in)))
        aligned = cv2.resize(rnd[y0:y1, x0:x1], (src.shape[1], src.shape[0]), interpolation=cv2.INTER_AREA)
        alignment = "custom_canvas"
    else:
        aligned, alignment = register_to_source(rnd, src.shape[:2])

    src_gray = cv2.cvtColor(src, cv2.COLOR_BGR2GRAY)
    rnd_gray = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY)
    src_edges = _edge_map(src_gray)
    rnd_edges = _edge_map(rnd_gray)

    diff = StructureDiff(
        edge_ssim=_safe_ssim(src_edges, rnd_edges),
        gray_ssim=_safe_ssim(src_gray, rnd_gray),
        source_size=(int(src.shape[1]), int(src.shape[0])),
        render_size=(int(rnd.shape[1]), int(rnd.shape[0])),
        alignment=alignment,
    )

    h, w = src_edges.shape
    scores: List[float] = []
    lows: List[dict] = []
    for y in range(0, h, BLOCK_SIZE):
        for x in range(0, w, BLOCK_SIZE):
            block_src = src_edges[y : y + BLOCK_SIZE, x : x + BLOCK_SIZE]
            block_rnd = rnd_edges[y : y + BLOCK_SIZE, x : x + BLOCK_SIZE]
            if block_src.size == 0 or block_rnd.size == 0:
                continue
            if not block_src.any() and not block_rnd.any():
                continue
            score = _safe_ssim(block_src, block_rnd)
            scores.append(score)
            if score < LOW_BLOCK_THRESHOLD:
                lows.append(
                    {
                        "x": int(x),
                        "y": int(y),
                        "w": int(block_src.shape[1]),
                        "h": int(block_src.shape[0]),
                        "ssim": round(score, 4),
                    }
                )
    diff.active_blocks = len(scores)
    diff.block_mean = float(np.mean(scores)) if scores else 1.0
    diff.block_min = float(np.min(scores)) if scores else 1.0
    diff.low_blocks = sorted(lows, key=lambda b: b["ssim"])[:20]
    return diff


def sample_center_color(image_path: str, bbox: dict, inset: float = 0.25) -> Tuple[int, int, int]:
    """形状中心区域采样（避开抗锯齿边缘），返回 BGR 均值。"""
    image = imread_unicode(image_path)
    h, w = image.shape[:2]
    x = int(round(float(bbox.get("x", 0))))
    y = int(round(float(bbox.get("y", 0))))
    bw = int(round(float(bbox.get("w", 0))))
    bh = int(round(float(bbox.get("h", 0))))
    x0 = max(0, min(w - 1, x + int(bw * inset)))
    x1 = max(x0 + 1, min(w, x + bw - int(bw * inset)))
    y0 = max(0, min(h - 1, y + int(bh * inset)))
    y1 = max(y0 + 1, min(h, y + bh - int(bh * inset)))
    patch = image[y0:y1, x0:x1]
    if patch.size == 0:
        return (0, 0, 0)
    mean = patch.reshape(-1, 3).mean(axis=0)
    return (int(mean[0]), int(mean[1]), int(mean[2]))
