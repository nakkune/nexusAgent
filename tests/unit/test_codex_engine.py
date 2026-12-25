from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from nexus_agent.agent.context_manager import ContextManager
from nexus_agent.agent.hitl_manager import HITLManager
from nexus_agent.agent.orchestrator import AgentOrchestrator
from nexus_agent.agent.policy_engine import PolicyEngine
from nexus_agent.agent.snapshot_manager import SnapshotManager
from nexus_agent.agent.workspace_context import WorkspaceContextBuilder
from nexus_agent.domain.enums import ApprovalMode, PolicyAction, Role, TransportType
from nexus_agent.domain.interfaces import LLMStreamChunk
from nexus_agent.domain.schemas import ChatMessage, MCPServerConfig, ModelParams, ToolCall
from nexus_agent.mcp_hub.hub_manager import MCPHubManager
from tests.conftest import MockLLMProvider


def test_policy_engine_approval_modes():
    policy_path = Path(__file__).resolve().parents[2] / "configs" / "security_policy.yaml"
    engine = PolicyEngine(policy_path)
    engine.register_server_policy(
        "workspace_fs",
        PolicyAction.AUTO_ALLOW,
        {"write_file": PolicyAction.REQUIRE_APPROVAL, "edit_file": PolicyAction.REQUIRE_APPROVAL},
    )
    engine.register_server_policy(
        "code_exec",
        PolicyAction.REQUIRE_APPROVAL,
        {"run_tests": PolicyAction.AUTO_ALLOW},
    )
    engine.register_server_policy(
        "git_tools",
        PolicyAction.AUTO_ALLOW,
        {"git_stage_and_commit": PolicyAction.REQUIRE_APPROVAL, "git_create_branch": PolicyAction.REQUIRE_APPROVAL},
    )

    # Virtual tools always allowed
    assert engine.evaluate("c1", "agent__update_plan", {}, ApprovalMode.SUGGEST)[0] == PolicyAction.AUTO_ALLOW
    assert engine.evaluate("c1", "agent__delegate_subtask", {}, ApprovalMode.SUGGEST)[0] == PolicyAction.AUTO_ALLOW

    # SUGGEST requires approval for edits and commands
    assert engine.evaluate("c1", "workspace_fs__edit_file", {"rel_path": "a.py"}, ApprovalMode.SUGGEST)[0] == PolicyAction.REQUIRE_APPROVAL
    assert engine.evaluate("c1", "code_exec__run_command", {"command": "pytest"}, ApprovalMode.SUGGEST)[0] == PolicyAction.REQUIRE_APPROVAL

    # AUTO_EDIT allows edits + safe single commands, blocks chained/arbitrary commands
    assert engine.evaluate("c1", "workspace_fs__edit_file", {"rel_path": "a.py"}, ApprovalMode.AUTO_EDIT)[0] == PolicyAction.AUTO_ALLOW
    assert engine.evaluate("c1", "code_exec__run_command", {"command": "pytest -q"}, ApprovalMode.AUTO_EDIT)[0] == PolicyAction.AUTO_ALLOW
    assert engine.evaluate("c1", "code_exec__run_command", {"command": "pytest && echo hi"}, ApprovalMode.AUTO_EDIT)[0] == PolicyAction.REQUIRE_APPROVAL
    assert engine.evaluate("c1", "code_exec__run_command", {"command": "python evil.py"}, ApprovalMode.AUTO_EDIT)[0] == PolicyAction.REQUIRE_APPROVAL

    # FULL_AUTO allows commands & branch creation, keeps commit gated, DENY always wins
    assert engine.evaluate("c1", "code_exec__run_command", {"command": "python script.py"}, ApprovalMode.FULL_AUTO)[0] == PolicyAction.AUTO_ALLOW
    assert engine.evaluate("c1", "git_tools__git_create_branch", {"branch_name": "feat/x"}, ApprovalMode.FULL_AUTO)[0] == PolicyAction.AUTO_ALLOW
    assert engine.evaluate("c1", "git_tools__git_stage_and_commit", {"message": "msg"}, ApprovalMode.FULL_AUTO)[0] == PolicyAction.REQUIRE_APPROVAL
    assert engine.evaluate("c1", "workspace_fs__read_file", {"rel_path": ".env"}, ApprovalMode.FULL_AUTO)[0] == PolicyAction.DENY


