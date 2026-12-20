from __future__ import annotations

from typing import Any

from fastmcp import FastMCP
from sqlalchemy import select

from nexus_agent.core.config import Settings, get_settings
from nexus_agent.core.security import SecretVault
from nexus_agent.db.models import AgentPresetORM, ConversationORM, MessageORM
from nexus_agent.db.repositories import seed_initial_data
from nexus_agent.db.session import create_engine_and_sessionmaker, init_db
from nexus_agent.domain.enums import PolicyAction, Role
from nexus_agent.domain.schemas import ChatMessage, MCPServerConfig, ModelParams, TransportType
from nexus_agent.llm.registry import LLMProviderRegistry
from nexus_agent.mcp_hub.hub_manager import MCPHubManager


def build_agent_mcp_server(settings: Settings | None = None) -> FastMCP:
    """NexusAgent 자체를 외부 MCP 클라이언트용 FastMCP 서버로 노출한다."""
    cfg = settings or get_settings()
    mcp = FastMCP(
        name="NexusAgentServer",
        instructions="NexusAgent LLM + FastMCP 통합 에이전트를 외부 MCP 클라이언트에 노출합니다.",
    )

    async def _bootstrap():
        from nexus_agent.agent.context_manager import ContextManager
        from nexus_agent.agent.hitl_manager import HITLManager
        from nexus_agent.agent.orchestrator import AgentOrchestrator
        from nexus_agent.agent.plugin_loader import load_plugin_hooks
        from nexus_agent.agent.policy_engine import PolicyEngine
        from nexus_agent.db.models import MCPServerORM

        engine, session_factory = create_engine_and_sessionmaker(cfg.database_url)
        await init_db(engine)
        vault = SecretVault(cfg.ensure_secret_key())
        mcp_hub = MCPHubManager(cfg.project_root, cfg.resolved_workspace_root())

        async with session_factory() as session:
            await seed_initial_data(session, cfg, vault)
            srv_rows = (await session.execute(select(MCPServerORM))).scalars().all()
            policy_engine = PolicyEngine(cfg.resolved_configs_dir() / "security_policy.yaml")
            for row in srv_rows:
                conn = row.connection_config or {}
                s_cfg = MCPServerConfig(
                    id=row.id,
                    display_name=row.display_name,
                    transport=TransportType(row.transport),
                    command=conn.get("command"),
                    args=conn.get("args") or [],
                    env=conn.get("env") or {},
                    url=conn.get("url"),
                    is_builtin=row.is_builtin,
                    is_enabled=row.is_enabled,
                    default_policy=PolicyAction(row.default_policy),
                    tool_policies={k: PolicyAction(v) for k, v in (row.tool_policies or {}).items()},
                    timeout_seconds=int(conn.get("timeout_seconds", 30)),
                )
                policy_engine.register_server_policy(s_cfg.id, s_cfg.default_policy, s_cfg.tool_policies)
                if s_cfg.is_enabled:
                    await mcp_hub.connect_server(s_cfg)

        llm_registry = LLMProviderRegistry(vault)
        hitl = HITLManager(timeout_seconds=cfg.approval_timeout_seconds)
        orch = AgentOrchestrator(
            llm_registry=llm_registry,
            mcp_hub=mcp_hub,
            policy_engine=policy_engine,
            hitl_manager=hitl,
            context_manager=ContextManager(),
            hooks=load_plugin_hooks(),
            max_iterations=cfg.max_iterations,
        )
        return engine, session_factory, mcp_hub, orch

    @mcp.tool()
    async def list_presets() -> list[dict[str, Any]]:
        """사용 가능한 NexusAgent 프리셋 목록을 조회한다."""
        engine, session_factory, mcp_hub, _ = await _bootstrap()
        try:
            async with session_factory() as session:
                rows = (await session.execute(select(AgentPresetORM))).scalars().all()
                return [
                    {
                        "id": r.id,
                        "name": r.name,
                        "description": r.description,
                        "allowed_mcp_servers": r.allowed_mcp_servers,
                    }
                    for r in rows
                ]
        finally:
            await mcp_hub.shutdown()
            await engine.dispose()

    @mcp.tool()
    async def get_conversation_summary(conversation_id: str) -> dict[str, Any]:
        """특정 대화 ID의 요약 및 메시지 개수를 반환한다."""
        engine, session_factory, mcp_hub, _ = await _bootstrap()
        try:
            async with session_factory() as session:
                conv = await session.get(ConversationORM, conversation_id)
                if conv is None:
                    return {"error": f"Conversation '{conversation_id}' not found"}
                msgs = (
                    await session.execute(
                        select(MessageORM)
                        .where(MessageORM.conversation_id == conversation_id)
                        .order_by(MessageORM.created_at)
                    )
                ).scalars().all()
                last_text = msgs[-1].content[:500] if msgs else ""
                return {
                    "conversation_id": conv.id,
                    "title": conv.title,
                    "message_count": len(msgs),
                    "last_message_preview": last_text,
                }
        finally:
            await mcp_hub.shutdown()
            await engine.dispose()

    @mcp.tool()
    async def ask_agent(
        prompt: str,
        preset_id: str = "general_assistant",
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        """NexusAgent에 질의하여 연결된 LLM 및 MCP 도구를 활용한 최종 응답을 반환한다."""
        engine, session_factory, mcp_hub, orch = await _bootstrap()
        try:
            async with session_factory() as session:
                preset = await session.get(AgentPresetORM, preset_id)
                prov_orm, provider = await orch.llm_registry.get_provider(
                    session, preset.default_provider_id if preset else None
                )
                model_name = (
                    (preset.default_model if preset else None)
                    or (prov_orm.available_models[0] if prov_orm and prov_orm.available_models else "gpt-4.1-mini")
                )
                history: list[ChatMessage] = []
                if preset and preset.system_prompt:
                    history.append(ChatMessage(role=Role.SYSTEM, content=preset.system_prompt))
                history.append(ChatMessage(role=Role.USER, content=prompt))

                answer_parts: list[str] = []
                tools_used: list[str] = []
                async for ev in orch.run_turn(
                    conversation_id=conversation_id or "mcp-headless",
                    history=history,
                    provider=provider,
                    provider_id=prov_orm.id if prov_orm else "override",
                    is_local=bool(prov_orm.is_local) if prov_orm else False,
                    model=model_name,
                    params=ModelParams(**(preset.model_params if preset and preset.model_params else {})),
                    allowed_servers=preset.allowed_mcp_servers if preset else None,
                    auto_approve_headless=True,
                ):
                    if ev.event == "text_delta":
                        answer_parts.append(ev.data.get("delta", ""))
                    elif ev.event == "tool_call_start":
                        tools_used.append(ev.data.get("namespaced_tool", ""))

                return {
                    "conversation_id": conversation_id or "mcp-headless",
                    "preset_id": preset_id,
                    "answer": "".join(answer_parts),
                    "tools_used": tools_used,
                }
        finally:
            await mcp_hub.shutdown()
            await engine.dispose()

    return mcp
