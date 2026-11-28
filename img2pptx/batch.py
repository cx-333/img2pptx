"""批量模式（方案 §13）：文件夹输入、逐图独立任务目录、单张失败不中断。"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from .config import get_settings
from .orchestrate import ReplicateOptions, replicate
from .slide_size import parse_slide_size
from .vision import VisionClientBase, build_vision_client

DEFAULT_PATTERNS = ("*.png", "*.jpg", "*.jpeg", "*.bmp", "*.webp")


@dataclass
class BatchItem:
    image: str
    ok: bool
    task_id: str = ""
    pptx: str = ""
    error: str = ""
    duration_s: float = 0.0
    cost: dict = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    intervention_free: bool = False

    def as_dict(self) -> dict:
        return {
            "image": self.image,
            "ok": self.ok,
            "task_id": self.task_id,
            "pptx": self.pptx,
            "error": self.error,
            "duration_s": round(self.duration_s, 2),
            "cost": self.cost,
            "warnings": self.warnings,
            "intervention_free": self.intervention_free,
        }


@dataclass
class BatchReport:
    out_dir: str
    items: List[BatchItem] = field(default_factory=list)
    totals: dict = field(default_factory=dict)
    started_at: str = ""
    finished_at: str = ""

    def as_dict(self) -> dict:
        successes = [i for i in self.items if i.ok]
        failures = [i for i in self.items if not i.ok]
        return {
            "out_dir": self.out_dir,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "count": len(self.items),
            "success_count": len(successes),
            "failure_count": len(failures),
            "successes": [i.as_dict() for i in successes],
            "failures": [i.as_dict() for i in failures],
            "totals": self.totals,
        }


def discover_images(input_dir: str | Path, patterns: Sequence[str] = DEFAULT_PATTERNS) -> List[Path]:
    root = Path(input_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"输入目录不存在：{input_dir}")
    found: Dict[str, Path] = {}
    for pattern in patterns:
        for path in root.glob(pattern):
            if path.is_file():
                found[str(path.resolve()).lower()] = path
    return sorted(found.values(), key=lambda p: p.name.lower())


def _sum_costs(items: Sequence[BatchItem]) -> dict:
    keys = ("calls", "prompt_tokens", "completion_tokens", "total_tokens", "latency_s", "estimated_cost")
    totals = {k: 0 for k in keys}
    for item in items:
        for key in keys:
            value = item.cost.get(key)
            if isinstance(value, (int, float)):
                totals[key] += value
    totals["latency_s"] = round(totals["latency_s"], 2)
    totals["estimated_cost"] = round(totals["estimated_cost"], 6)
    return totals


def run_batch(
    input_dir: str | Path,
    *,
    out_dir: Optional[str] = None,
    patterns: Sequence[str] = DEFAULT_PATTERNS,
    concurrency: Optional[int] = None,
    vision_fixture: Optional[str] = None,
    vision_factory: Optional[Callable[[], VisionClientBase]] = None,
    enable_icons: bool = True,
    enable_refine: bool = True,
    enable_ocr: bool = True,
    max_refine_rounds: Optional[int] = None,
    category: str = "default",
    store_root: Optional[str] = None,
    dpi: Optional[int] = None,
    slide_size: Optional[str] = None,
) -> BatchReport:
    parse_slide_size(slide_size)
    settings = get_settings()
    concurrency = max(1, concurrency or settings.batch_concurrency)
    images = discover_images(input_dir, patterns)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = Path(out_dir) if out_dir else settings.output_dir / f"batch_{stamp}"
    out.mkdir(parents=True, exist_ok=True)

    def worker(image: Path) -> BatchItem:
        started = time.perf_counter()
        try:
            vision = vision_factory() if vision_factory else build_vision_client(
                fixture=vision_fixture
            )
            options = ReplicateOptions(
                out_dir=str(out / f"{image.stem}_{image.suffix.lstrip('.').lower()}"),
                vision=vision,
                enable_icons=enable_icons,
                enable_refine=enable_refine,
                enable_ocr=enable_ocr,
                max_refine_rounds=max_refine_rounds,
                category=category,
                store_root=store_root,
                dpi=dpi,
                slide_size=slide_size,
            )
            result = replicate(str(image), options)
            warnings = list(getattr(result, "warnings", []) or [])
            metrics = getattr(result, "metrics", {}) or {}
            l1_pass = all((metrics.get("l1") or {}).get("pass", {}).values())
            intervention_free = l1_pass and not any(
                ("置信度" in w) or ("待确认" in w) for w in warnings
            )
            return BatchItem(
                image=str(image),
                ok=True,
                task_id=result.task_id,
                pptx=result.pptx,
                duration_s=time.perf_counter() - started,
                cost=result.cost,
                warnings=warnings,
                intervention_free=intervention_free,
            )
        except Exception as exc:
            return BatchItem(
                image=str(image),
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                duration_s=time.perf_counter() - started,
            )

    report = BatchReport(
        out_dir=str(out), started_at=datetime.now().isoformat(timespec="seconds")
    )
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {pool.submit(worker, image): image for image in images}
        for future in as_completed(futures):
            report.items.append(future.result())
    report.items.sort(key=lambda i: i.image.lower())
    report.finished_at = datetime.now().isoformat(timespec="seconds")
    report.totals = _sum_costs(report.items)
    durations = [i.duration_s for i in report.items]
    report.totals["duration_s"] = round(sum(durations), 2)
    report.totals["success_rate"] = (
        round(sum(1 for i in report.items if i.ok) / len(report.items), 4)
        if report.items
        else 0.0
    )
    report.totals["p50_s"] = round(_percentile(durations, 50), 2)
    report.totals["p90_s"] = round(_percentile(durations, 90), 2)
    report.totals["intervention_free_rate"] = (
        round(sum(1 for i in report.items if i.intervention_free) / len(report.items), 4)
        if report.items
        else 0.0
    )
    payload = report.as_dict()
    (out / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "summary.txt").write_text(_render_text(payload), encoding="utf-8")
    return report


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(
        len(ordered) - 1,
        max(0, int(round((pct / 100.0) * (len(ordered) - 1)))),
    )
    return ordered[index]


def _render_text(payload: dict) -> str:
    lines = [
        f"批处理完成：{payload['success_count']} 成功 / {payload['failure_count']} 失败"
        f"（共 {payload['count']} 张）",
        f"免干预通过率：{payload.get('totals', {}).get('intervention_free_rate', 0)}",
        f"输出目录：{payload['out_dir']}",
        "",
        "成功清单：",
    ]
    for item in payload["successes"]:
        lines.append(f"  ✓ {Path(item['image']).name} → {item['pptx']}  ({item['duration_s']}s)")
    if payload["failures"]:
        lines.append("")
        lines.append("失败清单：")
        for item in payload["failures"]:
            lines.append(f"  ✗ {Path(item['image']).name}：{item['error']}")
    totals = payload["totals"]
    lines.extend(
        [
            "",
            "合计：",
            f"  视觉调用 {totals.get('calls', 0)} 次，tokens {totals.get('total_tokens', 0)}",
            f"  预计成本 {totals.get('estimated_cost', 0)}，时延 {totals.get('duration_s', 0)}s"
            f"（P50 {totals.get('p50_s', 0)}s / P90 {totals.get('p90_s', 0)}s）",
        ]
    )
    return "\n".join(lines) + "\n"
