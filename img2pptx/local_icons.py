"""离线兜底图标库（Iconify 不可达时使用）。

只覆盖框图常见语义，风格为统一线性图标；这是降级路径，正式环境优先 Iconify。
模板中的 {color} 在写盘前替换为实际颜色。
"""
from __future__ import annotations

from typing import List, Optional, Tuple

_HEAD = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" fill="none" '
    'stroke="{color}" stroke-width="24" stroke-linecap="round" stroke-linejoin="round">'
)

ICONS = {
    "database": _HEAD
    + '<ellipse cx="256" cy="120" rx="120" ry="48"/>'
    '<path d="M136 120v272c0 27 54 48 120 48s120-21 120-48V120"/>'
    '<path d="M136 256c0 27 54 48 120 48s120-21 120-48"/></svg>',
    "cloud": _HEAD
    + '<path d="M160 360h224a80 80 0 0 0 8-159 120 120 0 0 0-232-24 72 72 0 0 0 0 183z"/></svg>',
    "server": _HEAD
    + '<rect x="120" y="96" width="272" height="120" rx="16"/>'
    '<rect x="120" y="256" width="272" height="120" rx="16"/>'
    '<path d="M168 156h.01M168 316h.01"/></svg>',
    "user": _HEAD
    + '<circle cx="256" cy="180" r="72"/>'
    '<path d="M112 432c0-80 64-136 144-136s144 56 144 136"/></svg>',
    "lock": _HEAD
    + '<rect x="128" y="224" width="256" height="192" rx="24"/>'
    '<path d="M176 224v-48a80 80 0 0 1 160 0v48"/>'
    '<circle cx="256" cy="312" r="20"/></svg>',
    "chart": _HEAD
    + '<path d="M96 416h320"/>'
    '<rect x="128" y="288" width="56" height="112" rx="8"/>'
    '<rect x="228" y="208" width="56" height="192" rx="8"/>'
    '<rect x="328" y="144" width="56" height="256" rx="8"/></svg>',
    "analytics": _HEAD
    + '<path d="M96 416h320"/>'
    '<path d="M128 352l80-96 72 56 104-136"/></svg>',
    "document": _HEAD
    + '<path d="M144 64h160l80 80v304H144z"/>'
    '<path d="M304 64v80h80"/>'
    '<path d="M192 240h144M192 304h144M192 368h96"/></svg>',
    "settings": _HEAD
    + '<circle cx="256" cy="256" r="72"/>'
    '<path d="M256 80v48M256 384v48M80 256h48M384 256h48'
    'M131 131l34 34M347 347l34 34M381 131l-34 34M165 347l-34 34"/></svg>',
    "network": _HEAD
    + '<circle cx="120" cy="256" r="48"/>'
    '<circle cx="392" cy="136" r="48"/>'
    '<circle cx="392" cy="376" r="48"/>'
    '<path d="M168 256h96M264 256l80-96M264 256l80 96"/></svg>',
    "api": _HEAD
    + '<rect x="96" y="176" width="320" height="160" rx="24"/>'
    '<path d="M160 256h.01M208 256h.01M256 256h.01M304 256h.01"/></svg>',
    "shield": _HEAD
    + '<path d="M256 64l144 56v120c0 104-64 168-144 208-80-40-144-104-144-208V120z"/>'
    '<path d="M192 256l48 48 88-96"/></svg>',
    "gear": _HEAD
    + '<circle cx="256" cy="256" r="64"/>'
    '<path d="M256 96v48M256 368v48M96 256h48M368 256h48'
    'M143 143l34 34M335 335l34 34M369 143l-34 34M177 335l-34 34"/></svg>',
}

KEYWORDS: List[Tuple[str, Tuple[str, ...]]] = [
    ("database", ("数据库", "存储", "数据仓库", "db", "database", "storage", "召回库")),
    ("cloud", ("云", "cloud", "saas")),
    ("server", ("服务器", "主机", "server", "vm", "计算节点", "算力")),
    ("user", ("用户", "人员", "账号", "客户", "user", "member", "角色")),
    ("lock", ("权限", "锁", "安全", "lock", "auth", "permission", "密")),
    ("shield", ("防护", "盾", "合规", "shield", "security")),
    ("chart", ("柱状", "统计", "报表", "chart", "bar", "数据看板")),
    ("analytics", ("分析", "趋势", "决策", "洞察", "analytics", "trend", "曲线")),
    ("document", ("文档", "文件", "报告", "document", "file", "日志")),
    ("settings", ("设置", "配置", "参数", "settings", "config")),
    ("gear", ("齿轮", "运维", "引擎", "engine", "ops")),
    ("network", ("网络", "节点", "拓扑", "network", "gateway", "网关")),
    ("api", ("接口", "api", "服务调用", "endpoint")),
]


def match_local_icon(semantic: str) -> Optional[Tuple[str, str]]:
    text = (semantic or "").lower()
    if not text:
        return None
    best_name = None
    best_score = 0
    for name, words in KEYWORDS:
        score = sum(1 for w in words if w.lower() in text)
        if score > best_score:
            best_score = score
            best_name = name
    if best_name is None:
        return None
    return best_name, ICONS[best_name].replace("{color}", "currentColor")


def render_local_svg(semantic: str, color: str) -> Optional[Tuple[str, str]]:
    """返回 (name, 已着色的 SVG 文本)。"""
    matched = match_local_icon(semantic)
    if matched is None:
        return None
    name, svg = matched
    return name, svg.replace("currentColor", color or "#333333")