def test_snapshot_manager_preview_diff_and_rollback(tmp_path: Path):
    target = tmp_path / "demo.py"
    target.write_text("line1\nline2\nline3\n", encoding="utf-8")
    mgr = SnapshotManager(tmp_path)

    preview = mgr.build_preview_diff(
        "workspace_fs__edit_file",
        {"rel_path": "demo.py", "target": "line2", "replacement": "line2_updated"},
    )
    assert preview is not None
    assert "-line2" in preview
    assert "+line2_updated" in preview

    before = mgr.capture_before("demo.py")
    target.write_text("line1\nline2_updated\nline3\n", encoding="utf-8")
    rec = mgr.build_snapshot_record("conv_1", "tex_1", "edit_file", "demo.py", before)
    assert rec["additions"] == 1
    assert rec["deletions"] == 1

    restore = mgr.restore_snapshot("demo.py", rec["existed_before"], rec["before_content"])
    assert restore["action"] == "restored_content"
    assert target.read_text(encoding="utf-8") == "line1\nline2\nline3\n"

    # Created file rollback deletes it
    new_before = mgr.capture_before("created.txt")
    (tmp_path / "created.txt").write_text("temp", encoding="utf-8")
    new_rec = mgr.build_snapshot_record("conv_1", "tex_2", "write_file", "created.txt", new_before)
    del_restore = mgr.restore_snapshot("created.txt", new_rec["existed_before"], new_rec["before_content"])
    assert del_restore["action"] == "deleted_created_file"
    assert not (tmp_path / "created.txt").exists()


