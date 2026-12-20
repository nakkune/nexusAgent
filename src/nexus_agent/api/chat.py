from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from nexus_agent.api.deps import AppContainer, get_container, get_db_session, require_auth
from nexus_agent.db.models import (
    AgentPresetORM,
    ApprovalRequestORM,
    ConversationORM,
    MessageORM,
    ToolExecutionORM,
    UsageLogORM,
)
from nexus_agent.domain.enums import MessageStatus, Role
from nexus_agent.domain.schemas import (
    ChatMessage,
    EditMessageRequest,
    ModelParams,
    SendMessageRequest,
    ToolCall,
)

router = APIRouter(prefix="/conversations", tags=["chat"], dependencies=[Depends(require_auth)])


def _merge_params(conv: ConversationORM, preset: AgentPresetORM | None, override: Any) -> ModelParams:
    base = dict(preset.model_params or {}) if preset else {}
    base.update(conv.model_params or {})
    if override is not None:
        for k in ("temperature", "max_tokens", "top_p", "reasoning_effort", "extra_body"):
            val = getattr(override, k, None)
            if val is not None:
                base[k] = val
    return ModelParams(**base)


async def _load_history(session: AsyncSession, conversation_id: str, system_prompt: str | None) -> list[ChatMessage]:
    rows = (
        await session.execute(
            select(MessageORM)
            .where(MessageORM.conversation_id == conversation_id)
            .order_by(MessageORM.created_at.asc())
        )
    ).scalars().all()
    history: list[ChatMessage] = []
    if system_prompt:
        history.append(ChatMessage(role=Role.SYSTEM, content=system_prompt))
    for r in rows:
        history.append(
            ChatMessage(
                role=Role(r.role),
                content=r.content or "",
                thinking_content=r.thinking_content,
                tool_calls=[ToolCall(**tc) for tc in (r.tool_calls or [])],
                tool_call_id=r.tool_call_id,
            )
        )
    return history


