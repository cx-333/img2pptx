"""对话式增量修改（方案 §8 / M4）。

结合编号对比图定位元素 ID → 最小 JSON 差异 → 写 spec → 局部重建 → 追加快照。
支持“回到第 N 版”与显式 ops 两种离线路径。
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import List, Optional

from .execution import build_and_render
from .parser import parse_diff_ops
from .preview import make_annotated_render, make_comparison_image
from .prompts import dialogue_prompt
from .schema import validate_spec
from .slide_size import parse_slide_size, slide_size_from_instruction, with_slide_size
from .spec_ops import apply_ops
from .taskstore import TaskStore
from .vision import VisionClientBase, build_vision_client, extract_json

_RESTORE_RE = re.compile(r"(?:回到第\s*(\d+)\s*版|restore\s*(?:v|version)?\s*(\d+))", re.I)


@dataclass
class DialogueResult:
    task_id: str
    version: int
    spec: dict
    ops: List[dict] = field(default_factory=list)
    clarify: str = ""
    reply: str = ""
    pptx: str = ""
    render: str = ""
    comparison: str = ""
    warnings: List[str] = field(default_factory=list)
    restored: bool = False
    preview: str = ""

    def as_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "version": self.version,
            "ops": list(self.ops),
            "clarify": self.clarify,
            "reply": self.reply,
            "pptx": self.pptx,
            "render": self.render,
            "comparison": self.comparison,
            "warnings": list(self.warnings),
            "restored": self.restored,
            "preview": self.preview,
        }


def _source_of(task) -> str:
    canvas = task.root / "canvas.png"
    if canvas.exists():
        return str(canvas)
    source = task.source_path
    if source is None:
        raise FileNotFoundError(f"任务 {task.task_id} 缺少原图")
    return str(source)


def _rebuild(task, spec: dict, source: str, *, dpi: Optional[int] = None):
    run = build_and_render(spec, source, task.root / "run", name="deck", dpi=dpi)
    page = run.first_page
    comparison = make_comparison_image(
        source, page, spec, str(task.root / "comparison.png")
    )
    deliver = task.root / "deliver"
    deliver.mkdir(parents=True, exist_ok=True)
    pptx = deliver / f"{task.task_id}.pptx"
    import shutil

    shutil.copy2(run.pptx_path, pptx)
    preview = deliver / f"{task.task_id}.png"
    shutil.copy2(page, preview)
    return run, page, comparison, str(pptx), str(preview)


def _finish(
    task,
    store: TaskStore,
    spec: dict,
    ops: List[dict],
    *,
    reply: str,
    dpi: Optional[int],
    warnings: Optional[List[str]] = None,
    clarify: str = "",
    restored: bool = False,
) -> DialogueResult:
    source = _source_of(task)
    task.session["dialogue_turns"] = int(task.session.get("dialogue_turns", 0)) + 1
    try:
        run, page, comparison, pptx, preview = _rebuild(task, spec, source, dpi=dpi)
    except Exception as exc:
        raise RuntimeError(f"重建失败：{exc}") from exc
    version = store.save_spec(
        task,
        spec,
        note=reply or "dialogue modify",
        render=page,
        diff={"ops": ops, "diffs": ops},
        report=run.report.as_dict(),
    )
    warnings = list(warnings or []) + list(run.report.warnings)
    return DialogueResult(
        task_id=task.task_id,
        version=version,
        spec=spec,
        ops=ops,
        clarify=clarify,
        reply=reply,
        pptx=pptx,
        render=page,
        comparison=comparison,
        warnings=warnings,
        restored=restored,
        preview=preview,
    )


def modify_task(
    task_id: str,
    instruction: str,
    *,
    store_root: Optional[str] = None,
    vision: Optional[VisionClientBase] = None,
    vision_fixture: Optional[str] = None,
    dpi: Optional[int] = None,
    slide_size: Optional[str] = None,
) -> DialogueResult:
    instruction = (instruction or "").strip()
    requested_size = parse_slide_size(slide_size)
    instruction_size = slide_size_from_instruction(instruction) if instruction else None
    size = requested_size or instruction_size
    store = TaskStore(store_root)
    task = store.load(task_id)
    spec = with_slide_size(task.load_spec(), size)

    if size is not None and (not instruction or instruction_size is not None):
        return _finish(task, store, spec, [], reply=instruction or f"PPTX 尺寸设置为 {slide_size}", dpi=dpi)

    match = _RESTORE_RE.search(instruction)
    if match:
        version = int(match.group(1) or match.group(2))
        restored = store.restore(task, version)
        return _finish(
            task,
            store,
            with_slide_size(restored, size),
            [],
            reply=f"已回到第 {version} 版",
            dpi=dpi,
            restored=True,
        )

    source = _source_of(task)
    client = vision or build_vision_client(fixture=vision_fixture)
    run = build_and_render(spec, source, task.root / "dialogue", name="current", dpi=dpi)
    page = run.first_page
    annotated = make_annotated_render(
        page,
        spec,
        str(task.root / "dialogue" / f"annotated_{int(time.time())}.png"),
    )
    resp = client.generate(
        dialogue_prompt(json.dumps(spec, ensure_ascii=False))
        + "\n用户指令：\n" + instruction,
        [source, annotated],
        stage="dialogue",
        temperature=0.1,
    )
    payload = extract_json(resp.text)
    ops = parse_diff_ops(payload)
    clarify = str(payload.get("clarify", "")) if isinstance(payload, dict) else ""
    if not ops:
        if size is not None:
            return _finish(task, store, spec, [], reply=instruction, clarify=clarify, dpi=dpi)
        comparison = make_comparison_image(
            source, page, spec, str(task.root / "comparison.png")
        )
        return DialogueResult(
            task_id=task.task_id,
            version=task.current_version,
            spec=spec,
            ops=[],
            clarify=clarify,
            reply=clarify or "模型未返回可执行修改",
            pptx=str(run.pptx_path),
            render=page,
            comparison=comparison,
            warnings=list(run.report.warnings),
        )

    applied = apply_ops(spec, ops)
    if not applied.changed:
        if size is not None:
            return _finish(
                task, store, spec, [], reply=instruction, clarify=clarify, dpi=dpi,
                warnings=applied.warnings,
            )
        comparison = make_comparison_image(
            source, page, spec, str(task.root / "comparison.png")
        )
        return DialogueResult(
            task_id=task.task_id,
            version=task.current_version,
            spec=spec,
            ops=ops,
            clarify=clarify,
            reply="修改操作均未能应用",
            pptx=str(run.pptx_path),
            render=page,
            comparison=comparison,
            warnings=applied.warnings,
        )
    validation = validate_spec(applied.spec)
    if not validation.ok:
        raise ValueError("修改后的 spec 未通过校验：\n" + validation.summary())
    result = _finish(
        task,
        store,
        applied.spec,
        applied.applied,
        reply=instruction,
        dpi=dpi,
        warnings=applied.warnings,
    )
    result.clarify = clarify
    return result


def modify_with_ops(
    task_id: str,
    ops: List[dict],
    *,
    note: str = "manual ops",
    store_root: Optional[str] = None,
    dpi: Optional[int] = None,
    slide_size: Optional[str] = None,
) -> DialogueResult:
    size = parse_slide_size(slide_size)
    store = TaskStore(store_root)
    task = store.load(task_id)
    spec = with_slide_size(task.load_spec(), size)
    applied = apply_ops(spec, ops)
    if not applied.changed and size is None:
        raise ValueError("没有操作被应用：" + "；".join(applied.warnings))
    validation = validate_spec(applied.spec)
    if not validation.ok:
        raise ValueError("修改后的 spec 未通过校验：\n" + validation.summary())
    return _finish(
        task,
        store,
        applied.spec,
        applied.applied,
        reply=note,
        dpi=dpi,
        warnings=applied.warnings,
    )


def history(task_id: str, *, store_root: Optional[str] = None) -> List[dict]:
    store = TaskStore(store_root)
    task = store.load(task_id)
    return store.history(task)


def restore_version(
    task_id: str,
    version: int,
    *,
    store_root: Optional[str] = None,
    dpi: Optional[int] = None,
) -> DialogueResult:
    store = TaskStore(store_root)
    task = store.load(task_id)
    restored = store.restore(task, version)
    return _finish(
        task,
        store,
        restored,
        [],
        reply=f"已回到第 {version} 版",
        dpi=dpi,
        restored=True,
    )
