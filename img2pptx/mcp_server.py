"""FastMCP 封装（方案 §15 可选交付）。

工具函数签名与方案 §5 完全一致，便于 Claude Code / 其他 MCP 客户端直接调用。
运行：pip install fastmcp && python -m img2pptx.mcp_server
"""
from __future__ import annotations

import json
from typing import Optional

from .builder import build_pptx
from .dialogue import modify_task
from .icons import search_icon, svg_to_png
from .orchestrate import ReplicateOptions, replicate
from .preprocess import crop_region, preprocess_image
from .render import render_preview
from .structure_diff import structure_diff
from .taskstore import TaskStore


def create_server():
    try:
        from fastmcp import FastMCP
    except ImportError as exc:  # pragma: no cover - 可选依赖
        raise RuntimeError(
            "未安装 fastmcp，请先 pip install fastmcp 再启动 MCP 服务"
        ) from exc

    mcp = FastMCP("img2pptx")

    @mcp.tool()
    def doctor_tool() -> str:
        """检查渲染依赖；模型密钥不会返回。"""
        from .render import find_soffice, find_pdftoppm
        return json.dumps({'soffice': bool(find_soffice()),
                           'pdftoppm': bool(find_pdftoppm())})

    @mcp.tool()
    def task_history_tool(task_id: str) -> str:
        """查看任务历史版本。"""
        store = TaskStore()
        return json.dumps(store.history(store.load(task_id)), ensure_ascii=False)

    @mcp.tool()
    def restore_task_tool(task_id: str, version: int) -> str:
        """恢复任务历史版本并重建交付物。"""
        from .dialogue import restore_version
        return json.dumps(restore_version(task_id, version).as_dict(), ensure_ascii=False)

    @mcp.tool()
    def preprocess_image_tool(image_path: str, max_long_edge: int = 2048) -> str:
        """压缩长边并返回可用于解析的图片路径。"""
        return preprocess_image(image_path, max_long_edge)

    @mcp.tool()
    def crop_region_tool(image_path: str, x: float, y: float, w: float, h: float, out_path: str) -> str:
        """按像素 bbox 裁剪区域。"""
        from .geometry import BBox

        return crop_region(image_path, BBox(x, y, w, h), out_path)

    @mcp.tool()
    def search_icon_tool(
        semantic: str, color: str, style_hint: str = "linear", icon_set: Optional[str] = None
    ) -> str:
        """检索图标，返回 SVG 路径与许可信息（JSON）。"""
        result = search_icon(semantic, color, style_hint, icon_set)
        return json.dumps(result.as_dict() if result else {"found": False}, ensure_ascii=False)

    @mcp.tool()
    def svg_to_png_tool(svg_path: str, out_path: str, size: int = 512, color: Optional[str] = None) -> str:
        """SVG 栅格化为 PNG。"""
        return svg_to_png(svg_path, out_path, size, color)

    @mcp.tool()
    def build_pptx_tool(spec: dict, out_path: str, source_image: Optional[str] = None) -> str:
        """按 spec v1.2 生成可编辑 pptx。"""
        return build_pptx(spec, out_path, source_image)

    @mcp.tool()
    def render_preview_tool(pptx_path: str, out_dir: str) -> str:
        """渲染 pptx 为 PNG，返回页路径列表（JSON）。"""
        return json.dumps(render_preview(pptx_path, out_dir), ensure_ascii=False)

    @mcp.tool()
    def structure_diff_tool(source_image: str, render_png: str) -> str:
        """本地独立对齐指标（边缘 SSIM）。"""
        return json.dumps(structure_diff(source_image, render_png).as_dict(), ensure_ascii=False)

    @mcp.tool()
    def replicate_tool(
        image_path: str,
        out_dir: Optional[str] = None,
        vision_fixture: Optional[str] = None,
        enable_icons: bool = True,
        enable_refine: bool = True,
        max_rounds: int = 2,
        score_l2: bool = True,
    ) -> str:
        """图片 → 可编辑 pptx 全流程，返回交付摘要 JSON。"""
        result = replicate(
            image_path,
            ReplicateOptions(
                out_dir=out_dir,
                vision_fixture=vision_fixture,
                enable_icons=enable_icons,
                enable_refine=enable_refine,
                max_refine_rounds=max_rounds,
                score_l2=score_l2,
            ),
        )
        return json.dumps(result.as_dict(), ensure_ascii=False)

    @mcp.tool()
    def modify_task_tool(
        task_id: str, instruction: str, vision_fixture: Optional[str] = None
    ) -> str:
        """对话式修改已有任务。"""
        result = modify_task(task_id, instruction, vision_fixture=vision_fixture)
        return json.dumps(result.as_dict(), ensure_ascii=False)

    return mcp


def main() -> None:  # pragma: no cover - 需要 fastmcp
    server = create_server()
    server.run()


if __name__ == "__main__":  # pragma: no cover
    main()
