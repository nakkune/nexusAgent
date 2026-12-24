from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import desc, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_agent.core.config import Settings
from nexus_agent.core.security import SecretVault
from nexus_agent.db.models import (
    AgentPresetORM,
    ApprovalRequestORM,
    ConversationORM,
    LLMProviderORM,
    MCPServerORM,
    MessageORM,
    ToolExecutionORM,
    UsageLogORM,
)
from nexus_agent.domain.enums import ApprovalStatus, ProviderType


async def seed_initial_data(session: AsyncSession, settings: Settings, vault: SecretVault) -> None:
    """configs/presets, configs/mcp_servers.json, .env 프로바이더 초기 시딩."""
    # 1. Presets 시딩
    presets_dir = settings.resolved_configs_dir() / "presets"
    if presets_dir.exists():
        for file in sorted(presets_dir.glob("*.y*ml")):
            data = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
            preset_id = data.get("id") or file.stem
            existing = await session.get(AgentPresetORM, preset_id)
            if existing is None:
                session.add(
                    AgentPresetORM(
                        id=preset_id,
                        name=data.get("name", preset_id),
                        description=data.get("description", ""),
                        system_prompt=data.get("system_prompt", ""),
                        default_provider_id=data.get("default_provider_id"),
                        default_model=data.get("default_model"),
                        model_params=data.get("model_params") or {},
                        allowed_mcp_servers=data.get("allowed_mcp_servers"),
                    )
                )
            elif preset_id == "codex_engineer":
                cur_allowed = list(existing.allowed_mcp_servers or [])
                if "web_qa_playwright" not in cur_allowed:
                    cur_allowed.append("web_qa_playwright")
                    existing.allowed_mcp_servers = cur_allowed

    # 2. MCP Servers 시딩
    mcp_file = settings.resolved_configs_dir() / "mcp_servers.json"
    if mcp_file.exists():
        raw_mcp = json.loads(mcp_file.read_text(encoding="utf-8"))
        for srv in raw_mcp.get("servers", []):
            srv_id = srv["id"]
            if await session.get(MCPServerORM, srv_id) is None:
                headers = dict(srv.get("headers") or {})
                encrypted_headers = {
                    k: (vault.encrypt(v) or "") for k, v in headers.items()
                }
                conn_cfg = {
                    "command": srv.get("command"),
                    "args": srv.get("args") or [],
                    "env": srv.get("env") or {},
                    "url": srv.get("url"),
                    "encrypted_headers": encrypted_headers,
                    "timeout_seconds": int(srv.get("timeout_seconds", 30)),
                }
                session.add(
                    MCPServerORM(
                        id=srv_id,
                        display_name=srv.get("display_name", srv_id),
                        transport=srv.get("transport", "stdio"),
                        connection_config=conn_cfg,
                        is_builtin=bool(srv.get("is_builtin", False)),
                        is_enabled=bool(srv.get("is_enabled", True)),
                        default_policy=srv.get("default_policy", "REQUIRE_APPROVAL"),
                        tool_policies=srv.get("tool_policies") or {},
                    )
                )

    # 3. 기본 LLM Provider 시딩 (환경변수 기반 + 기본 Ollama 슬롯)
    if await session.get(LLMProviderORM, "ollama-local") is None:
        session.add(
            LLMProviderORM(
                id="ollama-local",
                name="Ollama (Local)",
                provider_type=ProviderType.OLLAMA.value,
                base_url=settings.ollama_base_url,
                encrypted_api_key=None,
                available_models=["gemma4:e2b", "qwen2.5:7b", "llama3.1:8b", "deepseek-r1:8b"],
                extra_params={"num_ctx": 32768, "keep_alive": "15m"},
                is_local=True,
                timeout_seconds=settings.local_llm_read_timeout,
                is_default=not bool(settings.openai_api_key),
                is_enabled=True,
            )
        )

    if settings.openai_api_key and await session.get(LLMProviderORM, "openai-main") is None:
        session.add(
            LLMProviderORM(
                id="openai-main",
                name="OpenAI",
                provider_type=ProviderType.OPENAI_COMPAT.value,
                base_url=settings.openai_base_url,
                encrypted_api_key=vault.encrypt(settings.openai_api_key),
                available_models=["gpt-4.1", "gpt-4.1-mini", "gpt-4o", "o3-mini"],
                is_local=False,
                timeout_seconds=120,
                is_default=True,
                is_enabled=True,
            )
        )

    if settings.anthropic_api_key and await session.get(LLMProviderORM, "anthropic-main") is None:
        session.add(
            LLMProviderORM(
                id="anthropic-main",
                name="Anthropic Claude",
                provider_type=ProviderType.ANTHROPIC.value,
                base_url=None,
                encrypted_api_key=vault.encrypt(settings.anthropic_api_key),
                available_models=["claude-sonnet-4-20250514", "claude-3-7-sonnet-latest"],
                is_local=False,
                timeout_seconds=120,
                is_default=False,
                is_enabled=True,
            )
        )

    if settings.gemini_api_key and await session.get(LLMProviderORM, "gemini-main") is None:
        session.add(
            LLMProviderORM(
                id="gemini-main",
                name="Google Gemini",
                provider_type=ProviderType.GEMINI.value,
                base_url=None,
                encrypted_api_key=vault.encrypt(settings.gemini_api_key),
                available_models=["gemini-2.5-pro", "gemini-2.5-flash"],
                is_local=False,
                timeout_seconds=120,
                is_default=False,
                is_enabled=True,
            )
        )

    # 재기동 시 잔존 pending 승인 요청 만료 처리
    await session.execute(
        update(ApprovalRequestORM)
        .where(ApprovalRequestORM.status == ApprovalStatus.PENDING.value)
        .values(status=ApprovalStatus.EXPIRED.value, resolved_at=datetime.now(timezone.utc))
    )
    await session.commit()


