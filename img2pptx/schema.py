"""schema v1.3 校验器（兼容 v1.2 spec）。

两层校验：
1. JSON Schema 结构校验（schema_v1_2.json）；
2. 语义校验（ID 唯一、引用完整、z_order 分带、自环提示等）。

方案 §13 P0 要求随 schema 校验器落地 E1 旋转 45° 单元测试，
对应 tests/test_e1_rotation.py。
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import get_settings
from .slide_size import validate_slide_size

try:
    import jsonschema
except ImportError:  # pragma: no cover - 环境自检用
    jsonschema = None

SCHEMA_PATH = Path(__file__).resolve().parent / "schema_v1_3.json"

Z_BANDS = {
    "group": (1, 9),
    "panel": (1, 9),
    "edge": (10, 19),
    "node": (20, 39),
    "icon": (40, 49),
    "label": (50, 1000),
}


@dataclass
class Violation:
    path: str
    code: str
    message: str
    severity: str = "error"  # error | warning

    def __str__(self) -> str:
        return f"[{self.severity.upper()}] {self.path}: {self.message} ({self.code})"


@dataclass
class ValidationResult:
    errors: List[Violation] = field(default_factory=list)
    warnings: List[Violation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def add(self, path: str, code: str, message: str, severity: str = "error") -> None:
        item = Violation(path, code, message, severity)
        (self.errors if severity == "error" else self.warnings).append(item)

    def summary(self) -> str:
        lines = [str(v) for v in self.errors] + [str(v) for v in self.warnings]
        if not lines:
            return "校验通过：0 error / 0 warning"
        return "\n".join(lines) + f"\n共 {len(self.errors)} error / {len(self.warnings)} warning"


def load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def normalize_color(value: Optional[str]) -> Optional[str]:
    """#ABC → #AABBCC；非法值原样返回（由 schema 校验拦截）。"""
    if not isinstance(value, str):
        return value
    if len(value) == 4 and value.startswith("#"):
        return "#" + "".join(ch * 2 for ch in value[1:]).upper()
    return value.upper() if value.startswith("#") else value


