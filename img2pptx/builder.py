"""build_pptx：把 spec v1.3 一次绘制为可编辑 .pptx。

对应方案 §5 冻结签名 `build_pptx(spec, out_path, source_image=None) -> str`；
详细构建报告通过 `build_pptx_detailed` 返回。

内部封装（不暴露给模型）：箭头/虚线 lxml、单路径折线与贝塞尔曲线、SVG→PNG、坐标换算、
画布钳制、E1 原始 bbox 语义（本模块直接按原始 bbox 定位，不再做旋转反算）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

from .config import get_settings
from .fonts import fit_text, measure_width_px, substitutions_for
from .geometry import (
    BBox,
    LayoutTransform,
    anchor_point,
    aligned_edge_endpoints,
    audit_edge_route,
    compute_layout,
    default_anchors,
    polyline_label_point,
    route_elbow,
    route_with_waypoints,
    snap_bbox,
)
from .schema import normalize_color, normalize_spec, validate_spec

SHAPE_MAP = {
    "rectangle": MSO_SHAPE.RECTANGLE,
    "rounded": MSO_SHAPE.ROUNDED_RECTANGLE,
    "circle": MSO_SHAPE.OVAL,
    "diamond": MSO_SHAPE.DIAMOND,
    "container": MSO_SHAPE.ROUNDED_RECTANGLE,
}

DASH_MAP = {
    "none": MSO_LINE_DASH_STYLE.SOLID,
    "solid": MSO_LINE_DASH_STYLE.SOLID,
    "dash": MSO_LINE_DASH_STYLE.DASH,
    "dashed": MSO_LINE_DASH_STYLE.DASH,
    "dot": MSO_LINE_DASH_STYLE.ROUND_DOT,
    "dotted": MSO_LINE_DASH_STYLE.ROUND_DOT,
    "dash_dot": MSO_LINE_DASH_STYLE.DASH_DOT,
}

ALIGN_MAP = {
    "left": PP_ALIGN.LEFT,
    "center": PP_ALIGN.CENTER,
    "right": PP_ALIGN.RIGHT,
    "justify": PP_ALIGN.JUSTIFY,
}

ANCHOR_MAP = {
    "top": MSO_ANCHOR.TOP,
    "middle": MSO_ANCHOR.MIDDLE,
    "bottom": MSO_ANCHOR.BOTTOM,
}


@dataclass
class BuildReport:
    out_path: str = ""
    slide_w_in: float = 0.0
    slide_h_in: float = 0.0
    mode: str = "letterbox"
    warnings: List[str] = field(default_factory=list)
    stats: Dict[str, int] = field(default_factory=dict)
    degraded: List[str] = field(default_factory=list)
    delivery_notes: List[str] = field(default_factory=list)
    shape_map: Dict[str, List[int]] = field(default_factory=dict)

    edge_routes: Dict = field(default_factory=dict)
    routing_issues: List = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "out_path": self.out_path,
            "slide_w_in": round(self.slide_w_in, 4),
            "slide_h_in": round(self.slide_h_in, 4),
            "mode": self.mode,
            "warnings": list(self.warnings),
            "stats": dict(self.stats),
            "degraded": list(self.degraded),
            "delivery_notes": list(self.delivery_notes),
            "shape_map": dict(self.shape_map),
            "edge_routes": dict(self.edge_routes),
            "routing_issues": list(self.routing_issues),
        }


def _rgb(hex_color: Optional[str]) -> Optional[RGBColor]:
    if not hex_color:
        return None
    value = normalize_color(hex_color).lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    try:
        return RGBColor.from_string(value.upper())
    except Exception:
        return None


def _set_fill(shape, hex_color: Optional[str], opacity: float = 1.0) -> None:
    rgb = _rgb(hex_color)
    if rgb is None:
        shape.fill.background()
        return
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb
    if opacity < 0.999:
        alpha = OxmlElement("a:alpha")
        alpha.set("val", str(int(max(0.0, min(1.0, opacity)) * 100000)))
        solid_fill = shape._element.spPr.find(qn("a:solidFill"))
        srgb = solid_fill.find(qn("a:srgbClr")) if solid_fill is not None else None
        if srgb is not None:
            srgb.append(alpha)


_GRADIENT_COLORS = {
    "blue": "#4472C4",
    "green": "#70AD47",
    "red": "#C00000",
    "orange": "#ED7D31",
    "yellow": "#FFC000",
    "gray": "#A6A6A6",
    "grey": "#A6A6A6",
    "purple": "#7030A0",
    "white": "#FFFFFF",
    "black": "#000000",
}


def _parse_gradient(desc: str, fallback_fill: Optional[str]):
    """解析 'linear-45deg-blue' / 'linear-45deg-#4472C4-#2F5597' 等描述。"""
    colors = re.findall(r"#[0-9a-fA-F]{6}", desc)
    if not colors:
        lowered = desc.lower()
        for name, value in _GRADIENT_COLORS.items():
            if name in lowered:
                colors.append(value)
    angle_match = re.search(r"(?<![A-Za-z0-9])-?(\d+(?:\.\d+)?)\s*deg", desc, re.I)
    angle = float(angle_match.group(1)) if angle_match else 45.0
    if len(colors) == 1 and fallback_fill:
        colors.append(fallback_fill)
    if len(colors) < 2:
        return None
    return colors[:2], angle


def _set_gradient(shape, colors, angle: float, opacity: float = 1.0) -> None:
    sp_pr = shape._element.spPr
    for tag in ("a:noFill", "a:solidFill", "a:gradFill", "a:pattFill", "a:blipFill"):
        el = sp_pr.find(qn(tag))
        if el is not None:
            sp_pr.remove(el)
    grad = OxmlElement("a:gradFill")
    grad.set("rotWithShape", "1")
    stops = OxmlElement("a:gsLst")
    for pos, color in ((0, colors[0]), (100000, colors[1])):
        gs = OxmlElement("a:gs")
        gs.set("pos", str(pos))
        srgb = OxmlElement("a:srgbClr")
        srgb.set("val", normalize_color(color).lstrip("#").upper())
        if opacity < 0.999:
            alpha = OxmlElement("a:alpha")
            alpha.set("val", str(int(max(0.0, min(1.0, opacity)) * 100000)))
            srgb.append(alpha)
        gs.append(srgb)
        stops.append(gs)
    grad.append(stops)
    lin = OxmlElement("a:lin")
    lin.set("ang", str(int(round(angle * 60000)) % 21600000))
    lin.set("scaled", "0")
    grad.append(lin)
    line_el = sp_pr.find(qn("a:ln"))
    if line_el is not None:
        line_el.addprevious(grad)
    else:
        sp_pr.append(grad)


def _set_line(shape, border: Optional[dict], *, default_dash: str = "solid") -> None:
    if not border or border.get("style") == "none" or float(border.get("width", 1)) <= 0:
        shape.line.fill.background()
        return
    rgb = _rgb(border.get("color", "#808080"))
    shape.line.color.rgb = rgb or RGBColor(0x80, 0x80, 0x80)
    shape.line.width = Pt(float(border.get("width", 1)))
    shape.line.dash_style = DASH_MAP.get(border.get("style", default_dash), MSO_LINE_DASH_STYLE.SOLID)


def _strip_theme_style(shape) -> None:
    """断开主题样式引用：p:style 的 effectRef 会让 LO/PPT 仍投影，
    fillRef/lnRef 也可能覆盖显式样式。"""
    el = shape._element
    style = el.find(qn("p:style"))
    if style is not None:
        el.remove(style)


def _disable_shadow(shape) -> None:
    _strip_theme_style(shape)
    try:
        shape.shadow.inherit = False
    except Exception:
        pass


def _enable_shadow(shape) -> None:
    """schema 的 shadow=True 渲染为柔和外阴影。"""
    sp_pr = shape._element.spPr
    effect_lst = sp_pr.find(qn("a:effectLst"))
    if effect_lst is None:
        effect_lst = OxmlElement("a:effectLst")
        sp_pr.append(effect_lst)
    shdw = OxmlElement("a:outerShdw")
    shdw.set("blurRad", "50800")
    shdw.set("dist", "25400")
    shdw.set("dir", "5400000")
    shdw.set("algn", "ctr")
    shdw.set("rotWithShape", "0")
    clr = OxmlElement("a:srgbClr")
    clr.set("val", "000000")
    alpha = OxmlElement("a:alpha")
    alpha.set("val", "30000")
    clr.append(alpha)
    shdw.append(clr)
    effect_lst.append(shdw)


# hat/bar 用组合字符渲染（U+0302/U+0305），禁止用相似普通字符冒充
ACCENT_CHARS = {"hat": "̂", "bar": "̅"}


def _set_font(run, family: str, size_pt: float, bold: bool, italic: bool, color: str) -> None:
    run.font.size = Pt(size_pt)
    run.font.bold = bool(bold)
    run.font.italic = bool(italic)
    rgb = _rgb(color)
    if rgb is not None:
        run.font.color.rgb = rgb
    r_pr = run._r.get_or_add_rPr()
    for tag in ("a:latin", "a:ea", "a:cs"):
        el = r_pr.find(qn(tag))
        if el is None:
            el = OxmlElement(tag)
            r_pr.append(el)
        el.set("typeface", family)


def _set_vertical(tf, vertical: bool) -> None:
    body_pr = tf._txBody.bodyPr
    if vertical:
        body_pr.set("vert", "eaVert")
    elif body_pr.get("vert"):
        del body_pr.attrib["vert"]


def _apply_text_frame(
    shape,
    text_spec: dict,
    bbox: BBox,
    transform: LayoutTransform,
    report: BuildReport,
    owner: str,
    *,
    margins: Optional[Tuple[float, float, float, float]] = None,
    node_type: str = "",
) -> None:
    content = text_spec.get("content", "")
    font = text_spec.get("font") or {}
    family = font.get("family") or get_settings().default_font_family
    bold = bool(font.get("bold", False))
    italic = bool(font.get("italic", False))
    color = font.get("color", "#000000")
    align = font.get("align", "center")
    valign = font.get("valign", "middle")
    vertical = bool(text_spec.get("vertical", False))
    auto_fit = bool(text_spec.get("auto_fit", True))
    runs = [
        r for r in (text_spec.get("runs") or [])
        if isinstance(r, dict) and r.get("text")
    ]
    preserve = str(text_spec.get("line_breaks", "auto")) == "preserve"

    box_left, box_top, box_w, box_h = transform.rect_in(bbox)
    if margins is None:
        # 小文本框使用更小内边距，避免 10pt 下限下无谓换行
        if box_w < 0.75 or box_h < 0.45:
            margins = (0.02, 0.02, 0.01, 0.01)
        else:
            margins = (0.05, 0.05, 0.03, 0.03)
    tf = shape.text_frame
    tf.clear()
    # preserve：只按显式 \n 断行；text_only 默认不自动换行（仅原图多行时才多行）
    tf.word_wrap = not (preserve or node_type == "text_only")
    tf.auto_size = MSO_AUTO_SIZE.NONE
    left, right, top, bottom = margins
    tf.margin_left = Inches(left)
    tf.margin_right = Inches(right)
    tf.margin_top = Inches(top)
    tf.margin_bottom = Inches(bottom)
    tf.vertical_anchor = ANCHOR_MAP.get(valign, MSO_ANCHOR.MIDDLE)
    _set_vertical(tf, vertical)

    if not content:
        return

    requested_pt = float(font.get("size", 14.0)) * transform.scale
    requested_pt = max(1.0, min(requested_pt, 400.0))

    if auto_fit:
        fit = fit_text(
            content,
            box_w,
            box_h,
            family=family,
            requested_pt=requested_pt,
            min_pt=get_settings().min_font_pt,
            width_margin=get_settings().autofit_width_margin,
            bold=bold,
            vertical=vertical,
            insets_in=margins,
            runs=runs or None,
            preserve_lines=preserve,
        )
        lines = fit.lines
        size_pt = fit.size_pt
        if fit.overflow:
            report.warnings.append(f"{owner}: {fit.reason}")
            report.degraded.append(f"{owner}:overflow_font")
    else:
        lines = content.split("\n")
        size_pt = requested_pt

    paragraphs = tf.paragraphs

    def _new_para(index: int):
        p = paragraphs[0] if index == 0 else tf.add_paragraph()
        p.alignment = ALIGN_MAP.get(align, PP_ALIGN.CENTER)
        p.line_spacing = 1.0
        return p

    if runs:
        used_accent = False
        para_index = 0
        para = None
        for run_spec in runs:
            parts = str(run_spec.get("text", "")).split("\n")
            for part_index, part in enumerate(parts):
                if part_index:
                    para_index += 1
                    para = None
                if not part:
                    continue
                if para is None:
                    para = _new_para(para_index)
                run = para.add_run()
                accent = str(run_spec.get("accent", "none"))
                if accent in ("hat", "bar") and part.strip():
                    part = part + ACCENT_CHARS[accent]
                    used_accent = True
                run.text = part
                _set_font(
                    run,
                    family,
                    size_pt,
                    bold,
                    italic or bool(run_spec.get("italic", False)),
                    color,
                )
                baseline = str(run_spec.get("baseline", "normal"))
                if baseline in ("subscript", "superscript"):
                    run._r.get_or_add_rPr().set(
                        "baseline", "30000" if baseline == "superscript" else "-25000"
                    )
        if used_accent:
            report.delivery_notes.append(
                f"{owner}: 数学 accent（hat/bar）以组合字符渲染，建议在 PowerPoint 人工核对显示"
            )
        return

    for i, line in enumerate(lines):
        p = _new_para(i)
        run = p.add_run()
        run.text = line
        _set_font(run, family, size_pt, bold, italic, color)


def _add_edges_arrow(conn, arrow: str) -> None:
    if arrow not in ("end", "both"):
        return
    ln = conn.line._get_or_add_ln()
    tail = ln.find(qn("a:tailEnd"))
    if tail is None:
        tail = OxmlElement("a:tailEnd")
        ln.append(tail)
    tail.set("type", "triangle")
    tail.set("w", "med")
    tail.set("len", "med")


def _add_head_arrow(conn) -> None:
    ln = conn.line._get_or_add_ln()
    head = ln.find(qn("a:headEnd"))
    if head is None:
        head = OxmlElement("a:headEnd")
        ln.append(head)
    head.set("type", "triangle")
    head.set("w", "med")
    head.set("len", "med")


def _add_picture(slide, path: str, bbox: BBox, transform: LayoutTransform):
    left, top, w, h = transform.rect_emu(bbox)
    return slide.shapes.add_picture(path, left, top, width=w, height=h)


def _raster_icon(path: str, report: BuildReport) -> Optional[str]:
    p = Path(path)
    if not p.exists():
        report.warnings.append(f"图标文件不存在：{path}")
        return None
    if p.suffix.lower() != ".svg":
        return str(p)
    settings = get_settings()
    size = 1024 if settings.vector_icons else 512
    if settings.vector_icons and "vector_icons_rasterized" not in report.degraded:
        report.warnings.append(
            "vector_icons=true：V1 以 1024px 位图替代 SVG blip 注入（矢量注入列 V2）"
        )
        report.degraded.append("vector_icons_rasterized")
    try:
        import cairosvg  # type: ignore

        cache_dir = settings.output_dir / "icon_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        out = cache_dir / (p.stem + f"_{size}.png")
        cairosvg.svg2png(url=str(p), write_to=str(out), output_width=size, output_height=size)
        return str(out)
    except ImportError:
        report.warnings.append(f"SVG 图标需要 cairosvg，已跳过：{path}")
        report.degraded.append(f"icon_svg_skipped:{path}")
    except Exception as exc:  # pragma: no cover - 转换异常
        report.warnings.append(f"SVG 转换失败（{exc}），已跳过：{path}")
        report.degraded.append(f"icon_svg_failed:{path}")
    return None


def _add_group_frame(slide, group: dict, node_boxes: Dict[str, BBox], transform: LayoutTransform):
    boxes = [node_boxes[m] for m in group.get("contains", []) if m in node_boxes]
    if not boxes:
        return
    union = boxes[0]
    for box in boxes[1:]:
        union = union.union(box)
    frame = union.expand(float(group.get("pad", 12)))
    left, top, w, h = transform.rect_emu(frame)
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, w, h)
    _disable_shadow(shape)
    _set_fill(shape, None)
    style = group.get("style", "dashed")
    if style == "none":
        shape.line.fill.background()
    else:
        _set_line(
            shape,
            {"color": "#A6A6A6", "width": 1.0, "style": "dashed" if style == "dashed" else "solid"},
        )
    try:
        shape.adjustments[0] = 0.03
    except Exception:
        pass

    label = group.get("label")
    if label:
        label_pt = max(get_settings().min_font_pt, 11 * transform.scale)
        label_w = min(
            max(1.0, transform.length_in(measure_width_px(label, label_pt, "微软雅黑") + 16)),
            max(1.0, transform.length_in(frame.w)),
        )
        label_h = transform.length_in(20)
        # 默认把组标签放在框外上沿，避免被成员节点遮挡；顶部空间不足时放框内
        label_top_px = frame.y - 20 if frame.y >= 22 else frame.y + 3
        lx = transform.offset_in[0] + (frame.x + 8) * transform.scale / 96.0
        ly = transform.offset_in[1] + label_top_px * transform.scale / 96.0
        tb = slide.shapes.add_textbox(
            Inches(lx), Inches(ly), Inches(label_w), Inches(label_h)
        )
        tf = tb.text_frame
        tf.clear()
        tf.word_wrap = False
        tf.margin_left = Inches(0.02)
        tf.margin_right = Inches(0.02)
        tf.margin_top = Inches(0.0)
        tf.margin_bottom = Inches(0.0)
        tf.auto_size = MSO_AUTO_SIZE.NONE
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.LEFT
        run = p.add_run()
        run.text = label
        _set_font(run, "微软雅黑", label_pt, False, False, "#7F7F7F")


def _label_origin(position: str, cx: float, cy: float, w: float, h: float) -> Tuple[float, float]:
    if position == "above":
        return (cx - w / 2.0, cy - h - 3.0)
    if position == "below":
        return (cx - w / 2.0, cy + 3.0)
    if position == "left":
        return (cx - w - 3.0, cy - h / 2.0)
    if position == "right":
        return (cx + 3.0, cy - h / 2.0)
    return (cx - w / 2.0, cy - h / 2.0)


def _intersects(a: BBox, b: BBox) -> bool:
    return not (a.right <= b.x or b.right <= a.x or a.bottom <= b.y or b.bottom <= a.y)


def _add_edge_label(
    slide,
    edge: dict,
    points: Sequence[Tuple[float, float]],
    transform: LayoutTransform,
    report: BuildReport,
    node_boxes: Dict[str, BBox],
) -> None:
    label = edge.get("label") or {}
    text = label.get("text")
    if not text:
        return
    font = label.get("font") or {}
    size = float(font.get("size", 11)) * transform.scale
    size = max(1.0, size)
    color = font.get("color", "#666666")
    family = font.get("family") or get_settings().default_font_family
    mx, my = polyline_label_point(points)
    preferred = label.get("position", "above")
    box_w_px = max(24.0, measure_width_px(text, size, family) + 16.0)
    box_h_px = max(16.0, size * 1.8)

    order = [preferred] + [p for p in ("above", "below", "left", "right", "center") if p != preferred]
    left_px = top_px = 0.0
    for candidate in order:
        lx, ty = _label_origin(candidate, mx, my, box_w_px, box_h_px)
        rect = BBox(lx, ty, box_w_px, box_h_px)
        if not any(_intersects(rect, nb) for nb in node_boxes.values()):
            left_px, top_px = lx, ty
            break
    else:
        left_px, top_px = _label_origin(preferred, mx, my, box_w_px, box_h_px)

    left_in, top_in = transform.point_in(left_px, top_px)
    box_w = transform.length_in(box_w_px)
    box_h = transform.length_in(box_h_px)

    tb = slide.shapes.add_textbox(
        Inches(left_in), Inches(top_in), Inches(box_w), Inches(box_h)
    )
    tf = tb.text_frame
    tf.clear()
    tf.word_wrap = False
    tf.margin_left = Inches(0.01)
    tf.margin_right = Inches(0.01)
    tf.margin_top = Inches(0.0)
    tf.margin_bottom = Inches(0.0)
    tf.auto_size = MSO_AUTO_SIZE.NONE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    run = p.add_run()
    run.text = text
    _set_font(run, family, size, False, False, color)


def _draw_edge(
    slide,
    edge: dict,
    node_boxes: Dict[str, BBox],
    transform: LayoutTransform,
    report: BuildReport,
    aligned_points=None,
) -> Optional[List[Tuple[float, float]]]:
    from_id = edge.get("from")
    to_id = edge.get("to")
    if from_id == to_id:
        report.warnings.append(f"边 {edge.get('id')} 为自环，V1 不支持，已跳过")
        report.degraded.append(f"self_loop:{edge.get('id')}")
        return None
    if from_id not in node_boxes or to_id not in node_boxes:
        report.warnings.append(f"边 {edge.get('id')} 引用不存在的节点，已跳过")
        return None
    a = node_boxes[from_id]
    b = node_boxes[to_id]
    from_anchor, to_anchor = default_anchors(a, b)
    from_anchor = edge.get("from_anchor") or from_anchor
    to_anchor = edge.get("to_anchor") or to_anchor
    start = anchor_point(a, from_anchor)
    end = anchor_point(b, to_anchor)
    def offset_point(box, anchor, fraction):
        if anchor in {'top', 'bottom'}:
            return (box.x + box.w * fraction, box.y if anchor == 'top' else box.bottom)
        return (box.x if anchor == 'left' else box.right, box.y + box.h * fraction)
    if 'from_offset' in edge:
        start = offset_point(a, from_anchor, float(edge['from_offset']))
    if 'to_offset' in edge:
        end = offset_point(b, to_anchor, float(edge['to_offset']))
    waypoints = edge.get("waypoints") or []
    if waypoints:
        points = route_with_waypoints(start, end, waypoints)
    elif edge.get("type") == "elbow":
        points = route_elbow(start, end, from_anchor, to_anchor)
    else:
        points = [start, end]
    if aligned_points is not None:
        points = aligned_points
    if len(points) < 2:
        return None

    report.edge_routes[str(edge.get('id'))] = {
        'from': from_id, 'to': to_id, 'from_anchor': from_anchor, 'to_anchor': to_anchor,
        'points': [list(p) for p in points], 'type': edge.get('type', 'straight'),
        'control_points': edge.get('control_points', []),
    }
    issues = audit_edge_route(edge, points, from_anchor, to_anchor)
    report.routing_issues.extend(issues)
    for issue in issues:
        report.warnings.append("连线待修正：" + str(issue))
    style = edge.get("style") or {}
    color = style.get("color", "#666666")
    width = float(style.get("width", 1.5))
    dash = DASH_MAP.get(style.get("dash", "none"), MSO_LINE_DASH_STYLE.SOLID)
    arrow = style.get("arrow", "end")

    # A single open editable path preserves joins and continuous dash phase.
    emu = [transform.point_emu(*point) for point in points]
    if len(emu) == 2 and edge.get("type") != "curve":
        conn = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *emu[0], *emu[1])
    else:
        freeform = slide.shapes.build_freeform(*emu[0], scale=1.0)
        freeform.add_line_segments(emu[1:], close=False)
        conn = freeform.convert_to_shape()
    conn.name = str(edge.get("id", "edge"))
    _strip_theme_style(conn)
    if hasattr(conn, "fill"):
        conn.fill.background()
    conn.line.color.rgb = _rgb(color) or RGBColor(0x66, 0x66, 0x66)
    conn.line.width = Pt(width)
    conn.line.dash_style = dash
    # Round joins prevent oversized mitres at acute bends.
    ln = conn.line._get_or_add_ln()
    ln.append(OxmlElement("a:round"))
    if edge.get("type") == "curve" and len(edge.get("control_points") or []) == 2:
        controls = [transform.point_emu(p["x"], p["y"]) for p in edge["control_points"]]
        path = conn._element.spPr.find(qn("a:custGeom")).find(qn("a:pathLst"))[0]
        # Include the controls in the coordinate frame even when outside endpoints.
        all_points = [emu[0], *controls, emu[-1]]
        ox = min(p[0] for p in all_points); oy = min(p[1] for p in all_points)
        w = max(1, max(p[0] for p in all_points) - ox)
        h = max(1, max(p[1] for p in all_points) - oy)
        conn.left, conn.top, conn.width, conn.height = ox, oy, w, h
        path.set("w", str(w)); path.set("h", str(h))
        for child in list(path): path.remove(child)
        move = OxmlElement("a:moveTo")
        pt = OxmlElement("a:pt"); pt.set("x", str(emu[0][0]-ox)); pt.set("y", str(emu[0][1]-oy)); move.append(pt)
        path.append(move)
        curve = OxmlElement("a:cubicBezTo")
        for x, y in [*controls, emu[-1]]:
            pt = OxmlElement("a:pt"); pt.set("x", str(x-ox)); pt.set("y", str(y-oy)); curve.append(pt)
        path.append(curve)
    if arrow in ("end", "both"):
        _add_edges_arrow(conn, arrow)
    if arrow == "both":
        _add_head_arrow(conn)
    return points


def _add_stack_layers(slide, node: dict, bbox: BBox, transform: LayoutTransform) -> None:
    """堆叠卡片：按显式 count 从后往前绘制副本（顶层由主流程绘制）。"""
    stack = node.get("stack") or {}
    count = int(stack.get("count", 0) or 0)
    if count < 2:
        return
    offset = stack.get("offset") or {}
    dx = float(offset.get("dx", 4.0))
    dy = float(offset.get("dy", -4.0))
    style = node.get("style") or {}
    shape_type = SHAPE_MAP.get(node.get("type", "rectangle"), MSO_SHAPE.RECTANGLE)
    for layer in range(count - 1, 0, -1):
        shifted = BBox(bbox.x + dx * layer, bbox.y + dy * layer, bbox.w, bbox.h)
        left, top, w, h = transform.rect_emu(shifted)
        shape = slide.shapes.add_shape(shape_type, left, top, w, h)
        _disable_shadow(shape)
        _set_fill(shape, style.get("fill", "#FFFFFF"), float(style.get("fill_opacity", 1.0)))
        _set_line(shape, style.get("border"))


def _add_node_shape(
    slide,
    node: dict,
    bbox: BBox,
    transform: LayoutTransform,
    report: BuildReport,
) -> None:
    node_type = node.get("type", "rectangle")
    left, top, w, h = transform.rect_emu(bbox)
    style = node.get("style") or {}

    if node.get("stack") and node_type not in ("text_only", "image_region"):
        _add_stack_layers(slide, node, bbox, transform)

    if node_type == "text_only":
        shape = slide.shapes.add_textbox(left, top, w, h)
    elif node_type == "image_region":
        return
    else:
        shape = slide.shapes.add_shape(SHAPE_MAP.get(node_type, MSO_SHAPE.RECTANGLE), left, top, w, h)

    _disable_shadow(shape)
    if node_type == "text_only":
        shape.line.fill.background()
        shape.fill.background()
    else:
        default_fill = None if node_type == "container" else "#FFFFFF"
        fill = style.get("fill", default_fill)
        if node_type == "container" and fill is None:
            _set_fill(shape, None)
        else:
            _set_fill(shape, fill, float(style.get("fill_opacity", 1.0)))
        border = style.get("border")
        if node_type == "container" and border is None:
            border = {"color": "#A6A6A6", "width": 1.0, "style": "dashed"}
        _set_line(shape, border)
        if style.get("shadow"):
            _enable_shadow(shape)
        gradient = style.get("gradient")
        if gradient:
            parsed = _parse_gradient(str(gradient), style.get("fill"))
            if parsed:
                _set_gradient(
                    shape,
                    parsed[0],
                    parsed[1],
                    float(style.get("fill_opacity", 1.0)),
                )
            else:
                node_id = node.get("id", "?")
                report.warnings.append(
                    f"节点 {node_id} 的渐变描述 {gradient!r} 无法解析，降级纯色"
                )
                report.degraded.append(f"gradient_fallback:{node_id}")

    if node_type == "rounded" and "corner_radius" in style:
        try:
            shape.adjustments[0] = max(0.0, min(0.5, float(style["corner_radius"])))
        except Exception:
            pass
    if node_type == "container":
        try:
            shape.adjustments[0] = max(0.0, min(0.5, float(style.get("corner_radius", 0.02))))
        except Exception:
            pass

    rotation = float(node.get("rotation", 0) or 0)
    if rotation:
        shape.rotation = rotation

    text = node.get("text")
    if isinstance(text, dict) and text.get("content"):
        _apply_text_frame(
            shape, text, bbox, transform, report,
            f"节点 {node.get('id')}",
            node_type=node_type,
        )
    return


def _add_icon(
    slide,
    node_id: str,
    icon: dict,
    transform: LayoutTransform,
    report: BuildReport,
) -> None:
    image_path = icon.get("image_path")
    if not image_path:
        report.warnings.append(f"节点 {node_id} 的图标未解析（缺 image_path），已跳过")
        report.degraded.append(f"icon_missing:{node_id}")
        return
    raster = _raster_icon(str(image_path), report)
    if not raster:
        return
    bbox = BBox.from_obj(icon.get("bbox") or {})
    _add_picture(slide, raster, bbox, transform)


def _draw_image_region(
    slide,
    node: dict,
    bbox: BBox,
    transform: LayoutTransform,
    source_image: Optional[str],
    report: BuildReport,
) -> None:

    if not source_image:
        report.warnings.append(
            f"image_region 节点 {node.get('id')} 缺少 source_image，已跳过贴图"
        )
        report.degraded.append(f"image_region_skipped:{node.get('id')}")
        return
    try:
        from PIL import Image

        with Image.open(source_image) as im:
            src_w, src_h = im.size
    except Exception as exc:
        report.warnings.append(f"无法读取源图（{exc}），image_region 已跳过")
        report.degraded.append(f"source_image_unreadable:{node.get('id')}")
        return
    left, top, w, h = transform.rect_emu(bbox)
    pic = slide.shapes.add_picture(source_image, left, top, width=w, height=h)
    pic.crop_left = max(0.0, min(1.0, bbox.x / src_w))
    pic.crop_top = max(0.0, min(1.0, bbox.y / src_h))
    pic.crop_right = max(0.0, min(1.0, 1.0 - bbox.right / src_w))
    pic.crop_bottom = max(0.0, min(1.0, 1.0 - bbox.bottom / src_h))
    # 贴图标注：交付说明强制提示放大模糊（方案 §7）
    report.delivery_notes.append(f"节点 {node.get('id')}：贴图、放大可能模糊")


def build_pptx_detailed(
    spec: dict,
    out_path: str | Path,
    source_image: Optional[str] = None,
    *,
    strict: bool = True,
) -> BuildReport:
    settings = get_settings()
    spec = normalize_spec(spec)
    validation = validate_spec(spec)
    report = BuildReport()
    report.warnings.extend(v.message for v in validation.warnings)
    if validation.errors:
        if strict:
            raise ValueError("spec 校验失败：\n" + validation.summary())
        report.warnings.extend(v.message for v in validation.errors)

    canvas = spec["canvas"]
    mode = canvas.get("aspect_mode", "letterbox")
    transform = compute_layout(
        float(canvas["width"]),
        float(canvas["height"]),
        mode,
        canvas.get("letterbox_aspect"),
        max_slide_in=settings.max_slide_in,
        min_slide_in=settings.min_slide_in,
        letterbox_width_in=settings.letterbox_width_in,
        default_letterbox_aspect=settings.letterbox_aspect,
    )
    report.warnings.extend(transform.warnings)
    report.slide_w_in = transform.slide_w_in
    report.slide_h_in = transform.slide_h_in
    report.mode = mode

    prs = Presentation()
    prs.slide_width = transform.slide_w_emu
    prs.slide_height = transform.slide_h_emu
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    background = _rgb(canvas.get("background", "#FFFFFF"))
    if background is not None:
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = background

    node_boxes: Dict[str, BBox] = {}
    nodes = [n for n in spec.get("nodes", []) if isinstance(n, dict)]

    families = set()
    for node in nodes:
        text = node.get("text") or {}
        if text.get("content"):
            families.add((text.get("font") or {}).get("family") or settings.default_font_family)
    for edge in spec.get("edges", []):
        label = edge.get("label") or {}
        if label.get("text"):
            families.add((label.get("font") or {}).get("family") or settings.default_font_family)
    subs = substitutions_for(sorted(families))
    if subs:
        pairs = "、".join(f"{k}→{v}" for k, v in subs.items())
        report.delivery_notes.append(
            f"交付字体 / 校验替身：{pairs}；实际显示以本机字体为准"
        )

    for node in nodes:
        bbox = BBox.from_obj(node["position"])
        if settings.snap_grid_px > 0 and not node.get("stacked"):
            bbox = snap_bbox(bbox, settings.snap_grid_px)
        node_boxes[node["id"]] = bbox

    draw_items: List[Tuple[float, str, dict]] = []
    for group in spec.get("groups", []):
        if isinstance(group, dict):
            draw_items.append((float(group.get("z_order", 1)), "group", group))
    for idx, edge in enumerate(spec.get("edges", [])):
        if isinstance(edge, dict):
            draw_items.append((10.0 + idx * 0.01, "edge", edge))
    for node in nodes:
        draw_items.append((float(node.get("z_order", 20)), "node", node))
    for idx, node in enumerate(nodes):
        icon = node.get("icon")
        if isinstance(icon, dict) and icon.get("bbox"):
            draw_items.append((40.0 + idx * 0.01, "icon", node))
    for idx, edge in enumerate(spec.get("edges", [])):
        if isinstance(edge, dict) and edge.get("label"):
            draw_items.append((50.0 + idx * 0.01, "label", edge))
    draw_items.sort(key=lambda item: (item[0], {"group": 0, "edge": 1, "node": 2, "icon": 3, "label": 4}[item[1]]))

    stats = {"groups": 0, "nodes": 0, "edges": 0, "icons": 0, "images": 0, "texts": 0}
    drawn_edges = set()
    edge_points: Dict[str, List[Tuple[float, float]]] = {}
    aligned = aligned_edge_endpoints(spec.get('edges', []), node_boxes)
    for z, kind, item in draw_items:
        if kind == "group":
            _add_group_frame(slide, item, node_boxes, transform)
            stats["groups"] += 1
        elif kind == "node":
            node_id = item.get("id")
            bbox = node_boxes.get(node_id)
            if bbox is None:
                continue
            if item.get("type") == "image_region":
                _draw_image_region(slide, item, bbox, transform, source_image, report)
                stats["images"] += 1
            else:
                _add_node_shape(slide, item, bbox, transform, report)
                stats["nodes"] += 1
            report.shape_map[node_id] = list(transform.rect_emu(bbox))
        elif kind == "icon":
            node_id = item.get("id")
            _add_icon(slide, node_id, item["icon"], transform, report)
            stats["icons"] += 1
        elif kind == "edge":
            edge_id = item.get("id")
            if edge_id in drawn_edges:
                continue
            points = _draw_edge(slide, item, node_boxes, transform, report, aligned.get(edge_id))
            drawn_edges.add(edge_id)
            if points:
                edge_points[edge_id] = points
                stats["edges"] += 1
        elif kind == "label":
            edge_id = item.get("id")
            points = edge_points.get(edge_id)
            if points:
                _add_edge_label(slide, item, points, transform, report, node_boxes)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    report.out_path = str(out)
    report.stats = stats
    report.stats["texts"] = sum(
        1 for n in nodes if isinstance(n.get("text"), dict) and n["text"].get("content")
    )
    return report


def build_pptx(
    spec: dict,
    out_path: str,
    source_image: Optional[str] = None,
    *,
    strict: bool = True,
) -> str:
    """冻结签名入口：返回生成的 .pptx 路径。"""
    report = build_pptx_detailed(spec, out_path, source_image, strict=strict)
    return report.out_path
