from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_agent.api.codex import serialize_plan, serialize_snapshot
from nexus_agent.api.deps import AppContainer, get_container, get_db_session, require_auth
from nexus_agent.db.models import ConversationORM, FileSnapshotORM, MessageORM, TaskPlanORM, ToolExecutionORM
from nexus_agent.db.repositories import list_conversations as repo_list_conversations
from nexus_agent.domain.schemas import ConversationCreate, ConversationUpdate

router = APIRouter(prefix="/conversations", tags=["conversations"], dependencies=[Depends(require_auth)])


def _serialize_conversation(c: ConversationORM) -> dict[str, Any]:
    return {
        "id": c.id,
        "title": c.title,
        "preset_id": c.preset_id,
        "provider_id": c.provider_id,
        "model_name": c.model_name,
        "model_params": c.model_params or {},
        "approval_mode": getattr(c, "approval_mode", None) or "suggest",
        "workspace_path": getattr(c, "workspace_path", None),
        "is_pinned": c.is_pinned,
        "is_archived": c.is_archived,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


@router.get("")
async def list_conversations(
    q: str = Query(default=""),
    archived: bool = Query(default=False),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    rows = await repo_list_conversations(session, query=q, archived=archived)
    return [_serialize_conversation(r) for r in rows]


@router.post("", status_code=201)
async def create_conversation(
    body: ConversationCreate,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    conv = ConversationORM(
        title=body.title or "New Chat",
        preset_id=body.preset_id,
        provider_id=body.provider_id,
        model_name=body.model_name,
        model_params=body.model_params.model_dump(),
        approval_mode=body.approval_mode.value,
        workspace_path=body.workspace_path or str(container.settings.resolved_workspace_root()),
    )
    session.add(conv)
    await session.commit()
    await session.refresh(conv)
    return _serialize_conversation(conv)


@router.get("/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    conv = await session.get(ConversationORM, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    msgs = (
        await session.execute(
            select(MessageORM)
            .where(MessageORM.conversation_id == conversation_id)
            .order_by(MessageORM.created_at.asc())
        )
    ).scalars().all()
    tools = (
        await session.execute(
            select(ToolExecutionORM)
            .where(ToolExecutionORM.conversation_id == conversation_id)
            .order_by(ToolExecutionORM.created_at.asc())
        )
    ).scalars().all()
    plan = await session.get(TaskPlanORM, conversation_id)
    snapshots = (
        await session.execute(
            select(FileSnapshotORM)
            .where(FileSnapshotORM.conversation_id == conversation_id)
            .order_by(FileSnapshotORM.created_at.asc())
        )
    ).scalars().all()

    return {
        **_serialize_conversation(conv),
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "thinking_content": m.thinking_content,
                "tool_calls": m.tool_calls or [],
                "tool_call_id": m.tool_call_id,
                "attachments": m.attachments or [],
                "status": m.status,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in msgs
        ],
        "tool_executions": [
            {
                "id": t.id,
                "message_id": t.message_id,
                "mcp_server_id": t.mcp_server_id,
                "tool_call_id": t.tool_call_id,
                "namespaced_tool": t.namespaced_tool,
                "arguments": t.arguments or {},
                "result_payload": t.result_payload,
                "is_error": t.is_error,
                "policy_applied": t.policy_applied,
                "status": t.status,
                "duration_ms": t.duration_ms,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in tools
        ],
        "plan": serialize_plan(plan),
        "file_snapshots": [serialize_snapshot(s) for s in snapshots],
    }


@router.patch("/{conversation_id}")
async def update_conversation(
    conversation_id: str,
    body: ConversationUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    conv = await session.get(ConversationORM, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    if body.title is not None:
        conv.title = body.title
    if body.preset_id is not None:
        conv.preset_id = body.preset_id
    if body.provider_id is not None:
        conv.provider_id = body.provider_id
    if body.model_name is not None:
        conv.model_name = body.model_name
    if body.model_params is not None:
        conv.model_params = body.model_params.model_dump()
    if body.approval_mode is not None:
        conv.approval_mode = body.approval_mode.value
    if body.workspace_path is not None:
        conv.workspace_path = body.workspace_path
    if body.is_pinned is not None:
        conv.is_pinned = body.is_pinned
    if body.is_archived is not None:
        conv.is_archived = body.is_archived

    await session.commit()
    await session.refresh(conv)
    return _serialize_conversation(conv)


@router.delete("/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    conv = await session.get(ConversationORM, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    await session.execute(delete(ConversationORM).where(ConversationORM.id == conversation_id))
    await session.commit()
    return {"deleted": conversation_id}


@router.get("/{conversation_id}/export")
async def export_conversation(
    conversation_id: str,
    format: str = Query(default="md", pattern="^(md|json)$"),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    data = await get_conversation(conversation_id, session)
    if format == "json":
        return Response(
            content=json.dumps(data, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{conversation_id}.json"'},
        )

    lines = [f"# {data['title']}", ""]
    for m in data["messages"]:
        if m["role"] == "tool":
            continue
        lines.append(f"## {m['role'].upper()}")
        if m.get("thinking_content"):
            lines.append(f"<details><summary>Thinking</summary>\n\n{m['thinking_content']}\n\n</details>\n")
        lines.append(m["content"] or "")
        lines.append("")
    return Response(
        content="\n".join(lines),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{conversation_id}.md"'},
    )
