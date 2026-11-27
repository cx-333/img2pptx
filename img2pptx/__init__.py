"""img2pptx —— 看图复刻 PPT 框图的工具层。

完整链路：replicate(image) → 两轮视觉解析 + OCR 融合 + 图标解析 + 校验闭环。
"""

__version__ = "0.2.0"

from .builder import build_pptx  # noqa: F401
from .dialogue import modify_task, modify_with_ops  # noqa: F401
from .orchestrate import ReplicateOptions, replicate  # noqa: F401
from .render import render_preview  # noqa: F401
from .schema import validate_spec  # noqa: F401
