from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import typer
import uvicorn
from sqlalchemy import select

from nexus_agent.agent.context_manager import ContextManager
from nexus_agent.agent.hitl_manager import HITLManager
from nexus_agent.agent.orchestrator import AgentOrchestrator
from nexus_agent.agent.policy_engine import PolicyEngine
from nexus_agent.agent.snapshot_manager import SnapshotManager
from nexus_agent.agent.workspace_context import WorkspaceContextBuilder
from nexus_agent.api.mcp import orm_to_mcp_config
from nexus_agent.core.config import get_settings
from nexus_agent.core.security import SecretVault
from nexus_agent.db.models import AgentPresetORM, ConversationORM, MCPServerORM
from nexus_agent.db.repositories import seed_initial_data
from nexus_agent.db.session import create_engine_and_sessionmaker, init_db
from nexus_agent.domain.enums import ApprovalMode, Role
from nexus_agent.domain.schemas import ChatMessage, ModelParams
from nexus_agent.llm.local_utils import discover_local_runtimes
from nexus_agent.llm.registry import LLMProviderRegistry
from nexus_agent.mcp_hub.agent_mcp_server import build_agent_mcp_server
from nexus_agent.mcp_hub.hub_manager import MCPHubManager

app = typer.Typer(name="nexus-agent", help="NexusAgent CLI — Web Chat, FastMCP & Codex Autonomous Engineer")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind host"),
    port: int = typer.Option(8000, help="Bind port"),
    workspace: str | None = typer.Option(None, help="초기 작업공간 디렉토리 경로"),
    reload: bool = typer.Option(False, help="Enable auto-reload for development"),
) -> None:
    """FastAPI 웹 채팅 + FastMCP 에이전트 서버를 실행한다."""
    if workspace:
        import os

        os.environ["WORKSPACE_ROOT"] = str(Path(workspace).expanduser().resolve())
        os.environ["NEXUS_FORCE_DEFAULT_WORKSPACE"] = "1"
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


async def _bootstrap_codex_runtime(workspace: str | None):
    cfg = get_settings()
    ws_root = Path(workspace).resolve() if workspace else cfg.resolved_workspace_root()
    ws_root.mkdir(parents=True, exist_ok=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg.database_url)
    await init_db(engine)
    vault = SecretVault(cfg.ensure_secret_key())
    llm_registry = LLMProviderRegistry(vault)
    mcp_hub = MCPHubManager(cfg.project_root, ws_root)
    policy_engine = PolicyEngine(cfg.resolved_configs_dir() / "security_policy.yaml")
    hitl_manager = HITLManager(timeout_seconds=cfg.approval_timeout_seconds)
    context_manager = ContextManager(
        compaction_ratio=cfg.context_compaction_ratio,
        preserve_recent=cfg.preserve_recent_turns,
    )
    snapshot_manager = SnapshotManager(ws_root)
    workspace_context_builder = WorkspaceContextBuilder()
    orchestrator = AgentOrchestrator(
        llm_registry=llm_registry,
        mcp_hub=mcp_hub,
        policy_engine=policy_engine,
        hitl_manager=hitl_manager,
        context_manager=context_manager,
        max_iterations=max(cfg.max_iterations, 25),
        snapshot_manager=snapshot_manager,
        workspace_context_builder=workspace_context_builder,
    )
    async with session_factory() as session:
        await seed_initial_data(session, cfg, vault)
        rows = (await session.execute(select(MCPServerORM))).scalars().all()
        for row in rows:
            s_cfg = orm_to_mcp_config(row, vault)
            policy_engine.register_server_policy(s_cfg.id, s_cfg.default_policy, s_cfg.tool_policies)
            if s_cfg.is_enabled:
                await mcp_hub.connect_server(s_cfg)
    return cfg, ws_root, engine, session_factory, llm_registry, mcp_hub, snapshot_manager, workspace_context_builder, orchestrator


