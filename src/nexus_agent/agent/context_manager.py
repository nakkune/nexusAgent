from __future__ import annotations

import json

import tiktoken

from nexus_agent.domain.enums import Role
from nexus_agent.domain.schemas import ChatMessage


def _truncate_head_tail(text: str, max_chars: int = 800) -> str:
    if len(text) <= max_chars:
        return text
    head_len = max_chars // 3
    tail_len = max_chars - head_len
    omitted = len(text) - max_chars
    return (
        f"{text[:head_len]}\n"
        f"... [compacted {omitted} chars] ...\n"
        f"{text[-tail_len:]}"
    )


class ContextManager:
    """토큰 수 추정 및 코드/에러 보존형 컨텍스트 윈도우 자동 압축(System + Pinned Plan + 최근 N턴)."""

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

    async def fit_window(
        self,
        messages: list[ChatMessage],
        model: str = "",
        pinned_summary: str | None = None,
    ) -> list[ChatMessage]:
        budget = int(self.max_context_tokens * self.compaction_ratio)
        if self.estimate_tokens(messages) <= budget:
            return messages

        system_msgs = [m for m in messages if m.role == Role.SYSTEM]
        non_system = [m for m in messages if m.role != Role.SYSTEM]

        # 1차: 오래된 장문 Tool 결과를 Head+Tail 방식으로 축약 (하단 에러/요약 보존)
        compacted: list[ChatMessage] = []
        cutoff = max(0, len(non_system) - self.preserve_recent)
        for idx, m in enumerate(non_system):
            if idx < cutoff and m.role == Role.TOOL and len(m.content) > 600:
                compacted.append(
                    m.model_copy(update={"content": _truncate_head_tail(m.content, max_chars=500)})
                )
            else:
                compacted.append(m)

        candidate = [*system_msgs, *compacted]
        if self.estimate_tokens(candidate) <= budget:
            return candidate

        # 2차: 최근 preserve_recent 메시지 유지 + 이전 대화 요약 및 pinned_summary 보존
        older = compacted[:cutoff]
        recent = compacted[cutoff:]
        summary_blocks: list[str] = []
        if pinned_summary:
            summary_blocks.append(f"[Pinned Task State]\n{pinned_summary}")
        if older:
            summary_lines = [
                f"- {m.role.value}: {_truncate_head_tail((m.content or '').replace(chr(10), ' '), max_chars=140)}"
                for m in older[-6:]
            ]
            summary_blocks.append("[Earlier Conversation Summary]\n" + "\n".join(summary_lines))
        if summary_blocks:
            summary_msg = ChatMessage(role=Role.SYSTEM, content="\n\n".join(summary_blocks))
            candidate = [*system_msgs, summary_msg, *recent]
        else:
            candidate = [*system_msgs, *recent]

        # 최후 안전장치: 여전히 초과 시 가장 오래된 non-system 메시지부터 제거
        pinned_msgs = [ChatMessage(role=Role.SYSTEM, content=f"[Pinned Task State]\n{pinned_summary}")] if pinned_summary else []
        while self.estimate_tokens(candidate) > budget and len(recent) > 2:
            recent = recent[1:]
            candidate = [*system_msgs, *pinned_msgs, *recent]
        return candidate
