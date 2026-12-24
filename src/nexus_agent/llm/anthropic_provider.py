from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from anthropic import AsyncAnthropic

from nexus_agent.core.exceptions import ProviderCallError
from nexus_agent.domain.enums import Role
from nexus_agent.domain.interfaces import BaseLLMProvider, LLMStreamChunk
from nexus_agent.domain.schemas import ChatMessage, ModelParams, ToolCall


def _append_anthropic_user_blocks(out: list[dict[str, Any]], blocks: list[dict[str, Any]]) -> None:
    if out and out[-1]["role"] == "user":
        prev = out[-1]["content"]
        if isinstance(prev, str):
            prev_blocks = [{"type": "text", "text": prev}] if prev else []
        else:
            prev_blocks = list(prev)
        out[-1]["content"] = [*prev_blocks, *blocks]
    else:
        out.append({"role": "user", "content": blocks})


def _to_anthropic_payload(messages: list[ChatMessage]) -> tuple[str | None, list[dict[str, Any]]]:
    system_parts: list[str] = []
    out: list[dict[str, Any]] = []

    for msg in messages:
        if msg.role == Role.SYSTEM:
            if msg.content:
                system_parts.append(msg.content)
            continue
        if msg.role == Role.TOOL:
            _append_anthropic_user_blocks(
                out,
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": msg.tool_call_id or "",
                        "content": msg.content,
                    }
                ],
            )
            continue
        if msg.role == Role.ASSISTANT:
            blocks: list[dict[str, Any]] = []
            if msg.content:
                blocks.append({"type": "text", "text": msg.content})
            for tc in msg.tool_calls:
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc.id,
                        "name": tc.name,
                        "input": tc.arguments,
                    }
                )
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
            continue

        text_body = msg.content
        image_blocks: list[dict[str, Any]] = []
        for att in msg.attachments:
            if att.extracted_text:
                text_body += f"\n\n[Attached File: {att.filename}]\n{att.extracted_text}"
            elif att.content_base64 and att.mime_type.startswith("image/"):
                image_blocks.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": att.mime_type,
                            "data": att.content_base64,
                        },
                    }
                )
        if image_blocks:
            user_blocks: list[dict[str, Any]] = [{"type": "text", "text": text_body}, *image_blocks]
            _append_anthropic_user_blocks(out, user_blocks)
        else:
            _append_anthropic_user_blocks(out, [{"type": "text", "text": text_body}])

    return ("\n\n".join(system_parts) if system_parts else None), out


def _to_anthropic_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not tools:
        return None
    converted = []
    for t in tools:
        fn = t.get("function", {})
        converted.append(
            {
                "name": fn.get("name", ""),
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
            }
        )
    return converted


class AnthropicProvider(BaseLLMProvider):
    """Anthropic Claude 스트리밍 및 Thinking/Tool Use 어댑터."""

    DEFAULT_MODELS = [
        "claude-sonnet-4-20250514",
        "claude-3-7-sonnet-latest",
        "claude-3-5-haiku-latest",
    ]

    def __init__(self, api_key: str, timeout_seconds: int = 120) -> None:
        if not api_key:
            raise ProviderCallError("Anthropic API key is required.", recoverable=False)
        self.client = AsyncAnthropic(api_key=api_key, timeout=float(timeout_seconds))

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        params: ModelParams,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        system_prompt, anthropic_msgs = _to_anthropic_payload(messages)
        anthropic_tools = _to_anthropic_tools(tools)

        kwargs: dict[str, Any] = {
            "model": model,
            "messages": anthropic_msgs,
            "max_tokens": params.max_tokens,
            "temperature": params.temperature,
        }
        if system_prompt:
            kwargs["system"] = system_prompt
        if anthropic_tools:
            kwargs["tools"] = anthropic_tools

        current_tool: dict[str, str] | None = None
        prompt_tokens = 0
        completion_tokens = 0

        try:
            async with self.client.messages.stream(**kwargs) as stream:
                async for event in stream:
                    ev_type = getattr(event, "type", "")
                    if ev_type == "message_start":
                        usage = getattr(event.message, "usage", None)
                        if usage:
                            prompt_tokens = int(getattr(usage, "input_tokens", 0) or 0)
                    elif ev_type == "content_block_start":
                        block = getattr(event, "content_block", None)
                        if block and getattr(block, "type", "") == "tool_use":
                            current_tool = {"id": block.id, "name": block.name, "json": ""}
                    elif ev_type == "content_block_delta":
                        delta = getattr(event, "delta", None)
                        d_type = getattr(delta, "type", "")
                        if d_type == "text_delta":
                            yield LLMStreamChunk(type="text_delta", delta=delta.text)
                        elif d_type == "thinking_delta":
                            yield LLMStreamChunk(type="thinking_delta", delta=delta.thinking)
                        elif d_type == "input_json_delta" and current_tool is not None:
                            current_tool["json"] += delta.partial_json
                    elif ev_type == "content_block_stop":
                        if current_tool is not None:
                            try:
                                args = json.loads(current_tool["json"] or "{}")
                            except json.JSONDecodeError:
                                args = {}
                            yield LLMStreamChunk(
                                type="tool_call",
                                tool_call=ToolCall(
                                    id=current_tool["id"],
                                    name=current_tool["name"],
                                    arguments=args if isinstance(args, dict) else {},
                                ),
                            )
                            current_tool = None
                    elif ev_type == "message_delta":
                        usage = getattr(event, "usage", None)
                        if usage:
                            completion_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        except Exception as exc:
            raise ProviderCallError(f"Anthropic request failed: {exc}", recoverable=True) from exc

        if prompt_tokens or completion_tokens:
            yield LLMStreamChunk(
                type="usage",
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )

    async def list_models(self) -> list[str]:
        return list(self.DEFAULT_MODELS)

    async def health_check(self) -> bool:
        return True
