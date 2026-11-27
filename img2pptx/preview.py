"""编号对比图：原图 vs 渲染图并排，叠加元素 ID 框（方案 §6.7 / §8）。

对话修改依赖这张图定位元素；交付物也包含它。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

try:
    _RESAMPLE = Image.Resampling.LANCZOS
except AttributeError:  # Pillow < 9.1
    _RESAMPLE = _RESAMPLE

from .fonts import find_font_file
from .geometry import BBox, compute_layout
from .schema import normalize_spec

TITLE_H = 34
GAP = 16
MARGIN = 12
ACCENT = (220, 60, 40)


@lru_cache(maxsize=32)
def _load_font(size: int):
    path = find_font_file("微软雅黑")
    if path:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            pass
    return ImageFont.load_default()


def _draw_tag(draw: ImageDraw.ImageDraw, xy, text: str, font) -> None:
    x, y = xy
    try:
        box = draw.textbbox((x, y), text, font=font)
        w = box[2] - box[0]
        h = box[3] - box[1]
    except Exception:
        w, h = len(text) * 7, 12
    draw.rectangle([x - 2, y - 1, x + w + 4, y + h + 3], fill=(255, 255, 255))
    draw.text((x, y), text, fill=ACCENT, font=font)


def _draw_boxes(draw, boxes, color=ACCENT, width=2) -> None:
    for x, y, w, h, label in boxes:
        draw.rectangle([x, y, x + w, y + h], outline=color, width=width)
        if label:
            _draw_tag(draw, (x + 2, y + 1), label, _load_font(13))


def make_comparison_image(
    source_image: str,
    render_png: str,
    spec: dict,
    out_path: str,
    *,
    target_height: int = 900,
    show_ids: bool = True,
) -> str:
    spec = normalize_spec(spec)
    canvas = spec["canvas"]
    transform = compute_layout(
        float(canvas["width"]),
        float(canvas["height"]),
        canvas.get("aspect_mode", "letterbox"),
        canvas.get("letterbox_aspect"),
    )

    src = Image.open(source_image).convert("RGB")
    rnd = Image.open(render_png).convert("RGB")
    scale_src = target_height / src.height
    scale_rnd = target_height / rnd.height
    src_r = src.resize((max(1, int(src.width * scale_src)), target_height), _RESAMPLE)
    rnd_r = rnd.resize((max(1, int(rnd.width * scale_rnd)), target_height), _RESAMPLE)

    width = MARGIN * 2 + src_r.width + GAP + rnd_r.width
    height = TITLE_H + target_height + MARGIN
    comp = Image.new("RGB", (width, height), (255, 255, 255))
    comp.paste(src_r, (MARGIN, TITLE_H))
    rnd_x = MARGIN + src_r.width + GAP
    comp.paste(rnd_r, (rnd_x, TITLE_H))

    draw = ImageDraw.Draw(comp)
    title_font = _load_font(18)
    draw.text((MARGIN, 7), "原图", fill=(40, 40, 40), font=title_font)
    draw.text((rnd_x, 7), "渲染图（编号对比）", fill=(40, 40, 40), font=title_font)

    if show_ids:
        src_boxes = []
        rnd_boxes = []
        px_per_in = rnd_r.width / transform.slide_w_in if transform.slide_w_in else 1.0
        for node in spec.get("nodes", []):
            if not isinstance(node, dict):
                continue
            bbox = BBox.from_obj(node["position"])
            label = str(node.get("id", ""))
            src_boxes.append(
                (
                    MARGIN + bbox.x * scale_src,
                    TITLE_H + bbox.y * scale_src,
                    bbox.w * scale_src,
                    bbox.h * scale_src,
                    label,
                )
            )
            left, top, w, h = transform.rect_in(bbox)
            # px_per_in 基于已缩放到 target_height 的渲染图，不能再乘 scale_rnd
            rnd_boxes.append(
                (
                    rnd_x + left * px_per_in,
                    TITLE_H + top * px_per_in,
                    w * px_per_in,
                    h * px_per_in,
                    label,
                )
            )
        _draw_boxes(draw, src_boxes)
        _draw_boxes(draw, rnd_boxes)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    comp.save(str(out))
    return str(out)


def make_annotated_render(
    render_png: str,
    spec: dict,
    out_path: str,
    *,
    show_ids: bool = True,
) -> str:
    """只在渲染图上叠加元素 ID 框（校验闭环/对话修改的输入图）。"""
    spec = normalize_spec(spec)
    canvas = spec["canvas"]
    transform = compute_layout(
        float(canvas["width"]),
        float(canvas["height"]),
        canvas.get("aspect_mode", "letterbox"),
        canvas.get("letterbox_aspect"),
    )
    img = Image.open(render_png).convert("RGB")
    draw = ImageDraw.Draw(img)
    if show_ids:
        px_per_in = img.width / transform.slide_w_in if transform.slide_w_in else 1.0
        boxes = []
        for node in spec.get("nodes", []):
            if not isinstance(node, dict):
                continue
            bbox = BBox.from_obj(node["position"])
            left, top, w, h = transform.rect_in(bbox)
            boxes.append(
                (
                    left * px_per_in,
                    top * px_per_in,
                    w * px_per_in,
                    h * px_per_in,
                    str(node.get("id", "")),
                )
            )
        _draw_boxes(draw, boxes)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out))
    return str(out)


def make_overlay_image(
    source_image: str,
    render_png: str,
    out_path: str,
    *,
    alpha: float = 0.5,
) -> str:
    """50% 叠加图，便于直观看位移偏差（可选增强）。"""
    src = Image.open(source_image).convert("RGB")
    rnd = Image.open(render_png).convert("RGB").resize(src.size, _RESAMPLE)
    blended = Image.blend(src, rnd, alpha=alpha)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    blended.save(str(out))
    return str(out)
