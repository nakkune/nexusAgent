from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from nexus_agent.domain.enums import ApprovalStatus
from nexus_agent.domain.schemas import ToolCall


@dataclass
class PendingApproval:
    id: str
    tool_execution_id: str
    conversation_id: str
    namespaced_tool: str
    requested_args: dict[str, Any]
    expires_at: datetime
    future: asyncio.Future[ApprovalDecisionResult]


@dataclass
class ApprovalDecisionResult:
    status: ApprovalStatus
    resolved_args: dict[str, Any] | None = None
    reason: str | None = None
    resolved_at: datetime | None = None


class HITLManager:
    """Human-in-the-Loop 비동기 승인 대기 큐 및 Future 관리."""

    def __init__(self, timeout_seconds: int = 300) -> None:
        self.timeout_seconds = timeout_seconds
        self._pending: dict[str, PendingApproval] = {}

    def create_request(
        self,
        conversation_id: str,
        tool_execution_id: str,
        tool_call: ToolCall,
    ) -> PendingApproval:
        loop = asyncio.get_running_loop()
        approval_id = f"apr_{uuid.uuid4().hex[:12]}"
        req = PendingApproval(
            id=approval_id,
            tool_execution_id=tool_execution_id,
            conversation_id=conversation_id,
            namespaced_tool=tool_call.name,
            requested_args=dict(tool_call.arguments),
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=self.timeout_seconds),
            future=loop.create_future(),
        )
        self._pending[approval_id] = req
        return req

    async def wait_for_decision(self, approval: PendingApproval | str) -> ApprovalDecisionResult:
        req = approval if isinstance(approval, PendingApproval) else self._pending.get(approval)
        if req is None:
            return ApprovalDecisionResult(
                status=ApprovalStatus.EXPIRED,
                reason="Approval request not found.",
                resolved_at=datetime.now(timezone.utc),
            )
        try:
            return await asyncio.wait_for(req.future, timeout=float(self.timeout_seconds))
        except asyncio.TimeoutError:
            self._pending.pop(req.id, None)
            return ApprovalDecisionResult(
                status=ApprovalStatus.EXPIRED,
                reason=f"Approval timed out after {self.timeout_seconds}s.",
                resolved_at=datetime.now(timezone.utc),
            )

    def resolve(
        self,
        approval_id: str,
        decision: str,
        modified_arguments: dict[str, Any] | None = None,
        reason: str | None = None,
    ) -> tuple[PendingApproval | None, ApprovalDecisionResult]:
        req = self._pending.pop(approval_id, None)
        status = ApprovalStatus(decision)
        now = datetime.now(timezone.utc)
        resolved_args = modified_arguments if (status == ApprovalStatus.EDITED and modified_arguments is not None) else (
            req.requested_args if req else None
        )
        result = ApprovalDecisionResult(
            status=status,
            resolved_args=resolved_args,
            reason=reason,
            resolved_at=now,
        )
        if req is not None and not req.future.done():
            req.future.set_result(result)
        return req, result

    def list_pending(self, conversation_id: str | None = None) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        out = []
        for req in list(self._pending.values()):
            if conversation_id and req.conversation_id != conversation_id:
                continue
            out.append(
                {
                    "approval_id": req.id,
                    "tool_execution_id": req.tool_execution_id,
                    "conversation_id": req.conversation_id,
                    "namespaced_tool": req.namespaced_tool,
                    "requested_args": req.requested_args,
                    "expires_in_seconds": max(0, int((req.expires_at - now).total_seconds())),
                }
            )
        return out