@app.command("exec")
def exec_task(
    prompt: str = typer.Argument(..., help="실행할 코딩 작업 프롬프트"),
    mode: str = typer.Option("auto_edit", help="suggest | auto_edit | full_auto"),
    workspace: str | None = typer.Option(None, help="대상 워크스페이스 경로"),
    preset: str = typer.Option("codex_engineer", help="에이전트 프리셋 ID"),
    provider: str | None = typer.Option(None, help="LLM 프로바이더 ID"),
    model: str | None = typer.Option(None, help="모델명"),
    json_output: bool = typer.Option(False, "--json", help="JSONL 이벤트 스트림 출력"),
) -> None:
    """헤드리스 Codex 모드로 단일 코딩 작업을 자율 실행한다."""
    approval_mode = ApprovalMode(mode)

    async def _run() -> int:
        (
            cfg,
            ws_root,
            engine,
            session_factory,
            llm_registry,
            mcp_hub,
            snapshot_manager,
            ctx_builder,
            orchestrator,
        ) = await _bootstrap_codex_runtime(workspace)
        exit_code = 0
        try:
            async with session_factory() as session:
                preset_orm = await session.get(AgentPresetORM, preset)
                prov_orm, prov = await llm_registry.get_provider(session, provider or (preset_orm.default_provider_id if preset_orm else None))
                resolved_prov_id = prov_orm.id if prov_orm else (provider or "default")
                resolved_model = model or (preset_orm.default_model if preset_orm else None) or (
                    prov_orm.available_models[0] if prov_orm and prov_orm.available_models else "gpt-4.1-mini"
                )
                is_local = bool(prov_orm.is_local) if prov_orm else False
                conv = ConversationORM(
                    title=prompt[:42],
                    preset_id=preset,
                    provider_id=prov_orm.id if prov_orm else None,
                    model_name=resolved_model,
                    approval_mode=approval_mode.value,
                    workspace_path=str(ws_root),
                )
                session.add(conv)
                await session.commit()
                conv_id = conv.id
                sys_prompt = preset_orm.system_prompt if preset_orm else ""
                allowed_servers = preset_orm.allowed_mcp_servers if preset_orm else None

            ctx_info = ctx_builder.build_context(ws_root)
            full_sys = f"{sys_prompt}\n\n{ctx_info['system_prompt_block']}".strip()
            history = [
                ChatMessage(role=Role.SYSTEM, content=full_sys),
                ChatMessage(role=Role.USER, content=prompt),
            ]
            async for ev in orchestrator.run_turn(
                conversation_id=conv_id,
                history=history,
                provider=prov,
                provider_id=resolved_prov_id,
                model=resolved_model,
                params=ModelParams(temperature=0.15, max_tokens=8192),
                is_local=is_local,
                allowed_servers=allowed_servers,
                auto_approve_headless=(approval_mode == ApprovalMode.FULL_AUTO),
                approval_mode=approval_mode,
            ):
                if json_output:
                    typer.echo(json.dumps({"event": ev.event, "data": ev.data}, ensure_ascii=False))
                else:
                    if ev.event == "text_delta":
                        typer.echo(ev.data.get("delta", ""), nl=False)
                    elif ev.event == "plan_update":
                        typer.echo(f"\n[Plan] {ev.data.get('goal', '')} ({len(ev.data.get('steps', []))} steps)")
                    elif ev.event == "tool_call_start":
                        typer.echo(f"\n[Tool] {ev.data.get('namespaced_tool')} ({ev.data.get('policy')})")
                    elif ev.event == "file_diff":
                        typer.echo(f"\n[Diff] {ev.data.get('rel_path')} +{ev.data.get('additions')}/-{ev.data.get('deletions')}")
                    elif ev.event == "error":
                        typer.echo(f"\n[Error] {ev.data.get('message', '')}", err=True)
                        exit_code = 1
                    elif ev.event == "done":
                        typer.echo("")
        finally:
            await mcp_hub.shutdown()
            await engine.dispose()
        return exit_code

    code = asyncio.run(_run())
    raise typer.Exit(code=code)


