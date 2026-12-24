from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from nexus_agent.agent.context_manager import ContextManager
from nexus_agent.agent.hitl_manager import HITLManager
from nexus_agent.agent.orchestrator import AgentOrchestrator
from nexus_agent.agent.plugin_loader import load_plugin_hooks
from nexus_agent.agent.policy_engine import PolicyEngine
from nexus_agent.agent.snapshot_manager import SnapshotManager
from nexus_agent.agent.workspace_context import WorkspaceContextBuilder
from nexus_agent.api.deps import AppContainer
from nexus_agent.api.mcp import orm_to_mcp_config
from nexus_agent.api.router import api_router
from nexus_agent.core.config import Settings, get_settings
from nexus_agent.core.logging import configure_logging, get_logger
from nexus_agent.core.security import SecretVault
from nexus_agent.db.models import MCPServerORM
from nexus_agent.db.repositories import seed_initial_data
from nexus_agent.db.session import create_engine_and_sessionmaker, init_db
from nexus_agent.llm.registry import LLMProviderRegistry
from nexus_agent.mcp_hub.hub_manager import MCPHubManager

logger = get_logger(__name__)


def create_app(
    settings: Settings | None = None,
    connect_mcp_on_startup: bool = True,
) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(
        level=cfg.log_level,
        json_format=bool(cfg.yaml_config.get("logging", {}).get("json_format", False)),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine, session_factory = create_engine_and_sessionmaker(cfg.database_url)
        await init_db(engine)

        vault = SecretVault(cfg.ensure_secret_key())
        llm_registry = LLMProviderRegistry(vault)
        mcp_hub = MCPHubManager(cfg.project_root, cfg.resolved_workspace_root())
        policy_engine = PolicyEngine(cfg.resolved_configs_dir() / "security_policy.yaml")
        hitl_manager = HITLManager(timeout_seconds=cfg.approval_timeout_seconds)
        context_manager = ContextManager(
            compaction_ratio=cfg.context_compaction_ratio,
            preserve_recent=cfg.preserve_recent_turns,
        )
        hooks = load_plugin_hooks()
        snapshot_manager = SnapshotManager(cfg.resolved_workspace_root())
        workspace_context_builder = WorkspaceContextBuilder()
        orchestrator = AgentOrchestrator(
            llm_registry=llm_registry,
            mcp_hub=mcp_hub,
            policy_engine=policy_engine,
            hitl_manager=hitl_manager,
            context_manager=context_manager,
            hooks=hooks,
            max_iterations=cfg.max_iterations,
            snapshot_manager=snapshot_manager,
            workspace_context_builder=workspace_context_builder,
        )

        container = AppContainer(
            settings=cfg,
            engine=engine,
            session_factory=session_factory,
            vault=vault,
            llm_registry=llm_registry,
            mcp_hub=mcp_hub,
            policy_engine=policy_engine,
            hitl_manager=hitl_manager,
            orchestrator=orchestrator,
            snapshot_manager=snapshot_manager,
            workspace_context_builder=workspace_context_builder,
        )
        app.state.container = container

        async with session_factory() as session:
            await seed_initial_data(session, cfg, vault)
            rows = (await session.execute(select(MCPServerORM))).scalars().all()
            for row in rows:
                s_cfg = orm_to_mcp_config(row, vault)
                policy_engine.register_server_policy(s_cfg.id, s_cfg.default_policy, s_cfg.tool_policies)
                if connect_mcp_on_startup and s_cfg.is_enabled:
                    await mcp_hub.connect_server(s_cfg)
                    row.health_status = mcp_hub.get_health(s_cfg.id)
            await session.commit()

        logger.info("nexus_agent_started", host=cfg.app_host, port=cfg.app_port)
        try:
            yield
        finally:
            for task in list(container.active_runs.values()):
                if not task.done():
                    task.cancel()
            await mcp_hub.shutdown()
            await engine.dispose()
            logger.info("nexus_agent_stopped")

    app = FastAPI(
        title=cfg.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router)

    static_dir: Path = cfg.resolved_static_dir()
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

        @app.get("/", include_in_schema=False)
        async def serve_spa() -> FileResponse:
            return FileResponse(static_dir / "index.html")

    return app
