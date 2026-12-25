from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import AsyncIterator

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from nexus_agent.agent.hitl_manager import HITLManager
from nexus_agent.agent.orchestrator import AgentOrchestrator
from nexus_agent.agent.policy_engine import PolicyEngine
from nexus_agent.agent.skill_manager import SkillManager
from nexus_agent.agent.snapshot_manager import SnapshotManager
from nexus_agent.agent.workspace_context import WorkspaceContextBuilder
from nexus_agent.agent.workspace_manager import WorkspaceManager
from nexus_agent.core.config import Settings
from nexus_agent.core.security import SecretVault
from nexus_agent.llm.registry import LLMProviderRegistry
from nexus_agent.mcp_hub.hub_manager import MCPHubManager


@dataclass
class AppContainer:
    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    vault: SecretVault
    llm_registry: LLMProviderRegistry
    mcp_hub: MCPHubManager
    policy_engine: PolicyEngine
    hitl_manager: HITLManager
    orchestrator: AgentOrchestrator
    snapshot_manager: SnapshotManager | None = None
    workspace_context_builder: WorkspaceContextBuilder | None = None
    workspace_manager: WorkspaceManager | None = None
    skill_manager: SkillManager | None = None
    active_runs: dict[str, asyncio.Task] = field(default_factory=dict)


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


async def get_db_session(container: AppContainer = Depends(get_container)) -> AsyncIterator[AsyncSession]:
    async with container.session_factory() as session:
        yield session


def require_auth(request: Request, container: AppContainer = Depends(get_container)) -> None:
    if not container.settings.auth_enabled:
        return
    expected = container.settings.auth_token
    auth_header = request.headers.get("Authorization", "")
    if not expected or auth_header != f"Bearer {expected}":
        raise HTTPException(status_code=401, detail="Invalid or missing Bearer token.")