@app.command("chat")
def chat_repl(
    mode: str = typer.Option("auto_edit", help="suggest | auto_edit | full_auto"),
    workspace: str | None = typer.Option(None, help="대상 워크스페이스 경로"),
    preset: str = typer.Option("codex_engineer", help="에이전트 프리셋 ID"),
    provider: str | None = typer.Option(None, help="LLM 프로바이더 ID"),
    model: str | None = typer.Option(None, help="모델명"),
) -> None:
    """대화형 터미널 Codex REPL을 실행한다 (/mode, /plan, /diff, /rollback <id>, /exit)."""
    current_mode = ApprovalMode(mode)

    async def _run() -> None:
        nonlocal current_mode
        (
            _cfg,
            ws_root,
            engine,
            session_factory,
            llm_registry,
            mcp_hub,
            snapshot_manager,
            ctx_builder,
            orchestrator,
        ) = await _bootstrap_codex_runtime(workspace)
        try:
            async with session_factory() as session:
                preset_orm = await session.get(AgentPresetORM, preset)
                prov_orm, prov = await llm_registry.get_provider(session, provider or (preset_orm.default_provider_id if preset_orm else None))
                resolved_prov_id = prov_orm.id if prov_orm else (provider or "default")
                resolved_model = model or (preset_orm.default_model if preset_orm else None) or (
                    prov_orm.available_models[0] if prov_orm and prov_orm.available_models else "gpt-4.1-mini"
                )
                is_local = bool(prov_orm.is_local) if prov_orm else False
                conv = ConversationORM(
                    title="Codex CLI Session",
                    preset_id=preset,
                    provider_id=prov_orm.id if prov_orm else None,
                    model_name=resolved_model,
                    approval_mode=current_mode.value,
                    workspace_path=str(ws_root),
                )
                session.add(conv)
                await session.commit()
                conv_id = conv.id
                sys_prompt = preset_orm.system_prompt if preset_orm else ""
                allowed_servers = preset_orm.allowed_mcp_servers if preset_orm else None

            ctx_info = ctx_builder.build_context(ws_root)
            history: list[ChatMessage] = [
                ChatMessage(role=Role.SYSTEM, content=f"{sys_prompt}\n\n{ctx_info['system_prompt_block']}".strip())
            ]
            latest_plan: dict[str, Any] | None = None
            snapshots: list[dict[str, Any]] = []

            async def _save_plan(p: dict[str, Any]) -> None:
                nonlocal latest_plan
                latest_plan = p

            async def _save_diff(rec: dict[str, Any]) -> None:
                snapshots.append(rec)

            typer.echo(f"NexusAgent Codex CLI | workspace={ws_root} | mode={current_mode.value} | /exit 종료")
            while True:
                user_in = typer.prompt("codex>").strip()
                if not user_in:
                    continue
                if user_in == "/exit":
                    break
                if user_in.startswith("/mode"):
                    parts = user_in.split()
                    if len(parts) == 2 and parts[1] in {"suggest", "auto_edit", "full_auto"}:
                        current_mode = ApprovalMode(parts[1])
                        typer.echo(f"모드 변경: {current_mode.value}")
                    else:
                        typer.echo(f"현재 모드: {current_mode.value} (사용법: /mode suggest|auto_edit|full_auto)")
                    continue
                if user_in == "/plan":
                    typer.echo(json.dumps(latest_plan or {"steps": []}, ensure_ascii=False, indent=2))
                    continue
                if user_in == "/diff":
                    if not snapshots:
                        typer.echo("변경된 파일 스냅샷이 없습니다.")
                    for s in snapshots:
                        typer.echo(f"[{s['id']}] {s['rel_path']} +{s['additions']}/-{s['deletions']}\n{s['unified_diff']}")
                    continue
                if user_in.startswith("/rollback "):
                    sid = user_in.split(maxsplit=1)[1].strip()
                    target_snap = next((s for s in snapshots if s["id"] == sid), None)
                    if not target_snap:
                        typer.echo(f"스냅샷을 찾을 수 없습니다: {sid}")
                    else:
                        res = snapshot_manager.restore_snapshot(
                            target_snap["rel_path"],
                            bool(target_snap["existed_before"]),
                            target_snap.get("before_content"),
                        )
                        typer.echo(f"롤백 완료: {res}")
                    continue

                history.append(ChatMessage(role=Role.USER, content=user_in))
                reply_buf: list[str] = []
                async for ev in orchestrator.run_turn(
                    conversation_id=conv_id,
                    history=history,
                    provider=prov,
                    provider_id=resolved_prov_id,
                    model=resolved_model,
                    params=ModelParams(temperature=0.15, max_tokens=8192),
                    is_local=is_local,
                    allowed_servers=allowed_servers,
                    auto_approve_headless=(current_mode == ApprovalMode.FULL_AUTO),
                    approval_mode=current_mode,
                    on_plan_update=_save_plan,
                    on_file_diff=_save_diff,
                ):
                    if ev.event == "text_delta":
                        d = ev.data.get("delta", "")
                        reply_buf.append(d)
                        typer.echo(d, nl=False)
                    elif ev.event == "tool_call_start":
                        typer.echo(f"\n[Tool] {ev.data.get('namespaced_tool')}")
                    elif ev.event == "file_diff":
                        typer.echo(f"\n[Diff:{ev.data.get('snapshot_id')}] {ev.data.get('rel_path')} +{ev.data.get('additions')}/-{ev.data.get('deletions')}")
                    elif ev.event == "error":
                        typer.echo(f"\n[Error] {ev.data.get('message', '')}")
                typer.echo("")
                if reply_buf:
                    history.append(ChatMessage(role=Role.ASSISTANT, content="".join(reply_buf)))
        finally:
            await mcp_hub.shutdown()
            await engine.dispose()

    asyncio.run(_run())


if __name__ == "__main__":
    app()
