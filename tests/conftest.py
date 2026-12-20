from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from nexus_agent.core.config import Settings
from nexus_agent.domain.interfaces import BaseLLMProvider, LLMStreamChunk
from nexus_agent.domain.schemas import ChatMessage, ModelParams


class MockLLMProvider(BaseLLMProvider):
    """턴마다 미리 정의된 LLMStreamChunk 시퀀스를 방출하는 결정론적 Mock LLM."""

    def __init__(self, turns: list[list[LLMStreamChunk]]) -> None:
        self._turns = list(turns)
        self.call_count = 0
        self.recorded_messages: list[list[ChatMessage]] = []

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        params: ModelParams,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        self.recorded_messages.append(list(messages))
        idx = min(self.call_count, len(self._turns) - 1)
        self.call_count += 1
        for chunk in self._turns[idx]:
            yield chunk

    async def list_models(self) -> list[str]:
        return ["mock-model"]

    async def health_check(self) -> bool:
        return True


@pytest.fixture()
def tmp_settings(tmp_path: Path) -> Settings:
    project_root = Path(__file__).resolve().parent.parent
    db_file = tmp_path / "test.db"
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True, exist_ok=True)
    (ws_dir / "README.md").write_text("Hello NexusAgent Workspace", encoding="utf-8")

    return Settings(
        project_root=project_root,
        workspace_root=str(ws_dir),
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        app_secret_key="MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
        offline_mode=True,
    )
