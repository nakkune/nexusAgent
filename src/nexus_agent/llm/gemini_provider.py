from __future__ import annotations

import base64
import uuid
from collections.abc import AsyncIterator
from typing import Any

from google import genai
from google.genai import types

from nexus_agent.core.exceptions import ProviderCallError
from nexus_agent.domain.enums import Role
from nexus_agent.domain.interfaces import BaseLLMProvider, LLMStreamChunk
from nexus_agent.domain.schemas import ChatMessage, ModelParams, ToolCall


def _to_gemini_contents(messages: list[ChatMessage]) -> tuple[str | None, list[types.Content]]:
    system_parts: list[str] = []
    contents: list[types.Content] = []

    for msg in messages:
        if msg.role == Role.SYSTEM:
            if msg.content:
                system_parts.append(msg.content)
        elif msg.role == Role.USER:
            text_body = msg.content or ""
            image_parts: list[types.Part] = []
            for att in msg.attachments:
                if att.extracted_text:
                    text_body += f"\n\n[Attached File: {att.filename}]\n{att.extracted_text}"
                elif att.content_base64 and att.mime_type.startswith("image/"):
                    image_parts.append(
                        types.Part.from_bytes(
                            data=base64.b64decode(att.content_base64),
                            mime_type=att.mime_type,
                        )
                    )
            parts = [types.Part.from_text(text=text_body), *image_parts]
            contents.append(types.Content(role="user", parts=parts))
        elif msg.role == Role.ASSISTANT:
            parts = []
            if msg.content:
                parts.append(types.Part.from_text(text=msg.content))
            for tc in msg.tool_calls:
                parts.append(types.Part.from_function_call(name=tc.name, args=tc.arguments))
            contents.append(types.Content(role="model", parts=parts or [types.Part.from_text(text="")]))
        elif msg.role == Role.TOOL:
            contents.append(
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_function_response(
                            name=msg.tool_call_id or "tool",
                            response={"result": msg.content},
                        )
                    ],
                )
            )

    return ("\n\n".join(system_parts) if system_parts else None), contents


class GeminiProvider(BaseLLMProvider):
    """Google Gemini (`google-genai`) 비동기 스트리밍 & Function Calling 어댑터."""

    DEFAULT_MODELS = ["gemini-2.5-pro", "gemini-2.5-flash"]

    def __init__(self, api_key: str) -> None:
        if not api_key:
            raise ProviderCallError("Gemini API key is required.", recoverable=False)
        self.client = genai.Client(api_key=api_key)

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        params: ModelParams,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        system_instruction, contents = _to_gemini_contents(messages)

        gemini_tools = None
        if tools:
            decls = [
                types.FunctionDeclaration(
                    name=t["function"]["name"],
                    description=t["function"].get("description", ""),
                    parameters=t["function"].get("parameters"),
                )
                for t in tools
                if "function" in t
            ]
            if decls:
                gemini_tools = [types.Tool(function_declarations=decls)]

        config = types.GenerateContentConfig(
            temperature=params.temperature,
            max_output_tokens=params.max_tokens,
            top_p=params.top_p,
            system_instruction=system_instruction,
            tools=gemini_tools,
        )

        try:
            stream = await self.client.aio.models.generate_content_stream(
                model=model,
                contents=contents,
                config=config,
            )
            async for chunk in stream:
                if getattr(chunk, "text", None):
                    yield LLMStreamChunk(type="text_delta", delta=chunk.text)
                for fc in getattr(chunk, "function_calls", None) or []:
                    yield LLMStreamChunk(
                        type="tool_call",
                        tool_call=ToolCall(
                            id=f"gem_{uuid.uuid4().hex[:8]}",
                            name=fc.name,
                            arguments=dict(fc.args or {}),
                        ),
                    )
                usage = getattr(chunk, "usage_metadata", None)
                if usage:
                    yield LLMStreamChunk(
                        type="usage",
                        prompt_tokens=int(getattr(usage, "prompt_token_count", 0) or 0),
                        completion_tokens=int(getattr(usage, "candidates_token_count", 0) or 0),
                    )
        except Exception as exc:
            raise ProviderCallError(f"Gemini request failed: {exc}", recoverable=True) from exc

    async def list_models(self) -> list[str]:
        return list(self.DEFAULT_MODELS)

    async def health_check(self) -> bool:
        return True
