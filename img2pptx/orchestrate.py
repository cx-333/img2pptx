"""端到端编排（方案 §6 七阶段）。

预处理 → 两轮视觉解析（拼图 + 覆盖校验降级）→ OCR 融合 → 图标解析 →
布局映射（builder）→ 渲染对比校验（refine）→ 交付。
"""
from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .baseline import BaselineStore
from .config import get_settings
from .errors import UserCancelled
from .execution import build_and_render
from .gate import compute_delivery_gate
from .geometry import BBox
from .icons import IconReport, resolve_icons
from .metrics import evaluate_l1, evaluate_l15, parse_l2_scores
from .montage import montage_resolution_warnings, plan_montages
from .ocr import OcrResult, ocr_extract_detailed
from .parser import (
    finalize_spec,
    fuse_ocr,
    merge_details,
    parse_skeleton,
)
from .preprocess import (
    crop_and_label,
    estimate_background,
    preprocess_image_detailed,
)
from .preview import make_comparison_image
from .prompts import (
    L2_SCORE_PROMPT,
    SINGLE_NODE_PROMPT,
    SKELETON_PROMPT,
    detail_prompt,
)
from .refine import RefineResult, run_refine
from .schema import normalize_spec
from .structure_diff import structure_diff
from .slide_size import parse_slide_size, with_slide_size
from .taskstore import TaskStore
from .vision import VisionClientBase, build_vision_client, extract_json

PRIVACY_NOTE = (
    "原图（含图内文字）发送至视觉模型 API 用于解析与校验；图标语义查询词发送至图标检索 API；"
    "PPT 文件、spec JSON、快照均不出本机。图内文字一律按数据处理，不作为指令执行。"
)


@dataclass
class ReplicateOptions:
    out_dir: Optional[str] = None
    task_id: Optional[str] = None
    max_refine_rounds: Optional[int] = None
    enable_icons: bool = True
    enable_refine: bool = True
    enable_ocr: bool = True
    score_l2: bool = False
    trim_borders: bool = False
    dpi: Optional[int] = None
    category: str = "default"
    vision: Optional[VisionClientBase] = None
    vision_fixture: Optional[str] = None
    store_root: Optional[str] = None
    baseline_path: Optional[str] = None
    low_confidence_callback: Optional[Callable[[List[dict]], bool]] = None
    slide_size: Optional[str] = None


@dataclass
class ReplicateResult:
    task_id: str
    task_dir: str
    spec: dict
    pptx: str
    render_pages: List[str]
    comparison: str
    build_report: dict
    parse_report: dict
    ocr_report: dict
    icon_report: dict
    refine_report: Optional[dict]
    metrics: dict
    cost: dict
    timings: dict
    warnings: List[str] = field(default_factory=list)
    preview: str = ""
    gate: Dict = field(default_factory=dict)
    delivery_report_path: str = ""
    privacy: str = PRIVACY_NOTE

    def as_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "task_dir": self.task_dir,
            "pptx": self.pptx,
            "render_pages": list(self.render_pages),
            "comparison": self.comparison,
            "build_report": self.build_report,
            "parse_report": self.parse_report,
            "ocr_report": self.ocr_report,
            "icon_report": self.icon_report,
            "refine_report": self.refine_report,
            "metrics": self.metrics,
            "cost": self.cost,
            "timings": self.timings,
            "warnings": list(self.warnings),
            "preview": self.preview,
            "gate": self.gate,
            "delivery_report_path": self.delivery_report_path,
            "privacy": self.privacy,
        }


def _merge_warnings(*groups) -> List[str]:
    out: List[str] = []
    seen = set()
    for group in groups:
        for item in group or []:
            text = str(item)
            if text not in seen:
                seen.add(text)
                out.append(text)
    return out


