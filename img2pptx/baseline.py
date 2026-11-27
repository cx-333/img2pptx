"""SSIM 分布基线（M3-A / L1.5 层②）。

绝对阈值会因字体替身、图标来源、抗锯齿而全图误报；这里按图类别维护
边缘 SSIM 分布，用“偏离本类分布”报警。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Dict, Optional

from .config import PROJECT_ROOT


class BaselineStore:
    def __init__(self, path: Optional[str | Path] = None) -> None:
        self.path = Path(path) if path else PROJECT_ROOT / "data" / "ssim_baseline.json"
        self.data: Dict[str, list] = {}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def add(self, category: str, value: float) -> None:
        self.data.setdefault(category or "default", []).append(float(value))
        self.save()

    def stats(self, category: str) -> dict:
        values = self.data.get(category or "default", [])
        if not values:
            return {"n": 0, "mean": None, "std": None}
        mean = sum(values) / len(values)
        var = sum((v - mean) ** 2 for v in values) / len(values)
        return {"n": len(values), "mean": mean, "std": math.sqrt(var)}

    def is_anomaly(
        self,
        category: str,
        value: float,
        *,
        z: float = 2.0,
        min_samples: int = 5,
    ) -> bool:
        stats = self.stats(category)
        if stats["n"] < min_samples or stats["mean"] is None:
            return False
        if stats["std"] is None or stats["std"] < 1e-6:
            return value < stats["mean"] - 0.02
        return value < stats["mean"] - z * stats["std"]
