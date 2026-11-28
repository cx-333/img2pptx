"""render_preview：pptx → pdf（LibreOffice headless）→ png（pdftoppm）。

方案 §7 / B2：每次转换指定独立临时 profile，避免批量并发时 soffice 的
profile 锁冲突。天然支持多页。
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional

from .config import get_settings

_WINDOWS_SOFFICE_CANDIDATES = [
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
]


class RenderError(RuntimeError):
    pass


def find_soffice() -> Optional[str]:
    settings = get_settings()
    if settings.soffice_path and Path(settings.soffice_path).exists():
        return settings.soffice_path
    found = shutil.which("soffice") or shutil.which("soffice.exe")
    if found:
        return found
    for candidate in _WINDOWS_SOFFICE_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    return None


def find_pdftoppm() -> Optional[str]:
    settings = get_settings()
    if settings.pdftoppm_path and Path(settings.pdftoppm_path).exists():
        return settings.pdftoppm_path
    return shutil.which("pdftoppm") or shutil.which("pdftoppm.exe")


def convert_to_pdf(
    pptx_path: str | Path,
    out_dir: str | Path,
    *,
    timeout: int = 180,
) -> Path:
    soffice = find_soffice()
    if not soffice:
        raise RenderError("未找到 LibreOffice（soffice），无法渲染校验")
    pptx = Path(pptx_path).resolve()
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    pdf = out / (pptx.stem + ".pdf")
    if pdf.exists():
        pdf.unlink()  # Never accept an old preview after a failed conversion.

    # LibreOffice can leave a lock beside the PDF. Give each conversion a
    # fresh destination even when rebuilding a saved task in the same folder.
    work = Path(tempfile.mkdtemp(prefix=".lo-", dir=out))
    temporary_pdf = work / pdf.name
    cmd = [
        soffice,
        "--headless",
        "--norestore",
        "--invisible",
        "-env:UserInstallation=" + (work / "profile").as_uri(),
        "--convert-to",
        "pdf",
        "--outdir",
        str(work),
        str(pptx),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0 or not temporary_pdf.is_file():
            raise RenderError(
                f"PDF 未生成。soffice 退出码 {proc.returncode}\n"
                f"stdout: {proc.stdout.strip()}\nstderr: {proc.stderr.strip()}"
            )
        temporary_pdf.replace(pdf)
    except subprocess.TimeoutExpired as exc:
        raise RenderError(f"LibreOffice 转换超时（{timeout}s）") from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return pdf


def render_preview(
    pptx_path: str,
    out_dir: str,
    *,
    dpi: Optional[int] = None,
    timeout: int = 180,
) -> List[str]:
    """冻结签名：返回渲染出的 PNG 路径列表（多页按序）。"""
    pdftoppm = find_pdftoppm()
    if not pdftoppm:
        raise RenderError("未找到 pdftoppm（poppler-utils），无法把 PDF 转 PNG")
    out = Path(out_dir).resolve()
    pdf = convert_to_pdf(pptx_path, out, timeout=timeout)

    dpi = dpi or get_settings().render_dpi
    for stale in out.glob("page-*.png"):
        stale.unlink()
    prefix = out / "page"
    cmd = [pdftoppm, "-png", "-r", str(dpi), str(pdf), str(prefix)]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        timeout=timeout,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RenderError(
            f"pdftoppm 失败（退出码 {proc.returncode}）\n{proc.stderr.strip()}"
        )
    import re

    def page_index(path: Path) -> int:
        match = re.search(r"page-(\d+)\.png$", path.name)
        return int(match.group(1)) if match else 0

    pages = sorted(out.glob("page-*.png"), key=page_index)
    if not pages:
        raise RenderError("pdftoppm 未产出 PNG")
    return [str(p) for p in pages]
