from __future__ import annotations

import asyncio
import json

import httpx
from fastmcp import Client

from nexus_agent.domain.interfaces import LLMStreamChunk
from nexus_agent.domain.schemas import ToolCall
from nexus_agent.main import create_app
from nexus_agent.mcp_hub.agent_mcp_server import build_agent_mcp_server
from tests.conftest import MockLLMProvider


async def test_full_api_sse_hitl_and_metrics(tmp_settings):
    app = create_app(settings=tmp_settings, connect_mcp_on_startup=True)
    async with app.router.lifespan_context(app):
        container = app.state.container
        mock_llm = MockLLMProvider(
            turns=[
                [
                    LLMStreamChunk(
                        type="tool_call",
                        tool_call=ToolCall(
                            id="call_w1",
                            name="workspace_fs__write_file",
                            arguments={"rel_path": "e2e_test.txt", "content": "created via SSE+HITL"},
                        ),
                    )
                ],
                [
                    LLMStreamChunk(type="text_delta", delta="파일을 안전하게 저장했습니다."),
                    LLMStreamChunk(type="usage", prompt_tokens=120, completion_tokens=20),
                ],
            ]
        )
        container.llm_registry.register_override("mock-prov", mock_llm)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health = await client.get("/api/v1/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"
            assert health.json()["mcp_tools_loaded"] >= 5

            # 프로바이더 등록 및 API 키 마스킹 확인
            prov_resp = await client.post(
                "/api/v1/providers",
                json={
                    "id": "custom-openai",
                    "name": "Custom OpenAI",
                    "provider_type": "openai_compat",
                    "base_url": "https://api.openai.com/v1",
                    "api_key": "sk-secret-1234567890",
                },
            )
            assert prov_resp.status_code == 201
            assert prov_resp.json()["masked_api_key"].startswith("sk-s***")
            assert "1234567890" not in json.dumps(prov_resp.json())

            # Tool Playground 단건 실행 확인
            pg = await client.post(
                "/api/v1/mcp/tools/execute",
                json={"namespaced_tool": "local_sqlite_utils__compute_hash", "arguments": {"text": "nexus"}},
            )
            assert pg.status_code == 200
            assert pg.json()["is_error"] is False

            # 대화 생성 및 SSE 스트리밍 + 병행 HITL 승인 결정
            conv_resp = await client.post(
                "/api/v1/conversations",
                json={"title": "E2E Test", "provider_id": "mock-prov", "model_name": "mock-model"},
            )
            conv_id = conv_resp.json()["id"]

            async def _auto_approver() -> None:
                for _ in range(100):
                    pending = (await client.get(f"/api/v1/approvals/pending?conversation_id={conv_id}")).json()
                    if pending:
                        apr_id = pending[0]["approval_id"]
                        dec = await client.post(
                            f"/api/v1/approvals/{apr_id}/decision",
                            json={"decision": "approved_once"},
                        )
                        assert dec.status_code == 200
                        return
                    await asyncio.sleep(0.05)

            approver_task = asyncio.create_task(_auto_approver())

            events = []
            async with client.stream(
                "POST",
                f"/api/v1/conversations/{conv_id}/messages",
                json={"content": "e2e_test.txt를 만들어줘"},
            ) as sse_resp:
                assert sse_resp.status_code == 200
                cur_event = None
                async for line in sse_resp.aiter_lines():
                    if line.startswith("event:"):
                        cur_event = line[6:].strip()
                    elif line.startswith("data:") and cur_event:
                        events.append((cur_event, json.loads(line[5:].strip())))
                        cur_event = None

            await approver_task

            ev_types = [e[0] for e in events]
            assert "approval_required" in ev_types
            assert "approval_resolved" in ev_types
            assert "text_delta" in ev_types
            assert "done" in ev_types
            tool_results = [e[1] for e in events if e[0] == "tool_call_result"]
            assert tool_results and not tool_results[0]["is_error"], f"Tool failed: {events}"

            created_file = tmp_settings.resolved_workspace_root() / "e2e_test.txt"
            assert created_file.exists()
            assert created_file.read_text(encoding="utf-8") == "created via SSE+HITL"

            # 대화 복원 및 메트릭 확인
            conv_detail = await client.get(f"/api/v1/conversations/{conv_id}")
            assert conv_detail.status_code == 200
            assert len(conv_detail.json()["tool_executions"]) == 1

            metrics = await client.get("/api/v1/metrics?range=7d")
            assert metrics.status_code == 200
            assert metrics.json()["total_tokens"] == 140


async def test_agent_as_mcp_server_list_presets(tmp_settings):
    mcp_srv = build_agent_mcp_server(tmp_settings)
    async with Client(mcp_srv) as client:
        res = await client.call_tool("list_presets", {})
        presets = res.data
        ids = {p["id"] for p in presets}
        assert "general_assistant" in ids
        assert "code_mcp_engineer" in ids
