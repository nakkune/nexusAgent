from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from nexus_agent.llm.openai_compat import OpenAICompatibleProvider


class OllamaProvider(OpenAICompatibleProvider):
    """Ollama 전용 확장: OpenAI 호환 채팅 + /api/tags, /api/ps, /api/pull 네이티브 관리."""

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
