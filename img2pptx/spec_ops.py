"""校验闭环的差异操作（M3-B）：modify / add / remove + 去重哈希 + 豁免。"""
from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .parser import _ID_RE, clean_bbox, clean_edge, clean_node
from .schema import normalize_spec

_NODE_NUM_RE = re.compile(r"^n(\d+)$")
_EDGE_NUM_RE = re.compile(r"^e(\d+)$")
_GROUP_NUM_RE = re.compile(r"^g(\d+)$")


@dataclass
class ApplyResult:
    spec: dict
    applied: List[dict] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.applied)


def op_hash(op: dict) -> str:
    raw = f"{op.get('op')}|{op.get('target')}|{op.get('issue')}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _next_id(spec: dict, prefix: str) -> str:
    pattern = {"n": _NODE_NUM_RE, "e": _EDGE_NUM_RE, "g": _GROUP_NUM_RE}[prefix]
    pool = spec.get(
        {"n": "nodes", "e": "edges", "g": "groups"}[prefix], []
    )
    used = set()
    for item in pool:
        m = pattern.match(str(item.get("id", "")))
        if m:
            used.add(int(m.group(1)))
    all_ids = {str(i.get("id")) for key in ("nodes", "edges", "groups") for i in spec.get(key, [])}
    candidate = max(used, default=0) + 1
    while f"{prefix}{candidate}" in all_ids:
        candidate += 1
    return f"{prefix}{candidate}"


def _deep_merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _find(spec: dict, target: str) -> Tuple[Optional[str], Optional[int]]:
    for collection in ("nodes", "edges", "groups"):
        for idx, item in enumerate(spec.get(collection, [])):
            if isinstance(item, dict) and item.get("id") == target:
                return collection, idx
    return None, None


def _node_patch(payload: dict) -> dict:
    patch = copy.deepcopy(payload)
    patch.pop("id", None)
    position = patch.pop("position", None)
    if position is None and any(k in patch for k in ("x", "y", "w", "h")):
        position = {k: patch.pop(k) for k in ("x", "y", "w", "h") if k in patch}
    if position is not None:
        cleaned = clean_bbox(position)
        if cleaned:
            patch["position"] = cleaned
    if "type" in patch:
        allowed = {"rectangle", "rounded", "circle", "diamond", "container", "text_only", "image_region"}
        if patch["type"] not in allowed:
            patch.pop("type")
    return patch


def _apply_modify(spec: dict, op: dict, result: ApplyResult) -> None:
    target = op["target"]
    payload = op.get("payload")
    if not isinstance(payload, dict) or not payload:
        result.warnings.append(f"modify {target} 缺少 payload，已跳过")
        return
    collection, idx = _find(spec, target)
    if collection is None:
        result.warnings.append(f"modify 目标 {target} 不存在，已跳过")
        return
    item = spec[collection][idx]
    if collection == "nodes":
        patch = _node_patch(payload)
        if not patch:
            result.warnings.append(f"modify {target} payload 无可应用字段")
            return
        merged = _deep_merge(item, patch)
        # 保底清洗，避免模型给出非法颜色/样式
        cleaned = clean_node(
            {**merged, "id": target, "type": merged.get("type", "rectangle"),
             "position": merged.get("position", item.get("position"))},
            target,
        )
        if cleaned is None:
            result.warnings.append(f"modify {target} 合并后 position 非法，已跳过")
            return
        spec[collection][idx] = cleaned
    elif collection == "edges":
        merged = _deep_merge(item, payload)
        cleaned = clean_edge(merged, target)
        if cleaned is None:
            result.warnings.append(f"modify {target} 合并不合法，已跳过")
            return
        spec[collection][idx] = cleaned
    else:
        spec[collection][idx] = _deep_merge(item, payload)
    result.applied.append({"op": "modify", "target": target, "issue": op.get("issue", "")})


def _apply_add(spec: dict, op: dict, result: ApplyResult) -> None:
    payload = op.get("payload")
    if not isinstance(payload, dict) or not payload:
        result.warnings.append(f"add {op['target']} 缺少完整 payload，已跳过")
        return
    if "from" in payload and "to" in payload:
        edge = clean_edge(payload, op["target"])
        if edge is None:
            result.warnings.append(f"add 边 {op['target']} payload 不合法")
            return
        edge["id"] = edge.get("id") if _ID_RE.match(str(edge.get("id"))) else _next_id(spec, "e")
        if any(e.get("id") == edge["id"] for e in spec.get("edges", [])):
            edge["id"] = _next_id(spec, "e")
        spec.setdefault("edges", []).append(edge)
        result.applied.append({"op": "add", "target": edge["id"], "issue": op.get("issue", "")})
        return
    if "contains" in payload:
        group = {
            "id": str(payload.get("id") or _next_id(spec, "g")),
            "contains": [str(m) for m in payload.get("contains", [])],
            "label": str(payload.get("label", "")),
            "style": payload.get("style", "dashed"),
            "z_order": int(payload.get("z_order", 1)),
        }
        spec.setdefault("groups", []).append(group)
        result.applied.append({"op": "add", "target": group["id"], "issue": op.get("issue", "")})
        return

    node = clean_node(payload, _next_id(spec, "n"))
    if node is None:
        result.warnings.append(f"add 节点 {op['target']} payload 不合法")
        return
    existing = {n.get("id") for n in spec.get("nodes", [])}
    requested = str(payload.get("id") or "")
    if requested and requested not in existing and _ID_RE.match(requested):
        node["id"] = requested
    else:
        node["id"] = _next_id(spec, "n")
    if "z_order" not in payload:
        node["z_order"] = 55 if node.get("type") == "text_only" else 25
    spec.setdefault("nodes", []).append(node)
    result.applied.append({"op": "add", "target": node["id"], "issue": op.get("issue", "")})


