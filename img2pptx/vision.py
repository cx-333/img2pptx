"""视觉模型客户端（OpenAI 兼容协议）+ 离线 Mock。

真实环境使用 GLM-4.6V 等 OpenAI 兼容多模态 API；测试与离线演示使用
MockVision（按 stage 返回预置 JSON），从而把确定性链路与云端解耦。
"""
from __future__ import annotations

import base64
import json
import mimetypes
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

import requests

from .config import Settings, get_settings
from .errors import VisionConfigError, VisionError


@dataclass
class VisionResponse:
    text: str
    stage: str = ""
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0
    raw: Optional[dict] = None


class VisionClientBase:
    """统一记录调用与 token 消耗，供交付报告核算成本。"""

    model: str = ""

    def __init__(self) -> None:
        self.usage_log: List[dict] = []

    def generate(
        self,
        prompt: str,
        images: Sequence[str] = (),
        *,
        stage: str = "",
        system: str = "",
        temperature: Optional[float] = None,
        json_mode: bool = False,
    ) -> VisionResponse:  # pragma: no cover - 抽象
        raise NotImplementedError

    def _record(self, resp: VisionResponse) -> VisionResponse:
        self.usage_log.append(
            {
                "stage": resp.stage,
                "model": resp.model,
                "prompt_tokens": resp.prompt_tokens,
                "completion_tokens": resp.completion_tokens,
                "latency_s": round(resp.latency_s, 3),
            }
        )
        return resp

    def cost_summary(self, settings: Optional[Settings] = None) -> dict:
        settings = settings or get_settings()
        calls = len(self.usage_log)
        pin = sum(r["prompt_tokens"] for r in self.usage_log)
        pout = sum(r["completion_tokens"] for r in self.usage_log)
        latency = sum(r["latency_s"] for r in self.usage_log)
        cost = (
            pin / 1000.0 * settings.vision_price_input_per_1k
            + pout / 1000.0 * settings.vision_price_output_per_1k
        )
        stages: Dict[str, int] = {}
        for r in self.usage_log:
            stages[r["stage"]] = stages.get(r["stage"], 0) + 1
        return {
            "calls": calls,
            "prompt_tokens": pin,
            "completion_tokens": pout,
            "total_tokens": pin + pout,
            "latency_s": round(latency, 3),
            "estimated_cost": round(cost, 6),
            "currency": "CNY",
            "calls_by_stage": stages,
            "pricing_configured": bool(
                settings.vision_price_input_per_1k or settings.vision_price_output_per_1k
            ),
        }


class OpenAICompatVision(VisionClientBase):
    """OpenAI 兼容 /chat/completions 多模态客户端（GLM、Qwen-VL 等）。"""

    def __init__(
        self,
        api_base: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        *,
        timeout: Optional[int] = None,
        max_retries: Optional[int] = None,
        settings: Optional[Settings] = None,
    ) -> None:
        super().__init__()
        settings = settings or get_settings()
        self.api_base = (api_base or settings.vision_api_base).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.vision_api_key
        self.model = model or settings.vision_model
        self.timeout = timeout or settings.vision_timeout
        self.max_retries = settings.vision_max_retries if max_retries is None else max_retries
        if not self.api_key:
            raise VisionConfigError(
                "缺少 VISION_API_KEY；请在 .env 配置，或使用 --vision-fixture 离线演示"
            )

    def _image_part(self, path: str) -> dict:
        p = Path(path)
        if not p.exists():
            raise VisionError(f"图片不存在：{path}")
        mime = mimetypes.guess_type(p.name)[0] or "image/png"
        data = base64.b64encode(p.read_bytes()).decode("ascii")
        return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}

    def generate(
        self,
        prompt: str,
        images: Sequence[str] = (),
        *,
        stage: str = "",
        system: str = "",
        temperature: Optional[float] = None,
        json_mode: bool = False,
    ) -> VisionResponse:
        content: List[dict] = [{"type": "text", "text": prompt}]
        for path in images:
            content.append(self._image_part(path))
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": content})
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": get_settings().vision_temperature
            if temperature is None
            else temperature,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.api_base}/chat/completions"
        last_error = ""
        started = time.time()
        for attempt in range(self.max_retries + 1):
            try:
                resp = requests.post(
                    url, json=payload, headers=headers, timeout=self.timeout
                )
            except requests.RequestException as exc:
                last_error = "视觉 API 网络请求失败"
                if attempt < self.max_retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise VisionError(last_error) from exc
            if resp.status_code >= 500 or resp.status_code == 429:
                last_error = f"视觉 API 返回 HTTP {resp.status_code}"
                if attempt < self.max_retries:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                raise VisionError(last_error)
            if resp.status_code >= 400:
                raise VisionError(
                    f"视觉 API 返回 HTTP {resp.status_code}"
                )
            try:
                data = resp.json()
                text = _extract_message_text(data)
            except Exception as exc:
                raise VisionError("无法解析视觉 API 响应") from exc
            usage = data.get("usage") or {}
            latency = time.time() - started
            return self._record(
                VisionResponse(
                    text=text,
                    stage=stage,
                    model=self.model,
                    prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
                    completion_tokens=int(usage.get("completion_tokens", 0) or 0),
                    latency_s=latency,
                    raw=data,
                )
            )
        raise VisionError(last_error or "视觉 API 调用失败")


