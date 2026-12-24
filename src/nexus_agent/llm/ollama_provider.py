from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from nexus_agent.core.exceptions import ProviderCallError
from nexus_agent.domain.enums import Role
from nexus_agent.domain.interfaces import LLMStreamChunk
from nexus_agent.domain.schemas import ChatMessage, ModelParams, ToolCall
from nexus_agent.llm.local_utils import ThinkTagStreamParser
from nexus_agent.llm.openai_compat import OpenAICompatibleProvider


def _to_ollama_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for msg in messages:
        if msg.role == Role.TOOL:
            out.append({"role": "tool", "content": msg.content or ""})
            continue
        if msg.role == Role.ASSISTANT and msg.tool_calls:
            out.append(
                {
                    "role": "assistant",
                    "content": msg.content or "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": tc.name,
                                "arguments": tc.arguments if isinstance(tc.arguments, dict) else {},
                            }
                        }
                        for tc in msg.tool_calls
                    ],
                }
            )
            continue

        text_body = msg.content or ""
        images: list[str] = []
        for att in msg.attachments:
            if att.extracted_text:
                text_body += f"\n\n[Attached File: {att.filename}]\n{att.extracted_text}"
            elif att.content_base64 and att.mime_type.startswith("image/"):
                images.append(att.content_base64)
        entry: dict[str, Any] = {"role": msg.role.value, "content": text_body}
        if images:
            entry["images"] = images
        out.append(entry)
    return out


class OllamaProvider(OpenAICompatibleProvider):
    """Ollama 전용 확장: 네이티브 /api/chat(num_ctx 반영) + /api/tags, /api/ps, /api/pull 관리."""

    def __init__(
        self,
        base_url: str = "http://localhost:11434/v1",
        timeout_seconds: int = 240,
        default_extra_params: dict[str, Any] | None = None,
        use_prompt_tool_fallback: bool = False,
    ) -> None:
        super().__init__(
            base_url=base_url,
            api_key="ollama",
            timeout_seconds=timeout_seconds,
            default_extra_params=default_extra_params,
            use_prompt_tool_fallback=use_prompt_tool_fallback,
        )
        self.root_url = self.base_url.removesuffix("/v1").rstrip("/")

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        params: ModelParams,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        extra = {**self.default_extra_params, **params.extra_body}
        num_ctx = int(extra.get("num_ctx", 16384))
        keep_alive = extra.get("keep_alive", "15m")

        payload: dict[str, Any] = {
            "model": model,
            "messages": _to_ollama_messages(messages),
            "stream": True,
            "keep_alive": keep_alive,
            "options": {
                "num_ctx": num_ctx,
                "temperature": params.temperature,
                "top_p": params.top_p,
                "num_predict": params.max_tokens,
            },
        }
        if tools:
            payload["tools"] = tools

        think_parser = ThinkTagStreamParser()
        tool_calls_out: list[ToolCall] = []
        prompt_tokens = 0
        completion_tokens = 0
        fallback_to_openai = False

        timeout = httpx.Timeout(connect=10.0, read=float(self.timeout_seconds), write=30.0, pool=10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", f"{self.root_url}/api/chat", json=payload) as resp:
                if resp.status_code == 404:
                    fallback_to_openai = True
                elif resp.status_code >= 400:
                    err_bytes = await resp.aread()
                    err_text = err_bytes.decode("utf-8", errors="replace").strip()
                    raise ProviderCallError(
                        f"Ollama request failed ({resp.status_code}): {err_text}",
                        recoverable=False,
                    )
                else:
                    async for line in resp.aiter_lines():
                        if not line or not line.strip():
                            continue
                        try:
                            data = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if data.get("error"):
                            raise ProviderCallError(f"Ollama error: {data['error']}", recoverable=False)

                        msg = data.get("message") or {}
                        thinking_delta = msg.get("thinking")
                        if thinking_delta:
                            yield LLMStreamChunk(type="thinking_delta", delta=str(thinking_delta))

                        content_delta = msg.get("content")
                        if content_delta:
                            for ev_type, text_part in think_parser.feed(str(content_delta)):
                                yield LLMStreamChunk(type=ev_type, delta=text_part)

                        for tc_raw in msg.get("tool_calls") or []:
                            fn = tc_raw.get("function") or {}
                            raw_args = fn.get("arguments")
                            if isinstance(raw_args, str):
                                try:
                                    parsed_args = json.loads(raw_args)
                                except json.JSONDecodeError:
                                    parsed_args = {"_raw_invalid_json": raw_args}
                            elif isinstance(raw_args, dict):
                                parsed_args = raw_args
                            else:
                                parsed_args = {}
                            idx = len(tool_calls_out)
                            tc = ToolCall(
                                id=str(tc_raw.get("id") or f"call_{idx}"),
                                name=str(fn.get("name") or ""),
                                arguments=parsed_args if isinstance(parsed_args, dict) else {"raw": parsed_args},
                            )
                            tool_calls_out.append(tc)

                        if data.get("done"):
                            prompt_tokens = int(data.get("prompt_eval_count") or 0)
                            completion_tokens = int(data.get("eval_count") or 0)

        if fallback_to_openai:
            async for chunk in super().stream_chat(messages, model=model, params=params, tools=tools):
                yield chunk
            return

        for ev_type, text_part in think_parser.flush():
            yield LLMStreamChunk(type=ev_type, delta=text_part)

        for tc in tool_calls_out:
            yield LLMStreamChunk(type="tool_call", tool_call=tc)

        if prompt_tokens or completion_tokens:
            yield LLMStreamChunk(
                type="usage",
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )

    async def list_models(self) -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
                resp = await client.get(f"{self.root_url}/api/tags")
                resp.raise_for_status()
                data = resp.json()
                return [m["name"] for m in data.get("models", []) if "name" in m]
        except Exception:
            return await super().list_models()

    async def get_runtime_status(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
            resp = await client.get(f"{self.root_url}/api/ps")
            resp.raise_for_status()
            return resp.json()

    async def pull_model(self, model_name: str) -> AsyncIterator[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=600.0, write=30.0, pool=10.0)) as client:
            async with client.stream("POST", f"{self.root_url}/api/pull", json={"name": model_name, "stream": True}) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        yield {"status": line}
