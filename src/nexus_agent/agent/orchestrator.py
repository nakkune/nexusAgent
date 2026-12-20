from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from nexus_agent.agent.context_manager import ContextManager
from nexus_agent.agent.hitl_manager import HITLManager
from nexus_agent.agent.policy_engine import PolicyEngine
from nexus_agent.domain.enums import ApprovalStatus, PolicyAction, Role, ToolExecStatus
from nexus_agent.domain.interfaces import BaseLLMProvider, PluginHook
from nexus_agent.domain.schemas import AgentEvent, ChatMessage, ModelParams, ToolCall, ToolResult
from nexus_agent.llm.pricing import estimate_cost_usd
from nexus_agent.mcp_hub.converter import split_namespaced_tool_name
from nexus_agent.mcp_hub.hub_manager import MCPHubManager


class AgentOrchestrator:
    """ReAct 루프, 병렬 MCP 도구 호출, HITL 승인 일시정지/재개, 스트리밍 이벤트 오케스트레이터."""

    def __init__(
        self,
        llm_registry: Any,
        mcp_hub: MCPHubManager,
        policy_engine: PolicyEngine,
        hitl_manager: HITLManager,
        context_manager: ContextManager,
        hooks: list[PluginHook] | None = None,
        max_iterations: int = 12,
    ) -> None:
        self.llm_registry = llm_registry
        self.mcp_hub = mcp_hub
        self.policy_engine = policy_engine
        self.hitl_manager = hitl_manager
        self.context_manager = context_manager
        self.hooks = hooks or []
        self.max_iterations = max_iterations

    async def run_turn(
        self,
        conversation_id: str,
        history: list[ChatMessage],
        provider: BaseLLMProvider,
        provider_id: str,
        model: str,
        params: ModelParams,
        is_local: bool = False,
        allowed_servers: list[str] | None = None,
        message_id: str | None = None,
        trace_id: str | None = None,
        auto_approve_headless: bool = False,
        on_tool_record: Any = None,
        on_approval_record: Any = None,
        on_message_generated: Any = None,
    ) -> AsyncIterator[AgentEvent]:
        msg_id = message_id or f"msg_{uuid.uuid4().hex[:12]}"
        t_id = trace_id or f"tr_{uuid.uuid4().hex[:10]}"
        tools = self.mcp_hub.get_llm_tools(allowed_servers)
        messages = list(history)

        yield AgentEvent(
            event="message_start",
            data={
                "message_id": msg_id,
                "conversation_id": conversation_id,
                "trace_id": t_id,
                "model": model,
                "provider_id": provider_id,
            },
        )

        total_prompt_tokens = 0
        total_completion_tokens = 0
        turn_start = time.perf_counter()

        for iteration in range(1, self.max_iterations + 1):
            messages = await self.context_manager.fit_window(messages, model)
            ctx = {"conversation_id": conversation_id, "iteration": iteration, "trace_id": t_id}
            for hook in self.hooks:
                messages = await hook.before_llm_call(ctx, messages)

            text_buf: list[str] = []
            thinking_buf: list[str] = []
            tool_calls: list[ToolCall] = []

            try:
                async for chunk in provider.stream_chat(
                    messages,
                    model=model,
                    params=params,
                    tools=tools or None,
                ):
                    if chunk.type == "thinking_delta" and chunk.delta:
                        thinking_buf.append(chunk.delta)
                        yield AgentEvent(event="thinking_delta", data={"message_id": msg_id, "delta": chunk.delta})
                    elif chunk.type == "text_delta" and chunk.delta:
                        text_buf.append(chunk.delta)
                        yield AgentEvent(event="text_delta", data={"message_id": msg_id, "delta": chunk.delta})
                    elif chunk.type == "tool_call" and chunk.tool_call is not None:
                        tool_calls.append(chunk.tool_call)
                    elif chunk.type == "usage":
                        total_prompt_tokens += chunk.prompt_tokens
                        total_completion_tokens += chunk.completion_tokens
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                for hook in self.hooks:
                    await hook.on_error(ctx, exc)
                yield AgentEvent(
                    event="error",
                    data={
                        "code": getattr(exc, "code", "LLM_STREAM_ERROR"),
                        "message": str(exc),
                        "recoverable": bool(getattr(exc, "recoverable", True)),
                    },
                )
                return

            assistant_msg = ChatMessage(
                role=Role.ASSISTANT,
                content="".join(text_buf),
                thinking_content="".join(thinking_buf) or None,
                tool_calls=tool_calls,
            )
            messages.append(assistant_msg)

            if on_message_generated is not None:
                await on_message_generated(assistant_msg)

            if not tool_calls:
                latency_ms = int((time.perf_counter() - turn_start) * 1000)
                cost = estimate_cost_usd(model, total_prompt_tokens, total_completion_tokens, is_local=is_local)
                yield AgentEvent(
                    event="usage",
                    data={
                        "prompt_tokens": total_prompt_tokens,
                        "completion_tokens": total_completion_tokens,
                        "estimated_cost_usd": cost,
                        "latency_ms": latency_ms,
                    },
                )
                yield AgentEvent(
                    event="done",
                    data={"message_id": msg_id, "finish_reason": "stop", "iterations": iteration},
                )
                return

            # 병렬 도구 호출 처리 (실시간 SSE 이벤트를 위해 asyncio.Queue 버스 사용)
            event_queue: asyncio.Queue[AgentEvent | None] = asyncio.Queue()

            async def _execute_single(tc: ToolCall) -> tuple[ToolCall, ToolResult]:
                for hook in self.hooks:
                    tc = await hook.before_tool_call(ctx, tc)

                server_id, orig_tool = split_namespaced_tool_name(tc.name)
                tex_id = f"tex_{uuid.uuid4().hex[:12]}"
                policy, deny_reason = self.policy_engine.evaluate(conversation_id, tc.name, tc.arguments)

                await event_queue.put(
                    AgentEvent(
                        event="tool_call_start",
                        data={
                            "tool_execution_id": tex_id,
                            "tool_call_id": tc.id,
                            "server_id": server_id,
                            "tool_name": orig_tool,
                            "namespaced_tool": tc.name,
                            "arguments": tc.arguments,
                            "policy": policy.value,
                        },
                    )
                )

                if on_tool_record is not None:
                    await on_tool_record(
                        "create",
                        {
                            "id": tex_id,
                            "conversation_id": conversation_id,
                            "message_id": msg_id,
                            "mcp_server_id": server_id or "unknown",
                            "tool_call_id": tc.id,
                            "namespaced_tool": tc.name,
                            "arguments": tc.arguments,
                            "policy_applied": policy.value,
                            "status": ToolExecStatus.PENDING.value,
                        },
                    )

                if policy == PolicyAction.DENY:
                    res = ToolResult(
                        tool_call_id=tc.id,
                        name=tc.name,
                        is_error=True,
                        content=f"PolicyDeniedError: {deny_reason or 'Security policy prohibits this tool call.'}",
                    )
                    if on_tool_record is not None:
                        await on_tool_record(
                            "finish",
                            {"id": tex_id, "status": ToolExecStatus.DENIED.value, "is_error": True, "result_payload": res.content, "duration_ms": 0},
                        )
                    await event_queue.put(
                        AgentEvent(
                            event="tool_call_result",
                            data={
                                "tool_execution_id": tex_id,
                                "tool_call_id": tc.id,
                                "namespaced_tool": tc.name,
                                "status": ToolExecStatus.DENIED.value,
                                "is_error": True,
                                "duration_ms": 0,
                                "preview": res.content[:1000],
                            },
                        )
                    )
                    return tc, res

                final_args = dict(tc.arguments)
                if policy == PolicyAction.REQUIRE_APPROVAL and not auto_approve_headless:
                    pending_req = self.hitl_manager.create_request(conversation_id, tex_id, tc)
                    if on_tool_record is not None:
                        await on_tool_record("status", {"id": tex_id, "status": ToolExecStatus.WAITING_APPROVAL.value})
                    if on_approval_record is not None:
                        await on_approval_record(
                            "create",
                            {
                                "id": pending_req.id,
                                "tool_execution_id": tex_id,
                                "conversation_id": conversation_id,
                                "namespaced_tool": tc.name,
                                "requested_args": pending_req.requested_args,
                                "expires_at": pending_req.expires_at,
                            },
                        )

                    await event_queue.put(
                        AgentEvent(
                            event="approval_required",
                            data={
                                "approval_id": pending_req.id,
                                "tool_execution_id": tex_id,
                                "namespaced_tool": tc.name,
                                "arguments": pending_req.requested_args,
                                "expires_in_seconds": self.hitl_manager.timeout_seconds,
                            },
                        )
                    )

                    decision = await self.hitl_manager.wait_for_decision(pending_req)
                    if on_approval_record is not None:
                        await on_approval_record(
                            "resolve",
                            {
                                "id": pending_req.id,
                                "status": decision.status.value,
                                "resolved_args": decision.resolved_args,
                                "reason": decision.reason,
                                "resolved_at": decision.resolved_at,
                            },
                        )

                    await event_queue.put(
                        AgentEvent(
                            event="approval_resolved",
                            data={
                                "approval_id": pending_req.id,
                                "decision": decision.status.value,
                                "resolved_arguments": decision.resolved_args,
                                "reason": decision.reason,
                            },
                        )
                    )

                    if decision.status == ApprovalStatus.APPROVED_SESSION:
                        self.policy_engine.allow_for_session(conversation_id, tc.name)
                    elif decision.status in (ApprovalStatus.REJECTED, ApprovalStatus.EXPIRED):
                        reason_text = decision.reason or decision.status.value
                        res = ToolResult(
                            tool_call_id=tc.id,
                            name=tc.name,
                            is_error=True,
                            content=f"UserRejectedToolCall: {reason_text}",
                        )
                        if on_tool_record is not None:
                            await on_tool_record(
                                "finish",
                                {"id": tex_id, "status": ToolExecStatus.DENIED.value, "is_error": True, "result_payload": res.content, "duration_ms": 0},
                            )
                        await event_queue.put(
                            AgentEvent(
                                event="tool_call_result",
                                data={
                                    "tool_execution_id": tex_id,
                                    "tool_call_id": tc.id,
                                    "namespaced_tool": tc.name,
                                    "status": ToolExecStatus.DENIED.value,
                                    "is_error": True,
                                    "duration_ms": 0,
                                    "preview": res.content[:1000],
                                },
                            )
                        )
                        return tc, res

                    if decision.resolved_args is not None:
                        final_args = decision.resolved_args

                if on_tool_record is not None:
                    await on_tool_record("status", {"id": tex_id, "status": ToolExecStatus.RUNNING.value})

                res = await self.mcp_hub.call_tool(tc.id, tc.name, final_args)
                for hook in self.hooks:
                    new_content = await hook.after_tool_call(ctx, tc, res.content)
                    res = res.model_copy(update={"content": new_content})

                final_status = ToolExecStatus.ERROR.value if res.is_error else ToolExecStatus.SUCCESS.value
                if on_tool_record is not None:
                    await on_tool_record(
                        "finish",
                        {
                            "id": tex_id,
                            "status": final_status,
                            "is_error": res.is_error,
                            "result_payload": res.content,
                            "duration_ms": res.duration_ms,
                        },
                    )
                await event_queue.put(
                    AgentEvent(
                        event="tool_call_result",
                        data={
                            "tool_execution_id": tex_id,
                            "tool_call_id": tc.id,
                            "namespaced_tool": tc.name,
                            "status": final_status,
                            "is_error": res.is_error,
                            "duration_ms": res.duration_ms,
                            "preview": res.content[:2000],
                        },
                    )
                )
                return tc, res

            async def _run_batch() -> list[tuple[ToolCall, ToolResult]]:
                try:
                    return await asyncio.gather(*(_execute_single(tc) for tc in tool_calls))
                finally:
                    await event_queue.put(None)

            batch_task = asyncio.create_task(_run_batch())
            try:
                while True:
                    queued_ev = await event_queue.get()
                    if queued_ev is None:
                        break
                    yield queued_ev
                batch_results = await batch_task
            except asyncio.CancelledError:
                batch_task.cancel()
                raise

            for tc, res in batch_results:
                tool_msg = ChatMessage(role=Role.TOOL, tool_call_id=tc.id, content=res.content)
                messages.append(tool_msg)
                if on_message_generated is not None:
                    await on_message_generated(tool_msg)

        latency_ms = int((time.perf_counter() - turn_start) * 1000)
        cost = estimate_cost_usd(model, total_prompt_tokens, total_completion_tokens, is_local=is_local)
        yield AgentEvent(
            event="usage",
            data={
                "prompt_tokens": total_prompt_tokens,
                "completion_tokens": total_completion_tokens,
                "estimated_cost_usd": cost,
                "latency_ms": latency_ms,
            },
        )
        yield AgentEvent(
            event="done",
            data={"message_id": msg_id, "finish_reason": "max_iterations", "iterations": self.max_iterations},
        )