def _cleanup_references(spec: dict, removed_node_ids: Set[str]) -> None:
    if removed_node_ids:
        spec["edges"] = [
            e for e in spec.get("edges", [])
            if e.get("from") not in removed_node_ids and e.get("to") not in removed_node_ids
        ]
        kept_groups = []
        for group in spec.get("groups", []):
            members = [m for m in group.get("contains", []) if m not in removed_node_ids]
            if members:
                group["contains"] = members
                kept_groups.append(group)
        spec["groups"] = kept_groups


def _apply_remove(spec: dict, op: dict, result: ApplyResult) -> None:
    target = op["target"]
    collection, idx = _find(spec, target)
    if collection is None:
        result.warnings.append(f"remove 目标 {target} 不存在，已跳过")
        return
    spec[collection].pop(idx)
    if collection == "nodes":
        _cleanup_references(spec, {target})
    elif collection == "groups":
        pass
    result.applied.append({"op": "remove", "target": target, "issue": op.get("issue", "")})


def apply_ops(spec: dict, ops: Sequence[dict]) -> ApplyResult:
    work = copy.deepcopy(spec)
    result = ApplyResult(spec=work)
    for op in ops:
        kind = str(op.get("op", "")).lower()
        if not op.get("target"):
            result.warnings.append("操作缺少 target，已跳过")
            continue
        try:
            if kind == "modify":
                _apply_modify(work, op, result)
            elif kind == "add":
                _apply_add(work, op, result)
            elif kind == "remove":
                _apply_remove(work, op, result)
            else:
                result.warnings.append(f"未知操作 {kind!r}，已跳过")
        except Exception as exc:
            result.warnings.append(f"执行 {kind} {op.get('target')} 失败：{exc}")
    work = normalize_spec(work)
    result.spec = work
    return result


class ExemptionTracker:
    """同一哈希差异项连续出现超过 retries 次（默认 2）后豁免。

    计数语义：第 1 次出现（首次修正）计数 1，第 2 次（再修正）计数 2，
    第 3 次仍出现则豁免并停止重试。

    豁免只影响自动循环是否停止，不影响差异是否向用户展示：`ledger()` 保留每条
    差异的最新状态，unresolved（豁免但仍未修复）必须进入交付待确认清单。
    """

    def __init__(self, retries: int = 2) -> None:
        self.retries = retries
        self.counts: Dict[str, int] = {}
        self.latest: Dict[str, dict] = {}
        self.last_seen: set = set()

    def update(self, ops: Sequence[dict]) -> Tuple[List[dict], List[str]]:
        current = {op_hash(op): op for op in ops}
        for key in list(self.counts):
            if key not in current:
                self.counts[key] = 0
        for key, op in current.items():
            self.counts[key] = self.counts.get(key, 0) + 1
            self.latest[key] = op
        self.last_seen = set(current)
        active: List[dict] = []
        exempt: List[str] = []
        for key, op in current.items():
            if self.counts[key] > self.retries:
                exempt.append(key)
            else:
                active.append(op)
        return active, exempt

    @property
    def exempt_hashes(self) -> List[str]:
        return [k for k, v in self.counts.items() if v > self.retries]

    def ledger(self) -> List[dict]:
        """差异终态台账：供交付报告与门禁判定，unresolved 不得静默。

        状态：``resolved``（后续轮次已消失）、``unresolved``（最后一轮仍出现且
        连续超阈值，已放弃自动修复）、``in_progress``（最后一轮仍出现但仍在重试）。
        """
        rows: List[dict] = []
        for key, op in self.latest.items():
            count = self.counts.get(key, 0)
            if key not in self.last_seen:
                status = "resolved"
            elif count > self.retries:
                status = "unresolved"
            else:
                status = "in_progress"
            rows.append(
                {
                    "hash": key,
                    "op": op.get("op"),
                    "target": op.get("target"),
                    "issue": op.get("issue"),
                    "expected": op.get("expected"),
                    "actual": op.get("actual"),
                    "retries": count,
                    "status": status,
                }
            )
        return rows

    def as_dict(self) -> dict:
        return {"retries": self.retries, "counts": dict(self.counts)}