def load_spec(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_spec(spec: dict, *, raise_on_error: bool = False) -> ValidationResult:
    result = ValidationResult()
    if jsonschema is not None:
        validator = jsonschema.Draft202012Validator(load_schema())
        for err in sorted(validator.iter_errors(spec), key=lambda e: list(e.absolute_path)):
            path = "/".join(str(p) for p in err.absolute_path) or "<root>"
            result.add(path, "SCHEMA", err.message)
    else:  # pragma: no cover
        result.add(
            "<root>", "NO_JSONSCHEMA", "未安装 jsonschema，仅执行语义校验", "warning"
        )

    if isinstance(spec, dict):
        _semantic_checks(spec, result)
    if raise_on_error and result.errors:
        raise ValueError("spec 校验失败：\n" + result.summary())
    return result


def _semantic_checks(spec: dict, result: ValidationResult) -> None:
    nodes = spec.get("nodes") or []
    edges = spec.get("edges") or []
    groups = spec.get("groups") or []
    canvas = spec.get("canvas") or {}

    seen: Dict[str, str] = {}
    node_ids = set()
    for i, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        nid = node.get("id")
        path = f"nodes/{i}"
        if not isinstance(nid, str):
            result.add(path, "MISSING_ID", "节点缺少字符串 id")
            continue
        if nid in seen:
            result.add(path, "DUPLICATE_ID", f"id {nid!r} 与 {seen[nid]} 重复")
        seen[nid] = path
        node_ids.add(nid)

        if node.get("type") == "container":
            node_kind = "panel"
        elif node.get("type") == "text_only":
            node_kind = "label"
        else:
            node_kind = "node"
        _check_z(result, path, node.get("z_order", 20), node_kind)
        _check_node_geometry(result, path, node)
        if node.get("type") == "text_only":
            style = node.get("style") or {}
            if style.get("fill") or style.get("border"):
                result.add(
                    path,
                    "TEXT_ONLY_STYLE",
                    "text_only 不应有填充或边框，生成端将忽略这些样式",
                    "warning",
                )
            if node.get("z_order", 20) < 50:
                result.add(
                    path,
                    "Z_TEXT_ONLY",
                    "游离文字/边标签建议 z_order ≥ 50（方案 §4）",
                    "warning",
                )
        if node.get("type") == "image_region" and node.get("rotation"):
            result.add(
                path,
                "ROTATED_IMAGE",
                "image_region 不支持旋转，将按未旋转贴图",
                "warning",
            )
        _check_confidence(result, path, node.get("confidence", 1.0))
        _check_node_text(result, path, node)

    for i, edge in enumerate(edges):
        if not isinstance(edge, dict):
            continue
        path = f"edges/{i}"
        eid = edge.get("id", f"<edge#{i}>")
        if isinstance(edge.get("id"), str):
            if edge["id"] in seen:
                result.add(path, "DUPLICATE_ID", f"id {edge['id']!r} 与 {seen[edge['id']]} 重复")
            seen[edge["id"]] = path
        for end in ("from", "to"):
            ref = edge.get(end)
            if isinstance(ref, str) and ref not in node_ids:
                result.add(path, "DANGLING_EDGE", f"边 {eid} 的 {end}={ref!r} 不存在")
        if edge.get("from") and edge.get("from") == edge.get("to"):
            result.add(
                path,
                "SELF_LOOP",
                f"边 {eid} 为自环：V1 不支持，需提示用户确认近似表达；生成端将跳过",
                "warning",
            )
        _check_z(result, path, edge.get("z_order", 10), "edge")
        style = edge.get("style") or {}
        if style.get("arrow") not in (None, "none", "end", "both"):
            result.add(path, "ARROW", "arrow 仅支持 none/end/both")

    for i, group in enumerate(groups):
        if not isinstance(group, dict):
            continue
        path = f"groups/{i}"
        gid = group.get("id", f"<group#{i}>")
        if isinstance(group.get("id"), str):
            if group["id"] in seen:
                result.add(path, "DUPLICATE_ID", f"id {group['id']!r} 与 {seen[group['id']]} 重复")
            seen[group["id"]] = path
        members = group.get("contains") or []
        if len(set(members)) != len(members):
            result.add(path, "GROUP_DUP_MEMBER", f"分组 {gid} 的 contains 有重复成员")
        for member in members:
            if member not in node_ids:
                result.add(path, "GROUP_DANGLING", f"分组 {gid} 成员 {member!r} 不存在")
        _check_z(result, path, group.get("z_order", 1), "group")

    if isinstance(canvas, dict) and "slide_size" in canvas:
        settings = get_settings()
        try:
            validate_slide_size(canvas["slide_size"], settings.min_slide_in, settings.max_slide_in)
        except ValueError as exc:
            result.add("canvas/slide_size", "SLIDE_SIZE", str(exc))
    width = canvas.get("width")
    height = canvas.get("height")
    if isinstance(width, (int, float)) and isinstance(height, (int, float)):
        for i, node in enumerate(nodes):
            if not isinstance(node, dict) or node.get("type") == "image_region":
                continue
            pos = node.get("position") or {}
            try:
                if (
                    float(pos.get("x", 0)) < 0
                    or float(pos.get("y", 0)) < 0
                    or float(pos.get("x", 0)) + float(pos.get("w", 0)) > width + 1
                    or float(pos.get("y", 0)) + float(pos.get("h", 0)) > height + 1
                ):
                    result.add(
                        f"nodes/{i}",
                        "OUT_OF_CANVAS",
                        f"节点 {node.get('id')} 超出画布边界",
                        "warning",
                    )
            except (TypeError, ValueError):
                continue


def _check_z(result: ValidationResult, path: str, z: Any, kind: str) -> None:
    low, high = Z_BANDS[kind]
    try:
        z = int(z)
    except (TypeError, ValueError):
        return
    if not (low <= z <= high):
        result.add(
            path,
            "Z_ORDER_BAND",
            f"{kind} 的 z_order={z} 不在建议区间 {low}–{high}（方案 §4）",
            "warning",
        )


def _check_confidence(result: ValidationResult, path: str, confidence: Any) -> None:
    try:
        c = float(confidence)
    except (TypeError, ValueError):
        return
    if c < 0.6:
        result.add(path, "LOW_CONFIDENCE", f"置信度 {c:.2f} < 0.6，应打断询问用户", "warning")
    elif c <= 0.8:
        result.add(path, "MID_CONFIDENCE", f"置信度 {c:.2f}，标记待确认并随交付展示", "warning")


def _check_node_geometry(result: ValidationResult, path: str, node: dict) -> None:
    pos = node.get("position") or {}
    try:
        w = float(pos.get("w", 0))
        h = float(pos.get("h", 0))
    except (TypeError, ValueError):
        return
    if w <= 0 or h <= 0:
        result.add(path, "BAD_BBOX", "position 宽高必须为正数")
        return
    rotation = float(node.get("rotation", 0) or 0)
    if abs(rotation) % 180.0 in (45.0, 135.0) and node.get("type") in ("rectangle", "rounded", "image_region"):
        result.add(
            path,
            "E1_45DEG",
            "45° 旋转无法由外接框唯一还原原始宽高，需确认解析端是否已输出原始 bbox",
            "warning",
        )
    icon = node.get("icon") or {}
    ibox = icon.get("bbox") if isinstance(icon, dict) else None
    if isinstance(ibox, dict):
        try:
            if (
                float(ibox.get("x", 0)) < float(pos.get("x", 0)) - 1
                or float(ibox.get("y", 0)) < float(pos.get("y", 0)) - 1
                or float(ibox.get("x", 0)) + float(ibox.get("w", 0))
                > float(pos.get("x", 0)) + w + 1
                or float(ibox.get("y", 0)) + float(ibox.get("h", 0))
                > float(pos.get("y", 0)) + h + 1
            ):
                result.add(
                    path,
                    "ICON_OUTSIDE",
                    "icon.bbox 超出节点 bbox，将按图标坐标直接绘制",
                    "warning",
                )
        except (TypeError, ValueError):
            pass


def _check_node_text(result: ValidationResult, path: str, node: dict) -> None:
    text = node.get("text")
    if not isinstance(text, dict) or not text.get("content"):
        return
    font = text.get("font") or {}
    size = font.get("size")
    try:
        if size is not None and float(size) < 10:
            result.add(
                path,
                "SMALL_FONT",
                f"字号 {size}pt 低于 10pt 下限，生成端将钳制并标记",
                "warning",
            )
    except (TypeError, ValueError):
        pass
    if text.get("vertical") and node.get("rotation"):
        result.add(
            path,
            "VERTICAL_ROTATED",
            "竖排文字叠加旋转在 V1 中不做特殊处理，按 python-pptx 默认行为渲染",
            "warning",
        )
    runs = text.get("runs")
    if isinstance(runs, list) and runs:
        joined = "".join(
            str(r.get("text", "")) for r in runs if isinstance(r, dict)
        )
        strip = lambda s: "".join(ch for ch in s if ch.isalnum())
        if strip(joined) != strip(str(text.get("content", ""))):
            result.add(
                path,
                "RUNS_TEXT_MISMATCH",
                "runs 拼接与 content 不一致，以 runs 为准绘制，请核对",
                "warning",
            )
        if text.get("content_type") not in ("math", "mixed"):
            result.add(
                path,
                "RUNS_WITHOUT_CONTENT_TYPE",
                "提供 runs 但未声明 content_type=math/mixed，建议显式标注",
                "warning",
            )


# --------------------------------------------------------------------------
# 规范化：填默认值、颜色归一、补齐 edge id（不修改入参）
# --------------------------------------------------------------------------

def normalize_spec(spec: dict) -> dict:
    out = copy.deepcopy(spec)
    out.setdefault("edges", [])
    out.setdefault("groups", [])
    canvas = out.setdefault("canvas", {})
    canvas.setdefault("background", "#FFFFFF")
    canvas.setdefault("aspect_mode", "letterbox")
    canvas.setdefault("decorations", [])

    for node in out.get("nodes", []):
        if not isinstance(node, dict):
            continue
        node.setdefault("rotation", 0)
        node.setdefault("z_order", 20)
        node.setdefault("confidence", 1.0)
        style = node.get("style")
        if isinstance(style, dict):
            style["fill"] = normalize_color(style.get("fill"))
            if isinstance(style.get("border"), dict):
                style["border"]["color"] = normalize_color(style["border"].get("color"))
        text = node.get("text")
        if isinstance(text, dict):
            font = text.setdefault("font", {})
            font.setdefault("size", 14)
            font.setdefault("color", "#000000")
            font.setdefault("align", "center")
            font.setdefault("valign", "middle")
            font.setdefault("family", "微软雅黑")
            text.setdefault("vertical", False)
            text.setdefault("auto_fit", True)
        icon = node.get("icon")
        if isinstance(icon, dict):
            icon.setdefault("style_hint", "linear")

    used_ids = {n.get("id") for n in out.get("nodes", []) if isinstance(n, dict)}
    for i, edge in enumerate(out.get("edges", []), start=1):
        if not isinstance(edge, dict):
            continue
        if not edge.get("id"):
            candidate = f"e{i}"
            while candidate in used_ids:
                i += 1
                candidate = f"e{i}"
            edge["id"] = candidate
            used_ids.add(candidate)
        edge.setdefault("type", "straight")
        edge.setdefault("waypoints", [])
        style = edge.setdefault("style", {})
        style.setdefault("color", "#666666")
        style.setdefault("width", 1.5)
        style.setdefault("dash", "none")
        style.setdefault("arrow", "end")
        if isinstance(style.get("color"), str):
            style["color"] = normalize_color(style["color"])

    for i, group in enumerate(out.get("groups", []), start=1):
        if not isinstance(group, dict):
            continue
        if not group.get("id"):
            group["id"] = f"g{i}"
        group.setdefault("style", "dashed")
        group.setdefault("z_order", 1)
        group.setdefault("pad", 12)

    return out
