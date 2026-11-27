"""验收指标：L1 管线忠实度 / L1.5 原图对齐度 / L2 感知评分 / L3 汇总。"""
from __future__ import annotations

import math
import unicodedata
from typing import List, Optional, Sequence

import numpy as np

from .baseline import BaselineStore
from .config import get_settings
from .geometry import BBox, LayoutTransform, compute_layout
from .structure_diff import imread_unicode, structure_diff

# --------------------------------------------------------------------------
# 颜色科学：sRGB → Lab → ΔE2000
# --------------------------------------------------------------------------


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def srgb_to_lab(rgb: Sequence[float]) -> tuple:
    r, g, b = (max(0.0, min(1.0, v / 255.0)) for v in rgb)
    r, g, b = _srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b)
    x = r * 0.4124564 + g * 0.3575761 + b * 0.1804375
    y = r * 0.2126729 + g * 0.7151522 + b * 0.0721750
    z = r * 0.0193339 + g * 0.1191920 + b * 0.9503041
    xn, yn, zn = 0.95047, 1.0, 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else (7.787 * t + 16 / 116)

    fx, fy, fz = f(x / xn), f(y / yn), f(z / zn)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def delta_e_2000(rgb1: Sequence[float], rgb2: Sequence[float]) -> float:
    l1, a1, b1 = srgb_to_lab(rgb1)
    l2, a2, b2 = srgb_to_lab(rgb2)
    c1 = math.hypot(a1, b1)
    c2 = math.hypot(a2, b2)
    c_bar = (c1 + c2) / 2.0
    g = 0.5 * (1 - math.sqrt(c_bar**7 / (c_bar**7 + 25**7))) if c_bar > 0 else 0.0
    a1p = (1 + g) * a1
    a2p = (1 + g) * a2
    c1p = math.hypot(a1p, b1)
    c2p = math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360
    h2p = math.degrees(math.atan2(b2, a2p)) % 360
    dlp = l2 - l1
    dcp = c2p - c1p
    if c1p * c2p == 0:
        dhp = 0.0
    elif abs(h2p - h1p) <= 180:
        dhp = h2p - h1p
    elif h2p - h1p > 180:
        dhp = h2p - h1p - 360
    else:
        dhp = h2p - h1p + 360
    dhp_ = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(dhp) / 2)
    lbar = (l1 + l2) / 2
    cbarp = (c1p + c2p) / 2
    if c1p * c2p == 0:
        hbarp = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hbarp = (h1p + h2p) / 2
    elif h1p + h2p < 360:
        hbarp = (h1p + h2p + 360) / 2
    else:
        hbarp = (h1p + h2p - 360) / 2
    t = (
        1
        - 0.17 * math.cos(math.radians(hbarp - 30))
        + 0.24 * math.cos(math.radians(2 * hbarp))
        + 0.32 * math.cos(math.radians(3 * hbarp + 6))
        - 0.20 * math.cos(math.radians(4 * hbarp - 63))
    )
    dtheta = 30 * math.exp(-(((hbarp - 275) / 25) ** 2))
    rc = 2 * math.sqrt(cbarp**7 / (cbarp**7 + 25**7)) if cbarp > 0 else 0.0
    sl = 1 + 0.015 * (lbar - 50) ** 2 / math.sqrt(20 + (lbar - 50) ** 2)
    sc = 1 + 0.045 * cbarp
    sh = 1 + 0.015 * cbarp * t
    rt = -math.sin(math.radians(2 * dtheta)) * rc
    return math.sqrt(
        (dlp / sl) ** 2
        + (dcp / sc) ** 2
        + (dhp_ / sh) ** 2
        + rt * (dcp / sc) * (dhp_ / sh)
    )


