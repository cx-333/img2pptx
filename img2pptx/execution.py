"""构建 + 渲染的执行封装（refine / dialogue / orchestrate 共用）。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from .builder import BuildReport, build_pptx_detailed
from .render import render_preview


@dataclass
class BuildRun:
    pptx_path: str
    pages: List[str]
    report: BuildReport

    @property
    def first_page(self) -> Optional[str]:
        return self.pages[0] if self.pages else None


def build_and_render(
    spec: dict,
    source_image: Optional[str],
    out_dir: str | Path,
    *,
    dpi: Optional[int] = None,
    name: str = "deck",
) -> BuildRun:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pptx_path = out / f"{name}.pptx"
    report = build_pptx_detailed(spec, pptx_path, source_image)
    pages = render_preview(str(pptx_path), str(out / "render"), dpi=dpi)
    return BuildRun(str(pptx_path), pages, report)
