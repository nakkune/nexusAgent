from __future__ import annotations

import base64
import json
import mimetypes
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_agent.api.deps import AppContainer, get_container, get_db_session, require_auth
from nexus_agent.db.models import ConversationORM, FileSnapshotORM, TaskPlanORM

router = APIRouter(tags=["codex"], dependencies=[Depends(require_auth)])


def serialize_plan(plan: TaskPlanORM | None) -> dict[str, Any] | None:
    if plan is None:
        return None
    return {
        "conversation_id": plan.conversation_id,
        "goal": plan.goal or "",
        "steps": plan.steps or [],
        "updated_at": plan.updated_at.isoformat() if plan.updated_at else None,
    }


def serialize_snapshot(snap: FileSnapshotORM) -> dict[str, Any]:
    return {
        "id": snap.id,
        "conversation_id": snap.conversation_id,
        "tool_execution_id": snap.tool_execution_id,
        "rel_path": snap.rel_path,
        "operation": snap.operation,
        "existed_before": bool(snap.existed_before),
        "unified_diff": snap.unified_diff or "",
        "additions": int(snap.additions or 0),
        "deletions": int(snap.deletions or 0),
        "is_rolled_back": bool(snap.is_rolled_back),
        "created_at": snap.created_at.isoformat() if snap.created_at else None,
    }


@router.get("/conversations/{conversation_id}/plan")
async def get_conversation_plan(
    conversation_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any] | None:
    conv = await session.get(ConversationORM, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    plan = await session.get(TaskPlanORM, conversation_id)
    return serialize_plan(plan)


@router.get("/conversations/{conversation_id}/changes")
async def get_conversation_changes(
    conversation_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    conv = await session.get(ConversationORM, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    rows = (
        await session.execute(
            select(FileSnapshotORM)
            .where(FileSnapshotORM.conversation_id == conversation_id)
            .order_by(FileSnapshotORM.created_at.asc())
        )
    ).scalars().all()
    return [serialize_snapshot(r) for r in rows]


@router.post("/conversations/{conversation_id}/changes/{snapshot_id}/rollback")
async def rollback_file_snapshot(
    conversation_id: str,
    snapshot_id: str,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    snap = await session.get(FileSnapshotORM, snapshot_id)
    if snap is None or snap.conversation_id != conversation_id:
        raise HTTPException(status_code=404, detail="File snapshot not found")
    if container.snapshot_manager is None:
        raise HTTPException(status_code=500, detail="SnapshotManager is not configured")

    try:
        result = container.snapshot_manager.restore_snapshot(
            rel_path=snap.rel_path,
            existed_before=bool(snap.existed_before),
            before_content=snap.before_content,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    snap.is_rolled_back = True
    await session.commit()
    return {
        "snapshot_id": snap.id,
        "rel_path": snap.rel_path,
        "restored": bool(result.get("restored", False)),
        "action": str(result.get("action", "restored")),
        "is_rolled_back": True,
    }


@router.get("/workspace/context")
async def get_workspace_context(
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if container.workspace_context_builder is None:
        raise HTTPException(status_code=500, detail="WorkspaceContextBuilder is not configured")
    ws_root = container.settings.resolved_workspace_root()
    return container.workspace_context_builder.build_context(ws_root)


class ScreenCaptureRequest(BaseModel):
    filename: str = ""
    monitor_index: int = 0
    fallback_url: str = ""


@router.post("/workspace/screenshots/capture")
async def capture_workspace_screenshot(
    body: ScreenCaptureRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    res = await container.mcp_hub.call_tool(
        "api_screen_capture",
        "web_qa_playwright__capture_desktop_screen",
        body.model_dump(),
    )
    if res.is_error:
        raise HTTPException(status_code=500, detail=res.content)
    payload: dict[str, Any] = {}
    if isinstance(res.raw_payload, dict):
        payload = dict(res.raw_payload)
    else:
        try:
            parsed = json.loads(res.content or "{}")
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            payload = {}

    fname = str(payload.get("filename") or "").strip()
    if not fname or "/" in fname or "\\" in fname or ".." in fname:
        raise HTTPException(status_code=500, detail="Invalid captured screenshot filename")
    sdir = (container.settings.resolved_workspace_root() / "qa_screenshots").resolve()
    target = (sdir / fname).resolve()
    if not target.is_relative_to(sdir) or not target.is_file():
        raise HTTPException(status_code=404, detail="Captured screenshot file not found")

    mime, _ = mimetypes.guess_type(target.name)
    mime_type = mime if (mime and mime.startswith("image/")) else "image/png"
    b64 = base64.b64encode(target.read_bytes()).decode("ascii")
    return {
        **payload,
        "mime_type": mime_type,
        "content_base64": b64,
    }


@router.get("/workspace/screenshots/{filename}")
async def get_workspace_screenshot(
    filename: str,
    container: AppContainer = Depends(get_container),
) -> FileResponse:
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid screenshot filename")
    if not filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
        raise HTTPException(status_code=400, detail="Unsupported image extension")
    sdir = (container.settings.resolved_workspace_root() / "qa_screenshots").resolve()
    target = (sdir / filename).resolve()
    if not target.is_relative_to(sdir) or not target.is_file():
        raise HTTPException(status_code=404, detail="Screenshot not found")
    return FileResponse(target)