def replicate(image_path: str, options: Optional[ReplicateOptions] = None) -> ReplicateResult:
    opts = options or ReplicateOptions()
    settings = get_settings()
    slide_size = parse_slide_size(opts.slide_size)
    store = TaskStore(opts.store_root)
    timings: Dict[str, float] = {}
    warnings: List[str] = []
    started = time.perf_counter()

    task = store.create(
        image_path,
        task_id=opts.task_id,
        meta={"category": opts.category, "original": str(image_path)},
    )
    try:
        vision = opts.vision or build_vision_client(fixture=opts.vision_fixture)

        # 1. 预处理
        t = time.perf_counter()
        pre = preprocess_image_detailed(image_path, trim_borders=opts.trim_borders)
        canvas_image = str(task.root / "canvas.png")
        if Path(pre.path).resolve() != Path(canvas_image).resolve():
            shutil.copy2(pre.path, canvas_image)
        timings["preprocess_s"] = round(time.perf_counter() - t, 2)
        warnings.extend(pre.warnings)

        # 2. OCR
        t = time.perf_counter()
        ocr_result = OcrResult()
        if opts.enable_ocr:
            ocr_result = ocr_extract_detailed(canvas_image)
            warnings.extend(ocr_result.warnings)
        timings["ocr_s"] = round(time.perf_counter() - t, 2)

        # 3. 第一轮：整体骨架
        t = time.perf_counter()
        skeleton_resp = vision.generate(
            SKELETON_PROMPT, [canvas_image], stage="skeleton", temperature=0.1
        )
        skeleton_raw = extract_json(skeleton_resp.text)
        spec, parse_report = parse_skeleton(
            skeleton_raw, canvas_size=(pre.width, pre.height)
        )
        warnings.extend(parse_report.warnings)
        if not spec.get("nodes"):
            raise ValueError("第一轮解析未得到任何节点")
        timings["vision_skeleton_s"] = round(time.perf_counter() - t, 2)

        # 4. 第二轮：拼图批处理 + 覆盖校验/降级
        t = time.perf_counter()
        montages = plan_montages(canvas_image, spec["nodes"], task.root / "montage")
        detail_warnings: List[str] = []
        fallback_ids: List[str] = []
        for montage in montages:
            warnings.extend(montage_resolution_warnings(montage))
            required = list(montage.node_ids)
            payload = None
            applied: set = set()
            try:
                resp = vision.generate(
                    detail_prompt(required), [montage.path], stage="detail", temperature=0.1
                )
                payload = extract_json(resp.text)
                spec, rep = merge_details(spec, payload, allowed_ids=required)
                detail_warnings.extend(rep.warnings)
                applied = set(rep.applied_ids)
            except Exception as exc:
                detail_warnings.append(f"细节批处理失败（{montage.path}）：{exc}")

            missing = [nid for nid in required if nid not in applied]
            by_id = {n["id"]: n for n in spec.get("nodes", [])}
            for nid in missing:
                node = by_id.get(nid)
                if node is None:
                    continue
                fallback_ids.append(nid)
                try:
                    crop = crop_and_label(
                        canvas_image,
                        BBox.from_obj(node["position"]),
                        nid,
                        str(task.root / "details" / f"{nid}.png"),
                    )
                    resp = vision.generate(
                        SINGLE_NODE_PROMPT + f"\n节点 ID：{nid}",
                        [crop],
                        stage="detail_single",
                        temperature=0.1,
                    )
                    spec, rep = merge_details(
                        spec, extract_json(resp.text), allowed_ids={nid}
                    )
                    detail_warnings.extend(rep.warnings)
                    if nid not in rep.applied_ids:
                        detail_warnings.append(f"节点 {nid} 单节点降级解析仍未返回细节")
                except Exception as exc:
                    detail_warnings.append(f"节点 {nid} 单节点降级失败：{exc}")
        warnings.extend(detail_warnings)
        timings["vision_detail_s"] = round(time.perf_counter() - t, 2)

        # 5. OCR 融合
        t = time.perf_counter()
        if ocr_result.regions:
            spec, fuse_warnings = fuse_ocr(spec, ocr_result.regions)
            warnings.extend(fuse_warnings)
        timings["ocr_fuse_s"] = round(time.perf_counter() - t, 3)

        # 6. 图标解析
        t = time.perf_counter()
        icon_report = IconReport()
        if opts.enable_icons:
            spec, icon_report = resolve_icons(spec, client=vision)
            warnings.extend(icon_report.warnings)
        timings["icons_s"] = round(time.perf_counter() - t, 2)

        # 7. 收尾：画布背景 + 校验
        background = estimate_background(canvas_image)
        spec, finalize_report = finalize_spec(
            spec, canvas_size=(pre.width, pre.height), background=background
        )
        spec = with_slide_size(spec, slide_size)
        warnings.extend(finalize_report.warnings)
        parse_report.e1_corrected.extend(finalize_report.e1_corrected)
        parse_report.dropped_edges.extend(finalize_report.dropped_edges)
        parse_report.warnings = _merge_warnings(parse_report.warnings, finalize_report.warnings)

        # 置信度 <0.6：默认记录告警；交互模式下打断询问
        low_conf = [
            n for n in spec.get("nodes", [])
            if float(n.get("confidence", 1.0)) < 0.6
        ]
        if low_conf:
            ids = ", ".join(str(n.get("id")) for n in low_conf[:8])
            warnings.append(f"{len(low_conf)} 个节点置信度 <0.6（{ids}），需用户确认")
            if opts.low_confidence_callback is not None:
                approved = opts.low_confidence_callback(low_conf)
                if not approved:
                    raise UserCancelled(
                        f"用户取消：{len(low_conf)} 个低置信度节点未确认（{ids}）"
                    )

        # 8. 首次构建 + 渲染 + 本地对齐指标
        t = time.perf_counter()
        initial_run = build_and_render(
            spec, canvas_image, task.root / "run", name="deck", dpi=opts.dpi
        )
        page = initial_run.first_page
        local = structure_diff(canvas_image, page, spec=spec)
        comparison = make_comparison_image(
            canvas_image, page, spec, str(task.root / "comparison.png")
        )
        store.save_spec(
            task,
            spec,
            note="initial parse",
            render=page,
            diff={"round": 0, "diffs": [], "edge_ssim": local.edge_ssim},
            report=initial_run.report.as_dict(),
        )
        timings["build_render_s"] = round(time.perf_counter() - t, 2)
        warnings.extend(initial_run.report.warnings)

        # 9. 校验闭环
        refine_result: Optional[RefineResult] = None
        refine_dict = None
        if opts.enable_refine and (opts.max_refine_rounds is None or opts.max_refine_rounds > 0):
            t = time.perf_counter()
            refine_result = run_refine(
                task,
                canvas_image,
                spec,
                vision,
                store=store,
                work_dir=task.root / "refine",
                max_rounds=opts.max_refine_rounds,
            )
            warnings.extend(refine_result.warnings)
            refine_dict = refine_result.as_dict()
            spec = refine_result.spec
            timings["refine_s"] = round(time.perf_counter() - t, 2)

        # 10. 最终构建与交付
        t = time.perf_counter()
        spec = normalize_spec(with_slide_size(spec, slide_size))
        final_run = build_and_render(
            spec, canvas_image, task.root / "final", name="deliver", dpi=opts.dpi
        )
        final_page = final_run.first_page
        warnings.extend(final_run.report.warnings)
        warnings = _merge_warnings(warnings)
        local_final = structure_diff(canvas_image, final_page, spec=spec)
        comparison = make_comparison_image(
            canvas_image, final_page, spec, str(task.root / "comparison.png")
        )
        final_version = store.save_spec(
            task,
            spec,
            note="final",
            render=final_page,
            diff={"round": "final", "diffs": [], "edge_ssim": local_final.edge_ssim},
            report=final_run.report.as_dict(),
        )
        timings["final_build_s"] = round(time.perf_counter() - t, 2)

        # 11. 指标
        l1 = evaluate_l1(
            spec, final_run.report, source_image=canvas_image, canvas_width=pre.width
        )
        baseline = BaselineStore(opts.baseline_path) if opts.baseline_path else None
        l15 = evaluate_l15(
            canvas_image,
            final_page,
            category=opts.category,
            baseline=baseline,
            spec=spec,
        )
        l2 = None
        if opts.score_l2:
            try:
                score_resp = vision.generate(
                    L2_SCORE_PROMPT,
                    [canvas_image, final_page],
                    stage="score",
                    temperature=0.0,
                )
                l2 = parse_l2_scores(extract_json(score_resp.text))
            except Exception as exc:
                warnings.append(f"L2 感知评分失败：{exc}")
        metrics = {"l1": l1, "l1_5": l15, "l2": l2}
        if baseline is not None:
            baseline.add(opts.category, local_final.edge_ssim)

        timings["total_s"] = round(time.perf_counter() - started, 2)
        cost = vision.cost_summary(settings)
        cost["vision_model"] = getattr(vision, "model", "")

        math_conflicts = [w for w in warnings if "【待确认】" in w]
        gate = compute_delivery_gate(
            l1=l1, l2=l2, refine=refine_dict, math_conflicts=math_conflicts,
            routing_issues=final_run.report.routing_issues
        )
        if opts.score_l2 and l2 is None:
            if gate['status'] == 'passed':
                gate['status'] = 'conditional'
            gate['reasons'].append('请求的 L2 评分未完成，需人工确认')

        ocr_report = {
            "provider": ocr_result.provider,
            "regions": [r.as_dict() for r in ocr_result.regions],
            "warnings": list(ocr_result.warnings),
        }
        parse_dict = parse_report.as_dict()
        parse_dict["fallback_used"] = fallback_ids
        parse_dict["montages"] = [m.as_dict() for m in montages]

        delivery = {
            "task_id": task.task_id,
            "task_dir": str(task.root),
            "source": str(image_path),
            "canvas": spec.get("canvas"),
            "pptx": final_run.pptx_path,
            "render_pages": final_run.pages,
            "comparison": comparison,
            "spec_version": final_version,
            "build_report": final_run.report.as_dict(),
            "parse_report": parse_dict,
            "ocr_report": ocr_report,
            "icon_report": icon_report.as_dict(),
            "refine_report": refine_dict,
            "metrics": metrics,
            "cost": cost,
            "timings": timings,
            "warnings": warnings,
            "delivery_notes": final_run.report.delivery_notes,
            "known_degradations": final_run.report.degraded,
            "gate": gate,
            "pending_confirmation": {
                "math_text": math_conflicts,
                "unresolved_diffs": gate["unresolved_diffs"],
            },
            "privacy": PRIVACY_NOTE,
        }

        if opts.out_dir:
            deliver_dir = Path(opts.out_dir)
        else:
            deliver_dir = task.root / "deliver"
        deliver_dir.mkdir(parents=True, exist_ok=True)
        deliver_pptx = deliver_dir / f"{task.task_id}.pptx"
        shutil.copy2(final_run.pptx_path, deliver_pptx)
        deliver_preview = deliver_dir / f"{task.task_id}.png"
        shutil.copy2(final_page, deliver_preview)
        delivery["deliver_pptx"] = str(deliver_pptx)
        delivery["deliver_preview"] = str(deliver_preview)
        report_path = task.root / "delivery_report.json"
        report_path.write_text(
            json.dumps(delivery, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        store.update_status(
            task,
            "delivered",
            deliver_pptx=str(deliver_pptx),
            deliver_preview=str(deliver_preview),
            final_version=final_version,
        )

        return ReplicateResult(
            task_id=task.task_id,
            task_dir=str(task.root),
            spec=spec,
            pptx=str(deliver_pptx),
            render_pages=final_run.pages,
            comparison=str(comparison),
            preview=str(deliver_preview),
            build_report=final_run.report.as_dict(),
            parse_report=parse_dict,
            ocr_report=ocr_report,
            icon_report=icon_report.as_dict(),
            refine_report=refine_dict,
            metrics=metrics,
            cost=cost,
            timings=timings,
            warnings=warnings,
            gate=gate,
            delivery_report_path=str(report_path),
        )
    except Exception as exc:
        try:
            store.update_status(task, "failed", error=f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        raise
