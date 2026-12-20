from __future__ import annotations

import asyncio
from pathlib import Path

from nexus_agent.agent.context_manager import ContextManager
from nexus_agent.agent.hitl_manager import HITLManager
from nexus_agent.agent.orchestrator import AgentOrchestrator
from nexus_agent.agent.policy_engine import PolicyEngine
from nexus_agent.domain.enums import PolicyAction, Role, TransportType
from nexus_agent.domain.interfaces import LLMStreamChunk
from nexus_agent.domain.schemas import ChatMessage, MCPServerConfig, ModelParams, ToolCall
from nexus_agent.mcp_hub.hub_manager import MCPHubManager
from tests.conftest import MockLLMProvider


async def test_orchestrator_react_with_inmemory_fastmcp(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    (tmp_path / "hello.txt").write_text("FastMCP Works!", encoding="utf-8")

    import importlib
    import mcp_servers.workspace_fs as ws_mod
    importlib.reload(ws_mod)

    hub = MCPHubManager(tmp_path)
    hub.register_in_memory_server("workspace_fs", ws_mod.mcp)
    await hub.connect_server(
        MCPServerConfig(
            id="workspace_fs",
            display_name="Workspace",
            transport=TransportType.STDIO,
            default_policy=PolicyAction.AUTO_ALLOW,
            tool_policies={"write_file": PolicyAction.REQUIRE_APPROVAL},
        )
    )

    policy = PolicyEngine()
    policy.register_server_policy("workspace_fs", PolicyAction.AUTO_ALLOW, {"write_file": PolicyAction.REQUIRE_APPROVAL})
    hitl = HITLManager(timeout_seconds=10)

    mock_llm = MockLLMProvider(
        turns=[
            [
                LLMStreamChunk(type="thinking_delta", delta="파일을 먼저 읽겠습니다."),
                LLMStreamChunk(
                    type="tool_call",
                    tool_call=ToolCall(id="c1", name="workspace_fs__read_file", arguments={"rel_path": "hello.txt"}),
                ),
            ],
            [
                LLMStreamChunk(
                    type="tool_call",
                    tool_call=ToolCall(
                        id="c2",
                        name="workspace_fs__write_file",
                        arguments={"rel_path": "copied.txt", "content": "FastMCP Works!"},
                    ),
                ),
            ],
            [
                LLMStreamChunk(type="text_delta", delta="복사를 완료했습니다."),
                LLMStreamChunk(type="usage", prompt_tokens=100, completion_tokens=30),
            ],
        ]
    )

    orch = AgentOrchestrator(
        llm_registry=None,
        mcp_hub=hub,
        policy_engine=policy,
        hitl_manager=hitl,
        context_manager=ContextManager(),
    )

    events = []
    async for ev in orch.run_turn(
        conversation_id="conv_test",
        history=[ChatMessage(role=Role.USER, content="hello.txt를 copied.txt로 복사해줘")],
        provider=mock_llm,
        provider_id="mock",
        model="mock-model",
        params=ModelParams(),
        is_local=True,
    ):
        events.append(ev)
        if ev.event == "approval_required":
            asyncio.get_running_loop().call_soon(hitl.resolve, ev.data["approval_id"], "approved_once")

    await hub.shutdown()

    ev_names = [e.event for e in events]
    assert "thinking_delta" in ev_names
    assert "approval_required" in ev_names
    assert "approval_resolved" in ev_names
    assert "done" in ev_names
    assert (tmp_path / "copied.txt").read_text(encoding="utf-8") == "FastMCP Works!"
