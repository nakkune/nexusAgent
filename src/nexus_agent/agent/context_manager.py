from __future__ import annotations

import json

import tiktoken

from nexus_agent.domain.enums import Role
from nexus_agent.domain.schemas import ChatMessage


class ContextManager:
    """토큰 수 추정 및 컨텍스트 윈도우 자동 압축(System + 최근 N턴 보존)."""

    def __init__(self, max_context_tokens: int = 32000, compaction_ratio: float = 0.8, preserve_recent: int = 6) -> None:
        self.max_context_tokens = max_context_tokens
        self.compaction_ratio = compaction_ratio
        self.preserve_recent = preserve_recent
        try:
            self._encoding = tiktoken.get_encoding("cl100k_base")
        except Exception:
            self._encoding = None

    def estimate_tokens(self, messages: list[ChatMessage]) -> int:
        total = 0
        for m in messages:
            text = m.content or ""
            if m.tool_calls:
                text += json.dumps([tc.model_dump() for tc in m.tool_calls], ensure_ascii=False)
            if self._encoding is not None:
                total += len(self._encoding.encode(text)) + 4
            else:
                total += max(1, len(text) // 4) + 4
        return total

    async def fit_window(self, messages: list[ChatMessage], model: str = "") -> list[ChatMessage]:
        budget = int(self.max_context_tokens * self.compaction_ratio)
        if self.estimate_tokens(messages) <= budget:
            return messages

        system_msgs = [m for m in messages if m.role == Role.SYSTEM]
        non_system = [m for m in messages if m.role != Role.SYSTEM]

        # 1차: 오래된 장문 Tool 결과 축약
        compacted: list[ChatMessage] = []
        cutoff = max(0, len(non_system) - self.preserve_recent)
        for idx, m in enumerate(non_system):
            if idx < cutoff and m.role == Role.TOOL and len(m.content) > 600:
                compacted.append(
                    m.model_copy(update={"content": m.content[:400] + "\n... [compacted]"})
                )
            else:
                compacted.append(m)

        candidate = [*system_msgs, *compacted]
        if self.estimate_tokens(candidate) <= budget:
            return candidate

        # 2차: 최근 preserve_recent 메시지 유지 + 이전 대화 요약 노드 삽입
        older = compacted[:cutoff]
        recent = compacted[cutoff:]
        if older:
            summary_lines = [
                f"- {m.role.value}: {(m.content or '')[:120].replace(chr(10), ' ')}"
                for m in older[-6:]
            ]
            summary_msg = ChatMessage(
                role=Role.SYSTEM,
                content="[Earlier Conversation Summary]\n" + "\n".join(summary_lines),
            )
            candidate = [*system_msgs, summary_msg, *recent]

        # 최후 안전장치: 여전히 초과 시 가장 오래된 non-system 메시지부터 제거
        while self.estimate_tokens(candidate) > budget and len(recent) > 2:
            recent = recent[1:]
            candidate = [*system_msgs, *recent]
        return candidate
