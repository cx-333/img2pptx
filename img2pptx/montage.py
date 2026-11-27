"""第二轮解析：拼图批处理（方案 §6.2）。

三条防错位规则：
1. 编号叠加：每个 crop 左上角直接渲染节点 ID；
2. 分辨率预算：单格默认 480px（≥ MONTAGE_MIN_CELL_PX=256），超限拆多张；
3. 覆盖校验由 parser/编排层完成（缺失节点降级单节点调用）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence

from PIL import Image, ImageDraw, ImageFont

from .config import get_settings
from .fonts import find_font_file
from .geometry import BBox

try:
    _RESAMPLE = Image.Resampling.LANCZOS
except AttributeError:  # Pillow < 9.1
    _RESAMPLE = Image.LANCZOS


@dataclass
class MontageCell:
    node_id: str
    index: int
    cell_rect: tuple  # (x, y, w, h) in montage pixels
    source_bbox: BBox


@dataclass
class Montage:
    path: str
    cells: List[MontageCell] = field(default_factory=list)

    @property
    def node_ids(self) -> List[str]:
        return [c.node_id for c in self.cells]

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "node_ids": self.node_ids,
            "cells": [
                {
                    "node_id": c.node_id,
                    "cell_rect": list(c.cell_rect),
                    "source_bbox": c.source_bbox.to_dict(),
                }
                for c in self.cells
            ],
        }


def _label_font(size: int = 26):
    path = find_font_file("微软雅黑")
    if path:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            pass
    return ImageFont.load_default()


def _clamp_bbox(bbox: BBox, width: int, height: int, pad: int = 8) -> BBox:
    x0 = max(0, bbox.x - pad)
    y0 = max(0, bbox.y - pad)
    x1 = min(width, bbox.right + pad)
    y1 = min(height, bbox.bottom + pad)
    return BBox(x0, y0, max(1, x1 - x0), max(1, y1 - y0))


def plan_montages(
    image_path: str,
    nodes: Sequence[dict],
    out_dir: str | Path,
    *,
    cell_px: Optional[int] = None,
    cols: Optional[int] = None,
    rows: Optional[int] = None,
    min_cell: Optional[int] = None,
) -> List[Montage]:
    settings = get_settings()
    cell_px = cell_px or settings.montage_cell_px
    cols = cols or settings.montage_cols
    rows = rows or settings.montage_rows
    min_cell = min_cell or settings.montage_min_cell_px
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    with Image.open(image_path) as im:
        im = im.convert("RGB")
        width, height = im.size
        usable = [n for n in nodes if isinstance(n, dict) and n.get("type") != "image_region"]
        per_sheet = max(1, cols * rows)
        sheets: List[Montage] = []
        label_font = _label_font(26)

        for sheet_idx in range(0, len(usable), per_sheet):
            chunk = usable[sheet_idx : sheet_idx + per_sheet]
            sheet = Image.new(
                "RGB", (cols * cell_px, rows * cell_px), (255, 255, 255)
            )
            draw = ImageDraw.Draw(sheet)
            cells: List[MontageCell] = []
            for idx, node in enumerate(chunk):
                row, col = divmod(idx, cols)
                cx, cy = col * cell_px, row * cell_px
                # 单元格内边距 + 顶部留给 ID 标签
                pad = 14
                avail_w, avail_h = cell_px - 2 * pad, cell_px - 2 * pad - 26
                bbox = _clamp_bbox(BBox.from_obj(node["position"]), width, height)
                crop = im.crop(
                    (
                        int(bbox.x),
                        int(bbox.y),
                        int(bbox.right),
                        int(bbox.bottom),
                    )
                )
                scale = min(avail_w / crop.width, avail_h / crop.height)
                fit_w = max(1, int(round(crop.width * scale)))
                fit_h = max(1, int(round(crop.height * scale)))
                resized = crop.resize((fit_w, fit_h), _RESAMPLE)
                px = cx + pad + (avail_w - fit_w) // 2
                py = cy + pad + 26 + (avail_h - fit_h) // 2
                sheet.paste(resized, (px, py))
                draw.rectangle(
                    [cx, cy, cx + cell_px - 1, cy + cell_px - 1],
                    outline=(210, 210, 210),
                    width=2,
                )
                label = str(node.get("id", f"n{idx + 1}"))
                label_w = max(52, int(draw.textlength(label, font=label_font)) + 14)
                draw.rectangle([cx + 6, cy + 6, cx + 6 + label_w, cy + 34], fill=(255, 255, 255))
                draw.rectangle([cx + 6, cy + 6, cx + 6 + label_w, cy + 34], outline=(200, 30, 20), width=2)
                draw.text((cx + 12, cy + 8), label, fill=(200, 30, 20), font=label_font)
                cells.append(
                    MontageCell(
                        node_id=label,
                        index=idx,
                        cell_rect=(cx, cy, cell_px, cell_px),
                        source_bbox=bbox,
                    )
                )
            path = out / f"montage_{len(sheets) + 1}.png"
            sheet.save(path)
            sheets.append(Montage(str(path), cells))
        return sheets


def montage_resolution_warnings(montage: Montage, min_cell: Optional[int] = None) -> List[str]:
    settings = get_settings()
    min_cell = min_cell or settings.montage_min_cell_px
    warnings = []
    for cell in montage.cells:
        if min(cell.source_bbox.w, cell.source_bbox.h) < min_cell * 0.25:
            warnings.append(
                f"节点 {cell.node_id} 区域过扁/过窄（{cell.source_bbox.w:.0f}×{cell.source_bbox.h:.0f}），"
                "细节解析可能不足"
            )
    return warnings
