from __future__ import annotations

import asyncio
from pathlib import Path

from nexus_agent.agent.hitl_manager import HITLManager
from nexus_agent.agent.policy_engine import PolicyEngine
from nexus_agent.domain.enums import ApprovalStatus, PolicyAction
from nexus_agent.domain.schemas import ToolCall


def test_policy_engine_priority_and_env_deny():
    policy_path = Path(__file__).resolve().parents[2] / "configs" / "security_policy.yaml"
    engine = PolicyEngine(policy_path)
    engine.register_server_policy(
        "workspace_fs",
        PolicyAction.AUTO_ALLOW,
        {"write_file": PolicyAction.REQUIRE_APPROVAL},
    )

    act, reason = engine.evaluate("c1", "workspace_fs__read_file", {"rel_path": ".env"})
    assert act == PolicyAction.DENY
    assert reason is not None

    act2, _ = engine.evaluate("c1", "workspace_fs__read_file", {"rel_path": "README.md"})
    assert act2 == PolicyAction.AUTO_ALLOW

    act3, _ = engine.evaluate("c1", "workspace_fs__write_file", {"rel_path": "out.txt", "content": "hi"})
    assert act3 == PolicyAction.REQUIRE_APPROVAL

    engine.allow_for_session("c1", "workspace_fs__write_file")
    act4, _ = engine.evaluate("c1", "workspace_fs__write_file", {"rel_path": "out.txt", "content": "hi"})
    assert act4 == PolicyAction.AUTO_ALLOW


async def test_hitl_manager_edit_and_reject():
    mgr = HITLManager(timeout_seconds=5)
    tc = ToolCall(id="call_1", name="workspace_fs__write_file", arguments={"rel_path": "a.txt", "content": "1"})
    req = mgr.create_request("conv_1", "tex_1", tc)

    async def _resolve_later():
        await asyncio.sleep(0.05)
        mgr.resolve(req.id, "edited", modified_arguments={"rel_path": "b.txt", "content": "2"}, reason="경로 변경")

    asyncio.create_task(_resolve_later())
    decision = await mgr.wait_for_decision(req.id)
    assert decision.status == ApprovalStatus.EDITED
    assert decision.resolved_args == {"rel_path": "b.txt", "content": "2"}
