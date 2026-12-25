from __future__ import annotations

import base64
import json
import mimetypes
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_agent.api.deps import AppContainer, get_container, get_db_session, require_auth
from nexus_agent.db.models import ConversationORM, FileSnapshotORM, MCPServerORM, TaskPlanORM
from nexus_agent.domain.schemas import SkillSaveRequest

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


class WorkspaceSwitchRequest(BaseModel):
    path: str
    create_if_missing: bool = False
    conversation_id: str | None = None


class SandboxConfigUpdateRequest(BaseModel):
    mode: str | None = None
    docker_image: str | None = None
    docker_network: str | None = None
    docker_cpus: float | None = None
    docker_memory: str | None = None
    docker_pids_limit: int | None = None
    docker_readonly_root: bool | None = None


@router.get("/workspace/sandbox")
async def get_workspace_sandbox(
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if container.workspace_manager is None:
        raise HTTPException(status_code=500, detail="WorkspaceManager is not configured")
    return await container.workspace_manager.get_sandbox_status()


@router.post("/workspace/sandbox")
async def update_workspace_sandbox(
    body: SandboxConfigUpdateRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if container.workspace_manager is None:
        raise HTTPException(status_code=500, detail="WorkspaceManager is not configured")
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        return await container.workspace_manager.update_sandbox_config(
            updates=updates,
            settings=container.settings,
            mcp_hub=container.mcp_hub,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/workspace")
async def get_workspace_state(
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if container.workspace_manager is None:
        ws_root = container.settings.resolved_workspace_root()
        ctx = container.workspace_context_builder.build_context(ws_root) if container.workspace_context_builder else {}
        return {
            "workspace_root": str(ws_root),
            "name": ws_root.name or str(ws_root),
            "default_workspace": str(ws_root),
            "recent_workspaces": [str(ws_root)],
            "workspace_servers": container.mcp_hub.list_workspace_bound_server_ids(),
            "context": ctx,
        }
    ws_root = container.workspace_manager.current_root
    ctx = container.workspace_context_builder.build_context(ws_root) if container.workspace_context_builder else {}
    return {
        **container.workspace_manager.get_state(),
        "workspace_servers": container.mcp_hub.list_workspace_bound_server_ids(),
        "context": ctx,
    }


@router.get("/workspace/browse")
async def browse_workspace_directory(
    path: str | None = Query(default=None),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if container.workspace_manager is None:
        raise HTTPException(status_code=500, detail="WorkspaceManager is not configured")
    try:
        return container.workspace_manager.browse_directory(path)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/workspace/switch")
async def switch_workspace(
    body: WorkspaceSwitchRequest,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    if container.workspace_manager is None:
        raise HTTPException(status_code=500, detail="WorkspaceManager is not configured")
    try:
        result = await container.workspace_manager.switch_workspace(
            raw_path=body.path,
            settings=container.settings,
            mcp_hub=container.mcp_hub,
            snapshot_manager=container.snapshot_manager,
            create_if_missing=body.create_if_missing,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    for sid in result.get("reconnected_servers") or []:
        row = await session.get(MCPServerORM, sid)
        if row is not None:
            row.health_status = container.mcp_hub.get_health(sid)
    if body.conversation_id:
        conv = await session.get(ConversationORM, body.conversation_id)
        if conv is not None:
            conv.workspace_path = result["workspace_root"]
    await session.commit()

    ctx = (
        container.workspace_context_builder.build_context(container.workspace_manager.current_root)
        if container.workspace_context_builder
        else {}
    )
    return {
        "switched": True,
        **result,
        "workspace_servers": container.mcp_hub.list_workspace_bound_server_ids(),
        "context": ctx,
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


def _active_workspace_root(container: AppContainer):
    if container.workspace_manager is not None:
        return container.workspace_manager.current_root
    return container.settings.resolved_workspace_root()


@router.get("/skills")
async def list_skills(
    include_disabled: bool = Query(default=True),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if container.skill_manager is None:
        raise HTTPException(status_code=500, detail="SkillManager is not configured")
    ws_root = _active_workspace_root(container)
    return {
        "workspace_root": str(ws_root),
        "skills": container.skill_manager.list_skills(ws_root, include_disabled=include_disabled),
    }


@router.get("/skills/{name}")
async def get_skill_detail(
    name: str,
    scope: str | None = Query(default=None),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if container.skill_manager is None:
        raise HTTPException(status_code=500, detail="SkillManager is not configured")
    ws_root = _active_workspace_root(container)
    try:
        skill = container.skill_manager.get_skill(name, ws_root, scope=scope)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if skill is None:
        raise HTTPException(status_code=404, detail=f"Skill '{name}' not found")
    return skill


@router.post("/skills")
async def save_skill(
    body: SkillSaveRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if container.skill_manager is None:
        raise HTTPException(status_code=500, detail="SkillManager is not configured")
    ws_root = _active_workspace_root(container)
    try:
        saved = container.skill_manager.save_skill(
            name=body.name,
            description=body.description,
            body=body.body,
            scope=body.scope,
            workspace_root=ws_root,
            tags=body.tags,
            enabled=body.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"saved": True, "skill": saved}


@router.delete("/skills/{name}")
async def delete_skill(
    name: str,
    scope: str = Query(default="workspace"),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if container.skill_manager is None:
        raise HTTPException(status_code=500, detail="SkillManager is not configured")
    ws_root = _active_workspace_root(container)
    try:
        return container.skill_manager.delete_skill(
            name=name,
            scope=scope,  # type: ignore[arg-type]
            workspace_root=ws_root,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
