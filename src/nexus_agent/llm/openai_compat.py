from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from openai import APIConnectionError, AsyncOpenAI, RateLimitError

from nexus_agent.core.exceptions import ProviderCallError
from nexus_agent.domain.enums import Role
from nexus_agent.domain.interfaces import BaseLLMProvider, LLMStreamChunk
from nexus_agent.domain.schemas import ChatMessage, ModelParams, ToolCall
from nexus_agent.llm.local_utils import PromptToolCallFallback, ThinkTagStreamParser


def build_openai_compat_client(
    base_url: str | None,
    api_key: str | None,
    timeout_seconds: int = 240,
) -> AsyncOpenAI:
    """로컬 LLM(무인증, 긴 Cold-start 타임아웃)과 클라우드 OpenAI를 단일 팩토리로 생성."""
    return AsyncOpenAI(
        base_url=base_url or "https://api.openai.com/v1",
        api_key=api_key or "local-no-key",
        timeout=float(timeout_seconds),
    )


def _to_openai_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for msg in messages:
        if msg.role == Role.TOOL:
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": msg.tool_call_id or "",
                    "content": msg.content,
                }
            )
            continue

        if msg.role == Role.ASSISTANT and msg.tool_calls:
            out.append(
                {
                    "role": "assistant",
                    "content": msg.content or None,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                            },
                        }
                        for tc in msg.tool_calls
                    ],
                }
            )
            continue

        content_parts: list[dict[str, Any]] = []
        text_body = msg.content
        for att in msg.attachments:
            if att.extracted_text:
                text_body += f"\n\n[Attached File: {att.filename}]\n{att.extracted_text}"
            elif att.content_base64 and att.mime_type.startswith("image/"):
                content_parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{att.mime_type};base64,{att.content_base64}"},
                    }
                )
        if content_parts:
            content_parts.insert(0, {"type": "text", "text": text_body})
            out.append({"role": msg.role.value, "content": content_parts})
        else:
            out.append({"role": msg.role.value, "content": text_body})
    return out


class OpenAICompatibleProvider(BaseLLMProvider):
    """OpenAI, Ollama, vLLM, LM Studio, llama.cpp, OpenRouter 통합 어댑터."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: int = 240,
        default_extra_params: dict[str, Any] | None = None,
        use_prompt_tool_fallback: bool = False,
    ) -> None:
        self.base_url = base_url or "https://api.openai.com/v1"
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.default_extra_params = default_extra_params or {}
        self.use_prompt_tool_fallback = use_prompt_tool_fallback
        self.client = build_openai_compat_client(self.base_url, self.api_key, self.timeout_seconds)

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        params: ModelParams,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        prepared_messages = list(messages)
        effective_tools = tools
        if self.use_prompt_tool_fallback and tools:
            instruction = PromptToolCallFallback.build_tool_instruction(tools)
            prepared_messages = [ChatMessage(role=Role.SYSTEM, content=instruction), *prepared_messages]
            effective_tools = None

        oai_messages = _to_openai_messages(prepared_messages)
        extra_body = {**self.default_extra_params, **params.extra_body}

        kwargs: dict[str, Any] = {
            "model": model,
            "messages": oai_messages,
            "temperature": params.temperature,
            "max_tokens": params.max_tokens,
            "top_p": params.top_p,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if effective_tools:
            kwargs["tools"] = effective_tools
            kwargs["tool_choice"] = "auto"
        if params.reasoning_effort:
            kwargs["reasoning_effort"] = params.reasoning_effort
        if extra_body:
            kwargs["extra_body"] = extra_body

        stream = None
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                stream = await self.client.chat.completions.create(**kwargs)
                break
            except (RateLimitError, APIConnectionError) as exc:
                last_exc = exc
                await asyncio.sleep(0.5 * (2**attempt))
            except Exception as exc:
                # 일부 로컬 런타임은 stream_options를 미지원하므로 제거 후 1회 재시도
                if "stream_options" in kwargs:
                    kwargs.pop("stream_options", None)
                    continue
                raise ProviderCallError(f"OpenAI-compatible request failed: {exc}", recoverable=False) from exc

        if stream is None:
            raise ProviderCallError(f"LLM endpoint unreachable after retries: {last_exc}", recoverable=True)

        think_parser = ThinkTagStreamParser()
        tool_buffers: dict[int, dict[str, str]] = {}
        full_text_buf: list[str] = []

        async for event in stream:
            usage = getattr(event, "usage", None)
            if usage is not None:
                yield LLMStreamChunk(
                    type="usage",
                    prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
                    completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
                )

            choices = getattr(event, "choices", None) or []
            if not choices:
                continue
            delta = choices[0].delta

            reasoning_delta = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
            if reasoning_delta:
                yield LLMStreamChunk(type="thinking_delta", delta=str(reasoning_delta))

            content_delta = getattr(delta, "content", None)
            if content_delta:
                full_text_buf.append(content_delta)
                if self.use_prompt_tool_fallback:
                    # fallback 모드에서는 태그 검사를 위해 마지막에 한 번 더 파싱
                    for ev_type, text_part in think_parser.feed(content_delta):
                        yield LLMStreamChunk(type=ev_type, delta=text_part)
                else:
                    for ev_type, text_part in think_parser.feed(content_delta):
                        yield LLMStreamChunk(type=ev_type, delta=text_part)

            tc_deltas = getattr(delta, "tool_calls", None) or []
            for tc_delta in tc_deltas:
                idx = int(getattr(tc_delta, "index", 0) or 0)
                buf = tool_buffers.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if getattr(tc_delta, "id", None):
                    buf["id"] = str(tc_delta.id)
                fn = getattr(tc_delta, "function", None)
                if fn is not None:
                    if getattr(fn, "name", None):
                        buf["name"] += str(fn.name)
                    if getattr(fn, "arguments", None):
                        buf["arguments"] += str(fn.arguments)

        for ev_type, text_part in think_parser.flush():
            yield LLMStreamChunk(type=ev_type, delta=text_part)

        for idx in sorted(tool_buffers.keys()):
            buf = tool_buffers[idx]
            try:
                parsed_args = json.loads(buf["arguments"] or "{}")
                if not isinstance(parsed_args, dict):
                    parsed_args = {"raw": parsed_args}
            except json.JSONDecodeError:
                parsed_args = {"_raw_invalid_json": buf["arguments"]}
            yield LLMStreamChunk(
                type="tool_call",
                tool_call=ToolCall(
                    id=buf["id"] or f"call_{idx}",
                    name=buf["name"],
                    arguments=parsed_args,
                ),
            )

        if self.use_prompt_tool_fallback and tools:
            _, extracted = PromptToolCallFallback.extract_tool_calls("".join(full_text_buf))
            for tc in extracted:
                yield LLMStreamChunk(type="tool_call", tool_call=tc)

    async def list_models(self) -> list[str]:
        models_page = await self.client.models.list()
        return [m.id for m in models_page.data]

    async def health_check(self) -> bool:
        try:
            await self.list_models()
            return True
        except Exception:
            return False
