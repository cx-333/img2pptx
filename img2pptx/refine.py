"""渲染对比校验闭环（方案 §6.6 / M3）。

render → 视觉差异清单 → 归一化哈希（豁免）→ 按 modify/add/remove 更新 spec
→ 重建并保留快照 → 收敛判据：剔除豁免项后差异数连续两轮不下降则停止并回滚最优。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from .config import get_settings
from .errors import VisionError
from .execution import build_and_render
from .parser import parse_diff_ops
from .preview import make_annotated_render
from .prompts import diff_prompt, spec_summary
from .schema import validate_spec
from .spec_ops import ExemptionTracker, apply_ops
from .structure_diff import structure_diff
from .taskstore import Task
from .vision import VisionClientBase, extract_json


@dataclass
class RefineResult:
    spec: dict
    rounds: List[dict] = field(default_factory=list)
    converged: bool = False
    stopped: str = ""
    best_version: int = 0
    exempt_hashes: List[str] = field(default_factory=list)
    diff_ledger: List[dict] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    final_render: Optional[str] = None

    def as_dict(self) -> dict:
        return {
            "converged": self.converged,
            "stopped": self.stopped,
            "best_version": self.best_version,
            "exempt_hashes": list(self.exempt_hashes),
            "diff_ledger": list(self.diff_ledger),
            "unresolved": [r for r in self.diff_ledger if r.get("status") == "unresolved"],
            "rounds": list(self.rounds),
            "warnings": list(self.warnings),
            "final_render": self.final_render,
        }


def run_refine(
    task: Task,
    source_image: str,
    spec: dict,
    vision: VisionClientBase,
    *,
    store,
    work_dir: str | Path,
    max_rounds: Optional[int] = None,
) -> RefineResult:
    settings = get_settings()
    max_rounds = settings.max_refine_rounds if max_rounds is None else max_rounds
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    tracker = ExemptionTracker(settings.exempt_after_retries)
    result = RefineResult(spec=spec)
    current = spec
    best_key = None
    best_version = 0
    best_spec = None
    prev_count: Optional[int] = None
    no_improve = 0

    for round_idx in range(1, max_rounds + 1):
        try:
            run = build_and_render(
                current,
                source_image,
                work / f"round{round_idx}",
                name=f"round{round_idx}",
            )
        except Exception as exc:
            result.warnings.append(f"第 {round_idx} 轮构建/渲染失败：{exc}")
            result.stopped = "build_error"
            break
        page = run.first_page
        local = structure_diff(source_image, page, spec=current)
        annotated = make_annotated_render(
            page, current, str(work / f"round{round_idx}" / "annotated.png")
        )

        try:
            resp = vision.generate(
                diff_prompt(spec_summary(current)),
                [source_image, annotated],
                stage="diff",
                temperature=0.1,
            )
            ops = parse_diff_ops(extract_json(resp.text))
        except (VisionError, ValueError) as exc:
            result.warnings.append(f"第 {round_idx} 轮差异分析失败：{exc}")
            result.stopped = "vision_error"
            break

        active, exempt = tracker.update(ops)
        diff_payload = {
            "round": round_idx,
            "diffs": active,
            "exempt_hashes": exempt,
            "edge_ssim": local.edge_ssim,
            "gray_ssim": local.gray_ssim,
        }
        version = store.save_spec(
            task,
            current,
            note=f"refine round {round_idx}",
            render=page,
            diff=diff_payload,
            report={
                "edge_ssim": local.edge_ssim,
                "diff_count": len(active),
                "round": round_idx,
            },
        )
        key = (len(active), -local.edge_ssim)
        if best_key is None or key < best_key:
            best_key = key
            best_version = version
            best_spec = current

        result.rounds.append(
            {
                "round": round_idx,
                "version": version,
                "diff_count": len(active),
                "exempt": len(exempt),
                "edge_ssim": round(local.edge_ssim, 4),
                "ops": active,
            }
        )

        if not active:
            result.converged = True
            result.stopped = (
                "converged_with_exemptions" if exempt else "converged"
            )
            break

        if prev_count is not None and len(active) >= prev_count:
            no_improve += 1
        else:
            no_improve = 0
        prev_count = len(active)
        if no_improve >= 2:
            result.stopped = "no_improvement"
            break

        applied = apply_ops(current, active)
        result.warnings.extend(applied.warnings)
        if not applied.changed:
            result.stopped = "no_applicable_ops"
            break
        current = applied.spec
        validation = validate_spec(current)
        if not validation.ok:
            result.warnings.append("修改后的 spec 未通过校验，回滚到上一版")
            result.warnings.extend(v.message for v in validation.errors)
            result.stopped = "invalid_spec"
            break

    if not result.stopped:
        result.stopped = "max_rounds"
    result.spec = best_spec if best_spec is not None else current
    result.best_version = best_version
    result.exempt_hashes = tracker.exempt_hashes
    result.diff_ledger = tracker.ledger()
    if best_spec is not None and result.stopped not in ("converged", "converged_with_exemptions"):
        try:
            restored = store.restore(task, best_version)
            result.spec = restored
            result.warnings.append(f"已回滚到历史最优 v{best_version}")
        except Exception as exc:
            result.warnings.append(f"回滚 v{best_version} 失败：{exc}")

    final_run = None
    try:
        final_run = build_and_render(
            result.spec, source_image, work / "final", name="final"
        )
        result.final_render = final_run.first_page
    except Exception as exc:
        result.warnings.append(f"最终渲染失败：{exc}")

    (work / "refine_report.json").write_text(
        json.dumps(result.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result