async def _stream_turn_sse(
    container: AppContainer,
    conversation_id: str,
    user_msg_content: str,
    model_override: Any,
    enabled_mcp_servers: list[str] | None,
    attached_resources: list[Any],
    attachments: list[Any],
    save_user_message: bool = True,
):
    trace_id = f"tr_{uuid.uuid4().hex[:10]}"
    async with container.session_factory() as session:
        conv = await session.get(ConversationORM, conversation_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

        preset = await session.get(AgentPresetORM, conv.preset_id) if conv.preset_id else None
        provider_id = (model_override.provider_id if model_override and model_override.provider_id else None) or conv.provider_id or (
            preset.default_provider_id if preset else None
        )
        prov_orm, provider = await container.llm_registry.get_provider(session, provider_id)
        resolved_provider_id = prov_orm.id if prov_orm else (provider_id or "override")
        model_name = (
            (model_override.model_name if model_override and model_override.model_name else None)
            or conv.model_name
            or (preset.default_model if preset else None)
            or (prov_orm.available_models[0] if prov_orm and prov_orm.available_models else "gpt-4.1-mini")
        )
        params = _merge_params(conv, preset, model_override)

        # 첨부 리소스 읽기
        enriched_content = user_msg_content
        for ref in attached_resources:
            try:
                res_text = await container.mcp_hub.read_resource(ref.server_id, ref.uri)
                enriched_content += f"\n\n[MCP Resource: {ref.server_id} / {ref.uri}]\n{res_text[:8000]}"
            except Exception as exc:
                enriched_content += f"\n\n[MCP Resource Error ({ref.uri}): {exc}]"

        if save_user_message:
            if conv.title == "New Chat" and user_msg_content.strip():
                conv.title = user_msg_content.strip()[:42]
            conv.provider_id = resolved_provider_id if prov_orm else conv.provider_id
            conv.model_name = model_name
            conv.updated_at = datetime.now(timezone.utc)
            session.add(
                MessageORM(
                    conversation_id=conversation_id,
                    role=Role.USER.value,
                    content=enriched_content,
                    attachments=[a.model_dump() for a in attachments],
                    status=MessageStatus.COMPLETED.value,
                )
            )
            await session.commit()

        history = await _load_history(session, conversation_id, preset.system_prompt if preset else None)
        if attachments:
            # 방금 저장된 마지막 user 메시지에도 첨부파일 반영
            for hm in reversed(history):
                if hm.role == Role.USER:
                    hm.attachments = attachments
                    break

        allowed_servers = enabled_mcp_servers if enabled_mcp_servers is not None else (
            preset.allowed_mcp_servers if preset else None
        )
        is_local = bool(prov_orm.is_local) if prov_orm else False

    assistant_msg_id = f"msg_{uuid.uuid4().hex[:12]}"
    event_out_q: asyncio.Queue[dict[str, str] | None] = asyncio.Queue()

    async def _on_tool_record(action: str, payload: dict[str, Any]) -> None:
        async with container.session_factory() as s:
            if action == "create":
                s.add(ToolExecutionORM(**payload))
            elif action == "status":
                row = await s.get(ToolExecutionORM, payload["id"])
                if row:
                    row.status = payload["status"]
            elif action == "finish":
                row = await s.get(ToolExecutionORM, payload["id"])
                if row:
                    row.status = payload["status"]
                    row.is_error = payload["is_error"]
                    row.result_payload = payload["result_payload"]
                    row.duration_ms = payload["duration_ms"]
            await s.commit()

    async def _on_approval_record(action: str, payload: dict[str, Any]) -> None:
        async with container.session_factory() as s:
            if action == "create":
                s.add(ApprovalRequestORM(**payload))
            elif action == "resolve":
                row = await s.get(ApprovalRequestORM, payload["id"])
                if row:
                    row.status = payload["status"]
                    row.resolved_args = payload["resolved_args"]
                    row.decision_reason = payload["reason"]
                    row.resolved_at = payload["resolved_at"]
            await s.commit()

    partial_text: list[str] = []
    partial_thinking: list[str] = []

    async def _on_message_generated(msg: ChatMessage) -> None:
        async with container.session_factory() as s:
            s.add(
                MessageORM(
                    id=assistant_msg_id if (msg.role == Role.ASSISTANT and not msg.tool_calls) else f"msg_{uuid.uuid4().hex[:12]}",
                    conversation_id=conversation_id,
                    role=msg.role.value,
                    content=msg.content,
                    thinking_content=msg.thinking_content,
                    tool_calls=[tc.model_dump() for tc in msg.tool_calls],
                    tool_call_id=msg.tool_call_id,
                    status=MessageStatus.COMPLETED.value,
                )
            )
            await s.commit()

    async def _runner() -> None:
        try:
            async for ev in container.orchestrator.run_turn(
                conversation_id=conversation_id,
                history=history,
                provider=provider,
                provider_id=resolved_provider_id,
                model=model_name,
                params=params,
                is_local=is_local,
                allowed_servers=allowed_servers,
                message_id=assistant_msg_id,
                trace_id=trace_id,
                on_tool_record=_on_tool_record,
                on_approval_record=_on_approval_record,
                on_message_generated=_on_message_generated,
            ):
                if ev.event == "text_delta":
                    partial_text.append(ev.data.get("delta", ""))
                elif ev.event == "thinking_delta":
                    partial_thinking.append(ev.data.get("delta", ""))
                elif ev.event == "error":
                    async with container.session_factory() as s:
                        s.add(
                            MessageORM(
                                id=assistant_msg_id,
                                conversation_id=conversation_id,
                                role=Role.ASSISTANT.value,
                                content=f"**[오류]** {ev.data.get('message', 'Unknown error')}",
                                thinking_content="".join(partial_thinking) or None,
                                status=MessageStatus.ERROR.value,
                            )
                        )
                        await s.commit()
                elif ev.event == "usage":
                    async with container.session_factory() as s:
                        s.add(
                            UsageLogORM(
                                conversation_id=conversation_id,
                                provider_id=resolved_provider_id,
                                model_name=model_name,
                                prompt_tokens=int(ev.data.get("prompt_tokens", 0)),
                                completion_tokens=int(ev.data.get("completion_tokens", 0)),
                                estimated_cost_usd=float(ev.data.get("estimated_cost_usd", 0.0)),
                                latency_ms=int(ev.data.get("latency_ms", 0)),
                            )
                        )
                        await s.commit()
                await event_out_q.put({"event": ev.event, "data": json.dumps(ev.data, ensure_ascii=False)})
        except asyncio.CancelledError:
            if partial_text or partial_thinking:
                async with container.session_factory() as s:
                    s.add(
                        MessageORM(
                            id=assistant_msg_id,
                            conversation_id=conversation_id,
                            role=Role.ASSISTANT.value,
                            content="".join(partial_text),
                            thinking_content="".join(partial_thinking) or None,
                            status=MessageStatus.STOPPED.value,
                        )
                    )
                    await s.commit()
            await event_out_q.put(
                {
                    "event": "done",
                    "data": json.dumps({"message_id": assistant_msg_id, "finish_reason": "stopped"}),
                }
            )
        finally:
            container.active_runs.pop(conversation_id, None)
            await event_out_q.put(None)

    task = asyncio.create_task(_runner())
    container.active_runs[conversation_id] = task

    async def _gen():
        try:
            while True:
                item = await event_out_q.get()
                if item is None:
                    break
                yield item
        except asyncio.CancelledError:
            if not task.done():
                task.cancel()
            raise

    return EventSourceResponse(_gen(), headers={"X-Trace-Id": trace_id})


@router.post("/{conversation_id}/messages")
async def send_message(
    conversation_id: str,
    body: SendMessageRequest,
    container: AppContainer = Depends(get_container),
):
    return await _stream_turn_sse(
        container=container,
        conversation_id=conversation_id,
        user_msg_content=body.content,
        model_override=body.model_override,
        enabled_mcp_servers=body.enabled_mcp_servers,
        attached_resources=body.attached_resources,
        attachments=body.attachments,
        save_user_message=True,
    )


@router.post("/{conversation_id}/stop")
async def stop_generation(
    conversation_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    task = container.active_runs.get(conversation_id)
    if task and not task.done():
        task.cancel()
        return {"stopped": True, "conversation_id": conversation_id}
    return {"stopped": False, "conversation_id": conversation_id}


@router.post("/{conversation_id}/regenerate")
async def regenerate_last_turn(
    conversation_id: str,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
):
    msgs = (
        await session.execute(
            select(MessageORM)
            .where(MessageORM.conversation_id == conversation_id)
            .order_by(MessageORM.created_at.asc())
        )
    ).scalars().all()
    last_user_idx = None
    for idx in range(len(msgs) - 1, -1, -1):
        if msgs[idx].role == Role.USER.value:
            last_user_idx = idx
            break
    if last_user_idx is None:
        raise HTTPException(status_code=400, detail="No user message to regenerate from.")

    to_delete_ids = [m.id for m in msgs[last_user_idx + 1 :]]
    if to_delete_ids:
        await session.execute(delete(MessageORM).where(MessageORM.id.in_(to_delete_ids)))
        await session.commit()

    return await _stream_turn_sse(
        container=container,
        conversation_id=conversation_id,
        user_msg_content=msgs[last_user_idx].content,
        model_override=None,
        enabled_mcp_servers=None,
        attached_resources=[],
        attachments=[],
        save_user_message=False,
    )


@router.patch("/{conversation_id}/messages/{message_id}")
async def edit_message_and_branch(
    conversation_id: str,
    message_id: str,
    body: EditMessageRequest,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
):
    msgs = (
        await session.execute(
            select(MessageORM)
            .where(MessageORM.conversation_id == conversation_id)
            .order_by(MessageORM.created_at.asc())
        )
    ).scalars().all()
    target_idx = next((i for i, m in enumerate(msgs) if m.id == message_id), None)
    if target_idx is None or msgs[target_idx].role != Role.USER.value:
        raise HTTPException(status_code=404, detail="User message not found")

    msgs[target_idx].content = body.content
    to_delete_ids = [m.id for m in msgs[target_idx + 1 :]]
    if to_delete_ids:
        await session.execute(delete(MessageORM).where(MessageORM.id.in_(to_delete_ids)))
    await session.commit()

    return await _stream_turn_sse(
        container=container,
        conversation_id=conversation_id,
        user_msg_content=body.content,
        model_override=body.model_override,
        enabled_mcp_servers=body.enabled_mcp_servers,
        attached_resources=[],
        attachments=[],
        save_user_message=False,
    )