def hex_to_rgb(value: str) -> tuple:
    value = value.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def dominant_box_color(image_path: str, bbox: dict, inset: float = 0.06) -> tuple:
    """形状内部主色（BGR）：整框众数，抗居中文字/图标干扰。"""
    image = imread_unicode(image_path)
    h, w = image.shape[:2]
    x = int(round(float(bbox.get("x", 0))))
    y = int(round(float(bbox.get("y", 0))))
    bw = max(2, int(round(float(bbox.get("w", 0)))))
    bh = max(2, int(round(float(bbox.get("h", 0)))))
    ox, oy = max(1, int(bw * inset)), max(1, int(bh * inset))
    x0 = max(0, min(w - 1, x + ox))
    y0 = max(0, min(h - 1, y + oy))
    x1 = max(x0 + 1, min(w, x + bw - ox))
    y1 = max(y0 + 1, min(h, y + bh - oy))
    patch = image[y0:y1, x0:x1].reshape(-1, 3)
    if patch.size == 0:
        return (0, 0, 0)
    quant = (patch // 16).astype(np.int32)
    keys = quant[:, 0] * 10000 + quant[:, 1] * 100 + quant[:, 2]
    values, counts = np.unique(keys, return_counts=True)
    if values.size == 0:
        return (0, 0, 0)
    target = values[int(np.argmax(counts))]
    members = patch[keys == target]
    mean = members.mean(axis=0)
    return (int(mean[0]), int(mean[1]), int(mean[2]))


def _center_covered(node: dict, nodes: list) -> bool:
    """中心被更高层节点遮挡（堆叠卡片/面板内元素）时，颜色不可比较。"""
    pos = node.get("position") or {}
    cx = float(pos.get("x", 0)) + float(pos.get("w", 0)) / 2
    cy = float(pos.get("y", 0)) + float(pos.get("h", 0)) / 2
    z = int(node.get("z_order", 20))
    for other in nodes:
        if other is node or other.get("id") == node.get("id"):
            continue
        if int(other.get("z_order", 20)) <= z:
            continue
        op = other.get("position") or {}
        ox, oy = float(op.get("x", 0)), float(op.get("y", 0))
        if ox <= cx <= ox + float(op.get("w", 0)) and oy <= cy <= oy + float(op.get("h", 0)):
            return True
    return False


# --------------------------------------------------------------------------
# L1：对解析 JSON 的管线忠实度
# --------------------------------------------------------------------------

def _transform_for(spec: dict) -> LayoutTransform:
    settings = get_settings()
    canvas = spec.get("canvas", {})
    return compute_layout(
        float(canvas.get("width", 1)),
        float(canvas.get("height", 1)),
        canvas.get("aspect_mode", "letterbox"),
        canvas.get("letterbox_aspect"),
        max_slide_in=settings.max_slide_in,
        min_slide_in=settings.min_slide_in,
        letterbox_width_in=settings.letterbox_width_in,
        default_letterbox_aspect=settings.letterbox_aspect,
    )


def evaluate_l1(
    spec: dict,
    build_report,
    *,
    source_image: Optional[str] = None,
    canvas_width: Optional[float] = None,
) -> dict:
    transform = _transform_for(spec)
    canvas_w = canvas_width or float(spec.get("canvas", {}).get("width", 1200))
    nodes = [n for n in spec.get("nodes", []) if isinstance(n, dict)]
    shape_map = getattr(build_report, "shape_map", {}) or {}
    position_errors: List[float] = []
    size_errors: List[float] = []
    missing: List[str] = []
    color_rows: List[dict] = []

    for node in nodes:
        node_id = node.get("id")
        rect = shape_map.get(node_id)
        if rect is None:
            missing.append(str(node_id))
            continue
        pos = node.get("position") or {}
        expected = transform.rect_emu(BBox.from_obj(pos))
        left, top, w, h = rect
        position_errors.append(
            max(abs(left - expected[0]), abs(top - expected[1])) / 9525.0 / max(1.0, canvas_w)
        )
        size_errors.append(
            max(
                abs(w - expected[2]) / max(1, expected[2]),
                abs(h - expected[3]) / max(1, expected[3]),
            )
        )
        if source_image and node.get("type") not in {"text_only", "image_region", "container"}:
            style = node.get("style") or {}
            fill = style.get("fill")
            opacity = float(style.get("fill_opacity", 1.0) or 1.0)
            small = min(float(pos.get("w", 0)), float(pos.get("h", 0))) < 12
            occluded = _center_covered(node, nodes)
            # 渐变/半透明/过小/被遮挡时颜色不可比较，跳过
            if fill and opacity > 0.5 and not style.get("gradient") and not small and not occluded:
                bgr = dominant_box_color(source_image, pos)
                rgb = (bgr[2], bgr[1], bgr[0])
                de = delta_e_2000(rgb, hex_to_rgb(fill))
                color_rows.append(
                    {
                        "id": node_id,
                        "expected": fill,
                        "sampled": "#{:02X}{:02X}{:02X}".format(*rgb),
                        "delta_e": round(de, 2),
                    }
                )

    completeness = (len(nodes) - len(missing)) / len(nodes) if nodes else 1.0
    pos_max = max(position_errors, default=0.0)
    size_max = max(size_errors, default=0.0)
    de_max = max((r["delta_e"] for r in color_rows), default=0.0)
    return {
        "completeness": round(completeness, 4),
        "position_error_max": round(pos_max, 5),
        "position_error_mean": round(
            sum(position_errors) / len(position_errors), 5
        )
        if position_errors
        else 0.0,
        "size_error_max": round(size_max, 5),
        "color_delta_e_max": round(de_max, 3),
        "color_samples": color_rows,
        "missing_shapes": missing,
        "pass": {
            "completeness": completeness >= 0.999,
            "position": pos_max < 0.02,
            "size": size_max < 0.05,
            "color": de_max < 5.0,
        },
    }


# --------------------------------------------------------------------------
# L1.5：原图对齐度
# --------------------------------------------------------------------------

def evaluate_l15(
    source_image: str,
    render_png: str,
    *,
    category: str = "default",
    baseline: Optional[BaselineStore] = None,
) -> dict:
    result = structure_diff(source_image, render_png).as_dict()
    result["category"] = category
    if baseline is not None:
        stats = baseline.stats(category)
        result["baseline"] = stats
        result["anomaly"] = baseline.is_anomaly(category, result["edge_ssim"])
    return result


# --------------------------------------------------------------------------
# L2：感知评分
# --------------------------------------------------------------------------

L2_DIMENSIONS = ("structure", "text", "color", "edges", "icons")


def parse_l2_scores(payload: dict) -> dict:
    out = {}
    scores = []
    for dim in L2_DIMENSIONS:
        item = payload.get(dim)
        if isinstance(item, dict):
            score = float(item.get("score", 0))
            out[dim] = {"score": score, **{k: v for k, v in item.items() if k != "score"}}
        elif isinstance(item, (int, float)):
            score = float(item)
            out[dim] = {"score": score}
        else:
            score = 0.0
            out[dim] = {"score": score, "issues": ["缺失维度"]}
        scores.append(score)
    mean = sum(scores) / len(scores) if scores else 0.0
    passed = all(s >= 3 for s in scores) and mean >= 4.0
    return {
        "dimensions": out,
        "mean": round(mean, 2),
        "pass": passed,
        "summary": payload.get("summary", ""),
    }


def aggregate_l1(rows: Sequence[dict]) -> dict:
    if not rows:
        return {"count": 0}
    keys = ("completeness", "position_error_max", "size_error_max", "color_delta_e_max")
    return {
        "count": len(rows),
        "mean": {k: round(sum(float(r[k]) for r in rows) / len(rows), 4) for k in keys},
        "max": {k: round(max(float(r[k]) for r in rows), 4) for k in keys},
        "pass_rate": {
            k: round(sum(1 for r in rows if r["pass"].get(k)) / len(rows), 4)
            for k in ("completeness", "position", "size", "color")
        },
    }


# --------------------------------------------------------------------------
# 数学 run 准确率（T001 金标准：数学主体/上下标/hat 内容正确性）
# --------------------------------------------------------------------------

# Unicode 上下标 → ASCII 折叠表：视觉模型既可能输出 LaTeX 风格（H_{i-1}）
# 也可能输出 Unicode 记号（Hᵢ₋₁），双方折叠到同一种形式才能比对。
# 按 Unicode 名称自动生成，避免手写形近字（ᵖ/ᵐ 之类）出错。
_SUP_WORDS = {
    "ZERO": "0", "ONE": "1", "TWO": "2", "THREE": "3", "FOUR": "4",
    "FIVE": "5", "SIX": "6", "SEVEN": "7", "EIGHT": "8", "NINE": "9",
    "TEN": "10", "PLUS": "+", "MINUS": "-", "EQUALS": "=",
    "LEFT PARENTHESIS": "(", "RIGHT PARENTHESIS": ")", "ASTERISK": "*",
    "EXCLAMATION MARK": "!", "FULL STOP": ".", "COMMA": ",",
}


def _fold_base(tail: str) -> Optional[str]:
    """从 'SUPERSCRIPT/SUBSCRIPT …' 名称尾部解析基础字符。"""
    tail = tail.replace(" SIGN", "")
    for pat in ("LATIN SMALL LETTER ", "LATIN CAPITAL LETTER ",
                "SMALL LETTER ", "CAPITAL LETTER "):
        if tail.startswith(pat):
            return tail[len(pat):].lower()
    return _SUP_WORDS.get(tail)


def _build_script_maps() -> tuple:
    sub, sup = {}, {}
    for cp in range(0x00A0, 0x2DA0):
        ch = chr(cp)
        try:
            nm = unicodedata.name(ch)
        except Exception:
            continue
        tail, kind = None, None
        if nm.startswith("SUPERSCRIPT "):
            tail, kind = nm[len("SUPERSCRIPT "):], sup
        elif nm.startswith("SUBSCRIPT "):
            tail, kind = nm[len("SUBSCRIPT "):], sub
        elif nm.startswith("LATIN SUBSCRIPT "):
            tail, kind = nm[len("LATIN SUBSCRIPT "):], sub
        elif nm.startswith("MODIFIER LETTER SMALL "):
            words = nm[len("MODIFIER LETTER SMALL "):].split()
            tail = words[0].lower() if len(words) == 1 else None
            kind = sup  # 修饰小写字母在图中等同上标
        if not tail or kind is None:
            continue
        base = tail if len(tail) == 1 and tail.isascii() else _fold_base(tail)
        if base:
            kind[ch] = base
    return sub, sup


_SUB_CHARS, _SUP_CHARS = _build_script_maps()


def _norm_math(value: str) -> str:
    """数学式规范化：NFC、去空格花括号与逗号、上下标记号折叠为 _x/^x。

    连续同种标记只标记一次（Hᵢ₋₁ → H_i-1，与 LaTeX H_{i-1} 同形）。
    """
    value = unicodedata.normalize("NFC", str(value))
    value = "".join(c for c in value if not c.isspace() and c not in "{}," "，")
    out: List[str] = []
    prev_marker: Optional[str] = None
    for ch in value:
        if ch in _SUB_CHARS:
            marker, base = "_", _SUB_CHARS[ch]
        elif ch in _SUP_CHARS:
            marker, base = "^", _SUP_CHARS[ch]
        else:
            out.append(ch)
            prev_marker = None
            continue
        if marker != prev_marker:
            out.append(marker)
        out.append(base)
        prev_marker = marker
    return "".join(out)


def _runs_to_math_text(text_spec: dict) -> str:
    """由 runs 还原 LaTeX 风格串：下标 _x、上标 ^x、accent 组合字符。"""
    parts: List[str] = []
    for run in text_spec.get("runs") or []:
        if not isinstance(run, dict):
            continue
        piece = str(run.get("text", ""))
        accent = run.get("accent", "none")
        if accent == "hat":
            piece += "\u0302"
        elif accent == "bar":
            piece += "\u0305"
        baseline = run.get("baseline", "normal")
        if baseline == "subscript":
            piece = "_" + piece
        elif baseline == "superscript":
            piece = "^" + piece
        parts.append(piece)
    return "".join(parts)


def _spec_math_candidates(spec: dict) -> List[str]:
    candidates: List[str] = []
    for node in spec.get("nodes", []):
        text = node.get("text") if isinstance(node, dict) else None
        if isinstance(text, dict):
            if text.get("runs"):
                candidates.append(_norm_math(_runs_to_math_text(text)))
            if text.get("content"):
                candidates.append(_norm_math(text["content"]))
    for edge in spec.get("edges", []):
        label = edge.get("label") if isinstance(edge, dict) else None
        if isinstance(label, dict) and label.get("text"):
            candidates.append(_norm_math(label["text"]))
    return candidates


def evaluate_math_runs(spec: dict, required_symbols: Sequence[str]) -> dict:
    """run 级字符准确率：每个关键数学符号须能匹配（i→t 类混淆必然失配）。

    主比对用折叠后的严格形式；当排版差异导致上下标分段（如 Unicode 无
    下标大写 N，GT 写作 ₙ₋₁）时，用去标记且忽略大小写的形式兜底，
    字符内容仍须全同。
    """
    candidates = _spec_math_candidates(spec)
    loose_candidates = [
        c.replace("_", "").replace("^", "").lower() for c in candidates
    ]
    missing: List[str] = []
    for symbol in required_symbols:
        want = _norm_math(symbol)
        want_loose = want.replace("_", "").replace("^", "").lower()
        found = want and any(
            want in full or (want_loose in loose if want_loose else False)
            for full, loose in zip(candidates, loose_candidates)
        )
        if not found:
            missing.append(str(symbol))
    checked = len(list(required_symbols))
    matched = checked - len(missing)
    return {
        "checked": checked,
        "matched": matched,
        "accuracy": round(matched / checked, 4) if checked else 1.0,
        "missing": missing,
    }


# --------------------------------------------------------------------------
# 解析准确度（对人工核对 ground truth，L1.5 层①）
# --------------------------------------------------------------------------

def _bbox_iou(a: dict, b: dict) -> float:
    ax0, ay0 = float(a.get("x", 0)), float(a.get("y", 0))
    ax1, ay1 = ax0 + float(a.get("w", 0)), ay0 + float(a.get("h", 0))
    bx0, by0 = float(b.get("x", 0)), float(b.get("y", 0))
    bx1, by1 = bx0 + float(b.get("w", 0)), by0 + float(b.get("h", 0))
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = ix * iy
    area_a = max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0)
    area_b = max(0.0, bx1 - bx0) * max(0.0, by1 - by0)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _norm_text(value) -> str:
    return "".join(str(value or "").split()).lower()


