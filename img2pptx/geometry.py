"""几何与坐标换算。

包含方案 §4 的 E1 勘误实现：解析端可能给出旋转后的外接框，
布局映射前必须绕中心反算回原始 bbox 尺寸；以及像素 → EMU 换算、
画布尺寸钳制（§5.4 / §6.4）与锚点兜底规则。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence, Tuple

from .config import Settings, get_settings
from .slide_size import validate_slide_size

EMU_PER_INCH = 914400
PX_PER_INCH = 96.0
EMU_PER_PX = EMU_PER_INCH / PX_PER_INCH  # 9525

ANCHORS = ("top", "bottom", "left", "right")


class RotationAmbiguousError(ValueError):
    """45°（或 135°）时仅由外接框无法唯一恢复原始宽高。"""


def px_to_emu(px: float) -> int:
    return int(round(float(px) * EMU_PER_PX))


def emu_to_px(emu: float) -> float:
    return float(emu) / EMU_PER_PX


def inches_to_emu(inches: float) -> int:
    return int(round(float(inches) * EMU_PER_INCH))


@dataclass
class BBox:
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    def as_tuple(self) -> Tuple[float, float, float, float]:
        return (self.x, self.y, self.w, self.h)

    def union(self, other: "BBox") -> "BBox":
        x = min(self.x, other.x)
        y = min(self.y, other.y)
        r = max(self.right, other.right)
        b = max(self.bottom, other.bottom)
        return BBox(x, y, r - x, b - y)

    def expand(self, pad: float) -> "BBox":
        return BBox(self.x - pad, self.y - pad, self.w + 2 * pad, self.h + 2 * pad)

    @classmethod
    def from_obj(cls, obj) -> "BBox":
        return cls(float(obj["x"]), float(obj["y"]), float(obj["w"]), float(obj["h"]))

    def to_dict(self) -> dict:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}


# --------------------------------------------------------------------------
# E1：旋转外接框 → 原始 bbox
# --------------------------------------------------------------------------

def rotated_bbox_to_original(
    outer_w: float,
    outer_h: float,
    rotation_deg: float,
) -> Tuple[float, float]:
    """把旋转后轴对齐外接框的宽高反算为未旋转原始宽高（E1 勘误）。

    W = w*|cosθ| + h*|sinθ|
    H = w*|sinθ| + h*|cosθ|

    45°/135° 处两式线性相关，无法唯一恢复，抛 RotationAmbiguousError，
    调用方须降级（保留外接框或向用户确认）。
    """
    theta = math.radians(float(rotation_deg) % 180.0)
    c = abs(math.cos(theta))
    s = abs(math.sin(theta))
    denom = c * c - s * s
    if abs(denom) < 1e-6:
        raise RotationAmbiguousError(
            f"旋转 {rotation_deg:g}° 时外接框无法唯一还原原始宽高"
            f"（已知 {outer_w:g}×{outer_h:g}）"
        )
    w = (outer_w * c - outer_h * s) / denom
    h = (outer_h * c - outer_w * s) / denom
    if w <= 1e-6 or h <= 1e-6:
        raise ValueError(
            f"外接框 {outer_w:g}×{outer_h:g} 与旋转角 {rotation_deg:g}° 不自洽，"
            "反算结果非正数"
        )
    return w, h


def rotation_bbox_from_original(
    w: float, h: float, rotation_deg: float
) -> Tuple[float, float]:
    """正向换算：原始宽高 + 旋转角 → 轴对齐外接框宽高（用于测试与解析提示）。"""
    theta = math.radians(float(rotation_deg) % 180.0)
    c = abs(math.cos(theta))
    s = abs(math.sin(theta))
    return (w * c + h * s, w * s + h * c)


def original_bbox_from_parsed(bbox: BBox, rotation_deg: float) -> BBox:
    """按 E1 把解析出的（可能是旋转后）外接框还原为原始 bbox，中心保持不变。"""
    if abs(float(rotation_deg)) % 180.0 < 1e-6:
        return BBox(bbox.x, bbox.y, bbox.w, bbox.h)
    w, h = rotated_bbox_to_original(bbox.w, bbox.h, rotation_deg)
    return BBox(bbox.cx - w / 2.0, bbox.cy - h / 2.0, w, h)


# --------------------------------------------------------------------------
# 吸附与锚点
# --------------------------------------------------------------------------

def snap_value(value: float, grid: float) -> float:
    if grid <= 0:
        return float(value)
    return round(float(value) / grid) * grid


def _snap_dimension(value: float, grid: float, max_rel: float = 0.02) -> float:
    """尺寸吸附但限制相对误差，避免小尺寸节点被 5px 网格明显改变。"""
    if grid <= 0:
        return float(value)
    snapped = snap_value(value, grid)
    if snapped <= 0 or abs(snapped - value) / max(value, 1e-6) > max_rel:
        return float(value)
    return snapped


def snap_bbox(bbox: BBox, grid: float) -> BBox:
    x = snap_value(bbox.x, grid)
    y = snap_value(bbox.y, grid)
    w = _snap_dimension(bbox.w, grid)
    h = _snap_dimension(bbox.h, grid)
    return BBox(x, y, w, h)


def anchor_point(bbox: BBox, anchor: str) -> Tuple[float, float]:
    if anchor == "top":
        return (bbox.cx, bbox.y)
    if anchor == "bottom":
        return (bbox.cx, bbox.bottom)
    if anchor == "left":
        return (bbox.x, bbox.cy)
    if anchor == "right":
        return (bbox.right, bbox.cy)
    raise ValueError(f"未知锚点：{anchor}")


def default_anchors(from_bbox: BBox, to_bbox: BBox) -> Tuple[str, str]:
    """缺省锚点兜底：取两框中心相对方位最近的边。"""
    dx = to_bbox.cx - from_bbox.cx
    dy = to_bbox.cy - from_bbox.cy
    if abs(dx) >= abs(dy):
        return ("right", "left") if dx >= 0 else ("left", "right")
    return ("bottom", "top") if dy >= 0 else ("top", "bottom")


def nearest_anchor(bbox: BBox, point: Tuple[float, float]) -> str:
    px, py = point
    distances = {
        "top": abs(py - bbox.y),
        "bottom": abs(py - bbox.bottom),
        "left": abs(px - bbox.x),
        "right": abs(px - bbox.right),
    }
    return min(distances, key=distances.get)


# --------------------------------------------------------------------------
# 布局变换
# --------------------------------------------------------------------------

@dataclass
class LayoutTransform:
    """像素坐标 → 幻灯片 EMU 的统一变换（含 letterbox 居中偏移）。"""

    scale: float
    offset_in: Tuple[float, float]
    slide_w_in: float
    slide_h_in: float
    mode: str = "letterbox"
    warnings: list = field(default_factory=list)

    @property
    def slide_w_emu(self) -> int:
        return inches_to_emu(self.slide_w_in)

    @property
    def slide_h_emu(self) -> int:
        return inches_to_emu(self.slide_h_in)

    def rect_in(self, bbox: BBox) -> Tuple[float, float, float, float]:
        left = self.offset_in[0] + bbox.x * self.scale / PX_PER_INCH
        top = self.offset_in[1] + bbox.y * self.scale / PX_PER_INCH
        w = bbox.w * self.scale / PX_PER_INCH
        h = bbox.h * self.scale / PX_PER_INCH
        return (left, top, w, h)

    def rect_emu(self, bbox: BBox) -> Tuple[int, int, int, int]:
        left, top, w, h = self.rect_in(bbox)
        return (inches_to_emu(left), inches_to_emu(top), inches_to_emu(w), inches_to_emu(h))

    def point_in(self, x: float, y: float) -> Tuple[float, float]:
        return (
            self.offset_in[0] + x * self.scale / PX_PER_INCH,
            self.offset_in[1] + y * self.scale / PX_PER_INCH,
        )

    def point_emu(self, x: float, y: float) -> Tuple[int, int]:
        xi, yi = self.point_in(x, y)
        return (inches_to_emu(xi), inches_to_emu(yi))

    def length_in(self, px: float) -> float:
        return px * self.scale / PX_PER_INCH


def compute_layout(
    canvas_w: float,
    canvas_h: float,
    aspect_mode: str = "letterbox",
    letterbox_aspect: Optional[float] = None,
    *,
    slide_size: Optional[dict] = None,
    max_slide_in: float = 56.0,
    min_slide_in: float = 0.1,
    letterbox_width_in: float = 40.0 / 3.0,
    default_letterbox_aspect: float = 16.0 / 9.0,
) -> LayoutTransform:
    """复刻模式等比映射 + 钳制；适配模式等比缩放 + 居中留白。"""
    if canvas_w <= 0 or canvas_h <= 0:
        raise ValueError("canvas 宽高必须为正数")
    warnings: list = []

    if slide_size is not None:
        target_w, target_h = validate_slide_size(slide_size, min_slide_in, max_slide_in)
        return _fit_canvas(canvas_w, canvas_h, target_w, target_h, "custom", warnings)

    if aspect_mode == "letterbox":
        target_w = float(letterbox_width_in)
        aspect = float(letterbox_aspect or default_letterbox_aspect)
        target_h = target_w / aspect
        # 目标画布本身也要满足 PowerPoint 尺寸限制
        if target_h > max_slide_in:
            shrink = max_slide_in / target_h
            target_h *= shrink
            target_w *= shrink
            warnings.append(f"letterbox 目标画布超出 {max_slide_in:g} 英寸上限，已整体缩小")
        if min(target_w, target_h) < min_slide_in:
            warnings.append("letterbox 目标画布小于 PowerPoint 下限，已钳制")
            target_w = max(target_w, min_slide_in)
            target_h = max(target_h, min_slide_in)
        return _fit_canvas(canvas_w, canvas_h, target_w, target_h, "letterbox", warnings)

    # keep_original
    scale = 1.0
    longest_in = max(canvas_w, canvas_h) / PX_PER_INCH
    if longest_in > max_slide_in:
        scale = max_slide_in * PX_PER_INCH / max(canvas_w, canvas_h)
        warnings.append(
            f"画布最长边 {longest_in:.1f} 英寸超过上限 {max_slide_in:g}，已等比缩放至 {scale:.4f}"
        )
    slide_w = canvas_w * scale / PX_PER_INCH
    slide_h = canvas_h * scale / PX_PER_INCH
    if min(slide_w, slide_h) < min_slide_in:
        warnings.append(
            f"极端宽高比：短边 {min(slide_w, slide_h):.4f} 英寸低于下限 "
            f"{min_slide_in:g}，已抬高画布短边（内容不拉伸，留白处理）"
        )
        slide_w = max(slide_w, min_slide_in)
        slide_h = max(slide_h, min_slide_in)
    return LayoutTransform(scale, (0.0, 0.0), slide_w, slide_h, "keep_original", warnings)


def _fit_canvas(canvas_w, canvas_h, slide_w, slide_h, mode, warnings) -> LayoutTransform:
    scale = min(slide_w * PX_PER_INCH / canvas_w, slide_h * PX_PER_INCH / canvas_h)
    content_w = canvas_w * scale / PX_PER_INCH
    content_h = canvas_h * scale / PX_PER_INCH
    offset = ((slide_w - content_w) / 2.0, (slide_h - content_h) / 2.0)
    return LayoutTransform(scale, offset, slide_w, slide_h, mode, warnings)


def layout_for_canvas(canvas: dict, settings: Optional[Settings] = None) -> LayoutTransform:
    settings = settings or get_settings()
    if "slide_size" in canvas and canvas["slide_size"] is None:
        raise ValueError("canvas.slide_size 需要同时提供 width_in 和 height_in")
    return compute_layout(
        float(canvas.get("width", 1)),
        float(canvas.get("height", 1)),
        canvas.get("aspect_mode", "letterbox"),
        canvas.get("letterbox_aspect"),
        slide_size=canvas.get("slide_size"),
        max_slide_in=settings.max_slide_in,
        min_slide_in=settings.min_slide_in,
        letterbox_width_in=settings.letterbox_width_in,
        default_letterbox_aspect=settings.letterbox_aspect,
    )


_NORMALS = {
    "top": (0.0, -1.0),
    "bottom": (0.0, 1.0),
    "left": (-1.0, 0.0),
    "right": (1.0, 0.0),
}


def route_elbow(
    start: Tuple[float, float],
    end: Tuple[float, float],
    from_anchor: str,
    to_anchor: str,
    gap: float = 20.0,
) -> list:
    """无 waypoints 时的折线兜底走线，返回含起终点的点列。

    先沿锚点法向离开源节点、再沿目标锚点法向进入，避免线段穿过节点本身。
    """
    sx, sy = start
    ex, ey = end
    # Opposing sides with space between them need only a centred dogleg.
    # Cap the stub by available space: a fixed 20px stub reverses short edges.
    if from_anchor == 'right' and to_anchor == 'left' and ex > sx:
        gap = min(gap, (ex - sx) / 3.0)
    elif from_anchor == 'left' and to_anchor == 'right' and sx > ex:
        gap = min(gap, (sx - ex) / 3.0)
    elif from_anchor == 'bottom' and to_anchor == 'top' and ey > sy:
        gap = min(gap, (ey - sy) / 3.0)
    elif from_anchor == 'top' and to_anchor == 'bottom' and sy > ey:
        gap = min(gap, (sy - ey) / 3.0)
    nf = _NORMALS[from_anchor]
    nt = _NORMALS[to_anchor]
    exit_pt = (sx + nf[0] * gap, sy + nf[1] * gap)
    entry_pt = (ex + nt[0] * gap, ey + nt[1] * gap)
    from_vertical = from_anchor in ("top", "bottom")
    to_vertical = to_anchor in ("top", "bottom")

    if from_vertical and to_vertical:
        mid_y = (exit_pt[1] + entry_pt[1]) / 2.0
        points = [
            (sx, sy),
            exit_pt,
            (exit_pt[0], mid_y),
            (entry_pt[0], mid_y),
            entry_pt,
            (ex, ey),
        ]
    elif not from_vertical and not to_vertical:
        mid_x = (exit_pt[0] + entry_pt[0]) / 2.0
        points = [
            (sx, sy),
            exit_pt,
            (mid_x, exit_pt[1]),
            (mid_x, entry_pt[1]),
            entry_pt,
            (ex, ey),
        ]
    elif from_vertical:
        points = [
            (sx, sy),
            exit_pt,
            (entry_pt[0], exit_pt[1]),
            entry_pt,
            (ex, ey),
        ]
    else:
        points = [
            (sx, sy),
            exit_pt,
            (exit_pt[0], entry_pt[1]),
            entry_pt,
            (ex, ey),
        ]
    return dedupe_points(points)


def dedupe_points(points: Iterable[Tuple[float, float]]) -> list:
    out: list = []
    for p in points:
        if not out or abs(p[0] - out[-1][0]) > 1e-6 or abs(p[1] - out[-1][1]) > 1e-6:
            out.append((float(p[0]), float(p[1])))
    return out


def route_with_waypoints(
    start: Tuple[float, float],
    end: Tuple[float, float],
    waypoints: Sequence[dict],
) -> list:
    pts = [start] + [(float(w["x"]), float(w["y"])) for w in waypoints] + [end]
    return dedupe_points(pts)


def aligned_edge_endpoints(edges, node_boxes, tolerance=16.0):
    """Align near-collinear straight chains within the shared side intervals.

    Only facing parallel sides with overlapping intervals qualify. Explicit
    waypoints, curves and genuinely diagonal connections retain their geometry.
    Node rectangles are never moved. A component with no common interval is
    left untouched rather than forcing connections through unrelated nodes.
    """
    from statistics import median
    result = {}
    for horizontal in (True, False):
        parent = {}
        candidates = []
        def root(n):
            parent.setdefault(n, n)
            if parent[n] != n:
                parent[n] = root(parent[n])
            return parent[n]
        for edge in edges:
            if (edge.get('type', 'straight') != 'straight' or edge.get('waypoints')
                    or 'from_offset' in edge or 'to_offset' in edge):
                continue
            source, target = edge.get('from'), edge.get('to')
            if source not in node_boxes or target not in node_boxes or source == target:
                continue
            a, b = node_boxes[source], node_boxes[target]
            fa, ta = default_anchors(a, b)
            fa, ta = edge.get('from_anchor') or fa, edge.get('to_anchor') or ta
            pair = (fa, ta)
            allowed = {('right', 'left'), ('left', 'right')} if horizontal else {('bottom', 'top'), ('top', 'bottom')}
            if pair not in allowed:
                continue
            ca, cb = (a.cy, b.cy) if horizontal else (a.cx, b.cx)
            if abs(ca-cb) > tolerance:
                continue
            parent[root(source)] = root(target)
            candidates.append((edge, source, target, fa, ta))
        components = {}
        for node in parent:
            components.setdefault(root(node), []).append(node_boxes[node])
        axes = {}
        for key, boxes in components.items():
            lower = max(b.y if horizontal else b.x for b in boxes)
            upper = min(b.bottom if horizontal else b.right for b in boxes)
            if upper > lower:
                axes[key] = max(lower, min(upper, median(b.cy if horizontal else b.cx for b in boxes)))
        for edge, source, target, fa, ta in candidates:
            axis = axes.get(root(source))
            if axis is None:
                continue
            start = anchor_point(node_boxes[source], fa)
            end = anchor_point(node_boxes[target], ta)
            result[edge.get('id')] = ([(start[0], axis), (end[0], axis)] if horizontal
                                      else [(axis, start[1]), (axis, end[1])])
    return result


def polyline_label_point(points: Sequence[Tuple[float, float]]) -> Tuple[float, float]:
    """取折线总长度中点作为标签锚点。"""
    if len(points) < 2:
        return points[0]
    seg_lengths = []
    total = 0.0
    for a, b in zip(points, points[1:]):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        seg_lengths.append(length)
        total += length
    if total <= 0:
        return points[0]
    target = total / 2.0
    acc = 0.0
    for (a, b), length in zip(zip(points, points[1:]), seg_lengths):
        if acc + length >= target:
            ratio = (target - acc) / length if length else 0.0
            return (a[0] + (b[0] - a[0]) * ratio, a[1] + (b[1] - a[1]) * ratio)
        acc += length
    return points[-1]


def audit_edge_route(edge, points, from_anchor, to_anchor, tolerance=0.5):
    """Report suspicious geometry without silently changing explicit paths."""
    issues = []
    if len(points) < 2:
        return [{'edge_id': edge.get('id'), 'code': 'empty_route'}]
    if edge.get('type') == 'curve':
        controls = edge.get('control_points') or []
        if len(controls) != 2:
            return [{'edge_id': edge.get('id'), 'code': 'missing_curve_controls'}]
        points = [points[0], (controls[0]['x'], controls[0]['y']),
                  (controls[1]['x'], controls[1]['y']), points[-1]]
    elif edge.get('type') == 'elbow':
        for i, (a, b) in enumerate(zip(points, points[1:])):
            if abs(a[0]-b[0]) > tolerance and abs(a[1]-b[1]) > tolerance:
                issues.append({'edge_id': edge.get('id'), 'code': 'diagonal_elbow', 'segment': i})
    for code, a, b, side, sign in [
        ('source_port_reversed', points[0], points[1], from_anchor, 1),
        ('target_port_reversed', points[-2], points[-1], to_anchor, -1),
    ]:
        nx, ny = _NORMALS[side]
        if sign*((b[0]-a[0])*nx+(b[1]-a[1])*ny) < -tolerance:
            issues.append({'edge_id': edge.get('id'), 'code': code})
    return issues
