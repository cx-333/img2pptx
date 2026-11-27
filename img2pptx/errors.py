"""统一异常类型，便于 CLI 输出与上层分类处理。"""
from __future__ import annotations


class Img2pptxError(RuntimeError):
    """项目内所有可预期错误的基类。"""


class VisionError(Img2pptxError):
    """视觉模型调用/响应解析失败。"""


class VisionConfigError(VisionError):
    """缺少 API Key / Base URL 等必要配置。"""


class ParseError(Img2pptxError):
    """模型输出无法转为合法 spec。"""


class IconError(Img2pptxError):
    """图标检索、转换或生成失败。"""


class OcrUnavailable(Img2pptxError):
    """OCR 引擎未安装或不可用。"""


class TaskError(Img2pptxError):
    """任务目录/版本/快照操作失败。"""


class SpecOpsError(Img2pptxError):
    """差异操作无法应用（引用缺失、payload 非法等）。"""


class UserCancelled(Img2pptxError):
    """低置信度等需要用户确认的环节被取消。"""