def test_workspace_context_builder_and_context_compaction(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("Always run pytest after edits.", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hi')\n", encoding="utf-8")

    builder = WorkspaceContextBuilder()
    ctx = builder.build_context(tmp_path)
    assert ctx["agents_md_path"] == "AGENTS.md"
    assert "Always run pytest after edits." in ctx["system_prompt_block"]
    assert "app.py" in ctx["tree_preview"]


async def test_context_manager_preserves_tail_and_pinned_summary():
    cm = ContextManager(max_context_tokens=300, compaction_ratio=0.8, preserve_recent=2)
    long_tool_out = "HEADER\n" + ("x" * 1500) + "\nFINAL_TRACEBACK_ERROR: ZeroDivisionError"
    msgs = [
        ChatMessage(role=Role.SYSTEM, content="sys"),
        ChatMessage(role=Role.USER, content="run test"),
        ChatMessage(role=Role.TOOL, tool_call_id="t1", content=long_tool_out),
        ChatMessage(role=Role.USER, content="now fix it"),
        ChatMessage(role=Role.ASSISTANT, content="ok"),
    ]
    out = await cm.fit_window(msgs, pinned_summary="Goal: Fix ZeroDivisionError")
    joined = "\n".join(m.content for m in out)
    assert "FINAL_TRACEBACK_ERROR" in joined or "Fix ZeroDivisionError" in joined


async def test_orchestrator_plan_diff_subagent_and_loopguard(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    (tmp_path / "hello.py").write_text("value = 1\n", encoding="utf-8")

    import mcp_servers.workspace_fs as ws_mod

    importlib.reload(ws_mod)

    hub = MCPHubManager(tmp_path, tmp_path)
    hub.register_in_memory_server("workspace_fs", ws_mod.mcp)
    await hub.connect_server(
        MCPServerConfig(
            id="workspace_fs",
            display_name="Workspace",
            transport=TransportType.STDIO,
            default_policy=PolicyAction.AUTO_ALLOW,
            tool_policies={"edit_file": PolicyAction.REQUIRE_APPROVAL},
        )
    )

    policy = PolicyEngine()
    policy.register_server_policy("workspace_fs", PolicyAction.AUTO_ALLOW, {"edit_file": PolicyAction.REQUIRE_APPROVAL})
    snap_mgr = SnapshotManager(tmp_path)

    mock_llm = MockLLMProvider(
        turns=[
            # Turn 1: update_plan + delegate_subtask
            [
                LLMStreamChunk(
                    type="tool_call",
                    tool_call=ToolCall(
                        id="p1",
                        name="agent__update_plan",
                        arguments={
                            "goal": "Update value",
                            "steps": [
                                {"id": "s1", "title": "Inspect hello.py", "status": "in_progress"},
                                {"id": "s2", "title": "Patch hello.py", "status": "pending"},
                            ],
                        },
                    ),
                ),
                LLMStreamChunk(
                    type="tool_call",
                    tool_call=ToolCall(id="sub1", name="agent__delegate_subtask", arguments={"task": "Find value variable"}),
                ),
            ],
            # Subagent turn response
            [LLMStreamChunk(type="text_delta", delta="Subagent found value=1 in hello.py")],
            # Main turn 2: edit_file (auto-allowed in AUTO_EDIT!)
            [
                LLMStreamChunk(
                    type="tool_call",
                    tool_call=ToolCall(
                        id="e1",
                        name="workspace_fs__edit_file",
                        arguments={"rel_path": "hello.py", "target": "value = 1", "replacement": "value = 42"},
                    ),
                )
            ],
            # Trigger LoopGuard with 3 consecutive identical failing calls
            [LLMStreamChunk(type="tool_call", tool_call=ToolCall(id="f1", name="workspace_fs__edit_file", arguments={"rel_path": "hello.py", "target": "MISSING", "replacement": "x"}))],
            [LLMStreamChunk(type="tool_call", tool_call=ToolCall(id="f2", name="workspace_fs__edit_file", arguments={"rel_path": "hello.py", "target": "MISSING", "replacement": "x"}))],
            [LLMStreamChunk(type="tool_call", tool_call=ToolCall(id="f3", name="workspace_fs__edit_file", arguments={"rel_path": "hello.py", "target": "MISSING", "replacement": "x"}))],
            [LLMStreamChunk(type="text_delta", delta="완료했습니다.")],
        ]
    )

    orch = AgentOrchestrator(
        llm_registry=None,
        mcp_hub=hub,
        policy_engine=policy,
        hitl_manager=HITLManager(timeout_seconds=10),
        context_manager=ContextManager(),
        snapshot_manager=snap_mgr,
    )

    plan_records = []
    diff_records = []
    events = []
    async for ev in orch.run_turn(
        conversation_id="conv_codex",
        history=[ChatMessage(role=Role.USER, content="update hello.py")],
        provider=mock_llm,
        provider_id="mock",
        model="mock-model",
        params=ModelParams(),
        approval_mode=ApprovalMode.AUTO_EDIT,
        on_plan_update=lambda p: _async_append(plan_records, p),
        on_file_diff=lambda d: _async_append(diff_records, d),
    ):
        events.append(ev)

    await hub.shutdown()

    ev_names = [e.event for e in events]
    assert "plan_update" in ev_names
    assert "subagent_start" in ev_names
    assert "subagent_result" in ev_names
    assert "file_diff" in ev_names
    assert "done" in ev_names
    assert len(plan_records) == 1
    assert len(diff_records) == 1
    assert (tmp_path / "hello.py").read_text(encoding="utf-8") == "value = 42\n"
    # Verify LoopGuard warning injected on 3rd consecutive failure
    last_recorded = mock_llm.recorded_messages[-1]
    assert any("LoopGuard Warning" in m.content for m in last_recorded if m.role == Role.TOOL)


async def _async_append(lst, item):
    lst.append(item)


def test_select_tools_for_local_llm_prioritizes_screenshot():
    from nexus_agent.agent.orchestrator import _select_tools_for_local_llm

    fake_tools = [
        {"type": "function", "function": {"name": f"weather_tools__w{i}", "description": "w" * 200, "parameters": {}}}
        for i in range(10)
    ] + [
        {"type": "function", "function": {"name": f"git_tools__g{i}", "description": "g" * 200, "parameters": {}}}
        for i in range(6)
    ] + [
        {"type": "function", "function": {"name": "web_qa_playwright__capture_desktop_screen", "description": "capture desktop", "parameters": {}}},
        {"type": "function", "function": {"name": "web_qa_playwright__qa_take_screenshot", "description": "take screenshot", "parameters": {}}},
    ]

    selected = _select_tools_for_local_llm(
        fake_tools,
        [ChatMessage(role=Role.USER, content="화면을 캡쳐해줘")],
        max_tools=12,
    )
    assert len(selected) == 12
    names = [t["function"]["name"] for t in selected]
    assert names[0] == "web_qa_playwright__capture_desktop_screen"
    assert "web_qa_playwright__qa_take_screenshot" in names
    assert all(len(t["function"]["description"]) <= 140 for t in selected)


async def test_ollama_provider_native_api_chat_num_ctx(monkeypatch):
    import json

    import httpx

    from nexus_agent.llm.ollama_provider import OllamaProvider

    captured_payload: dict = {}

    class _FakeStreamResp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def aiter_lines(self):
            lines = [
                {"message": {"thinking": "캡쳐 도구를 호출할게요."}, "done": False},
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {"function": {"name": "web_qa_playwright__capture_desktop_screen", "arguments": {"filename": "a.png"}}}
                        ],
                    },
                    "done": False,
                },
                {"message": {"content": "완료!"}, "done": True, "prompt_eval_count": 55, "eval_count": 12},
            ]
            for obj in lines:
                yield json.dumps(obj)

    def _fake_stream(self, method, url, json=None, **kwargs):
        captured_payload["url"] = url
        captured_payload["json"] = json
        return _FakeStreamResp()

    monkeypatch.setattr(httpx.AsyncClient, "stream", _fake_stream)

    prov = OllamaProvider(
        base_url="http://localhost:11434/v1",
        default_extra_params={"num_ctx": 32768, "keep_alive": "15m"},
    )
    chunks = [
        c
        async for c in prov.stream_chat(
            [ChatMessage(role=Role.USER, content="화면 캡쳐")],
            model="gemma4:e2b",
            params=ModelParams(),
            tools=[{"type": "function", "function": {"name": "web_qa_playwright__capture_desktop_screen"}}],
        )
    ]
    assert captured_payload["url"] == "http://localhost:11434/api/chat"
    assert captured_payload["json"]["options"]["num_ctx"] == 32768
    kinds = [c.type for c in chunks]
    assert "thinking_delta" in kinds
    assert "tool_call" in kinds
    assert "text_delta" in kinds
    assert "usage" in kinds


