from __future__ import annotations

import json

import httpx

from nexus_agent.domain.interfaces import LLMStreamChunk
from nexus_agent.domain.schemas import ToolCall
from nexus_agent.main import create_app
from tests.conftest import MockLLMProvider


async def test_codex_e2e_plan_diff_rollback_and_workspace_context(tmp_settings):
    ws_root = tmp_settings.resolved_workspace_root()
    (ws_root / "AGENTS.md").write_text("Follow clean Python conventions.", encoding="utf-8")
    target_file = ws_root / "sample.py"
    target_file.write_text("def hello():\n    return 'old'\n", encoding="utf-8")

    app = create_app(settings=tmp_settings, connect_mcp_on_startup=True)
    async with app.router.lifespan_context(app):
        container = app.state.container
        mock_llm = MockLLMProvider(
            turns=[
                [
                    LLMStreamChunk(
                        type="tool_call",
                        tool_call=ToolCall(
                            id="plan_1",
                            name="agent__update_plan",
                            arguments={
                                "goal": "Update greeting",
                                "steps": [
                                    {"id": "s1", "title": "Edit sample.py", "status": "in_progress"},
                                    {"id": "s2", "title": "Verify result", "status": "pending"},
                                ],
                            },
                        ),
                    ),
                    LLMStreamChunk(
                        type="tool_call",
                        tool_call=ToolCall(
                            id="edit_1",
                            name="workspace_fs__edit_file",
                            arguments={
                                "rel_path": "sample.py",
                                "target": "return 'old'",
                                "replacement": "return 'codex'",
                            },
                        ),
                    ),
                ],
                [
                    LLMStreamChunk(type="text_delta", delta="sample.py를 성공적으로 수정했습니다."),
                    LLMStreamChunk(type="usage", prompt_tokens=150, completion_tokens=40),
                ],
            ]
        )
        container.llm_registry.register_override("mock-codex", mock_llm)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Workspace context endpoint
            ctx_resp = await client.get("/api/v1/workspace/context")
            assert ctx_resp.status_code == 200
            assert ctx_resp.json()["agents_md_path"] == "AGENTS.md"
            assert "clean Python" in ctx_resp.json()["agents_md_content"]

            # Create Codex conversation in auto_edit mode
            conv_resp = await client.post(
                "/api/v1/conversations",
                json={
                    "title": "Codex E2E",
                    "preset_id": "codex_engineer",
                    "provider_id": "mock-codex",
                    "model_name": "mock-model",
                    "approval_mode": "auto_edit",
                },
            )
            assert conv_resp.status_code == 201
            assert conv_resp.json()["approval_mode"] == "auto_edit"
            conv_id = conv_resp.json()["id"]

            events = []
            async with client.stream(
                "POST",
                f"/api/v1/conversations/{conv_id}/messages",
                json={"content": "hello 반환값을 codex로 바꿔줘", "approval_mode": "auto_edit"},
            ) as sse_resp:
                assert sse_resp.status_code == 200
                cur_ev = None
                async for line in sse_resp.aiter_lines():
                    if line.startswith("event:"):
                        cur_ev = line[6:].strip()
                    elif line.startswith("data:") and cur_ev:
                        events.append((cur_ev, json.loads(line[5:].strip())))
                        cur_ev = None

            ev_names = [e[0] for e in events]
            assert "plan_update" in ev_names
            assert "file_diff" in ev_names
            assert "done" in ev_names
            assert "return 'codex'" in target_file.read_text(encoding="utf-8")

            # System prompt injected AGENTS.md
            first_msgs = mock_llm.recorded_messages[0]
            assert "clean Python" in first_msgs[0].content

            # /plan endpoint
            plan_resp = await client.get(f"/api/v1/conversations/{conv_id}/plan")
            assert plan_resp.status_code == 200
            assert plan_resp.json()["goal"] == "Update greeting"
            assert len(plan_resp.json()["steps"]) == 2

            # /changes endpoint
            changes_resp = await client.get(f"/api/v1/conversations/{conv_id}/changes")
            assert changes_resp.status_code == 200
            changes = changes_resp.json()
            assert len(changes) == 1
            snap_id = changes[0]["id"]
            assert changes[0]["additions"] == 1
            assert changes[0]["deletions"] == 1

            # /rollback endpoint restores original file
            rb_resp = await client.post(f"/api/v1/conversations/{conv_id}/changes/{snap_id}/rollback")
            assert rb_resp.status_code == 200
            assert rb_resp.json()["is_rolled_back"] is True
            assert "return 'old'" in target_file.read_text(encoding="utf-8")

            # Screenshot serving endpoint + traversal protection
            sdir = ws_root / "qa_screenshots"
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / "sample.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            img_ok = await client.get("/api/v1/workspace/screenshots/sample.png")
            assert img_ok.status_code == 200
            assert img_ok.content.startswith(b"\x89PNG")
            img_bad = await client.get("/api/v1/workspace/screenshots/..secret.png")
            assert img_bad.status_code == 400
            img_ext = await client.get("/api/v1/workspace/screenshots/note.txt")
            assert img_ext.status_code == 400

            # POST /workspace/screenshots/capture returns base64 payload
            import base64

            async def _fake_call_tool(tc_id, name, args):
                from nexus_agent.domain.schemas import ToolResult

                (sdir / "api_cap.png").write_bytes(b"\x89PNG\r\n\x1a\n1234")
                payload = {
                    "ok": True,
                    "capture_mode": "desktop_screen",
                    "filename": "api_cap.png",
                    "image_url": "/api/v1/workspace/screenshots/api_cap.png",
                }
                return ToolResult(tool_call_id=tc_id, name=name, content=json.dumps(payload), raw_payload=payload)

            orig_call = container.mcp_hub.call_tool
            container.mcp_hub.call_tool = _fake_call_tool
            try:
                cap_resp = await client.post("/api/v1/workspace/screenshots/capture", json={"filename": "api_cap.png"})
                assert cap_resp.status_code == 200
                cap_json = cap_resp.json()
                assert cap_json["mime_type"] == "image/png"
                assert base64.b64decode(cap_json["content_base64"]).startswith(b"\x89PNG")
            finally:
                container.mcp_hub.call_tool = orig_call

            # User image attachment persists & is passed to LLM
            img_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")
            conv2 = (
                await client.post(
                    "/api/v1/conversations",
                    json={"title": "Vision Turn", "provider_id": "mock-codex", "model_name": "mock-model"},
                )
            ).json()
            mock_llm.recorded_messages.clear()
            async with client.stream(
                "POST",
                f"/api/v1/conversations/{conv2['id']}/messages",
                json={
                    "content": "이 이미지 설명해줘",
                    "attachments": [{"filename": "ui.png", "mime_type": "image/png", "content_base64": img_b64}],
                },
            ) as sse_resp2:
                assert sse_resp2.status_code == 200
                async for _ in sse_resp2.aiter_lines():
                    pass
            assert any(
                any(a.content_base64 == img_b64 for a in m.attachments)
                for m in mock_llm.recorded_messages[0]
            )
