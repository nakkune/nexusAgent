from __future__ import annotations

from fastapi import APIRouter

from nexus_agent.api import approvals, chat, codex, conversations, mcp, presets, providers, system

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(conversations.router)
api_router.include_router(chat.router)
api_router.include_router(codex.router)
api_router.include_router(approvals.router)
api_router.include_router(providers.router)
api_router.include_router(mcp.router)
api_router.include_router(presets.router)
api_router.include_router(system.router)
