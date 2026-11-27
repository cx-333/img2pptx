"""交付门禁（复盘 P0-C）：取消“豁免后不再展示”的静默放行通道。

指标职责边界（必须在文档/报告中明示）：
- L1 执行完整率：spec 是否被完整执行，不代表解析正确；
- L1.5 配准 SSIM：结构性缺失/明显几何偏差，不代表小字与数学内容正确；
- L2 强制枚举：多/少元素与语义差异，不保证差异可自动修复。

终态：
- passed      全部门禁通过，可标记“自动通过”；
- conditional 可编辑 PPT 正常生成，但必须附待确认清单与定位图（“有条件交付”）；
- failed      结构骨架/主数据流错误，不建议使用（“不通过”）。
"""
from __future__ import annotations

from typing import List, Optional

L2_MEAN_MIN = 4.0
L2_SINGLE_MIN = 3.0
COMPLETENESS_FLOOR = 0.8


def compute_delivery_gate(
    *,
    routing_issues: Optional[List[dict]] = None,
    l1: Optional[dict] = None,
    l2: Optional[dict] = None,
    refine: Optional[dict] = None,
    math_conflicts: Optional[List[str]] = None,
) -> dict:
    """按硬规则汇总门禁结论；任一拦截项命中即不得标记“自动通过”。"""
    reasons: List[str] = []
    if routing_issues:
        reasons.append(f"{len(routing_issues)} 项连线几何问题待修正：" + "、".join(str(i.get("edge_id")) for i in routing_issues[:8]))
    unresolved_diffs = [
        row for row in (refine or {}).get("diff_ledger", [])
        if row.get("status") == "unresolved"
    ]
    math_conflicts = list(math_conflicts or [])
    for name, passed in (l1 or {}).get('pass', {}).items():
        if not passed:
            reasons.append(f'L1 {name} 未通过')
    if refine and refine.get('stopped') in {'build_error', 'vision_error', 'invalid_spec'}:
        reasons.append('自动校正中断：' + refine['stopped'])

    # 结构骨架错误：spec 都没执行完整，直接不通过
    if l1 and float(l1.get("completeness", 1.0)) < COMPLETENESS_FLOOR:
        return {
            "status": "failed",
            "reasons": [
                f"L1 执行完整率 {l1.get('completeness')} 低于 {COMPLETENESS_FLOOR}，"
                "结构骨架或主数据流可能错误"
            ],
            "unresolved_diffs": unresolved_diffs,
            "math_conflicts": math_conflicts,
            "note": "不建议使用该交付物；请核对解析结果或人工修正 spec。",
        }

    if unresolved_diffs:
        targets = "、".join(
            str(row.get("target", "?")) for row in unresolved_diffs[:8]
        )
        reasons.append(
            f"{len(unresolved_diffs)} 项差异两次修正仍失败（{targets}），进入待确认清单"
        )
    if math_conflicts:
        reasons.append(
            f"{len(math_conflicts)} 处数学文本视觉/OCR 分歧未确认，禁止静默采用 OCR"
        )
    if l2:
        mean = l2.get("mean")
        if mean is not None and float(mean) < L2_MEAN_MIN:
            reasons.append(f"L2 均值 {mean} < {L2_MEAN_MIN}")
        dimensions = l2.get("dimensions", l2)
        for dim in ("structure", "text", "color", "edges", "icons"):
            entry = dimensions.get(dim)
            score = entry.get("score") if isinstance(entry, dict) else entry
            if score is not None and float(score) < L2_SINGLE_MIN:
                reasons.append(f"L2 单项 {dim}={score} < {L2_SINGLE_MIN}")
        structure = dimensions.get("structure")
        if isinstance(structure, dict):
            missing = list(structure.get("missing") or [])
            extra = list(structure.get("extra") or [])
            if missing or extra:
                reasons.append(
                    f"L2 结构枚举存在未解释差异：缺 {len(missing)} / 多 {len(extra)}"
                )

    status = "conditional" if reasons else "passed"
    note = (
        "以下数学符号与长连接建议人工核对；可按元素 ID 对话修正后重新交付。"
        if reasons
        else "SSIM 通过不代表文字正确；文字与数学内容以对比图人工抽查为准。"
    )
    return {
        "status": status,
        "reasons": reasons,
        "unresolved_diffs": unresolved_diffs,
        "math_conflicts": math_conflicts,
        "note": note,
    }