def match_nodes(gt_spec: dict, pred_spec: dict, iou_threshold: float = 0.3) -> dict:
    gt_nodes = [n for n in gt_spec.get("nodes", []) if isinstance(n, dict)]
    pred_nodes = [n for n in pred_spec.get("nodes", []) if isinstance(n, dict)]
    pairs = []
    for gi, g in enumerate(gt_nodes):
        for pi, p in enumerate(pred_nodes):
            iou = _bbox_iou(g.get("position") or {}, p.get("position") or {})
            if iou >= iou_threshold:
                pairs.append((iou, gi, pi))
    pairs.sort(reverse=True)
    used_g, used_p = set(), set()
    matches = []
    for iou, gi, pi in pairs:
        if gi in used_g or pi in used_p:
            continue
        used_g.add(gi)
        used_p.add(pi)
        matches.append({"gt": gt_nodes[gi], "pred": pred_nodes[pi], "iou": iou})
    missing = [gt_nodes[i] for i in range(len(gt_nodes)) if i not in used_g]
    extra = [pred_nodes[i] for i in range(len(pred_nodes)) if i not in used_p]
    return {"matches": matches, "missing": missing, "extra": extra}


def evaluate_parse_accuracy(gt_spec: dict, pred_spec: dict) -> dict:
    matched = match_nodes(gt_spec, pred_spec)
    matches = matched["matches"]
    text_ok = 0
    type_ok = 0
    fill_ok = 0
    deltas = []
    details = []
    for pair in matches:
        g, p = pair["gt"], pair["pred"]
        g_text = _norm_text((g.get("text") or {}).get("content", ""))
        p_text = _norm_text((p.get("text") or {}).get("content", ""))
        same_text = g_text == p_text
        same_type = g.get("type") == p.get("type")
        g_fill = (g.get("style") or {}).get("fill") or ""
        p_fill = (p.get("style") or {}).get("fill") or ""
        same_fill = str(g_fill).upper() == str(p_fill).upper()
        text_ok += int(same_text)
        type_ok += int(same_type)
        fill_ok += int(same_fill)
        if g_fill and p_fill:
            de = delta_e_2000(hex_to_rgb(g_fill), hex_to_rgb(p_fill))
            deltas.append(de)
        details.append(
            {
                "gt_id": g.get("id"),
                "pred_id": p.get("id"),
                "iou": round(pair["iou"], 4),
                "type_match": same_type,
                "text_match": same_text,
                "fill_match": same_fill,
            }
        )
    count = len(matches) or 1
    gt_count = len(gt_spec.get("nodes", []))
    pred_count = len(pred_spec.get("nodes", []))
    precision = len(matches) / pred_count if pred_count else 0.0
    recall = len(matches) / gt_count if gt_count else 0.0
    return {
        "gt_nodes": gt_count,
        "pred_nodes": pred_count,
        "matched": len(matches),
        "missing": len(matched["missing"]),
        "extra": len(matched["extra"]),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "type_match_rate": round(type_ok / count, 4),
        "text_match_rate": round(text_ok / count, 4),
        "fill_match_rate": round(fill_ok / count, 4),
        "mean_iou": round(sum(p["iou"] for p in matches) / count, 4),
        "color_delta_e_mean": round(sum(deltas) / len(deltas), 3) if deltas else None,
        "details": details,
    }


def aggregate_parse(rows: Sequence[dict]) -> dict:
    if not rows:
        return {"count": 0}
    keys = ("precision", "recall", "type_match_rate", "text_match_rate", "fill_match_rate", "mean_iou")
    return {
        "count": len(rows),
        "mean": {k: round(sum(float(r[k]) for r in rows) / len(rows), 4) for k in keys},
        "min": {k: round(min(float(r[k]) for r in rows), 4) for k in keys},
        "missing_total": sum(int(r["missing"]) for r in rows),
        "extra_total": sum(int(r["extra"]) for r in rows),
    }
