from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_agent.api.deps import AppContainer, get_container, get_db_session, require_auth
from nexus_agent.core.security import SecretVault
from nexus_agent.db.models import MCPServerORM
from nexus_agent.domain.enums import PolicyAction, TransportType
from nexus_agent.domain.schemas import (
    MCPServerConfig,
    MCPServerCreateRequest,
    MCPServerUpdateRequest,
    ToolExecuteRequest,
)

router = APIRouter(prefix="/mcp", tags=["mcp"], dependencies=[Depends(require_auth)])


def orm_to_mcp_config(row: MCPServerORM, vault: SecretVault) -> MCPServerConfig:
    conn = row.connection_config or {}
    enc_headers = conn.get("encrypted_headers") or {}
    headers = {k: (vault.decrypt(v) or "") for k, v in enc_headers.items()}
    return MCPServerConfig(
        id=row.id,
        display_name=row.display_name,
        transport=TransportType(row.transport),
        command=conn.get("command"),
        args=conn.get("args") or [],
        env=conn.get("env") or {},
        url=conn.get("url"),
        headers=headers,
        is_builtin=row.is_builtin,
        is_enabled=row.is_enabled,
        default_policy=PolicyAction(row.default_policy),
        tool_policies={k: PolicyAction(v) for k, v in (row.tool_policies or {}).items()},
        timeout_seconds=int(conn.get("timeout_seconds", 30)),
    )


def _serialize_server(row: MCPServerORM, container: AppContainer) -> dict[str, Any]:
    conn = row.connection_config or {}
    return {
        "id": row.id,
        "display_name": row.display_name,
        "transport": row.transport,
        "command": conn.get("command"),
        "args": conn.get("args") or [],
        "url": conn.get("url"),
        "is_builtin": row.is_builtin,
        "is_enabled": row.is_enabled,
        "default_policy": row.default_policy,
        "tool_policies": row.tool_policies or {},
        "health_status": container.mcp_hub.get_health(row.id),
        "tool_count": container.mcp_hub.get_server_tool_count(row.id),
        "last_checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
    }


@router.get("/servers")
async def list_mcp_servers(
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    rows = (await session.execute(select(MCPServerORM))).scalars().all()
    return [_serialize_server(r, container) for r in rows]


@router.post("/servers", status_code=201)
async def create_mcp_server(
    body: MCPServerCreateRequest,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    if await session.get(MCPServerORM, body.id):
        raise HTTPException(status_code=409, detail="MCP server ID already exists")

    enc_headers = {k: (container.vault.encrypt(v) or "") for k, v in body.headers.items()}
    row = MCPServerORM(
        id=body.id,
        display_name=body.display_name,
        transport=body.transport.value,
        connection_config={
            "command": body.command,
            "args": body.args,
            "env": body.env,
            "url": body.url,
            "encrypted_headers": enc_headers,
            "timeout_seconds": body.timeout_seconds,
        },
        is_builtin=False,
        is_enabled=body.is_enabled,
        default_policy=body.default_policy.value,
        tool_policies={k: v.value for k, v in body.tool_policies.items()},
    )
    session.add(row)
    await session.commit()

    cfg = orm_to_mcp_config(row, container.vault)
    container.policy_engine.register_server_policy(cfg.id, cfg.default_policy, cfg.tool_policies)
    if cfg.is_enabled:
        await container.mcp_hub.connect_server(cfg)
    row.health_status = container.mcp_hub.get_health(cfg.id)
    row.last_checked_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(row)
    return _serialize_server(row, container)


@router.patch("/servers/{server_id}")
async def update_mcp_server(
    server_id: str,
    body: MCPServerUpdateRequest,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    row = await session.get(MCPServerORM, server_id)
    if row is None:
        raise HTTPException(status_code=404, detail="MCP server not found")

    if body.display_name is not None:
        row.display_name = body.display_name
    if body.is_enabled is not None:
        row.is_enabled = body.is_enabled
    if body.default_policy is not None:
        row.default_policy = body.default_policy.value
    if body.tool_policies is not None:
        row.tool_policies = {k: v.value for k, v in body.tool_policies.items()}
    if body.timeout_seconds is not None:
        conn = dict(row.connection_config or {})
        conn["timeout_seconds"] = body.timeout_seconds
        row.connection_config = conn

    await session.commit()
    cfg = orm_to_mcp_config(row, container.vault)
    container.policy_engine.register_server_policy(cfg.id, cfg.default_policy, cfg.tool_policies)
    if cfg.is_enabled:
        await container.mcp_hub.connect_server(cfg)
    else:
        await container.mcp_hub.disconnect_server(cfg.id)

    row.health_status = container.mcp_hub.get_health(cfg.id)
    row.last_checked_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(row)
    return _serialize_server(row, container)


@router.delete("/servers/{server_id}")
async def delete_mcp_server(
    server_id: str,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    row = await session.get(MCPServerORM, server_id)
    if row is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    await container.mcp_hub.disconnect_server(server_id)
    await session.delete(row)
    await session.commit()
    return {"deleted": server_id}


@router.post("/servers/{server_id}/reconnect")
async def reconnect_mcp_server(
    server_id: str,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    row = await session.get(MCPServerORM, server_id)
    if row is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    row.is_enabled = True
    cfg = orm_to_mcp_config(row, container.vault)
    ok = await container.mcp_hub.connect_server(cfg)
    row.health_status = container.mcp_hub.get_health(cfg.id)
    row.last_checked_at = datetime.now(timezone.utc)
    await session.commit()
    return {"ok": ok, **_serialize_server(row, container)}


@router.get("/servers/{server_id}/logs")
async def get_mcp_server_logs(
    server_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"server_id": server_id, "logs": container.mcp_hub.log_buffer.get_logs(server_id)}


@router.get("/tools")
async def list_mcp_tools(container: AppContainer = Depends(get_container)) -> list[dict[str, Any]]:
    return container.mcp_hub.list_tools_metadata()


@router.post("/tools/execute")
async def execute_tool_playground(
    body: ToolExecuteRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    policy, deny_reason = container.policy_engine.evaluate("playground", body.namespaced_tool, body.arguments)
    if policy == PolicyAction.DENY:
        return {
            "namespaced_tool": body.namespaced_tool,
            "is_error": True,
            "content": f"PolicyDeniedError: {deny_reason or 'Blocked by security policy'}",
            "duration_ms": 0,
        }
    res = await container.mcp_hub.call_tool("playground_call", body.namespaced_tool, body.arguments)
    return res.model_dump()


@router.get("/resources")
async def list_mcp_resources(container: AppContainer = Depends(get_container)) -> list[dict[str, Any]]:
    return container.mcp_hub.list_all_resources()


@router.post("/resources/read")
async def read_mcp_resource(
    body: dict[str, str],
    container: AppContainer = Depends(get_container),
) -> dict[str, str]:
    server_id = body.get("server_id", "")
    uri = body.get("uri", "")
    try:
        content = await container.mcp_hub.read_resource(server_id, uri)
        return {"server_id": server_id, "uri": uri, "content": content}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/prompts")
async def list_mcp_prompts(container: AppContainer = Depends(get_container)) -> list[dict[str, Any]]:
    return container.mcp_hub.list_all_prompts()


@router.post("/prompts/render")
async def render_mcp_prompt(
    body: dict[str, Any],
    container: AppContainer = Depends(get_container),
) -> dict[str, str]:
    server_id = str(body.get("server_id", ""))
    name = str(body.get("name", ""))
    args = body.get("arguments") or {}
    try:
        rendered = await container.mcp_hub.render_prompt(server_id, name, args)
        return {"rendered": rendered}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
