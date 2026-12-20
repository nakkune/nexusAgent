from __future__ import annotations

import asyncio
import json

import typer
import uvicorn

from nexus_agent.core.config import get_settings
from nexus_agent.db.session import create_engine_and_sessionmaker, init_db
from nexus_agent.llm.local_utils import discover_local_runtimes
from nexus_agent.mcp_hub.agent_mcp_server import build_agent_mcp_server

app = typer.Typer(name="nexus-agent", help="NexusAgent CLI — Web Chat & FastMCP Platform")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind host"),
    port: int = typer.Option(8000, help="Bind port"),
    reload: bool = typer.Option(False, help="Enable auto-reload for development"),
) -> None:
    """FastAPI 웹 채팅 + FastMCP 에이전트 서버를 실행한다."""
    if reload:
        uvicorn.run("nexus_agent.main:create_app", factory=True, host=host, port=port, reload=True)
    else:
        from nexus_agent.main import create_app

        fastapi_app = create_app()
        uvicorn.run(fastapi_app, host=host, port=port)


@app.command("mcp-serve")
def mcp_serve(
    transport: str = typer.Option("stdio", help="stdio | streamable-http"),
    host: str = typer.Option("127.0.0.1", help="HTTP bind host"),
    port: int = typer.Option(8090, help="HTTP bind port"),
) -> None:
    """NexusAgent 자체를 Agent-as-MCP-Server 모드로 실행한다."""
    mcp_server = build_agent_mcp_server()
    if transport == "stdio":
        mcp_server.run(transport="stdio")
    else:
        mcp_server.run(transport="streamable-http", host=host, port=port)


@app.command("db-init")
def db_init() -> None:
    """데이터베이스 테이블을 초기화한다."""
    cfg = get_settings()

    async def _run() -> None:
        engine, _ = create_engine_and_sessionmaker(cfg.database_url)
        await init_db(engine)
        await engine.dispose()

    asyncio.run(_run())
    typer.echo(f"Initialized database at {cfg.database_url}")


@app.command()
def doctor() -> None:
    """설정, 워크스페이스 및 로컬 LLM 런타임 상태를 진단한다."""
    cfg = get_settings()
    found = asyncio.run(
        discover_local_runtimes([cfg.ollama_base_url, cfg.lmstudio_base_url, cfg.vllm_base_url, cfg.llamacpp_base_url])
    )
    report = {
        "database_url": cfg.database_url,
        "workspace_root": str(cfg.resolved_workspace_root()),
        "offline_mode": cfg.offline_mode,
        "openai_configured": bool(cfg.openai_api_key),
        "anthropic_configured": bool(cfg.anthropic_api_key),
        "gemini_configured": bool(cfg.gemini_api_key),
        "discovered_local_runtimes": found,
    }
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    app()
