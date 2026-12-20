from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from nexus_agent.api.deps import AppContainer, get_container, require_auth
from nexus_agent.domain.schemas import ApprovalDecisionRequest, ApprovalDecisionResponse

router = APIRouter(prefix="/approvals", tags=["approvals"], dependencies=[Depends(require_auth)])


@router.get("/pending")
async def list_pending_approvals(
    conversation_id: str | None = Query(default=None),
    container: AppContainer = Depends(get_container),
) -> list[dict]:
    return container.hitl_manager.list_pending(conversation_id=conversation_id)


@router.post("/{approval_id}/decision", response_model=ApprovalDecisionResponse)
async def submit_approval_decision(
    approval_id: str,
    body: ApprovalDecisionRequest,
    container: AppContainer = Depends(get_container),
) -> ApprovalDecisionResponse:
    req, result = container.hitl_manager.resolve(
        approval_id=approval_id,
        decision=body.decision,
        modified_arguments=body.modified_arguments,
        reason=body.reason,
    )
    if req is None:
        raise HTTPException(status_code=404, detail="Approval request not found or already resolved")

    return ApprovalDecisionResponse(
        approval_id=approval_id,
        status=result.status,
        resolved_at=result.resolved_at or datetime.now(timezone.utc),
    )
