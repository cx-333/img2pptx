"""运行配置。

方案 §12 以 .env + pydantic-settings 为目标；P0 环境未装 pydantic，这里用
零依赖的 .env 解析实现同一组配置项，避免阻断开工。后续接入 pydantic-settings
时保持同名配置键即可平滑替换。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"


def _read_env_file(path: Path) -> dict:
    values: dict = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        val = val.strip().strip('"').strip("'")
        values[key.strip()] = val
    return values


def _env(env: Mapping[str, str], key: str, default: str) -> str:
    return env.get(key, default)


def _env_float(env: Mapping[str, str], key: str, default: float) -> float:
    try:
        return float(env.get(key, default))
    except (TypeError, ValueError):
        return default


def _env_int(env: Mapping[str, str], key: str, default: int) -> int:
    try:
        return int(float(env.get(key, default)))
    except (TypeError, ValueError):
        return default


def _env_bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    # 字体与自动适配
    min_font_pt: float = 10.0
    autofit_width_margin: float = 0.05
    default_font_family: str = "微软雅黑"

    # 画布
    max_slide_in: float = 56.0
    min_slide_in: float = 0.1
    letterbox_width_in: float = 40.0 / 3.0  # 16:9 宽屏：33.867cm × 19.05cm（12192000×6858000 EMU）
    letterbox_aspect: float = 16.0 / 9.0
    snap_grid_px: float = 0.0

    # 校验闭环
    max_refine_rounds: int = 3
    exempt_after_retries: int = 2
    batch_concurrency: int = 2
    montage_min_cell_px: int = 256

    # 图标
    icon_set_linear: str = "tabler"
    icon_set_filled: str = "fluent"
    vector_icons: bool = False
    iconify_base: str = "https://api.iconify.design"
    icon_cache_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "cache" / "icons")
    icon_fetch_timeout: int = 10
    allow_local_icon_fallback: bool = True
    iconify_offline: bool = False
    icon_l2_enabled: bool = False
    icon_l3_enabled: bool = False

    # 渲染
    soffice_path: str = ""
    pdftoppm_path: str = ""
    render_dpi: int = 150

    # 输出与任务
    output_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "output")
    task_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "tasks")
    task_ttl_days: int = 7

    # 视觉模型（M1）
    vision_provider: str = "openai"  # openai | mock
    vision_api_base: str = "https://open.bigmodel.cn/api/paas/v4"
    vision_model: str = "glm-4.6v"
    vision_api_key: str = ""
    vision_timeout: int = 120
    vision_max_retries: int = 1
    vision_temperature: float = 0.1
    vision_price_input_per_1k: float = 0.0
    vision_price_output_per_1k: float = 0.0

    # 视觉解析预算
    montage_cell_px: int = 480
    montage_cols: int = 3
    montage_rows: int = 3
    max_montage_long_edge: int = 2000
    preprocess_max_long_edge: int = 2048

    # OCR
    ocr_provider: str = "auto"  # auto | rapidocr | none
    ocr_min_confidence: float = 0.5
    ocr_enabled: bool = True

    # 文生图（L3 图标兜底）
    image_gen_api_base: str = ""
    image_gen_model: str = "cogview-4"
    image_gen_api_key: str = ""
    rembg_enabled: bool = True

    # 字体两档映射：交付字体 -> 校验替身字体（方案 §7）
    font_substitutes: dict = field(
        default_factory=lambda: {
            "微软雅黑": "Noto Sans SC",
            "Microsoft YaHei": "Noto Sans SC",
            "SimSun": "Noto Serif SC",
            "宋体": "Noto Serif SC",
            "SimHei": "Noto Sans SC",
            "黑体": "Noto Sans SC",
            "Arial": "Liberation Sans",
            "Calibri": "Carlito",
        }
    )


def load_settings(env_file: Path | str | None = None) -> Settings:
    env: dict = dict(os.environ)
    env.update(_read_env_file(Path(env_file) if env_file else DEFAULT_ENV_FILE))

    return Settings(
        min_font_pt=_env_float(env, "MIN_FONT_PT", 10.0),
        autofit_width_margin=_env_float(env, "AUTOFIT_WIDTH_MARGIN", 0.05),
        default_font_family=_env(env, "DEFAULT_FONT_FAMILY", "微软雅黑"),
        max_slide_in=_env_float(env, "MAX_SLIDE_IN", 56.0),
        min_slide_in=_env_float(env, "MIN_SLIDE_IN", 0.1),
        letterbox_width_in=_env_float(env, "LETTERBOX_WIDTH_IN", 40.0 / 3.0),
        letterbox_aspect=_env_float(env, "LETTERBOX_ASPECT", 16.0 / 9.0),
        snap_grid_px=_env_float(env, "SNAP_GRID_PX", 0.0),
        max_refine_rounds=_env_int(env, "MAX_REFINE_ROUNDS", 3),
        exempt_after_retries=_env_int(env, "EXEMPT_AFTER_RETRIES", 2),
        batch_concurrency=_env_int(env, "BATCH_CONCURRENCY", 2),
        montage_min_cell_px=_env_int(env, "MONTAGE_MIN_CELL_PX", 256),
        icon_set_linear=_env(env, "ICON_SET_LINEAR", "tabler"),
        icon_set_filled=_env(env, "ICON_SET_FILLED", "fluent"),
        vector_icons=_env_bool(env, "VECTOR_ICONS", False),
        iconify_base=_env(env, "ICONIFY_BASE", "https://api.iconify.design"),
        icon_cache_dir=Path(_env(env, "ICON_CACHE_DIR", str(PROJECT_ROOT / "cache" / "icons"))),
        icon_fetch_timeout=_env_int(env, "ICON_FETCH_TIMEOUT", 10),
        allow_local_icon_fallback=_env_bool(env, "ALLOW_LOCAL_ICON_FALLBACK", True),
        iconify_offline=_env_bool(env, "ICONIFY_OFFLINE", False),
        icon_l2_enabled=_env_bool(env, "ICON_L2_ENABLED", False),
        icon_l3_enabled=_env_bool(env, "ICON_L3_ENABLED", False),
        soffice_path=_env(env, "SOFFICE_PATH", ""),
        pdftoppm_path=_env(env, "PDFTOPPM_PATH", ""),
        render_dpi=_env_int(env, "RENDER_DPI", 150),
        output_dir=Path(_env(env, "OUTPUT_DIR", str(PROJECT_ROOT / "output"))),
        task_dir=Path(_env(env, "TASK_DIR", str(PROJECT_ROOT / "tasks"))),
        task_ttl_days=_env_int(env, "TASK_TTL_DAYS", 7),
        vision_provider=_env(env, "VISION_PROVIDER", "openai"),
        vision_api_base=_env(env, "VISION_API_BASE", "https://open.bigmodel.cn/api/paas/v4"),
        vision_model=_env(env, "VISION_MODEL", "glm-4.6v"),
        vision_api_key=_env(env, "VISION_API_KEY", ""),
        vision_timeout=_env_int(env, "VISION_TIMEOUT", 120),
        vision_max_retries=_env_int(env, "VISION_MAX_RETRIES", 1),
        vision_temperature=_env_float(env, "VISION_TEMPERATURE", 0.1),
        vision_price_input_per_1k=_env_float(env, "VISION_PRICE_INPUT_PER_1K", 0.0),
        vision_price_output_per_1k=_env_float(env, "VISION_PRICE_OUTPUT_PER_1K", 0.0),
        montage_cell_px=_env_int(env, "MONTAGE_CELL_PX", 480),
        montage_cols=_env_int(env, "MONTAGE_COLS", 3),
        montage_rows=_env_int(env, "MONTAGE_ROWS", 3),
        max_montage_long_edge=_env_int(env, "MAX_MONTAGE_LONG_EDGE", 2000),
        preprocess_max_long_edge=_env_int(env, "PREPROCESS_MAX_LONG_EDGE", 2048),
        ocr_provider=_env(env, "OCR_PROVIDER", "auto"),
        ocr_min_confidence=_env_float(env, "OCR_MIN_CONFIDENCE", 0.5),
        ocr_enabled=_env_bool(env, "OCR_ENABLED", True),
        image_gen_api_base=_env(env, "IMAGE_GEN_API_BASE", ""),
        image_gen_model=_env(env, "IMAGE_GEN_MODEL", "cogview-4"),
        image_gen_api_key=_env(env, "IMAGE_GEN_API_KEY", ""),
        rembg_enabled=_env_bool(env, "REMBG_ENABLED", True),
    )


_SETTINGS: Settings | None = None


def get_settings() -> Settings:
    global _SETTINGS
    if _SETTINGS is None:
        _SETTINGS = load_settings()
        _SETTINGS.output_dir.mkdir(parents=True, exist_ok=True)
    return _SETTINGS


def reset_settings() -> None:
    """测试用：清空配置缓存。"""
    global _SETTINGS
    _SETTINGS = None
