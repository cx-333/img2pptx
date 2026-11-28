"""命令行入口。

    python -m img2pptx replicate 原图.png -o output/demo --vision-fixture script.json
    python -m img2pptx batch ./images -o output/batch --vision-fixture script.json
    python -m img2pptx modify <task_id> "把数据接入层改成绿色"
    python -m img2pptx history <task_id>
    python -m img2pptx restore <task_id> 3
    python -m img2pptx icon "数据库" --color "#2F5597"
    python -m img2pptx eval testsets/synthetic -o output/eval
    python -m img2pptx validate spec.json
    python -m img2pptx build spec.json -o out.pptx
    python -m img2pptx render out.pptx -d out/render
    python -m img2pptx diff 原图.png out/render/page-1.png
    python -m img2pptx compare 原图.png out/render/page-1.png --spec spec.json -o cmp.png
    python -m img2pptx pipeline spec.json --source 原图.png -o output/run
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .batch import run_batch
from .config import get_settings
from .builder import build_pptx_detailed
from .dialogue import history, modify_task, modify_with_ops, restore_version
from .errors import Img2pptxError, VisionConfigError
from .eval import evaluate_dataset
from .icons import search_icon, svg_to_png
from .orchestrate import ReplicateOptions, replicate
from .preview import make_comparison_image
from .render import RenderError, render_preview
from .schema import load_spec, validate_spec
from .slide_size import parse_slide_size, with_slide_size
from .structure_diff import structure_diff
from .taskstore import TaskStore


def _print_json(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _cmd_validate(args) -> int:
    spec = load_spec(args.spec)
    result = validate_spec(spec)
    print(result.summary())
    return 0 if result.ok else 1


def _cmd_build(args) -> int:
    spec = with_slide_size(load_spec(args.spec), parse_slide_size(args.slide_size))
    report = build_pptx_detailed(
        spec, args.out, args.source, strict=not args.no_strict
    )
    payload = report.as_dict()
    _print_json(payload)
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


def _cmd_render(args) -> int:
    pages = render_preview(args.pptx, args.out_dir, dpi=args.dpi)
    _print_json(pages)
    return 0


def _cmd_diff(args) -> int:
    spec = load_spec(args.spec) if args.spec else None
    diff = structure_diff(args.source, args.render, spec=spec)
    payload = diff.as_dict()
    if args.json:
        _print_json(payload)
    else:
        print(f"edge SSIM : {payload['edge_ssim']}")
        print(f"gray SSIM : {payload['gray_ssim']}")
        print(f"block mean: {payload['block_mean']}  min: {payload['block_min']}")
        print(f"低分区块  : {len(payload['low_blocks'])} 个（阈值 0.60）")
        for b in payload["low_blocks"][:5]:
            print(f"  - ({b['x']},{b['y']}) {b['w']}x{b['h']} ssim={b['ssim']}")
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


def _cmd_compare(args) -> int:
    spec = load_spec(args.spec)
    path = make_comparison_image(args.source, args.render, spec, args.out)
    print(path)
    return 0


def _cmd_pipeline(args) -> int:
    spec = with_slide_size(load_spec(args.spec), parse_slide_size(args.slide_size))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    pptx_path = out_dir / (Path(args.spec).stem + ".pptx")
    report = build_pptx_detailed(spec, pptx_path, args.source)
    (out_dir / "build_report.json").write_text(
        json.dumps(report.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )

    pages = render_preview(str(pptx_path), str(out_dir / "render"), dpi=args.dpi)
    diff_payload = {}
    if args.source:
        diff = structure_diff(args.source, pages[0], spec=spec)
        diff_payload = diff.as_dict()
        (out_dir / "diff.json").write_text(
            json.dumps(diff_payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        make_comparison_image(
            args.source, pages[0], spec, str(out_dir / "comparison.png")
        )

    summary = {
        "pptx": str(pptx_path),
        "pages": pages,
        "build": report.as_dict(),
        "structure_diff": diff_payload,
        "comparison": str(out_dir / "comparison.png") if args.source else None,
    }
    _print_json(summary)
    return 0


def _cmd_replicate(args) -> int:
    if args.offline_icons:
        get_settings().iconify_offline = True
    def ask_low_confidence(nodes):
        print("以下节点置信度 <0.6，请确认：", file=sys.stderr)
        for node in nodes:
            pos = node.get("position") or {}
            print(
                f"  - {node.get('id')}  type={node.get('type')}  "
                f"bbox=({pos.get('x')},{pos.get('y')},{pos.get('w')},{pos.get('h')})  "
                f"conf={node.get('confidence')}",
                file=sys.stderr,
            )
        try:
            answer = input("继续生成？[y/N] ").strip().lower()
        except EOFError:
            return False
        return answer in {"y", "yes", "是"}

    options = ReplicateOptions(
        out_dir=args.out,
        task_id=args.task_id,
        max_refine_rounds=args.max_rounds,
        enable_icons=not args.no_icons,
        enable_refine=not args.no_refine,
        enable_ocr=not args.no_ocr,
        score_l2=args.score_l2,
        trim_borders=args.trim_borders,
        dpi=args.dpi,
        category=args.category,
        vision_fixture=args.vision_fixture,
        store_root=args.task_root,
        baseline_path=args.baseline,
        low_confidence_callback=ask_low_confidence if args.ask_low_confidence else None,
        slide_size=args.slide_size,
    )
    result = replicate(args.image, options)
    _print_json(result.as_dict())
    return 0


def _cmd_batch(args) -> int:
    if args.offline_icons:
        get_settings().iconify_offline = True
    report = run_batch(
        args.input_dir,
        out_dir=args.out,
        patterns=tuple(args.pattern or ("*.png", "*.jpg", "*.jpeg", "*.bmp", "*.webp")),
        concurrency=args.concurrency,
        vision_fixture=args.vision_fixture,
        enable_icons=not args.no_icons,
        enable_refine=not args.no_refine,
        enable_ocr=not args.no_ocr,
        max_refine_rounds=args.max_rounds,
        category=args.category,
        store_root=args.task_root,
        dpi=args.dpi,
        slide_size=args.slide_size,
    )
    payload = report.as_dict()
    _print_json(payload)
    print(f"\n汇总：{report.out_dir / 'summary.txt'}", file=sys.stderr)
    return 0 if payload["failure_count"] == 0 else 1


def _cmd_modify(args) -> int:
    if not args.ops_file and args.slide_size is None and not (args.instruction or "").strip():
        print("错误：请提供修改指令、--ops-file 或 --slide-size", file=sys.stderr)
        return 2
    if args.ops_file:
        ops = json.loads(Path(args.ops_file).read_text(encoding="utf-8"))
        if isinstance(ops, dict):
            ops = ops.get("ops") or ops.get("diffs") or []
        result = modify_with_ops(
            args.task_id, ops, note=args.note, store_root=args.task_root, dpi=args.dpi,
            slide_size=args.slide_size,
        )
    else:
        result = modify_task(
            args.task_id,
            args.instruction,
            store_root=args.task_root,
            vision_fixture=args.vision_fixture,
            dpi=args.dpi,
            slide_size=args.slide_size,
        )
    _print_json(result.as_dict())
    return 0


def _cmd_history(args) -> int:
    _print_json(history(args.task_id, store_root=args.task_root))
    return 0


def _cmd_restore(args) -> int:
    result = restore_version(
        args.task_id, args.version, store_root=args.task_root, dpi=args.dpi
    )
    _print_json(result.as_dict())
    return 0


def _cmd_tasks(args) -> int:
    _print_json(TaskStore(args.task_root).list_tasks())
    return 0


def _cmd_icon(args) -> int:
    if args.offline:
        get_settings().iconify_offline = True
    result = search_icon(
        args.semantic,
        args.color,
        args.style,
        args.icon_set,
    )
    if result is None:
        print("未找到图标", file=sys.stderr)
        return 1
    payload = result.as_dict()
    if args.out:
        out = Path(args.out)
        if out.suffix.lower() == ".png":
            png = svg_to_png(result.path, str(out), size=args.size, color=args.color if result.tinted else None)
        else:
            png = svg_to_png(result.path, str(out.with_suffix(".png")), size=args.size, color=args.color if result.tinted else None)
        payload["output"] = png
    _print_json(payload)
    return 0


def _cmd_eval(args) -> int:
    vision = None
    if args.score_l2:
        from .vision import build_vision_client

        vision = build_vision_client(fixture=args.vision_fixture)
    report = evaluate_dataset(
        args.dataset,
        out_dir=args.out,
        vision=vision,
        score_l2=args.score_l2,
        dpi=args.dpi,
        baseline_path=args.baseline,
    )
    _print_json(report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="img2pptx",
        description="看图复刻 PPT 框图 —— 本地工具层（M1–M4）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("replicate", help="图片 → 可编辑 pptx（完整七阶段）")
    p.add_argument("image")
    p.add_argument("-o", "--out", help="交付目录（默认任务目录下 deliver/）")
    p.add_argument("--task-id")
    p.add_argument("--vision-fixture", help="离线 Mock 视觉脚本 JSON")
    p.add_argument("--no-icons", action="store_true")
    p.add_argument("--no-refine", action="store_true")
    p.add_argument("--no-ocr", action="store_true")
    p.add_argument("--max-rounds", type=int, default=None)
    p.add_argument("--score-l2", action="store_true")
    p.add_argument("--trim-borders", action="store_true")
    p.add_argument("--category", default="default")
    p.add_argument("--dpi", type=int, default=None)
    p.add_argument("--baseline", help="SSIM 分布基线 JSON 路径")
    p.add_argument("--task-root", help="任务目录根（默认 ./tasks）")
    p.add_argument("--offline-icons", action="store_true", help="跳过 Iconify，直接用本地兜底图标")
    p.add_argument("--ask-low-confidence", action="store_true", help="置信度 <0.6 时交互确认")
    p.add_argument("--slide-size", metavar="WIDTHxHEIGHTUNIT", help="指定幻灯片宽高，例如 297x210mm")
    p.set_defaults(func=_cmd_replicate)

    p = sub.add_parser("batch", help="文件夹批量处理")
    p.add_argument("input_dir")
    p.add_argument("-o", "--out")
    p.add_argument("--pattern", action="append", help="可重复，如 --pattern *.png")
    p.add_argument("--concurrency", type=int, default=None)
    p.add_argument("--vision-fixture")
    p.add_argument("--no-icons", action="store_true")
    p.add_argument("--no-refine", action="store_true")
    p.add_argument("--no-ocr", action="store_true")
    p.add_argument("--max-rounds", type=int, default=None)
    p.add_argument("--category", default="default")
    p.add_argument("--dpi", type=int, default=None)
    p.add_argument("--task-root")
    p.add_argument("--offline-icons", action="store_true")
    p.add_argument("--slide-size", metavar="WIDTHxHEIGHTUNIT", help="指定幻灯片宽高，例如 297x210mm")
    p.set_defaults(func=_cmd_batch)

    p = sub.add_parser("modify", help="对话式修改")
    p.add_argument("task_id")
    p.add_argument("instruction", nargs="?", default="")
    p.add_argument("--ops-file", help="直接提供 ops JSON")
    p.add_argument("--slide-size", metavar="WIDTHxHEIGHTUNIT", help="指定幻灯片宽高，例如 297x210mm")
    p.add_argument("--note", default="manual ops")
    p.add_argument("--vision-fixture")
    p.add_argument("--dpi", type=int, default=None)
    p.add_argument("--task-root")
    p.set_defaults(func=_cmd_modify)

    p = sub.add_parser("history", help="查看任务版本历史")
    p.add_argument("task_id")
    p.add_argument("--task-root")
    p.set_defaults(func=_cmd_history)

    p = sub.add_parser("restore", help="回到指定版本")
    p.add_argument("task_id")
    p.add_argument("version", type=int)
    p.add_argument("--task-root")
    p.add_argument("--dpi", type=int, default=None)
    p.set_defaults(func=_cmd_restore)

    p = sub.add_parser("tasks", help="列出任务")
    p.add_argument("--task-root")
    p.set_defaults(func=_cmd_tasks)

    p = sub.add_parser("icon", help="图标检索/栅格化")
    p.add_argument("semantic")
    p.add_argument("--color", default="#333333")
    p.add_argument("--style", default="linear", choices=["linear", "filled", "any"])
    p.add_argument("--icon-set")
    p.add_argument("--out")
    p.add_argument("--size", type=int, default=512)
    p.add_argument("--offline", action="store_true")
    p.set_defaults(func=_cmd_icon)

    p = sub.add_parser("eval", help="测试集回归评测")
    p.add_argument("dataset")
    p.add_argument("-o", "--out")
    p.add_argument("--vision-fixture")
    p.add_argument("--score-l2", action="store_true")
    p.add_argument("--dpi", type=int, default=None)
    p.add_argument("--baseline")
    p.set_defaults(func=_cmd_eval)

    p = sub.add_parser("validate", help="校验 spec JSON")
    p.add_argument("spec")
    p.set_defaults(func=_cmd_validate)

    p = sub.add_parser("build", help="构建 .pptx")
    p.add_argument("spec")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--source", help="原图路径（image_region 裁剪用）")
    p.add_argument("--report", help="构建报告 JSON 输出路径")
    p.add_argument("--no-strict", action="store_true", help="校验失败仍尝试构建")
    p.add_argument("--slide-size", metavar="WIDTHxHEIGHTUNIT", help="指定幻灯片宽高，例如 297x210mm")
    p.set_defaults(func=_cmd_build)

    p = sub.add_parser("render", help="渲染 pptx 为 PNG")
    p.add_argument("pptx")
    p.add_argument("-d", "--out-dir", required=True)
    p.add_argument("--dpi", type=int, default=None)
    p.set_defaults(func=_cmd_render)

    p = sub.add_parser("diff", help="结构 SSIM 对比")
    p.add_argument("source")
    p.add_argument("render")
    p.add_argument("--spec", help="指定用于对齐自定义页尺寸的 spec")
    p.add_argument("--json", action="store_true")
    p.add_argument("--report", help="差异 JSON 输出路径")
    p.set_defaults(func=_cmd_diff)

    p = sub.add_parser("compare", help="生成编号对比图")
    p.add_argument("source")
    p.add_argument("render")
    p.add_argument("--spec", required=True)
    p.add_argument("-o", "--out", required=True)
    p.set_defaults(func=_cmd_compare)

    p = sub.add_parser("pipeline", help="构建 + 渲染 + 对比一条龙（手写 spec）")
    p.add_argument("spec")
    p.add_argument("--source")
    p.add_argument("--slide-size", metavar="WIDTHxHEIGHTUNIT", help="指定幻灯片宽高，例如 297x210mm")
    p.add_argument("-o", "--out-dir", required=True)
    p.add_argument("--dpi", type=int, default=None)
    p.set_defaults(func=_cmd_pipeline)

    return parser


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (RenderError, Img2pptxError, ValueError, FileNotFoundError, RuntimeError) as exc:
        if isinstance(exc, VisionConfigError):
            print(
                "错误：缺少视觉模型配置。请在 .env 设置 VISION_API_KEY，"
                "或用 --vision-fixture 提供离线脚本。",
                file=sys.stderr,
            )
        print(f"错误：{exc}", file=sys.stderr)
        return 2
