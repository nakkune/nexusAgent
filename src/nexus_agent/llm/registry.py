from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_agent.core.exceptions import ProviderNotFoundError
from nexus_agent.core.security import SecretVault
from nexus_agent.db.models import LLMProviderORM
from nexus_agent.domain.enums import ProviderType
from nexus_agent.domain.interfaces import BaseLLMProvider
from nexus_agent.llm.anthropic_provider import AnthropicProvider
from nexus_agent.llm.gemini_provider import GeminiProvider
from nexus_agent.llm.ollama_provider import OllamaProvider
from nexus_agent.llm.openai_compat import OpenAICompatibleProvider


class LLMProviderRegistry:
    """DB 설정 기반 LLM 어댑터 팩토리 및 인메모리 오버라이드(테스트/플러그인용) 레지스트리."""

    def __init__(self, vault: SecretVault) -> None:
        self.vault = vault
        self._overrides: dict[str, BaseLLMProvider] = {}

    def register_override(self, provider_id: str, provider: BaseLLMProvider) -> None:
        self._overrides[provider_id] = provider

    def build_from_orm(self, row: LLMProviderORM) -> BaseLLMProvider:
        if row.id in self._overrides:
            return self._overrides[row.id]

        api_key = self.vault.decrypt(row.encrypted_api_key)
        p_type = row.provider_type

        if p_type == ProviderType.OLLAMA.value:
            return OllamaProvider(
                base_url=row.base_url or "http://localhost:11434/v1",
                timeout_seconds=row.timeout_seconds,
                default_extra_params=row.extra_params or {},
            )
        if p_type == ProviderType.OPENAI_COMPAT.value:
            return OpenAICompatibleProvider(
                base_url=row.base_url,
                api_key=api_key,
                timeout_seconds=row.timeout_seconds,
                default_extra_params=row.extra_params or {},
            )
        if p_type == ProviderType.ANTHROPIC.value:
            return AnthropicProvider(api_key=api_key or "", timeout_seconds=row.timeout_seconds)
        if p_type == ProviderType.GEMINI.value:
            return GeminiProvider(api_key=api_key or "")
        raise ProviderNotFoundError(row.id)

    async def get_provider(
        self, session: AsyncSession, provider_id: str | None = None
    ) -> tuple[LLMProviderORM | None, BaseLLMProvider]:
        if provider_id and provider_id in self._overrides:
            return None, self._overrides[provider_id]

        if provider_id:
            row = await session.get(LLMProviderORM, provider_id)
            if row and row.is_enabled:
                return row, self.build_from_orm(row)
            raise ProviderNotFoundError(provider_id)

        stmt = (
            select(LLMProviderORM)
            .where(LLMProviderORM.is_enabled == True)  # noqa: E712
            .order_by(LLMProviderORM.is_default.desc())
        )
        row = (await session.execute(stmt)).scalars().first()
        if row is None:
            raise ProviderNotFoundError("default")
        return row, self.build_from_orm(row)
