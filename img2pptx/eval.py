"""测试集与回归评测（方案 §10 / §11 / M5）。

数据集目录约定：
    testsets/<set>/<case_id>/source.png
    testsets/<set>/<case_id>/spec.json    人工核对后的 ground truth
    testsets/<set>/<case_id>/pred.json    可选：解析器输出（用于解析准确度）

本模块评估“给定 spec 的管线忠实度”与“GT 对齐度”；完整端到端复刻需接视觉模型。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from .baseline import BaselineStore
from .execution import build_and_render
from .metrics import (
    aggregate_l1,
    aggregate_parse,
    evaluate_l1,
    evaluate_l15,
    evaluate_math_runs,
    evaluate_parse_accuracy,
    parse_l2_scores,
)
from .prompts import L2_SCORE_PROMPT
from .schema import load_spec, validate_spec
from .vision import VisionClientBase, extract_json

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


@dataclass
class EvalCase:
    case_id: str
    root: Path
    source: Path
    gt_spec_path: Path
    pred_spec_path: Optional[Path] = None
    category: str = "default"


def discover_cases(dataset_dir: str | Path) -> List[EvalCase]:
    root = Path(dataset_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"数据集目录不存在：{dataset_dir}")
    cases: List[EvalCase] = []
    for case_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        spec_path = case_dir / "spec.json"
        if not spec_path.exists():
            continue
        sources = [p for p in case_dir.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES]
        if not sources:
            continue
        source = next((p for p in sources if p.stem.lower() == "source"), sources[0])
        pred = case_dir / "pred.json"
        category_file = case_dir / "category.txt"
        category = (
            category_file.read_text(encoding="utf-8").strip()
            if category_file.exists()
            else root.name
        )
        cases.append(
            EvalCase(
                case_id=case_dir.name,
                root=case_dir,
                source=source,
                gt_spec_path=spec_path,
                pred_spec_path=pred if pred.exists() else None,
                category=category or "default",
            )
        )
    return cases


def evaluate_case(
    case: EvalCase,
    out_dir: Path,
    *,
    vision: Optional[VisionClientBase] = None,
    score_l2: bool = False,
    dpi: Optional[int] = None,
    baseline_path: Optional[str] = None,
) -> dict:
    gt_spec = load_spec(case.gt_spec_path)
    validation = validate_spec(gt_spec)
    if not validation.ok:
        return {
            "case_id": case.case_id,
            "ok": False,
            "error": "ground truth spec 校验失败",
            "details": validation.summary(),
        }
    run = build_and_render(
        gt_spec, str(case.source), out_dir / case.case_id, name="gt", dpi=dpi
    )
    page = run.first_page
    l1 = evaluate_l1(
        gt_spec,
        run.report,
        source_image=str(case.source),
        canvas_width=float(gt_spec.get("canvas", {}).get("width", 1200)),
    )
    baseline = BaselineStore(baseline_path) if baseline_path else None
    l15 = evaluate_l15(
        str(case.source), page, category=case.category, baseline=baseline, spec=gt_spec
    )
    parse_accuracy = None
    if case.pred_spec_path:
        pred = load_spec(case.pred_spec_path)
        parse_accuracy = evaluate_parse_accuracy(gt_spec, pred)
    math_runs = None
    checklist_path = case.root / "math_symbols.json"
    if checklist_path.exists():
        checklist = json.loads(checklist_path.read_text(encoding="utf-8"))
        symbols = checklist.get("required_symbols") or []
        if symbols:
            math_runs = {"required": len(symbols), "gt": evaluate_math_runs(gt_spec, symbols)}
            if case.pred_spec_path:
                math_runs["pred"] = evaluate_math_runs(
                    load_spec(case.pred_spec_path), symbols
                )
    l2 = None
    if score_l2 and vision is not None:
        prompt = L2_SCORE_PROMPT
        resp = vision.generate(
            prompt, [str(case.source), page], stage="score", temperature=0.0
        )
        l2 = parse_l2_scores(extract_json(resp.text))
    return {
        "case_id": case.case_id,
        "ok": True,
        "category": case.category,
        "pptx": run.pptx_path,
        "render": page,
        "l1": l1,
        "l1_5": l15,
        "parse_accuracy": parse_accuracy,
        "math_runs": math_runs,
        "l2": l2,
    }


def evaluate_dataset(
    dataset_dir: str | Path,
    *,
    out_dir: Optional[str | Path] = None,
    vision: Optional[VisionClientBase] = None,
    score_l2: bool = False,
    dpi: Optional[int] = None,
    baseline_path: Optional[str] = None,
) -> dict:
    root = Path(dataset_dir)
    out = Path(out_dir) if out_dir else root / "_eval"
    out.mkdir(parents=True, exist_ok=True)
    cases = discover_cases(root)
    rows = [
        evaluate_case(
            case,
            out,
            vision=vision,
            score_l2=score_l2,
            dpi=dpi,
            baseline_path=baseline_path,
        )
        for case in cases
    ]
    ok_rows = [r for r in rows if r.get("ok")]
    report = {
        "dataset": str(root),
        "cases": rows,
        "l1": aggregate_l1([r["l1"] for r in ok_rows]),
        "l1_5": {
            "count": len(ok_rows),
            "edge_ssim_mean": round(
                sum(r["l1_5"]["edge_ssim"] for r in ok_rows) / len(ok_rows), 4
            )
            if ok_rows
            else None,
            "edge_ssim_min": round(
                min(r["l1_5"]["edge_ssim"] for r in ok_rows), 4
            )
            if ok_rows
            else None,
            "anomalies": [r["case_id"] for r in ok_rows if r["l1_5"].get("anomaly")],
        },
        "parse_accuracy": aggregate_parse(
            [r["parse_accuracy"] for r in ok_rows if r.get("parse_accuracy")]
        ),
        "math_runs": _aggregate_math(rows),
        "l2": {
            "mean": round(
                sum(r["l2"]["mean"] for r in ok_rows if r.get("l2"))
                / max(1, sum(1 for r in ok_rows if r.get("l2"))),
                2,
            )
            if any(r.get("l2") for r in ok_rows)
            else None,
            "pass_rate": round(
                sum(1 for r in ok_rows if r.get("l2") and r["l2"]["pass"])
                / max(1, sum(1 for r in ok_rows if r.get("l2"))),
                4,
            )
            if any(r.get("l2") for r in ok_rows)
            else None,
        },
    }
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "report.md").write_text(_render_markdown(report), encoding="utf-8")
    return report


def _aggregate_math(rows: list) -> Optional[dict]:
    """汇总含 math_symbols.json 清单用例的 run 级数学符号准确率。"""
    gt = [r["math_runs"]["gt"] for r in rows if r.get("ok") and r.get("math_runs")]
    pred = [
        r["math_runs"]["pred"]
        for r in rows
        if r.get("ok") and r.get("math_runs") and r["math_runs"].get("pred")
    ]
    if not gt:
        return None
    agg = {
        "count": len(gt),
        "gt_accuracy_mean": round(sum(g["accuracy"] for g in gt) / len(gt), 4),
        "gt_missing_total": sum(len(g["missing"]) for g in gt),
    }
    if pred:
        agg["pred_accuracy_mean"] = round(
            sum(p["accuracy"] for p in pred) / len(pred), 4
        )
        agg["pred_missing_total"] = sum(len(p["missing"]) for p in pred)
    return agg


def _render_markdown(report: dict) -> str:
    l1 = report.get("l1") or {}
    l15 = report.get("l1_5") or {}
    parse = report.get("parse_accuracy") or {}
    math_agg = report.get("math_runs") or {}
    lines = [
        f"# 评测报告：{Path(report['dataset']).name}",
        "",
        f"- 用例数：{l1.get('count', 0)}",
        f"- L1 完整率：{l1.get('mean', {}).get('completeness')}",
        f"- L1 位置误差均值：{l1.get('mean', {}).get('position_error_max')}",
        f"- L1 尺寸误差均值：{l1.get('mean', {}).get('size_error_max')}",
        f"- L1 色差 ΔE2000 均值：{l1.get('mean', {}).get('color_delta_e_max')}",
        f"- L1.5 边缘 SSIM 均值/最小：{l15.get('edge_ssim_mean')} / {l15.get('edge_ssim_min')}",
        f"- 解析准确度（若有 pred.json）：{parse.get('mean')}",
    ]
    if math_agg:
        lines.append(
            f"- 数学符号 runs 准确率（gt / pred）：{math_agg.get('gt_accuracy_mean')}"
            f" / {math_agg.get('pred_accuracy_mean')}，gt 缺失符号数："
            f"{math_agg.get('gt_missing_total')}"
        )
    lines += [
        "",
        "| case | edge SSIM | 完整率 | pos max | size max | ΔE max | 数学 |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in report.get("cases", []):
        if not row.get("ok"):
            lines.append(f"| {row['case_id']} | — | — | — | — | — | — |")
            continue
        l1r = row["l1"]
        math_cell = "—"
        if row.get("math_runs"):
            mr = row["math_runs"].get("pred") or row["math_runs"].get("gt")
            math_cell = f"{mr['accuracy']:.2f}({len(mr['missing'])})"
        lines.append(
            f"| {row['case_id']} | {row['l1_5']['edge_ssim']:.3f} | "
            f"{l1r['completeness']:.3f} | {l1r['position_error_max']:.4f} | "
            f"{l1r['size_error_max']:.4f} | {l1r['color_delta_e_max']:.2f} | "
            f"{math_cell} |"
        )
    return "\n".join(lines) + "\n"