async def test_orchestrator_injects_captured_screenshot_for_vision_analysis(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    import mcp_servers.web_qa_playwright as qa_mod

    importlib.reload(qa_mod)

    tiny_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"

    def _fake_capture(target: Path, monitor_index: int = 0) -> tuple[int, int]:
        target.write_bytes(tiny_png)
        return 1280, 720

    monkeypatch.setattr(qa_mod, "_capture_desktop_screen_sync", _fake_capture)

    hub = MCPHubManager(tmp_path, tmp_path)
    hub.register_in_memory_server("web_qa_playwright", qa_mod.mcp)
    await hub.connect_server(
        MCPServerConfig(
            id="web_qa_playwright",
            display_name="QA",
            transport=TransportType.STDIO,
            default_policy=PolicyAction.AUTO_ALLOW,
        )
    )

    policy = PolicyEngine()
    policy.register_server_policy("web_qa_playwright", PolicyAction.AUTO_ALLOW)

    mock_llm = MockLLMProvider(
        turns=[
            [
                LLMStreamChunk(
                    type="tool_call",
                    tool_call=ToolCall(
                        id="cap_1",
                        name="web_qa_playwright__capture_desktop_screen",
                        arguments={"filename": "vision_check.png"},
                    ),
                )
            ],
            [LLMStreamChunk(type="text_delta", delta="이 화면은 NexusAgent 메인 UI입니다.")],
        ]
    )

    orch = AgentOrchestrator(
        llm_registry=None,
        mcp_hub=hub,
        policy_engine=policy,
        hitl_manager=HITLManager(timeout_seconds=10),
        context_manager=ContextManager(),
        snapshot_manager=SnapshotManager(tmp_path),
    )

    persisted_roles = []

    async def _on_msg(m):
        persisted_roles.append((m.role, bool(m.attachments)))

    events = [
        ev
        async for ev in orch.run_turn(
            conversation_id="conv_vision",
            history=[ChatMessage(role=Role.USER, content="화면을 캡쳐해서 설명해줘")],
            provider=mock_llm,
            provider_id="mock",
            model="mock-vision",
            params=ModelParams(),
            on_message_generated=_on_msg,
        )
    ]
    await hub.shutdown()

    assert any(e.event == "text_delta" and "메인 UI" in e.data.get("delta", "") for e in events)
    # Turn 2 received the transient multimodal image attachment
    turn2_msgs = mock_llm.recorded_messages[1]
    assert any(
        m.role == Role.USER and any(a.mime_type == "image/png" and a.content_base64 for a in m.attachments)
        for m in turn2_msgs
    )
    # Transient vision message was NOT persisted to DB
    assert not any(role == Role.USER for role, _ in persisted_roles)


async def test_orchestrator_vision_unsupported_fallback():
    from collections.abc import AsyncIterator
    from typing import Any

    from nexus_agent.domain.interfaces import BaseLLMProvider
    from nexus_agent.domain.schemas import Attachment

    class _NoVisionLLM(BaseLLMProvider):
        def __init__(self) -> None:
            self.calls = 0

        async def stream_chat(
            self,
            messages: list[ChatMessage],
            model: str,
            params: ModelParams,
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[LLMStreamChunk]:
            self.calls += 1
            has_img = any(a.content_base64 and a.mime_type.startswith("image/") for m in messages for a in m.attachments)
            if has_img:
                raise RuntimeError("model does not support image input")
            yield LLMStreamChunk(type="text_delta", delta="비전 미지원 안내")

        async def list_models(self) -> list[str]:
            return ["text-only"]

        async def health_check(self) -> bool:
            return True

    hub = MCPHubManager()
    orch = AgentOrchestrator(
        llm_registry=None,
        mcp_hub=hub,
        policy_engine=PolicyEngine(),
        hitl_manager=HITLManager(timeout_seconds=10),
        context_manager=ContextManager(),
    )
    llm = _NoVisionLLM()
    events = [
        ev
        async for ev in orch.run_turn(
            conversation_id="conv_novision",
            history=[
                ChatMessage(
                    role=Role.USER,
                    content="이 이미지 설명해줘",
                    attachments=[Attachment(filename="x.png", mime_type="image/png", content_base64="AAAA")],
                )
            ],
            provider=llm,
            provider_id="mock",
            model="text-only",
            params=ModelParams(),
        )
    ]
    assert llm.calls == 2
    assert any(e.event == "text_delta" and "비전 미지원 안내" in e.data.get("delta", "") for e in events)
    assert not any(e.event == "error" for e in events)


def test_anthropic_and_gemini_image_attachment_payloads():
    import base64

    from nexus_agent.domain.schemas import Attachment
    from nexus_agent.llm.anthropic_provider import _to_anthropic_payload
    from nexus_agent.llm.gemini_provider import _to_gemini_contents

    b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")
    msgs = [
        ChatMessage(role=Role.SYSTEM, content="sys"),
        ChatMessage(role=Role.TOOL, tool_call_id="t1", content="ok"),
        ChatMessage(
            role=Role.USER,
            content="설명해줘",
            attachments=[Attachment(filename="cap.png", mime_type="image/png", content_base64=b64)],
        ),
    ]

    sys_a, a_msgs = _to_anthropic_payload(msgs)
    assert sys_a == "sys"
    # TOOL + USER merged into a single Anthropic user turn
    assert len(a_msgs) == 1
    assert a_msgs[0]["role"] == "user"
    assert any(b.get("type") == "image" and b["source"]["data"] == b64 for b in a_msgs[0]["content"])

    sys_g, g_contents = _to_gemini_contents(msgs)
    assert sys_g == "sys"
    user_parts = g_contents[-1].parts
    assert any(getattr(p, "inline_data", None) is not None for p in user_parts)


async def test_workspace_manager_validation_browse_and_persistence(tmp_path: Path):
    import sys

    import pytest

    from nexus_agent.agent.workspace_manager import WorkspaceManager
    from nexus_agent.core.config import Settings

    default_ws = tmp_path / "default_ws"
    default_ws.mkdir()
    proj_ws = tmp_path / "other_project"
    proj_ws.mkdir()
    (proj_ws / ".git").mkdir()
    (proj_ws / "AGENTS.md").write_text("Custom instructions", encoding="utf-8")
    (proj_ws / "node_modules").mkdir()
    state_file = tmp_path / "data" / "workspace_state.json"

    wm = WorkspaceManager(default_root=default_ws, state_file=state_file)
    assert wm.current_root == default_ws.resolve()

    # Block OS roots
    root_bad = "C:\\" if sys.platform == "win32" else "/"
    with pytest.raises(ValueError):
        wm.validate_workspace_path(root_bad)

    # Browse detects git & AGENTS.md, skips node_modules
    browsed = wm.browse_directory(str(tmp_path))
    names = {d["name"]: d for d in browsed["directories"]}
    assert "other_project" in names
    assert names["other_project"]["has_git"] is True
    assert names["other_project"]["has_agents_md"] is True

    proj_browse = wm.browse_directory(str(proj_ws))
    assert not any(d["name"] == "node_modules" for d in proj_browse["directories"])

    # Switch & persist
    settings = Settings(project_root=tmp_path, workspace_root=str(default_ws))
    hub = MCPHubManager(tmp_path, default_ws)
    snap = SnapshotManager(default_ws)
    res = await wm.switch_workspace(str(proj_ws), settings=settings, mcp_hub=hub, snapshot_manager=snap)
    assert res["workspace_root"] == str(proj_ws.resolve())
    assert settings.workspace_root == str(proj_ws.resolve())
    assert hub.workspace_root == proj_ws.resolve()
    assert snap.workspace_root == proj_ws.resolve()
    assert state_file.exists()

    # Reload preserves last selected workspace
    wm_reloaded = WorkspaceManager(default_root=default_ws, state_file=state_file)
    assert wm_reloaded.current_root == proj_ws.resolve()
    assert str(proj_ws.resolve()) == wm_reloaded.recent_workspaces[0]


def test_skill_manager_discovery_override_and_crud(tmp_path: Path):
    from nexus_agent.agent.skill_manager import SkillManager

    proj_root = tmp_path / "proj"
    ws_root = tmp_path / "ws"
    (proj_root / "skills" / "common-guide").mkdir(parents=True)
    (proj_root / "skills" / "common-guide" / "SKILL.md").write_text(
        "---\nname: common-guide\ndescription: Global desc\ntags:\n- global\nenabled: true\n---\n\nGLOBAL_SECRET_BODY\n",
        encoding="utf-8",
    )
    (proj_root / "skills" / "disabled-one").mkdir(parents=True)
    (proj_root / "skills" / "disabled-one" / "SKILL.md").write_text(
        "---\nname: disabled-one\ndescription: Disabled\nenabled: false\n---\n\nHIDDEN\n",
        encoding="utf-8",
    )
    # .agents/skills workspace skill
    agents_skill = ws_root / ".agents" / "skills" / "ws-helper"
    (agents_skill / "references").mkdir(parents=True)
    (agents_skill / "SKILL.md").write_text(
        "---\nname: ws-helper\ndescription: Workspace helper\ntags: [ws]\n---\n\nWS_HELPER_BODY\n",
        encoding="utf-8",
    )
    (agents_skill / "references" / "notes.md").write_text("REF_DETAIL_TEXT", encoding="utf-8")

    # Workspace override of global skill
    (ws_root / "skills" / "common-guide").mkdir(parents=True)
    (ws_root / "skills" / "common-guide" / "SKILL.md").write_text(
        "---\nname: common-guide\ndescription: Workspace override desc\n---\n\nWS_OVERRIDE_BODY\n",
        encoding="utf-8",
    )

    mgr = SkillManager(project_root=proj_root)

    # Discovery & override precedence
    all_skills = mgr.list_skills(ws_root, include_disabled=True)
    by_name = {s["name"]: s for s in all_skills}
    assert set(by_name.keys()) == {"common-guide", "ws-helper", "disabled-one"}
    assert by_name["common-guide"]["scope"] == "workspace"
    assert by_name["common-guide"]["overrides_global"] is True
    assert "body" not in by_name["common-guide"]

    # Progressive disclosure catalog excludes body & disabled skills
    catalog = mgr.build_catalog_prompt_block(ws_root)
    assert "common-guide" in catalog
    assert "ws-helper" in catalog
    assert "disabled-one" not in catalog
    assert "WS_OVERRIDE_BODY" not in catalog
    assert "WS_HELPER_BODY" not in catalog

    # On-demand load with companion files
    loaded = mgr.load_skill_for_agent("ws-helper", ws_root, include_files=True)
    assert loaded["body"] == "WS_HELPER_BODY"
    assert loaded["companion_contents"]["references/notes.md"] == "REF_DETAIL_TEXT"

    # Disabled skill cannot be loaded for agent
    with pytest.raises(ValueError):
        mgr.load_skill_for_agent("disabled-one", ws_root)

    # Invalid name / traversal blocked
    for bad in ("../escape", "bad/name", "UpperCase", "a b", ""):
        with pytest.raises(ValueError):
            mgr.save_skill(bad, "d", "b", "workspace", ws_root)

    # Save & delete CRUD
    saved = mgr.save_skill(
        name="deploy-check",
        description="Deploy steps",
        body="Step 1: Verify tests.",
        scope="workspace",
        workspace_root=ws_root,
        tags=["ops", "deploy"],
        enabled=True,
    )
    assert saved["name"] == "deploy-check"
    assert saved["tags"] == ["ops", "deploy"]
    assert mgr.delete_skill("deploy-check", "workspace", ws_root)["deleted"] is True
    with pytest.raises(FileNotFoundError):
        mgr.delete_skill("deploy-check", "workspace", ws_root)


async def test_orchestrator_load_skill_virtual_tool(tmp_path: Path):
    from nexus_agent.agent.skill_manager import SkillManager

    proj_root = tmp_path / "proj"
    ws_root = tmp_path / "ws"
    ws_root.mkdir(parents=True)
    skill_mgr = SkillManager(project_root=proj_root)
    skill_mgr.save_skill(
        name="qa-checklist",
        description="QA checks before release",
        body="CHECKLIST_UNIQUE_TOKEN: run smoke tests",
        scope="workspace",
        workspace_root=ws_root,
        tags=["qa"],
        enabled=True,
    )

    hub = MCPHubManager(proj_root, ws_root)
    policy = PolicyEngine()
    assert policy.evaluate("c1", "agent__load_skill", {"skill_name": "qa-checklist"}, ApprovalMode.SUGGEST)[0] == PolicyAction.AUTO_ALLOW

    mock_llm = MockLLMProvider(
        turns=[
            [
                LLMStreamChunk(
                    type="tool_call",
                    tool_call=ToolCall(id="sk1", name="agent__load_skill", arguments={"skill_name": "qa-checklist"}),
                )
            ],
            [LLMStreamChunk(type="text_delta", delta="체크리스트를 확인했습니다.")],
        ]
    )
    orch = AgentOrchestrator(
        llm_registry=None,
        mcp_hub=hub,
        policy_engine=policy,
        hitl_manager=HITLManager(timeout_seconds=10),
        context_manager=ContextManager(),
        skill_manager=skill_mgr,
    )

    events = [
        ev
        async for ev in orch.run_turn(
            conversation_id="conv_skill",
            history=[ChatMessage(role=Role.USER, content="QA 체크리스트 스킬 참고해서 확인해줘")],
            provider=mock_llm,
            provider_id="mock",
            model="mock-model",
            params=ModelParams(),
            approval_mode=ApprovalMode.SUGGEST,
        )
    ]
    await hub.shutdown()

    skill_events = [e for e in events if e.event == "skill_loaded"]
    assert len(skill_events) == 1
    assert skill_events[0].data["skill_name"] == "qa-checklist"
    assert skill_events[0].data["source"] == "agent"
    assert any("CHECKLIST_UNIQUE_TOKEN" in m.content for m in mock_llm.recorded_messages[1] if m.role == Role.TOOL)