async def list_conversations(
    session: AsyncSession, query: str = "", archived: bool = False
) -> list[ConversationORM]:
    stmt = select(ConversationORM).where(ConversationORM.is_archived == archived)
    if query.strip():
        like_q = f"%{query.strip()}%"
        msg_sub = select(MessageORM.conversation_id).where(MessageORM.content.ilike(like_q))
        stmt = stmt.where(or_(ConversationORM.title.ilike(like_q), ConversationORM.id.in_(msg_sub)))
    stmt = stmt.order_by(desc(ConversationORM.is_pinned), desc(ConversationORM.updated_at))
    res = await session.execute(stmt)
    return list(res.scalars().all())


async def get_usage_summary(session: AsyncSession, days: int = 7) -> dict[str, Any]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    agg_stmt = select(
        func.coalesce(func.sum(UsageLogORM.prompt_tokens), 0),
        func.coalesce(func.sum(UsageLogORM.completion_tokens), 0),
        func.coalesce(func.sum(UsageLogORM.estimated_cost_usd), 0.0),
        func.count(UsageLogORM.id),
    ).where(UsageLogORM.created_at >= since)
    row = (await session.execute(agg_stmt)).one()

    by_model_stmt = (
        select(
            UsageLogORM.model_name,
            func.sum(UsageLogORM.prompt_tokens + UsageLogORM.completion_tokens),
            func.sum(UsageLogORM.estimated_cost_usd),
            func.count(UsageLogORM.id),
        )
        .where(UsageLogORM.created_at >= since)
        .group_by(UsageLogORM.model_name)
    )
    by_model = [
        {"model": r[0], "total_tokens": int(r[1] or 0), "cost_usd": round(float(r[2] or 0.0), 6), "calls": r[3]}
        for r in (await session.execute(by_model_stmt)).all()
    ]

    tool_stmt = (
        select(
            ToolExecutionORM.namespaced_tool,
            ToolExecutionORM.status,
            func.count(ToolExecutionORM.id),
            func.avg(ToolExecutionORM.duration_ms),
        )
        .where(ToolExecutionORM.created_at >= since)
        .group_by(ToolExecutionORM.namespaced_tool, ToolExecutionORM.status)
    )
    tools = [
        {
            "tool": r[0],
            "status": r[1],
            "count": r[2],
            "avg_duration_ms": round(float(r[3] or 0.0), 1),
        }
        for r in (await session.execute(tool_stmt)).all()
    ]

    return {
        "range_days": days,
        "prompt_tokens": int(row[0] or 0),
        "completion_tokens": int(row[1] or 0),
        "total_tokens": int((row[0] or 0) + (row[1] or 0)),
        "estimated_cost_usd": round(float(row[2] or 0.0), 6),
        "llm_calls": int(row[3] or 0),
        "by_model": by_model,
        "tools": tools,
    }
