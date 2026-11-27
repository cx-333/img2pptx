"""模型输出 → schema v1.2 spec：E1 反算、细节合并、OCR 融合、清洗。"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .geometry import (
    BBox,
    RotationAmbiguousError,
    original_bbox_from_parsed,
)
from .ocr import TextRegion
from .schema import normalize_color, normalize_spec, validate_spec
from .vision import extract_json

_HEX_RE = re.compile(r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")
_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")

NODE_TYPES = {"rectangle", "rounded", "circle", "diamond", "container", "text_only", "image_region"}
NODE_FIELDS = {"id", "type", "position", "rotation", "z_order", "style", "text", "icon", "confidence", "stacked"}
EDGE_FIELDS = {"id", "from", "to", "type", "from_anchor", "to_anchor", "waypoints", "style", "label"}


@dataclass
class ParseReport:
    warnings: List[str] = field(default_factory=list)
    e1_corrected: List[str] = field(default_factory=list)
    dropped_edges: List[str] = field(default_factory=list)
    coverage_missing: List[str] = field(default_factory=list)
    applied_ids: List[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "warnings": list(self.warnings),
            "e1_corrected": list(self.e1_corrected),
            "dropped_edges": list(self.dropped_edges),
            "coverage_missing": list(self.coverage_missing),
            "applied_ids": list(self.applied_ids),
        }


# --------------------------------------------------------------------------
# 基础清洗
# --------------------------------------------------------------------------

def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clean_color(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.lower() in {"none", "null", "transparent", ""}:
        return None
    if not value.startswith("#"):
        return None
    if not _HEX_RE.match(value):
        return None
    return normalize_color(value)


def _clean_bbox(value: Any) -> Optional[dict]:
    if isinstance(value, (list, tuple)) and len(value) == 4:
        value = {"x": value[0], "y": value[1], "w": value[2], "h": value[3]}
    if not isinstance(value, dict):
        return None
    try:
        x = _as_float(value.get("x"))
        y = _as_float(value.get("y"))
        w = _as_float(value.get("w"))
        h = _as_float(value.get("h"))
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return {"x": round(x, 2), "y": round(y, 2), "w": round(w, 2), "h": round(h, 2)}


def _clean_style(value: Any) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    out: dict = {}
    fill = value.get("fill")
    if isinstance(fill, dict):
        fill = fill.get("color") or fill.get("value")
    out["fill"] = _clean_color(fill) if fill else None
    opacity = value.get("fill_opacity")
    if isinstance(opacity, (int, float)):
        out["fill_opacity"] = max(0.0, min(1.0, float(opacity)))
    border = value.get("border")
    if isinstance(border, str):
        border = None if border.lower() == "none" else {"color": "#808080"}
    if isinstance(border, dict):
        style = str(border.get("style", "solid")).lower()
        if style not in {"solid", "dashed", "dotted", "none"}:
            style = "solid"
        out["border"] = {
            "color": _clean_color(border.get("color")) or "#808080",
            "width": max(0.0, min(20.0, _as_float(border.get("width"), 1.0))),
            "style": style,
        }
    else:
        out["border"] = None
    out["shadow"] = bool(value.get("shadow", False))
    gradient = value.get("gradient")
    out["gradient"] = gradient if isinstance(gradient, str) else None
    radius = value.get("corner_radius")
    if isinstance(radius, (int, float)):
        out["corner_radius"] = max(0.0, min(0.5, float(radius)))
    return out


def _clean_font(value: Any) -> dict:
    value = value if isinstance(value, dict) else {}
    size = _as_float(value.get("size"), 14.0)
    align = str(value.get("align", "center")).lower()
    valign = str(value.get("valign", "middle")).lower()
    return {
        "size": max(1.0, min(400.0, size)),
        "color": _clean_color(value.get("color")) or "#000000",
        "bold": bool(value.get("bold", False)),
        "italic": bool(value.get("italic", False)),
        "align": align if align in {"left", "center", "right", "justify"} else "center",
        "valign": valign if valign in {"top", "middle", "bottom"} else "middle",
        "family": str(value.get("family") or "微软雅黑"),
    }


def _clean_stack(value: Any) -> Optional[dict]:
    """堆叠卡片显式计数：count≥2 生效，偏移符号按 direction 归一。"""
    if not isinstance(value, dict):
        return None
    count = int(_as_float(value.get("count"), 0))
    if count < 2:
        return None
    offset = value.get("offset") if isinstance(value.get("offset"), dict) else {}
    direction = str(value.get("direction", "up_right")).lower()
    if direction not in {"up_right", "up_left", "down_right", "down_left"}:
        direction = "up_right"
    sign = {"up_right": (1, -1), "up_left": (-1, -1),
            "down_right": (1, 1), "down_left": (-1, 1)}[direction]
    return {
        "count": min(32, count),
        "offset": {
            "dx": sign[0] * abs(_as_float(offset.get("dx"), 4.0)),
            "dy": sign[1] * abs(_as_float(offset.get("dy"), 4.0)),
        },
        "direction": direction,
    }


def _clean_run(value: Any) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    text = str(value.get("text", ""))
    if not text:
        return None
    baseline = str(value.get("baseline", "normal")).lower()
    if baseline not in {"normal", "subscript", "superscript"}:
        baseline = "normal"
    accent = str(value.get("accent", "none")).lower()
    if accent not in {"none", "hat", "bar"}:
        accent = "none"
    return {
        "text": text,
        "baseline": baseline,
        "italic": bool(value.get("italic", False)),
        "accent": accent,
    }


def _clean_runs(value: Any) -> Optional[List[dict]]:
    if not isinstance(value, list):
        return None
    runs = [r for r in (_clean_run(item) for item in value) if r]
    return runs or None


def _clean_text(value: Any) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    content = value.get("content", value.get("text", ""))
    if content is None:
        content = ""
    content = str(content)
    vertical = bool(value.get("vertical", False))
    auto_fit = bool(value.get("auto_fit", True))
    out = {
        "content": content,
        "vertical": vertical,
        "font": _clean_font(value.get("font")),
        "auto_fit": auto_fit,
    }
    content_type = str(value.get("content_type", "plain")).lower()
    if content_type in {"plain", "math", "mixed"}:
        out["content_type"] = content_type
    runs = _clean_runs(value.get("runs"))
    if runs:
        out["runs"] = runs
        if not content:
            out["content"] = "".join(r["text"] for r in runs)
    line_breaks = str(value.get("line_breaks", "auto")).lower()
    if line_breaks in {"preserve", "auto"}:
        out["line_breaks"] = line_breaks
    source = str(value.get("source", "")).lower()
    if source in {"vision", "ocr", "fused", "user"}:
        out["source"] = source
    if isinstance(value.get("confidence"), (int, float)):
        out["confidence"] = max(0.0, min(1.0, float(value["confidence"])))
    return out


def _clean_icon(value: Any) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    bbox = _clean_bbox(value.get("bbox"))
    semantic = str(value.get("semantic", "")).strip()
    if bbox is None and not semantic:
        return None
    hint = str(value.get("style_hint", "linear")).lower()
    if hint not in {"linear", "filled", "any"}:
        hint = "linear"
    out = {
        "semantic": semantic,
        "style_hint": hint,
    }
    if bbox is not None:
        out["bbox"] = bbox
    if isinstance(value.get("image_path"), str):
        out["image_path"] = value["image_path"]
    return out


def _clean_node(raw: dict, fallback_id: str) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    node_type = str(raw.get("type", "rectangle")).lower()
    if node_type not in NODE_TYPES:
        node_type = "rectangle"
    position = _clean_bbox(raw.get("position") or raw.get("bbox"))
    if position is None:
        return None
    out = {
        "id": str(raw.get("id") or fallback_id),
        "type": node_type,
        "position": position,
        "rotation": _as_float(raw.get("rotation"), 0.0),
        "z_order": int(_as_float(raw.get("z_order"), 55 if node_type == "text_only" else 20)),
        "confidence": max(0.0, min(1.0, _as_float(raw.get("confidence"), 1.0))),
    }
    style = _clean_style(raw.get("style"))
    if style is not None:
        out["style"] = style
    text = _clean_text(raw.get("text"))
    if text is not None:
        out["text"] = text
    icon = _clean_icon(raw.get("icon"))
    if icon is not None:
        out["icon"] = icon
    if raw.get("stacked"):
        out["stacked"] = True
    stack = _clean_stack(raw.get("stack"))
    if stack is not None:
        out["stack"] = stack
    # E1 标记需要保留到 _apply_e1 处理后再移除
    if raw.get("bbox_mode"):
        out["bbox_mode"] = str(raw["bbox_mode"])
    return out


def _clean_edge(raw: dict, fallback_id: str) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    out = {
        "id": str(raw.get("id") or fallback_id),
        "from": str(raw.get("from", raw.get("source", ""))),
        "to": str(raw.get("to", raw.get("target", ""))),
    }
    if not out["from"] or not out["to"]:
        return None
    etype = str(raw.get("type", "straight")).lower()
    out["type"] = etype if etype in {"straight", "elbow", "curve"} else "straight"
    for key in ("from_anchor", "to_anchor"):
        val = str(raw.get(key, "")).lower()
        if val in {"top", "bottom", "left", "right"}:
            out[key] = val
    waypoints = raw.get("waypoints")
    if isinstance(waypoints, list):
        clean_points = []
        for p in waypoints:
            if isinstance(p, dict):
                clean_points.append({"x": _as_float(p.get("x")), "y": _as_float(p.get("y"))})
        out["waypoints"] = clean_points
    controls = raw.get("control_points")
    for key in ('from_offset', 'to_offset'):
        if key in raw:
            out[key] = max(0.0, min(1.0, _as_float(raw[key], 0.5)))
    if isinstance(controls, list) and len(controls) == 2 and all(isinstance(p, dict) for p in controls):
        out["control_points"] = [{"x": _as_float(p.get("x")), "y": _as_float(p.get("y"))} for p in controls]
    style = raw.get("style")
    if isinstance(style, dict):
        dash = str(style.get("dash", "none")).lower()
        arrow = str(style.get("arrow", "end")).lower()
        out["style"] = {
            "color": _clean_color(style.get("color")) or "#666666",
            "width": max(0.0, min(20.0, _as_float(style.get("width"), 1.5))),
            "dash": dash if dash in {"none", "solid", "dash", "dot", "dash_dot"} else "none",
            "arrow": arrow if arrow in {"none", "end", "both"} else "end",
        }
    label = raw.get("label")
    if isinstance(label, dict) and label.get("text"):
        out["label"] = {
            "text": str(label["text"]),
            "position": str(label.get("position", "above"))
            if str(label.get("position", "above")) in {"above", "below", "left", "right", "center"}
            else "above",
            "font": _clean_font(label.get("font")),
        }
    return out


def _apply_e1(node: dict, report: ParseReport) -> None:
    mode = str(node.pop("bbox_mode", "")).lower()
    if mode not in {"rotated_outer", "rotated", "outer"}:
        return
    rotation = _as_float(node.get("rotation"), 0.0)
    if abs(rotation) % 180.0 < 1e-6:
        return
    try:
        restored = original_bbox_from_parsed(BBox.from_obj(node["position"]), rotation)
        node["position"] = restored.to_dict()
        report.e1_corrected.append(node["id"])
    except RotationAmbiguousError:
        node["confidence"] = min(node.get("confidence", 1.0), 0.5)
        report.warnings.append(
            f"节点 {node.get('id')} 旋转 {rotation:g}° 的外接框无法唯一还原，保留外接框并降置信度"
        )
    except ValueError as exc:
        report.warnings.append(f"节点 {node.get('id')} E1 反算失败：{exc}")


def _ensure_ids(spec: dict, report: ParseReport) -> None:
    """补齐/修正 ID，并同步 edges / groups 引用。"""
    id_map: Dict[str, str] = {}
    used: Set[str] = set()
    counter = 0

    def next_id(prefix: str) -> str:
        nonlocal counter
        while True:
            counter += 1
            candidate = f"{prefix}{counter}"
            if candidate not in used:
                return candidate

    for node in spec.get("nodes", []):
        original = str(node.get("id") or "")
        candidate = original
        if not _ID_RE.match(candidate) or candidate in used:
            candidate = next_id("n")
            report.warnings.append(f"节点 id {original!r} 非法或重复，已改为 {candidate}")
        if original and original != candidate and original not in id_map:
            id_map[original] = candidate
        node["id"] = candidate
        used.add(candidate)

    for edge in spec.get("edges", []):
        for key in ("from", "to"):
            ref = str(edge.get(key, ""))
            if ref in id_map:
                edge[key] = id_map[ref]
        eid = str(edge.get("id") or "")
        if not _ID_RE.match(eid) or eid in used:
            edge["id"] = next_id("e")
        used.add(edge["id"])

    for group in spec.get("groups", []):
        group["contains"] = [
            id_map.get(m, m) for m in group.get("contains", []) if isinstance(m, str)
        ]
        gid = str(group.get("id") or "")
        if not _ID_RE.match(gid) or gid in used:
            group["id"] = next_id("g")
        used.add(group["id"])


def parse_skeleton(raw: Any, *, canvas_size: Optional[Tuple[int, int]] = None) -> Tuple[dict, ParseReport]:
    """解析第一轮骨架输出。"""
    report = ParseReport()
    data = raw if isinstance(raw, dict) else extract_json(str(raw))
    if not isinstance(data, dict):
        raise ValueError("骨架输出必须是 JSON 对象")
    for key in ("spec", "diagram", "result"):
        if isinstance(data.get(key), dict):
            data = data[key]
            break

    nodes_raw = data.get("nodes") or []
    nodes: List[dict] = []
    for idx, item in enumerate(nodes_raw):
        node = _clean_node(item, f"n{idx + 1}")
        if node is None:
            report.warnings.append(f"第 {idx + 1} 个节点缺少合法 position，已忽略")
            continue
        _apply_e1(node, report)
        nodes.append(node)

    edges = []
    for idx, item in enumerate(data.get("edges") or []):
        edge = _clean_edge(item, f"e{idx + 1}")
        if edge is not None:
            edges.append(edge)

    groups = []
    for idx, item in enumerate(data.get("groups") or []):
        if not isinstance(item, dict):
            continue
        members = [m for m in item.get("contains", []) if isinstance(m, str)]
        if not members:
            continue
        groups.append(
            {
                "id": str(item.get("id") or f"g{idx + 1}"),
                "contains": members,
                "label": str(item.get("label", "")),
                "style": item.get("style") if item.get("style") in {"dashed", "solid", "none"} else "dashed",
                "z_order": int(_as_float(item.get("z_order"), 1)),
                "pad": max(0.0, min(200.0, _as_float(item.get("pad"), 12))),
            }
        )

    canvas_raw = data.get("canvas") if isinstance(data.get("canvas"), dict) else {}
    if canvas_size:
        width, height = canvas_size
    else:
        width = _as_float(canvas_raw.get("width"), 1200)
        height = _as_float(canvas_raw.get("height"), 800)
    canvas = {
        "width": max(1.0, width),
        "height": max(1.0, height),
        "background": _clean_color(canvas_raw.get("background")) or "#FFFFFF",
        "aspect_mode": canvas_raw.get("aspect_mode")
        if canvas_raw.get("aspect_mode") in {"keep_original", "letterbox"}
        else "letterbox",
    }
    if isinstance(canvas_raw.get("letterbox_aspect"), (int, float)):
        canvas["letterbox_aspect"] = float(canvas_raw["letterbox_aspect"])

    spec = {
        "schema_version": "1.3",
        "canvas": canvas,
        "nodes": nodes,
        "edges": edges,
        "groups": groups,
    }
    _ensure_ids(spec, report)
    return spec, report


# --------------------------------------------------------------------------
# 第二轮细节合并
# --------------------------------------------------------------------------

def merge_details(spec: dict, detail_payload: Any, *, allowed_ids: Optional[Iterable[str]] = None) -> Tuple[dict, ParseReport]:
    """把某个 montage 的细节合并进骨架；返回新 spec。"""
    report = ParseReport()
    data = detail_payload if isinstance(detail_payload, dict) else extract_json(str(detail_payload))
    nodes_detail: Dict[str, dict] = {}
    if isinstance(data, dict):
        raw_nodes = data.get("nodes")
        if isinstance(raw_nodes, dict):
            nodes_detail = {str(k): v for k, v in raw_nodes.items() if isinstance(v, dict)}
        elif isinstance(raw_nodes, list):
            for item in raw_nodes:
                if isinstance(item, dict) and item.get("id"):
                    nodes_detail[str(item["id"])] = item
        elif data.get("node_id"):
            nodes_detail[str(data["node_id"])] = data
        missing = data.get("missing")
        if isinstance(missing, list):
            report.coverage_missing.extend(str(m) for m in missing)
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("id"):
                nodes_detail[str(item["id"])] = item

    allowed = set(allowed_ids) if allowed_ids is not None else None
    by_id = {n["id"]: n for n in spec.get("nodes", [])}
    applied: List[str] = []
    for node_id, detail in nodes_detail.items():
        if allowed is not None and node_id not in allowed:
            continue
        node = by_id.get(node_id)
        if node is None:
            report.warnings.append(f"细节返回了未知节点 {node_id}，已忽略")
            continue
        if detail.get("rotation") is not None:
            node["rotation"] = _as_float(detail.get("rotation"), node.get("rotation", 0))
        raw_style = detail.get("style")
        style = _clean_style(raw_style)
        if style is not None:
            # 只覆盖模型明确给出的字段，避免“未提供”被当作 null 抹掉骨架信息
            given = set(raw_style.keys()) if isinstance(raw_style, dict) else set()
            style = {k: v for k, v in style.items() if k in given}
            node["style"] = {**(node.get("style") or {}), **style}
        raw_text = detail.get("text")
        text = _clean_text(raw_text)
        if text is not None:
            existing = node.get("text") or {}
            raw_font = (raw_text or {}).get("font") if isinstance(raw_text, dict) else None
            merged_font = {**(existing.get("font") or {})}
            if isinstance(raw_font, dict):
                for key in ("size", "color", "bold", "italic", "align", "valign", "family"):
                    if key in raw_font:
                        merged_font[key] = text["font"][key]
            merged = dict(existing)
            merged["content"] = text["content"] if text["content"] else existing.get("content", "")
            if isinstance(raw_text, dict):
                if "vertical" in raw_text:
                    merged["vertical"] = text["vertical"]
                if "auto_fit" in raw_text:
                    merged["auto_fit"] = text["auto_fit"]
                for key in ("content_type", "line_breaks", "source", "confidence"):
                    if key in text:
                        merged[key] = text[key]
                if "runs" in text:
                    merged["runs"] = text["runs"]
            merged["font"] = merged_font
            node["text"] = merged
        stack = _clean_stack(detail.get("stack"))
        if stack is not None:
            node["stack"] = stack
        icon = _clean_icon(detail.get("icon"))
        if icon is not None:
            node["icon"] = icon
        if detail.get("confidence") is not None:
            node["confidence"] = max(
                0.0, min(1.0, _as_float(detail.get("confidence"), node.get("confidence", 1.0)))
            )
        applied.append(node_id)

    # 第二轮分组内部几何校正：分组外框以第一轮为准，内部元素按 local_bbox 仿射回全局
    raw_groups = data.get("groups") if isinstance(data, dict) else None
    if isinstance(raw_groups, dict):
        spec_groups = {g.get("id"): g for g in spec.get("groups", []) if isinstance(g, dict)}
        for gid, gdata in raw_groups.items():
            if not isinstance(gdata, dict):
                continue
            group = spec_groups.get(str(gid))
            local_canvas = _clean_bbox(gdata.get("local_canvas"))
            local_nodes = gdata.get("nodes")
            if group is None:
                report.warnings.append(f"坐标校正：未知分组 {gid}，已忽略")
                continue
            if local_canvas is None or not isinstance(local_nodes, dict):
                continue
            member_ids = set(group.get("contains", []))
            member_ids.update(str(nid) for nid in local_nodes)
            if allowed is not None:
                member_ids &= set(allowed)
            members = [by_id[nid] for nid in sorted(member_ids) if nid in by_id]
            if not members:
                continue
            gx0 = min(float(m["position"]["x"]) for m in members)
            gy0 = min(float(m["position"]["y"]) for m in members)
            gx1 = max(float(m["position"]["x"]) + float(m["position"]["w"]) for m in members)
            gy1 = max(float(m["position"]["y"]) + float(m["position"]["h"]) for m in members)
            gw = max(1.0, gx1 - gx0)
            gh = max(1.0, gy1 - gy0)
            sx = gw / max(1.0, local_canvas["w"])
            sy = gh / max(1.0, local_canvas["h"])
            for nid, ldetail in local_nodes.items():
                node = by_id.get(str(nid))
                if node is None or node not in members or not isinstance(ldetail, dict):
                    continue
                lb = _clean_bbox(ldetail.get("local_bbox"))
                if lb is None:
                    continue
                node["position"] = {
                    "x": round(gx0 + lb["x"] * sx, 2),
                    "y": round(gy0 + lb["y"] * sy, 2),
                    "w": round(max(1.0, lb["w"] * sx), 2),
                    "h": round(max(1.0, lb["h"] * sy), 2),
                }
                if node["id"] not in applied:
                    applied.append(node["id"])
            for constraint in gdata.get("relative_constraints") or []:
                if not isinstance(constraint, dict):
                    continue
                ctype = str(constraint.get("type", "")).lower()
                node_a = by_id.get(str(constraint.get("a", "")))
                node_b = by_id.get(str(constraint.get("b", "")))
                if node_a is None or node_b is None or ctype not in {"above", "right_of"}:
                    continue

                def _center(node):
                    pos = node["position"]
                    return (
                        float(pos["x"]) + float(pos["w"]) / 2.0,
                        float(pos["y"]) + float(pos["h"]) / 2.0,
                    )

                (ax, ay), (bx, by) = _center(node_a), _center(node_b)
                violated = (ay >= by) if ctype == "above" else (ax <= bx)
                if violated:
                    report.warnings.append(
                        f"相对位置约束未满足：{node_a['id']} {ctype} {node_b['id']}（待人工确认）"
                    )

    report.warnings.extend(
        f"细节缺失节点：{nid}" for nid in report.coverage_missing
    )
    report.applied_ids = applied
    return spec, report


# --------------------------------------------------------------------------
# OCR 融合
# --------------------------------------------------------------------------

def _center_inside(region: TextRegion, bbox: BBox) -> bool:
    return bbox.x <= region.bbox.cx <= bbox.right and bbox.y <= region.bbox.cy <= bbox.bottom


def _estimate_font_size(bbox: BBox) -> float:
    # 汉字字高约等于字号像素；96 DPI 下 px = pt * 96/72
    pt = bbox.h * 0.72 * 72.0 / 96.0
    return max(8.0, min(72.0, round(pt * 2) / 2))


def fuse_ocr(
    spec: dict,
    regions: Sequence[TextRegion],
    *,
    warnings: Optional[List[str]] = None,
) -> Tuple[dict, List[str]]:
    warnings = warnings if warnings is not None else []
    nodes = spec.get("nodes", [])
    boxes = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        try:
            boxes.append((node, BBox.from_obj(node["position"])))
        except Exception:
            continue

    assigned: Dict[str, List[TextRegion]] = {}
    orphans: List[TextRegion] = []
    for region in regions:
        if not region.text.strip():
            continue
        candidates = [(node, box) for node, box in boxes if _center_inside(region, box)]
        if not candidates:
            orphans.append(region)
            continue
        # 重叠时归属面积最小的节点，避免被容器/分组框抢走
        node, _ = min(candidates, key=lambda item: item[1].w * item[1].h)
        assigned.setdefault(node["id"], []).append(region)

    for node_id, items in assigned.items():
        node = next(n for n in nodes if n.get("id") == node_id)
        items = sorted(items, key=lambda r: (round(r.bbox.y), r.bbox.x))
        text = (node.get("text") or {}).copy()
        # P0-A 文本类型分流：math/mixed 以视觉为准，OCR 仅交叉提示，禁止覆盖
        if str(text.get("content_type", "plain")) in {"math", "mixed"}:
            ocr_text = "\n".join(r.text for r in items).strip()
            vision_text = str(text.get("content", "")).strip()
            if ocr_text and ocr_text != vision_text:
                warnings.append(
                    f"【待确认】数学文本分歧（节点 {node_id}）："
                    f"视觉='{vision_text}' OCR='{ocr_text}'，保留视觉结果，建议人工核对"
                )
                node["confidence"] = min(node.get("confidence", 1.0), 0.6)
            continue
        text["content"] = "\n".join(r.text for r in items)
        font = (text.get("font") or {}).copy()
        if not font.get("size") or (node.get("text") or {}).get("content", "") == "":
            font["size"] = _estimate_font_size(items[0].bbox)
        text["font"] = font
        text.setdefault("vertical", False)
        text.setdefault("auto_fit", True)
        node["text"] = text
        node["confidence"] = min(
            node.get("confidence", 1.0), max(r.confidence for r in items)
        )

    existing_ids = {n.get("id") for n in nodes}
    counter = 0
    for region in orphans:
        text = region.text.strip()
        if not text:
            continue
        counter += 1
        while f"t{counter}" in existing_ids:
            counter += 1
        node_id = f"t{counter}"
        existing_ids.add(node_id)
        bbox = region.bbox.expand(2)
        nodes.append(
            {
                "id": node_id,
                "type": "text_only",
                "position": {
                    "x": round(bbox.x, 2),
                    "y": round(bbox.y, 2),
                    "w": max(4.0, round(bbox.w, 2)),
                    "h": max(4.0, round(bbox.h, 2)),
                },
                "rotation": 0,
                "z_order": 55,
                "style": {"fill": None, "border": None},
                "text": {
                    "content": text,
                    "vertical": False,
                    "auto_fit": True,
                    "font": {
                        "size": _estimate_font_size(region.bbox),
                        "color": "#333333",
                        "bold": False,
                        "align": "left",
                        "valign": "middle",
                        "family": "微软雅黑",
                    },
                },
                "confidence": max(0.0, min(1.0, region.confidence)),
            }
        )
    if orphans:
        warnings.append(f"OCR 发现 {len(orphans)} 处游离文字，已生成 text_only 节点")
    return spec, warnings


# --------------------------------------------------------------------------
# 收尾
# --------------------------------------------------------------------------

def _overlap_warnings(spec: dict, report: ParseReport) -> None:
    """碰撞检测：非堆叠、非容器元素重叠面积超过较小者 10% 时报警（不自动拉大间距）。"""
    boxes = []
    for node in spec.get("nodes", []):
        if not isinstance(node, dict):
            continue
        if node.get("stack") or node.get("stacked"):
            continue
        if node.get("type") in {"container", "image_region"}:
            continue
        try:
            boxes.append((node, BBox.from_obj(node["position"])))
        except Exception:
            continue
    flagged = 0
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            node_a, box_a = boxes[i]
            node_b, box_b = boxes[j]
            if any(
                n.get("type") == "text_only" and other.get("type") != "text_only"
                for n, other in ((node_a, node_b), (node_b, node_a))
            ):
                continue
            ox = max(0.0, min(box_a.right, box_b.right) - max(box_a.x, box_b.x))
            oy = max(0.0, min(box_a.bottom, box_b.bottom) - max(box_a.y, box_b.y))
            inter = ox * oy
            if inter <= 0:
                continue
            smaller = min(box_a.w * box_a.h, box_b.w * box_b.h)
            if smaller > 0 and inter / smaller > 0.10:
                flagged += 1
                if flagged <= 10:
                    report.warnings.append(
                        f"疑似碰撞：{node_a['id']} 与 {node_b['id']} "
                        f"重叠 {inter / smaller:.0%}（>10%，待人工确认）"
                    )
    if flagged > 10:
        report.warnings.append(f"共 {flagged} 组疑似碰撞，仅列前 10 组")


def finalize_spec(
    spec: dict,
    *,
    canvas_size: Optional[Tuple[int, int]] = None,
    background: Optional[str] = None,
) -> Tuple[dict, ParseReport]:
    """清理悬空引用、补默认值、执行 schema 校验。"""
    report = ParseReport()
    spec = copy.deepcopy(spec)
    node_ids = {n.get("id") for n in spec.get("nodes", []) if isinstance(n, dict)}

    kept_edges = []
    for edge in spec.get("edges", []):
        if not isinstance(edge, dict):
            continue
        if edge.get("from") == edge.get("to"):
            report.dropped_edges.append(str(edge.get("id")))
            report.warnings.append(f"边 {edge.get('id')} 为自环，V1 不支持，已移除")
            continue
        if edge.get("from") not in node_ids or edge.get("to") not in node_ids:
            report.dropped_edges.append(str(edge.get("id")))
            report.warnings.append(f"边 {edge.get('id')} 引用不存在的节点，已移除")
            continue
        kept_edges.append(edge)
    spec["edges"] = kept_edges

    kept_groups = []
    for group in spec.get("groups", []):
        if not isinstance(group, dict):
            continue
        members = [m for m in group.get("contains", []) if m in node_ids]
        if not members:
            report.warnings.append(f"分组 {group.get('id')} 无有效成员，已移除")
            continue
        group["contains"] = members
        kept_groups.append(group)
    spec["groups"] = kept_groups

    if canvas_size:
        spec.setdefault("canvas", {})
        spec["canvas"]["width"] = float(canvas_size[0])
        spec["canvas"]["height"] = float(canvas_size[1])
        # 清理画布外的节点/文字区域：钳制到画布内
        for node in spec.get("nodes", []):
            pos = node.get("position") or {}
            if node.get("type") == "image_region":
                continue
            x = max(0.0, min(float(canvas_size[0]) - 1, _as_float(pos.get("x"))))
            y = max(0.0, min(float(canvas_size[1]) - 1, _as_float(pos.get("y"))))
            w = min(_as_float(pos.get("w"), 1), float(canvas_size[0]) - x)
            h = min(_as_float(pos.get("h"), 1), float(canvas_size[1]) - y)
            pos.update({"x": x, "y": y, "w": max(1.0, w), "h": max(1.0, h)})
    if background:
        spec.setdefault("canvas", {})["background"] = background

    # 未解析出图标的节点（缺 bbox）不能通过 schema，直接丢弃
    for node in spec.get("nodes", []):
        icon = node.get("icon") if isinstance(node, dict) else None
        if isinstance(icon, dict) and not icon.get("bbox"):
            node.pop("icon", None)

    _overlap_warnings(spec, report)

    spec = normalize_spec(spec)
    result = validate_spec(spec)
    report.warnings.extend(v.message for v in result.warnings)
    if not result.ok:
        raise ValueError("解析结果未通过 schema 校验：\n" + result.summary())
    return spec, report


# --------------------------------------------------------------------------
# 差异操作解析
# --------------------------------------------------------------------------

def parse_diff_ops(payload: Any) -> List[dict]:
    data = payload if isinstance(payload, (dict, list)) else extract_json(str(payload))
    if isinstance(data, dict):
        raw_ops = data.get("diffs") or data.get("ops") or []
    elif isinstance(data, list):
        raw_ops = data
    else:
        raw_ops = []
    ops = []
    for item in raw_ops:
        if not isinstance(item, dict):
            continue
        op = str(item.get("op", "")).lower()
        if op not in {"modify", "add", "remove"}:
            continue
        target = item.get("target")
        if not isinstance(target, str) or not target:
            continue
        clean = {
            "op": op,
            "target": target,
            "issue": str(item.get("issue", "")),
            "expected": str(item.get("expected", "")),
            "actual": str(item.get("actual", "")),
        }
        if isinstance(item.get("payload"), dict):
            clean["payload"] = item["payload"]
        ops.append(clean)
    return ops


def diff_hashes(ops: Iterable[dict]) -> Set[str]:
    import hashlib

    out = set()
    for op in ops:
        raw = f"{op.get('op')}|{op.get('target')}|{op.get('issue')}"
        out.add(hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16])
    return out


# 供 spec_ops 复用（同一套清洗规则，避免两处漂移）
clean_node = _clean_node
clean_edge = _clean_edge
clean_bbox = _clean_bbox
