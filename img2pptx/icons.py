"""图标工具链（L1 检索 / L2 SVG 生成 / L3 文生图）。

冻结签名：
    search_icon(...) -> IconResult | None
    svg_to_png(...) -> str
    generate_svg(prompt) -> str
    generate_icon_image(prompt) -> str

样式分支（方案 §7）：linear 按 color 染色；filled 原样禁 tint，颜色词并入语义查询。
Iconify 不可达时可降级到本地兜底图标库（明确记录来源与许可）。
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from lxml import etree

from .config import Settings, get_settings
from .errors import IconError, VisionConfigError
from .local_icons import render_local_svg
from .prompts import SVG_PROMPT_TEMPLATE
from .vision import VisionClientBase

try:
    from PIL import Image

    _RESAMPLE = Image.Resampling.LANCZOS
except Exception:  # pragma: no cover
    Image = None
    _RESAMPLE = None

LICENSES = {
    "tabler": ("MIT", "https://github.com/tabler/tabler-icons"),
    "fluent": ("MIT", "https://github.com/microsoft/fluentui-system-icons"),
    "fluent-emoji": ("MIT", "https://github.com/microsoft/fluentui-emoji"),
    "material-symbols": ("Apache-2.0", "https://github.com/google/material-design-icons"),
    "mdi": ("Apache-2.0", "https://github.com/Templarian/MaterialDesign"),
    "lucide": ("ISC", "https://github.com/lucide-icons/lucide"),
    "ph": ("MIT", "https://github.com/phosphor-icons/core"),
    "local": ("internal", "offline fallback"),
    "generated": ("model-generated", "L2/L3"),
}

_ZH_EN = {
    "数据库": "database",
    "存储": "database",
    "数据仓库": "database",
    "服务器": "server",
    "主机": "server",
    "云": "cloud",
    "用户": "user",
    "人员": "user",
    "账号": "user",
    "权限": "lock",
    "安全": "shield",
    "锁": "lock",
    "图表": "chart",
    "分析": "analytics",
    "决策": "analytics",
    "趋势": "trend",
    "文档": "file",
    "文件": "file",
    "日志": "file",
    "设置": "settings",
    "配置": "settings",
    "网络": "network",
    "节点": "network",
    "网关": "network",
    "接口": "api",
    "服务": "api",
    "链接": "link",
    "搜索": "search",
    "邮件": "mail",
    "消息": "message",
    "监控": "activity",
    "告警": "alert",
    "模型": "brain",
    "人工智能": "ai",
    "机器学习": "machine-learning",
}

_COLOR_WORDS = {
    "blue": (0.6, 0.5, 0.85),
    "green": (0.35, 0.7, 0.4),
    "red": (0.9, 0.35, 0.3),
    "orange": (0.95, 0.6, 0.2),
    "yellow": (0.95, 0.85, 0.3),
    "purple": (0.6, 0.4, 0.8),
    "gray": (0.55, 0.55, 0.55),
    "black": (0.2, 0.2, 0.2),
    "white": (0.95, 0.95, 0.95),
}


@dataclass
class IconResult:
    path: str
    png_path: Optional[str] = None
    prefix: str = ""
    name: str = ""
    license: str = ""
    license_url: str = ""
    tinted: bool = False
    source: str = "iconify"
    warnings: List[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "png_path": self.png_path,
            "prefix": self.prefix,
            "name": self.name,
            "license": self.license,
            "license_url": self.license_url,
            "tinted": self.tinted,
            "source": self.source,
            "warnings": list(self.warnings),
        }


@dataclass
class IconReport:
    resolved: List[dict] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    licenses: Dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "resolved": list(self.resolved),
            "warnings": list(self.warnings),
            "licenses": dict(self.licenses),
        }


def _cache_dir() -> Path:
    path = get_settings().icon_cache_dir
    path.mkdir(parents=True, exist_ok=True)
    return path


def _color_name(hex_color: Optional[str]) -> str:
    if not hex_color or not hex_color.startswith("#") or len(hex_color) < 7:
        return ""
    try:
        r, g, b = (int(hex_color[i : i + 2], 16) / 255.0 for i in (1, 3, 5))
    except ValueError:
        return ""
    import colorsys

    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    degree = h * 360
    if v < 0.2:
        return "black"
    if s < 0.12:
        return "white" if v > 0.85 else "gray"
    if degree < 15 or degree >= 345:
        return "red"
    if degree < 45:
        return "orange"
    if degree < 70:
        return "yellow"
    if degree < 170:
        return "green"
    if degree < 260:
        return "blue"
    return "purple"


def _http_get(url: str, *, params: Optional[dict] = None, timeout: int = 10) -> str:
    resp = requests.get(url, params=params, timeout=timeout)
    if resp.status_code != 200:
        raise IconError(f"Iconify 返回 HTTP {resp.status_code}：{resp.text[:200]}")
    return resp.text


def _cache_path(prefix: str, name: str, color: Optional[str]) -> Path:
    raw = f"{prefix}_{name}_{color or 'native'}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{prefix}_{name}")[:60]
    return _cache_dir() / f"{safe}_{digest}.svg"


def _english_query(semantic: str) -> str:
    """把中文图标语义转成 Iconify 更易命中的英文检索词。"""
    text = semantic or ""
    hits = [en for zh, en in _ZH_EN.items() if zh in text]
    words = re.findall(r"[A-Za-z][A-Za-z0-9_-]+", text)
    query = " ".join(dict.fromkeys(hits + [w.lower() for w in words]))
    return query or text


def search_icon(
    semantic: str,
    color: str,
    style_hint: str = "linear",
    icon_set: str | None = None,
    *,
    fetcher=None,
) -> Optional[IconResult]:
    """L1：Iconify 检索；linear 染色，filled 禁 tint、颜色词并入查询。"""
    settings = get_settings()
    style_hint = style_hint if style_hint in {"linear", "filled", "any"} else "linear"
    filled = style_hint == "filled"
    tint_color = None if filled else (color or "#333333")
    query = _english_query(semantic or "")
    if not query.strip():
        return None
    if filled:
        word = _color_name(color)
        if word:
            query = f"{query} {word}"
    prefix = icon_set or (settings.icon_set_filled if filled else settings.icon_set_linear)
    warnings: List[str] = []

    if settings.iconify_offline and fetcher is None:
        warnings.append("Iconify 离线模式，尝试本地兜底")
        local = render_local_svg(semantic, color or "#333333")
        if local is not None:
            name, svg = local
            cache = _cache_path("local", name, color)
            cache.write_text(svg, encoding="utf-8")
            license_name, license_url = LICENSES["local"]
            return IconResult(
                path=str(cache), prefix="local", name=name,
                license=license_name, license_url=license_url,
                tinted=True, source="local", warnings=warnings,
            )
        return None

    fetch = fetcher or _http_get
    try:
        search_url = f"{settings.iconify_base}/search"
        text = fetch(
            search_url,
            params={"query": query, "limit": 8, "prefixes": prefix},
            timeout=settings.icon_fetch_timeout,
        )
        data = json.loads(text)
        icons = [str(i) for i in (data.get("icons") or []) if isinstance(i, str)]
        if not icons:
            raise IconError(f"Iconify 无结果：{query}")
        icon_id = icons[0]
        if ":" in icon_id:
            icon_prefix, name = icon_id.split(":", 1)
        elif "/" in icon_id:
            icon_prefix, name = icon_id.split("/", 1)
        else:
            raise IconError(f"非法图标 id：{icon_id}")
        cache = _cache_path(icon_prefix, name, tint_color)
        if cache.exists():
            svg = cache.read_text(encoding="utf-8")
        else:
            svg_url = f"{settings.iconify_base}/{icon_prefix}/{name}.svg"
            params = {"height": "512"}
            if tint_color:
                params["color"] = tint_color
            svg = fetch(svg_url, params=params, timeout=settings.icon_fetch_timeout)
            cache.write_text(svg, encoding="utf-8")
        license_name, license_url = LICENSES.get(icon_prefix, ("unknown", ""))
        return IconResult(
            path=str(cache),
            prefix=icon_prefix,
            name=name,
            license=license_name,
            license_url=license_url,
            tinted=bool(tint_color),
            source="iconify",
            warnings=warnings,
        )
    except Exception as exc:
        warnings.append(f"Iconify 检索失败（{exc}），尝试本地兜底")

    if settings.allow_local_icon_fallback:
        local = render_local_svg(semantic, color or "#333333")
        if local is not None:
            name, svg = local
            cache = _cache_path("local", name, color)
            cache.write_text(svg, encoding="utf-8")
            license_name, license_url = LICENSES["local"]
            return IconResult(
                path=str(cache),
                prefix="local",
                name=name,
                license=license_name,
                license_url=license_url,
                tinted=True,
                source="local",
                warnings=warnings,
            )
    return None


def svg_to_png(
    svg_path: str,
    out_path: str,
    size: int = 512,
    color: str | None = None,
) -> str:
    """SVG → PNG：优先 cairosvg，缺失时用 LibreOffice headless 兜底。"""
    src = Path(svg_path)
    if not src.exists():
        raise IconError(f"SVG 不存在：{svg_path}")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() != ".svg":
        shutil.copy2(src, out)
        return str(out)

    svg_text = src.read_text(encoding="utf-8")
    if color and "currentColor" in svg_text:
        svg_text = svg_text.replace("currentColor", color)
        src = out.parent / f".tint_{src.stem}_{hashlib.sha1(color.encode()).hexdigest()[:8]}.svg"
        src.write_text(svg_text, encoding="utf-8")

    try:
        import cairosvg  # type: ignore

        cairosvg.svg2png(
            url=str(src),
            write_to=str(out),
            output_width=size,
            output_height=size,
        )
        return str(out)
    except ImportError:
        pass
    except Exception as exc:
        raise IconError(f"cairosvg 转换失败：{exc}") from exc

    # LibreOffice 兜底
    from .render import find_soffice

    soffice = find_soffice()
    if not soffice:
        raise IconError("SVG 转 PNG 需要 cairosvg 或 LibreOffice")
    tmp = Path(tempfile.mkdtemp(prefix="svg2png_"))
    profile = Path(tempfile.mkdtemp(prefix="lo_"))
    try:
        local_svg = tmp / src.name
        local_svg.write_text(svg_text, encoding="utf-8")
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            "-env:UserInstallation=" + profile.as_uri(),
            "--convert-to",
            "png",
            "--outdir",
            str(tmp),
            str(local_svg),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=120, text=True, errors="replace")
        produced = tmp / (local_svg.stem + ".png")
        if not produced.exists():
            raise IconError(f"LibreOffice SVG 转换失败：{proc.stderr[:200]}")
        _strip_white_background(produced)
        if Image is not None:
            with Image.open(produced) as im:
                im = im.convert("RGBA")
                im = im.resize((size, size), _RESAMPLE)
                im.save(out)
        else:
            shutil.copy2(produced, out)
        return str(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(profile, ignore_errors=True)


def _strip_white_background(path: Path) -> None:
    """LibreOffice 导出的 PNG 背景是不透明白色；把与边缘连通的白色变透明。"""
    try:
        import cv2
        import numpy as np
    except Exception:  # pragma: no cover
        return
    from .structure_diff import imread_unicode

    img = imread_unicode(str(path))
    h, w = img.shape[:2]
    near_white = np.all(img >= 246, axis=2)
    mask = np.zeros((h + 2, w + 2), np.uint8)
    for seed in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        x, y = seed
        if not near_white[y, x]:
            continue
        cv2.floodFill(
            img,
            mask,
            (x, y),
            (0, 0, 0),
            loDiff=(6, 6, 6),
            upDiff=(6, 6, 6),
            flags=4 | cv2.FLOODFILL_MASK_ONLY | (255 << 8),
        )
    bg = mask[1:-1, 1:-1].astype(bool)
    if not bg.any():
        return
    rgba = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    rgba[bg, 3] = 0
    tmp = path.with_suffix(".alpha.png")
    ok, buf = cv2.imencode(".png", rgba)
    if not ok:
        return
    buf.tofile(str(tmp))
    tmp.replace(path)


def _validate_svg(svg_text: str) -> None:
    """XML 合法性 + 基础安全审查（禁脚本/外部引用/事件属性）。"""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(svg_text.encode("utf-8"), parser)
    except etree.XMLSyntaxError as exc:
        raise IconError(f"SVG XML 非法：{exc}") from exc
    tag = etree.QName(root).localname
    if tag != "svg":
        raise IconError(f"根元素不是 svg：{tag}")
    for el in root.iter():
        local = etree.QName(el).localname.lower()
        if local in ("script", "foreignobject"):
            raise IconError(f"SVG 含不允许的元素：{local}")
        for key, value in el.attrib.items():
            attr = key.split("}")[-1].lower()
            if attr.startswith("on"):
                raise IconError(f"SVG 含事件属性：{attr}")
            if attr in ("href", "src"):
                lowered = str(value).strip().lower()
                if lowered.startswith(("http://", "https://", "//", "javascript:", "data:")):
                    raise IconError(f"SVG 含外部引用：{value[:60]}")


def generate_svg(
    prompt: str,
    *,
    client: Optional[VisionClientBase] = None,
    out_path: Optional[str] = None,
) -> str:
    """L2：大模型写 SVG，校验 XML 合法性后落盘。"""
    if client is None:
        raise VisionConfigError("generate_svg 需要视觉客户端")
    resp = client.generate(
        SVG_PROMPT_TEMPLATE.format(prompt=prompt), stage="svg", temperature=0.2
    )
    text = resp.text or ""
    match = re.search(r"<svg\b.*?</svg>", text, re.S | re.I)
    if not match:
        raise IconError(f"模型未返回 SVG：{text[:200]}")
    svg = match.group(0)
    _validate_svg(svg)
    digest = hashlib.sha1((prompt + svg).encode("utf-8")).hexdigest()[:12]
    out = Path(out_path) if out_path else _cache_dir() / f"gen_{digest}.svg"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(svg, encoding="utf-8")
    return str(out)


class ImageGenClient:
    """OpenAI 兼容文生图接口（CogView 等），返回 PNG 字节。"""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        settings = settings or get_settings()
        self.api_base = (settings.image_gen_api_base or settings.vision_api_base).rstrip("/")
        self.api_key = settings.image_gen_api_key or settings.vision_api_key
        self.model = settings.image_gen_model
        if not self.api_key:
            raise VisionConfigError("文生图需要 IMAGE_GEN_API_KEY 或 VISION_API_KEY")

    def generate_bytes(self, prompt: str, size: str = "1024x1024") -> bytes:
        url = f"{self.api_base}/images/generations"
        payload = {
            "model": self.model,
            "prompt": prompt,
            "size": size,
            "response_format": "b64_json",
        }
        resp = requests.post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=get_settings().vision_timeout,
        )
        if resp.status_code >= 400:
            raise IconError(f"文生图 HTTP {resp.status_code}：{resp.text[:300]}")
        data = resp.json()
        items = data.get("data") or []
        if not items:
            raise IconError("文生图响应无 data")
        if items[0].get("b64_json"):
            return base64.b64decode(items[0]["b64_json"])
        if items[0].get("url"):
            image_resp = requests.get(items[0]["url"], timeout=60)
            image_resp.raise_for_status()
            return image_resp.content
        raise IconError("文生图响应缺少图片内容")


def generate_icon_image(
    prompt: str,
    *,
    out_path: Optional[str] = None,
    client: Optional[ImageGenClient] = None,
) -> str:
    """L3：文生图 + 可选 rembg 抠图。"""
    client = client or ImageGenClient()
    data = client.generate_bytes(prompt)
    digest = hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:12]
    out = Path(out_path) if out_path else _cache_dir() / f"genimg_{digest}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    if get_settings().rembg_enabled:
        try:
            from rembg import remove  # type: ignore

            out.write_bytes(remove(data))
        except ImportError:
            pass
        except Exception:
            pass
    return str(out)


# --------------------------------------------------------------------------
# 应用到 spec
# --------------------------------------------------------------------------

def _infer_icon_bbox(node: dict) -> Optional[dict]:
    try:
        x = float(node["position"]["x"])
        y = float(node["position"]["y"])
        w = float(node["position"]["w"])
        h = float(node["position"]["h"])
    except Exception:
        return None
    if w <= 0 or h <= 0:
        return None
    size = min(32.0, max(16.0, min(w, h) * 0.4))
    return {
        "x": round(x + 12.0, 2),
        "y": round(y + (h - size) / 2.0, 2),
        "w": round(size, 2),
        "h": round(size, 2),
    }


def resolve_icons(
    spec: dict,
    *,
    client: Optional[VisionClientBase] = None,
    settings: Optional[Settings] = None,
) -> Tuple[dict, IconReport]:
    """为所有 icon.semantic 节点解析本地文件；失败按 L2/L3 顺序兜底。"""
    settings = settings or get_settings()
    out = copy.deepcopy(spec)
    report = IconReport()
    for node in out.get("nodes", []):
        icon = node.get("icon")
        if not isinstance(icon, dict):
            continue
        if icon.get("image_path") and Path(icon["image_path"]).exists():
            report.resolved.append(
                {
                    "node_id": node.get("id"),
                    "path": icon["image_path"],
                    "source": "existing",
                    "license": "unknown",
                }
            )
            continue
        semantic = str(icon.get("semantic", "")).strip()
        if not semantic:
            node.pop("icon", None)
            continue
        if not icon.get("bbox"):
            bbox = _infer_icon_bbox(node)
            if bbox is None:
                node.pop("icon", None)
                report.warnings.append(f"节点 {node.get('id')} 图标缺少 bbox，已跳过")
                continue
            icon["bbox"] = bbox
        text_color = ((node.get("text") or {}).get("font") or {}).get("color") or "#333333"
        color = text_color if str(text_color).upper() != "#FFFFFF" else "#FFFFFF"
        style_hint = icon.get("style_hint", "linear")

        result = search_icon(semantic, color, style_hint)
        if result is None and settings.icon_l2_enabled and client is not None:
            try:
                svg = generate_svg(semantic, client=client)
                png = svg_to_png(svg, str(_cache_dir() / (Path(svg).stem + ".png")), color=color)
                result = IconResult(
                    path=svg,
                    png_path=png,
                    prefix="generated",
                    name=Path(svg).stem,
                    license=LICENSES["generated"][0],
                    license_url=LICENSES["generated"][1],
                    tinted=True,
                    source="generated_svg",
                )
            except Exception as exc:
                report.warnings.append(f"节点 {node.get('id')} SVG 生成失败：{exc}")
        if result is None and settings.icon_l3_enabled:
            try:
                prompt = f"flat icon, {semantic}, {color}, transparent background, minimal"
                png = generate_icon_image(prompt)
                result = IconResult(
                    path=png,
                    png_path=png,
                    prefix="generated",
                    name=Path(png).stem,
                    license=LICENSES["generated"][0],
                    license_url=LICENSES["generated"][1],
                    tinted=False,
                    source="generated_image",
                )
            except Exception as exc:
                report.warnings.append(f"节点 {node.get('id')} 文生图失败：{exc}")
        if result is None:
            report.warnings.append(
                f"节点 {node.get('id')} 图标未解析（{semantic}），已降级为无图标"
            )
            node.pop("icon", None)
            continue

        report.warnings.extend(result.warnings)
        png_path = result.png_path
        if not png_path and Path(result.path).suffix.lower() == ".svg":
            try:
                png_path = svg_to_png(
                    result.path,
                    str(Path(result.path).with_suffix(".png")),
                    color=color if result.tinted else None,
                )
            except Exception as exc:
                report.warnings.append(
                    f"节点 {node.get('id')} SVG 栅格化失败（{exc}），将跳过该图标"
                )
        if not png_path:
            continue
        icon["image_path"] = png_path
        meta = {
            "node_id": node.get("id"),
            "path": png_path,
            "source": result.source,
            "prefix": result.prefix,
            "name": result.name,
            "license": result.license,
            "license_url": result.license_url,
            "tinted": result.tinted,
        }
        report.resolved.append(meta)
        key = f"{result.prefix}:{result.license}"
        report.licenses[key] = report.licenses.get(key, 0) + 1
    return out, report
