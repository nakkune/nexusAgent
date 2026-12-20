from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any

import httpx

from nexus_agent.domain.schemas import ToolCall


class ThinkTagStreamParser:
    """청크 경계 분할에 안전한 <think>...</think> 실시간 스트림 분리 파서."""

    OPEN_TAG = "<think>"
    CLOSE_TAG = "</think>"

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        if not chunk:
            return []
        self._buf += chunk
        events: list[tuple[str, str]] = []

        while self._buf:
            tag = self.CLOSE_TAG if self._in_think else self.OPEN_TAG
            idx = self._buf.find(tag)
            if idx != -1:
                if idx > 0:
                    ev_type = "thinking_delta" if self._in_think else "text_delta"
                    events.append((ev_type, self._buf[:idx]))
                self._buf = self._buf[idx + len(tag) :]
                self._in_think = not self._in_think
                continue

            keep = len(tag) - 1
            if len(self._buf) > keep:
                emit = self._buf[:-keep]
                self._buf = self._buf[-keep:]
                ev_type = "thinking_delta" if self._in_think else "text_delta"
                events.append((ev_type, emit))
            break
        return events

    def flush(self) -> list[tuple[str, str]]:
        if not self._buf:
            return []
        ev_type = "thinking_delta" if self._in_think else "text_delta"
        out = [(ev_type, self._buf)]
        self._buf = ""
        return out


class PromptToolCallFallback:
    """네이티브 Tool Calling 미지원 로컬 모델용 <tool_call>{...}</tool_call> 파서."""

    PATTERN = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)

    @classmethod
    def build_tool_instruction(cls, tools: list[dict[str, Any]]) -> str:
        specs = []
        for t in tools:
            fn = t.get("function", {})
            specs.append(
                {
                    "name": fn.get("name"),
                    "description": fn.get("description", ""),
                    "parameters": fn.get("parameters", {}),
                }
            )
        return (
            "You can call external tools by emitting XML blocks in this exact format:\n"
            '<tool_call>{"name": "<tool_name>", "arguments": { ... }}</tool_call>\n'
            "Available tools:\n"
            + json.dumps(specs, ensure_ascii=False, indent=2)
        )

    @classmethod
    def extract_tool_calls(cls, text: str) -> tuple[str, list[ToolCall]]:
        calls: list[ToolCall] = []
        for match in cls.PATTERN.finditer(text):
            raw_json = match.group(1)
            try:
                parsed = json.loads(raw_json)
                name = str(parsed.get("name", "")).strip()
                args = parsed.get("arguments") or {}
                if name and isinstance(args, dict):
                    calls.append(
                        ToolCall(id=f"local_call_{uuid.uuid4().hex[:10]}", name=name, arguments=args)
                    )
            except json.JSONDecodeError:
                continue
        cleaned = cls.PATTERN.sub("", text).strip()
        return cleaned, calls


LOCAL_RUNTIME_TARGETS = [
    {"runtime": "ollama", "label": "Ollama", "base_url": "http://localhost:11434/v1", "native_tags": "http://localhost:11434/api/tags"},
    {"runtime": "lmstudio", "label": "LM Studio", "base_url": "http://localhost:1234/v1", "native_tags": None},
    {"runtime": "vllm", "label": "vLLM / SGLang", "base_url": "http://localhost:8000/v1", "native_tags": None},
    {"runtime": "llamacpp", "label": "llama.cpp server", "base_url": "http://localhost:8080/v1", "native_tags": None},
]


async def _probe_runtime(client: httpx.AsyncClient, target: dict[str, Any]) -> dict[str, Any] | None:
    base_url = target["base_url"]
    models: list[str] = []
    try:
        if target["native_tags"]:
            resp = await client.get(target["native_tags"])
            if resp.status_code == 200:
                data = resp.json()
                models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
                return {
                    "runtime": target["runtime"],
                    "label": target["label"],
                    "base_url": base_url,
                    "provider_type": "ollama",
                    "models": models,
                }
        resp = await client.get(f"{base_url}/models")
        if resp.status_code == 200:
            data = resp.json()
            models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
            return {
                "runtime": target["runtime"],
                "label": target["label"],
                "base_url": base_url,
                "provider_type": "openai_compat",
                "models": models,
            }
    except Exception:
        return None
    return None


async def discover_local_runtimes(custom_urls: list[str] | None = None) -> list[dict[str, Any]]:
    targets = list(LOCAL_RUNTIME_TARGETS)
    if custom_urls:
        known = {t["base_url"] for t in targets}
        for url in custom_urls:
            if url and url not in known:
                targets.append({"runtime": "custom_local", "label": "Custom Local", "base_url": url.rstrip("/"), "native_tags": None})

    async with httpx.AsyncClient(timeout=httpx.Timeout(1.5)) as client:
        results = await asyncio.gather(*(_probe_runtime(client, t) for t in targets), return_exceptions=True)
    return [r for r in results if isinstance(r, dict)]
