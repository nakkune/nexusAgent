from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel

from nexus_agent.domain.schemas import ChatMessage, ModelParams, ToolCall


class LLMStreamChunk(BaseModel):
    type: str  # "thinking_delta" | "text_delta" | "tool_call" | "usage"
    delta: str = ""
    tool_call: ToolCall | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0


class BaseLLMProvider(ABC):
    """모든 LLM 어댑터가 구현해야 하는 표준 인터페이스."""

    @abstractmethod
    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        params: ModelParams,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        """표준화된 비동기 스트림 청크를 방출한다."""
        yield LLMStreamChunk(type="text_delta", delta="")  # pragma: no cover

    @abstractmethod
    async def list_models(self) -> list[str]:
        """사용 가능한 모델 ID 목록을 조회한다."""

    @abstractmethod
    async def health_check(self) -> bool:
        """API 키 및 엔드포인트 유효성을 점검한다."""


class PluginHook(ABC):
    """오케스트레이터 생명주기 가로채기(Intercept) 훅."""

    async def before_llm_call(self, ctx: dict[str, Any], messages: list[ChatMessage]) -> list[ChatMessage]:
        return messages

    async def before_tool_call(self, ctx: dict[str, Any], tool_call: ToolCall) -> ToolCall:
        return tool_call

    async def after_tool_call(self, ctx: dict[str, Any], tool_call: ToolCall, result: str) -> str:
        return result

    async def on_error(self, ctx: dict[str, Any], error: Exception) -> None:
        return None


class BaseMemoryStore(ABC):
    """장기 메모리 확장 슬롯."""

    @abstractmethod
    async def recall(self, conversation_id: str, query: str, limit: int = 5) -> list[str]:
        """대화 관련 장기 기억을 조회한다."""

    @abstractmethod
    async def memorize(self, conversation_id: str, facts: list[str]) -> None:
        """대화에서 추출한 사실을 저장한다."""


class BaseRetriever(ABC):
    """RAG 검색 확장 슬롯."""

    @abstractmethod
    async def retrieve(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        """외부 지식 베이스에서 관련 청크를 검색한다."""
