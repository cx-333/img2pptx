"""任务目录、快照与版本管理（方案 §8）。

tasks/{task_id}/
  session.json        修改历史、版本指针、状态
  source.<ext>        原图副本
  spec.json           唯一事实源（当前版本）
  snapshots/v{n}/     spec.json + render.png + diff.json + report.json
  deliver/            交付物（<task_id>.pptx + <task_id>.png 预览）
  comparison.png      编号对比图（内部核对）
  delivery_report.json 交付报告（内部核对）
"""
from __future__ import annotations

import json
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, List, Optional

from .config import get_settings
from .errors import TaskError

_TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass
class Task:
    task_id: str
    root: Path
    session: dict

    @property
    def spec_path(self) -> Path:
        return self.root / "spec.json"

    @property
    def session_path(self) -> Path:
        return self.root / "session.json"

    @property
    def source_path(self) -> Optional[Path]:
        for p in self.root.glob("source.*"):
            return p
        return None

    @property
    def current_version(self) -> int:
        return int(self.session.get("current_version", 0))

    def snapshot_dir(self, version: int) -> Path:
        return self.root / "snapshots" / f"v{version}"

    def load_spec(self) -> dict:
        data = _read_json(self.spec_path)
        if data is None:
            raise TaskError(f"任务 {self.task_id} 尚无 spec.json")
        return data

    def touch(self) -> None:
        self.session["updated_at"] = _now()
        _write_json(self.session_path, self.session)


class TaskStore:
    def __init__(self, root: Optional[str | Path] = None) -> None:
        self.root = Path(root) if root else get_settings().task_dir
        self.root.mkdir(parents=True, exist_ok=True)

    def create(
        self,
        source_image: str | Path,
        spec: Optional[dict] = None,
        *,
        task_id: Optional[str] = None,
        meta: Optional[dict] = None,
    ) -> Task:
        source = Path(source_image)
        if not source.exists():
            raise TaskError(f"原图不存在：{source}")
        task_id = task_id or self._new_id()
        if not _TASK_ID_RE.match(task_id):
            raise TaskError(f"非法 task_id：{task_id}")
        root = self.root / task_id
        if root.exists():
            raise TaskError(f"任务已存在：{task_id}")
        root.mkdir(parents=True)
        dest = root / f"source{source.suffix.lower() or '.png'}"
        shutil.copy2(source, dest)
        session = {
            "task_id": task_id,
            "created_at": _now(),
            "updated_at": _now(),
            "current_version": 0,
            "versions": [],
            "status": "created",
            "source_image": str(source),
            "meta": meta or {},
        }
        _write_json(root / "session.json", session)
        task = Task(task_id=task_id, root=root, session=session)
        if spec is not None:
            self.save_spec(task, spec, note="initial")
        return task

    def _new_id(self) -> str:
        return datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]

    def load(self, task_id: str) -> Task:
        if not _TASK_ID_RE.match(task_id):
            raise TaskError(f"非法 task_id：{task_id}")
        root = self.root / task_id
        session_path = root / "session.json"
        if not session_path.exists():
            raise TaskError(f"任务不存在：{task_id}")
        return Task(task_id=task_id, root=root, session=_read_json(session_path, {}))

    def list_tasks(self) -> List[dict]:
        out = []
        now = datetime.now()
        ttl = timedelta(days=get_settings().task_ttl_days)
        for session_path in self.root.glob("*/session.json"):
            try:
                session = _read_json(session_path, {})
                updated = datetime.fromisoformat(session.get("updated_at", ""))
                expired = (now - updated) > ttl
            except Exception:
                expired = False
            out.append(
                {
                    "task_id": session_path.parent.name,
                    "status": session.get("status", ""),
                    "current_version": session.get("current_version", 0),
                    "updated_at": session.get("updated_at", ""),
                    "dialogue_turns": session.get("dialogue_turns", 0),
                    "handle_expired": expired,
                }
            )
        return sorted(out, key=lambda x: x["updated_at"], reverse=True)

    def save_spec(
        self,
        task: Task,
        spec: dict,
        *,
        note: str = "",
        render: Optional[str | Path] = None,
        diff: Optional[dict] = None,
        report: Optional[dict] = None,
    ) -> int:
        used = [int(v.get("version", 0)) for v in task.session.get("versions", [])]
        version = max(used, default=0) + 1
        snap = task.snapshot_dir(version)
        snap.mkdir(parents=True, exist_ok=True)
        _write_json(snap / "spec.json", spec)
        if render and Path(render).exists():
            shutil.copy2(render, snap / "render.png")
        if diff is not None:
            _write_json(snap / "diff.json", diff)
        if report is not None:
            _write_json(snap / "report.json", report)
        _write_json(task.spec_path, spec)

        metrics = {}
        if isinstance(diff, dict):
            metrics = {
                "diff_count": len(diff.get("diffs", [])),
                "edge_ssim": diff.get("edge_ssim"),
            }
        elif isinstance(report, dict):
            metrics = {"edge_ssim": report.get("edge_ssim")}
        entry = {
            "version": version,
            "ts": _now(),
            "note": note,
            "metrics": metrics,
        }
        task.session.setdefault("versions", []).append(entry)
        task.session["current_version"] = version
        task.session["status"] = "ok"
        task.session["updated_at"] = _now()
        _write_json(task.session_path, task.session)
        return version

    def update_status(self, task: Task, status: str, **extra) -> None:
        task.session["status"] = status
        task.session.update(extra)
        task.session["updated_at"] = _now()
        _write_json(task.session_path, task.session)

    def history(self, task: Task) -> List[dict]:
        return list(task.session.get("versions", []))

    def restore(self, task: Task, version: int) -> dict:
        snap = task.snapshot_dir(version) / "spec.json"
        if not snap.exists():
            raise TaskError(f"快照 v{version} 不存在")
        spec = _read_json(snap)
        _write_json(task.spec_path, spec)
        task.session["current_version"] = version
        task.session.setdefault("versions", []).append(
            {
                "version": version,
                "ts": _now(),
                "note": f"restore v{version}",
                "metrics": {},
                "restore": True,
            }
        )
        task.session["updated_at"] = _now()
        _write_json(task.session_path, task.session)
        return spec

    def snapshot_artifact(self, task: Task, version: int, name: str) -> Optional[Path]:
        path = task.snapshot_dir(version) / name
        return path if path.exists() else None

    def best_version(self, task: Task, *, prefer: str = "diff") -> int:
        """按 diff 数最少、edge_ssim 最高选历史最优。"""
        best_version = 0
        best_key = None
        for entry in task.session.get("versions", []):
            metrics = entry.get("metrics") or {}
            count = metrics.get("diff_count")
            ssim = metrics.get("edge_ssim")
            if count is None and ssim is None:
                continue
            key = (
                count if count is not None else 10**9,
                -(ssim if ssim is not None else 0.0),
            )
            if best_key is None or key < best_key:
                best_key = key
                best_version = int(entry["version"])
        return best_version or task.current_version


def save_copy(pptx_path: str, version: int, *, root: Optional[str | Path] = None) -> str:
    """冻结签名兼容：把 pptx 存为 snapshots/v{n}/ 快照，返回快照路径。"""
    src = Path(pptx_path)
    base = Path(root) if root else src.parent
    dest = base / "snapshots" / f"v{version}" / src.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    return str(dest)
