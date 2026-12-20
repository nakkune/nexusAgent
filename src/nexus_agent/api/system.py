from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_agent.api.deps import AppContainer, get_container, get_db_session, require_auth
from nexus_agent.db.models import ToolExecutionORM
from nexus_agent.db.repositories import get_usage_summary

router = APIRouter(tags=["system"])


@router.get("/health")
async def health_check(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return {
        "status": "ok",
        "app": container.settings.app_name,
        "offline_mode": container.settings.offline_mode,
        "mcp_tools_loaded": len(container.mcp_hub.list_tools_metadata()),
    }


@router.get("/config/ui")
async def get_ui_config(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    ui_cfg = container.settings.yaml_config.get("ui", {})
    return {
        "app_title": ui_cfg.get("app_title", container.settings.app_name),
        "default_theme": ui_cfg.get("default_theme", "dark"),
        "offline_mode": container.settings.offline_mode,
    }


@router.get("/metrics", dependencies=[Depends(require_auth)])
async def get_metrics(
    range: str = Query(default="7d", pattern="^(1d|7d|30d)$"),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    days = {"1d": 1, "7d": 7, "30d": 30}[range]
    return await get_usage_summary(session, days=days)


@router.get("/audit-logs", dependencies=[Depends(require_auth)])
async def list_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(select(ToolExecutionORM).order_by(desc(ToolExecutionORM.created_at)).limit(limit))
    ).scalars().all()
    return [
        {
            "id": r.id,
            "conversation_id": r.conversation_id,
            "namespaced_tool": r.namespaced_tool,
            "policy_applied": r.policy_applied,
            "status": r.status,
            "is_error": r.is_error,
            "duration_ms": r.duration_ms,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