def _extract_message_text(data: dict) -> str:
    choices = data.get("choices") or []
    if not choices:
        raise VisionError(f"响应无 choices：{json.dumps(data, ensure_ascii=False)[:300]}")
    content = (choices[0].get("message") or {}).get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                elif "text" in item:
                    parts.append(str(item["text"]))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    return str(content)


class MockVision(VisionClientBase):
    """离线/测试用：按 stage 返回预置响应。

    script 支持：
    - dict: {stage: value | callable(prompt, images) | {"responses": [...]}}
    - list: 按调用顺序消费
    """

    def __init__(self, script: Union[dict, list, Callable], model: str = "mock-vision") -> None:
        super().__init__()
        self.script = script
        self.model = model
        self.calls: List[dict] = []
        self._cursor = 0

    def _next_from(self, value):
        if callable(value):
            return value
        if isinstance(value, dict) and "responses" in value:
            seq = value["responses"]
            idx = self._cursor
            self._cursor += 1
            if idx >= len(seq):
                raise VisionError(f"MockVision 响应序列耗尽（stage 调用 #{idx}）")
            return seq[idx]
        if isinstance(value, list):
            idx = self._cursor
            self._cursor += 1
            if idx >= len(value):
                raise VisionError(f"MockVision 响应序列耗尽（调用 #{idx}）")
            return value[idx]
        return value

    def generate(
        self,
        prompt: str,
        images: Sequence[str] = (),
        *,
        stage: str = "",
        system: str = "",
        temperature: Optional[float] = None,
        json_mode: bool = False,
    ) -> VisionResponse:
        self.calls.append(
            {"stage": stage, "images": list(images), "prompt": prompt}
        )
        if callable(self.script):
            value = self.script(stage, prompt, images)
        elif isinstance(self.script, dict):
            if stage in self.script:
                value = self.script[stage]
            elif "default" in self.script:
                value = self.script["default"]
            else:
                raise VisionError(f"MockVision 未配置 stage={stage!r}")
            value = self._next_from(value)
        else:
            idx = self._cursor
            self._cursor += 1
            if idx >= len(self.script):
                raise VisionError("MockVision 响应序列耗尽")
            value = self.script[idx]
        if isinstance(value, VisionResponse):
            resp = value
            resp.stage = stage or resp.stage
        elif isinstance(value, str):
            resp = VisionResponse(text=value, stage=stage, model=self.model)
        else:
            resp = VisionResponse(
                text=json.dumps(value, ensure_ascii=False),
                stage=stage,
                model=self.model,
            )
        return self._record(resp)


def build_vision_client(
    provider: Optional[str] = None,
    *,
    fixture: Optional[str | Path | dict] = None,
    settings: Optional[Settings] = None,
) -> VisionClientBase:
    settings = settings or get_settings()
    provider = (provider or settings.vision_provider).lower()
    if fixture is not None:
        script = fixture
        if isinstance(fixture, (str, Path)):
            script = json.loads(Path(fixture).read_text(encoding="utf-8"))
        return MockVision(script)
    if provider == "mock":
        raise VisionConfigError("mock 视觉模式需要提供 fixture（JSON 脚本）")
    if provider in ("openai", "glm", "openai_compat"):
        return OpenAICompatVision(settings=settings)
    if provider in ("none", "off"):
        raise VisionConfigError("视觉模型已禁用")
    raise VisionConfigError(f"未知视觉 provider：{provider}")


def extract_json(text: str) -> Any:
    """从模型输出中提取 JSON（容忍代码块与前后说明）。"""
    if not text or not text.strip():
        raise VisionError("模型返回空内容")
    raw = text.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    start_candidates = [i for i in (raw.find("{"), raw.find("[")) if i >= 0]
    if not start_candidates:
        raise VisionError(f"模型输出不含 JSON：{raw[:200]}")
    start = min(start_candidates)
    for end in range(len(raw), start, -1):
        if raw[end - 1] not in "}]":
            continue
        snippet = raw[start:end]
        try:
            return json.loads(snippet)
        except json.JSONDecodeError:
            continue
    raise VisionError(f"模型输出 JSON 解析失败：{raw[:300]}")
