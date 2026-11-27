"""OCR 提取与融合（RapidOCR，可选依赖）。

冻结签名：
    ocr_extract(image_path) -> list[TextRegion]

OCR 结果只提供文字与 bbox；结构、样式、布局仍以视觉模型为准（方案 §4 融合规则）。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from .config import get_settings
from .geometry import BBox

_ENGINE = None


@dataclass
class TextRegion:
    text: str
    bbox: BBox
    confidence: float = 1.0

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "bbox": self.bbox.to_dict(),
            "confidence": round(self.confidence, 4),
        }


@dataclass
class OcrResult:
    regions: List[TextRegion] = field(default_factory=list)
    provider: str = "none"
    warnings: List[str] = field(default_factory=list)


def _load_engine():
    global _ENGINE
    if _ENGINE is not None:
        return _ENGINE
    from rapidocr_onnxruntime import RapidOCR  # noqa: F401

    _ENGINE = RapidOCR()
    return _ENGINE


def _points_to_bbox(points) -> BBox:
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return BBox(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def ocr_extract_detailed(
    image_path: str,
    *,
    min_confidence: Optional[float] = None,
    provider: Optional[str] = None,
) -> OcrResult:
    settings = get_settings()
    provider = provider or settings.ocr_provider
    min_confidence = settings.ocr_min_confidence if min_confidence is None else min_confidence
    result = OcrResult(provider=provider)

    # 测试/批处理注入：IMG2PPTX_OCR_JSON 指向预置 OCR 结果（同一图片）
    sidecar = os.environ.get("IMG2PPTX_OCR_JSON")
    if sidecar:
        try:
            candidate = Path(sidecar)
            if candidate.is_dir():
                candidate = candidate / f"{Path(image_path).stem}.json"
            raw = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and "regions" in raw:
                raw = raw["regions"]
            for item in raw:
                box = item.get("bbox") or {}
                result.regions.append(
                    TextRegion(
                        text=str(item.get("text", "")),
                        bbox=BBox.from_obj(box),
                        confidence=float(item.get("confidence", 1.0)),
                    )
                )
            result.provider = "sidecar"
            return result
        except Exception as exc:
            result.warnings.append(f"读取 OCR sidecar 失败：{exc}")

    if not settings.ocr_enabled or provider == "none":
        result.warnings.append("OCR 已禁用，文字仅来自视觉模型")
        return result

    try:
        engine = _load_engine()
    except ImportError:
        result.warnings.append(
            "未安装 rapidocr-onnxruntime，OCR 跳过（pip install rapidocr-onnxruntime）"
        )
        result.provider = "unavailable"
        return result
    try:
        raw, _elapse = engine(image_path)
    except Exception as exc:  # pragma: no cover - 引擎内部异常
        result.warnings.append(f"OCR 执行失败：{exc}")
        result.provider = "error"
        return result

    for item in raw or []:
        try:
            points, text, score = item[0], item[1], float(item[2])
        except (IndexError, TypeError, ValueError):
            continue
        text = str(text).strip()
        if not text or score < min_confidence:
            continue
        try:
            bbox = _points_to_bbox(points)
        except Exception:
            continue
        result.regions.append(TextRegion(text, bbox, score))
    return result


def ocr_extract(image_path: str) -> List[TextRegion]:
    """冻结签名。"""
    return ocr_extract_detailed(image_path).regions
