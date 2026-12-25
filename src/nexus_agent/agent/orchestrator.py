from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import re
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nexus_agent.agent.context_manager import ContextManager
from nexus_agent.agent.hitl_manager import HITLManager
from nexus_agent.agent.policy_engine import PolicyEngine
from nexus_agent.agent.skill_manager import SkillManager
from nexus_agent.agent.snapshot_manager import SnapshotManager
from nexus_agent.agent.workspace_context import WorkspaceContextBuilder
from nexus_agent.domain.enums import (
    ApprovalMode,
    ApprovalStatus,
    PlanStepStatus,
    PolicyAction,
    Role,
    ToolExecStatus,
)
from nexus_agent.domain.interfaces import BaseLLMProvider, PluginHook
from nexus_agent.domain.schemas import AgentEvent, Attachment, ChatMessage, ModelParams, ToolCall, ToolResult
from nexus_agent.llm.pricing import estimate_cost_usd
from nexus_agent.mcp_hub.converter import split_namespaced_tool_name
from nexus_agent.mcp_hub.hub_manager import MCPHubManager

_SNAPSHOT_TOOL_OPS = {
    "workspace_fs__write_file": "write_file",
    "workspace_fs__edit_file": "edit_file",
    "workspace_fs__apply_patch": "apply_patch",
    "workspace_fs__delete_file": "delete_file",
}

_READONLY_SUBAGENT_SERVERS = ["workspace_fs", "git_tools", "local_sqlite_utils"]

_LOCAL_TOOL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "web_qa_playwright": (
        "캡쳐", "캡처", "스크린샷", "화면", "screenshot", "screen", "capture",
        "브라우저", "클릭", "qa", "페이지", "스냅샷",
    ),
    "weather_tools": ("날씨", "기온", "비", "눈", "weather", "예보", "강수", "미세먼지"),
    "git_tools": ("git", "커밋", "브랜치", "diff", "commit", "branch", "로그", "스테이징"),
    "code_exec": ("테스트", "실행", "명령", "린트", "pytest", "test", "lint", "command", "run", "빌드"),
    "web_tools": ("웹", "url", "http", "https", "검색", "크롤", "fetch", "링크", "사이트"),
    "local_sqlite_utils": ("sqlite", "sql", "시간", "해시", "json", "hash", "time", "db", "시각"),
    "workspace_fs": ("파일", "코드", "폴더", "디렉토리", "수정", "읽", "작성", "패치", "file", "code", "edit", "read", "write", "검색"),
}

_LOCAL_CORE_TOOLS = (
    "web_qa_playwright__capture_desktop_screen",
    "workspace_fs__list_dir",
    "workspace_fs__read_file",
    "workspace_fs__edit_file",
    "workspace_fs__write_file",
    "agent__load_skill",
)

_LOCAL_SKILL_KEYWORDS = (
    "skill", "스킬", "가이드", "체크리스트", "절차", "리뷰", "보안", "엔드포인트", "매뉴얼",
)


def _select_tools_for_local_llm(
    tools: list[dict[str, Any]],
    messages: list[ChatMessage],
    max_tools: int = 12,
) -> list[dict[str, Any]]:
    """로컬 소형 LLM의 컨텍스트 초과를 방지하기 위해 질문과 관련도 높은 도구만 선별하고 설명을 축약한다."""
    if len(tools) <= max_tools:
        return tools

    latest_user_text = ""
    for msg in reversed(messages):
        if msg.role == Role.USER and msg.content:
            latest_user_text = msg.content.lower()
            break

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, tool in enumerate(tools):
        fn = tool.get("function") or {}
        name = str(fn.get("name") or "")
        server_id = name.split("__", 1)[0] if "__" in name else ""
        score = 0
        for kw in _LOCAL_TOOL_KEYWORDS.get(server_id, ()):
            if kw in latest_user_text:
                score += 5
        if name == "web_qa_playwright__capture_desktop_screen" and any(
            kw in latest_user_text for kw in ("캡쳐", "캡처", "스크린샷", "화면", "screenshot", "capture")
        ):
            score += 20
        if name == "web_qa_playwright__qa_take_screenshot" and any(
            kw in latest_user_text for kw in ("캡쳐", "캡처", "스크린샷", "화면", "screenshot", "capture")
        ):
            score += 12
        if name in _LOCAL_CORE_TOOLS:
            score += 2
        if name == "agent__load_skill" and any(kw in latest_user_text for kw in _LOCAL_SKILL_KEYWORDS):
            score += 10
        if name == "agent__update_plan" and len(latest_user_text) > 30:
            score += 1
        scored.append((score, -idx, tool))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected: list[dict[str, Any]] = []
    for _, _, tool in scored[:max_tools]:
        fn = dict(tool.get("function") or {})
        desc = str(fn.get("description") or "")
        if len(desc) > 140:
            fn["description"] = desc[:137] + "..."
        selected.append({**tool, "function": fn})
    return selected


def _is_context_length_error(exc: Exception) -> bool:
    low = str(exc).lower()
    return any(tok in low for tok in ("context length", "maximum context", "too long", "prompt is longer"))


_SCREENSHOT_URL_RE = re.compile(r"/api/v1/workspace/screenshots/([A-Za-z0-9._-]+)")
_MAX_VISION_IMAGE_BYTES = 8 * 1024 * 1024


def _extract_screenshot_attachments(
    batch_results: list[tuple[ToolCall, ToolResult]],
    workspace_root: Path | None,
) -> list[Attachment]:
    """성공한 도구 결과에 포함된 캡쳐 이미지 경로를 읽어 base64 Attachment 목록으로 변환한다."""
    if workspace_root is None:
        return []
    sdir = (workspace_root.resolve() / "qa_screenshots").resolve()
    seen: set[str] = set()
    attachments: list[Attachment] = []
    for _tc, res in batch_results:
        if res.is_error or not res.content:
            continue
        for fname in _SCREENSHOT_URL_RE.findall(res.content):
            if fname in seen or ".." in fname or "/" in fname or "\\" in fname:
                continue
            target = (sdir / fname).resolve()
            if not target.is_relative_to(sdir) or not target.is_file():
                continue
            try:
                if target.stat().st_size > _MAX_VISION_IMAGE_BYTES:
                    continue
                raw = target.read_bytes()
            except OSError:
                continue
            mime, _ = mimetypes.guess_type(target.name)
            if not mime or not mime.startswith("image/"):
                mime = "image/png"
            attachments.append(
                Attachment(
                    filename=target.name,
                    mime_type=mime,
                    content_base64=base64.b64encode(raw).decode("ascii"),
                )
            )
            seen.add(fname)
    return attachments


def _is_vision_unsupported_error(exc: Exception) -> bool:
    low = str(exc).lower()
    return any(
        tok in low
        for tok in (
            "does not support image",
            "not support vision",
            "image input",
            "multimodal",
            "vision not supported",
            "cannot read image",
            "unknown field \"images\"",
        )
    )


def _strip_image_attachments(messages: list[ChatMessage]) -> tuple[list[ChatMessage], bool]:
    changed = False
    out: list[ChatMessage] = []
    for m in messages:
        kept = [a for a in m.attachments if not (a.content_base64 and a.mime_type.startswith("image/"))]
        if len(kept) != len(m.attachments):
            changed = True
            out.append(m.model_copy(update={"attachments": kept}))
        else:
            out.append(m)
    return out, changed

_UPDATE_PLAN_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "agent__update_plan",
        "description": "다단계 코딩 작업의 구조화 태스크 플랜을 생성하거나 단계 상태를 갱신한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "전체 작업 목표 요약"},
                "steps": {
                    "type": "array",
                    "description": "정렬된 작업 단계 목록",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "title": {"type": "string"},
                            "status": {
                                "type": "string",
                                "enum": ["pending", "in_progress", "completed", "failed", "skipped"],
                            },
                        },
                        "required": ["title", "status"],
                    },
                },
            },
            "required": ["steps"],
        },
    },
}

_DELEGATE_SUBTASK_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "agent__delegate_subtask",
        "description": "읽기 전용 탐색/분석 서브에이전트에게 독립 조사를 위임하고 요약 결과를 받는다.",
        "parameters": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "서브에이전트에게 맡길 구체적 조사 작업"},
                "focus": {
                    "type": "string",
                    "description": "조사 관점(예: explore, architecture, tests, git)",
                    "default": "explore",
                },
            },
            "required": ["task"],
        },
    },
}


_LOAD_SKILL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "agent__load_skill",
        "description": "작업과 관련된 Skill(SKILL.md)의 전체 지침과 참고 문서를 필요할 때만 온디맨드로 로드한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "skill_name": {"type": "string", "description": "로드할 Skill 이름 (slug)"},
                "include_files": {
                    "type": "boolean",
                    "description": "scripts/references/resources 하위 텍스트 파일 내용 일부를 함께 로드할지 여부",
                    "default": False,
                },
            },
            "required": ["skill_name"],
        },
    },
}


class AgentOrchestrator:
    """ReAct 루프, 병렬 MCP 도구 호출, 가상 Codex 도구, 스냅샷/Diff, HITL 승인 및 LoopGuard 오케스트레이터."""

    def __init__(
        self,
        llm_registry: Any,
        mcp_hub: MCPHubManager,
        policy_engine: PolicyEngine,
        hitl_manager: HITLManager,
        context_manager: ContextManager,
        hooks: list[PluginHook] | None = None,
        max_iterations: int = 12,
        snapshot_manager: SnapshotManager | None = None,
        workspace_context_builder: WorkspaceContextBuilder | None = None,
        skill_manager: SkillManager | None = None,
    ) -> None:
        self.llm_registry = llm_registry
        self.mcp_hub = mcp_hub
        self.policy_engine = policy_engine
        self.hitl_manager = hitl_manager
        self.context_manager = context_manager
        self.hooks = hooks or []
        self.max_iterations = max_iterations
        self.snapshot_manager = snapshot_manager
        self.workspace_context_builder = workspace_context_builder
        self.skill_manager = skill_manager

    def _resolve_workspace_root(self) -> Path | None:
        if self.snapshot_manager is not None:
            return self.snapshot_manager.workspace_root
        return getattr(self.mcp_hub, "workspace_root", None)

    @staticmethod
    def _normalize_plan(args: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
        goal = str(args.get("goal") or "").strip()
        raw_steps = args.get("steps") or []
        valid_statuses = {s.value for s in PlanStepStatus}
        steps: list[dict[str, str]] = []
        for idx, item in enumerate(raw_steps, start=1):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            status = str(item.get("status") or PlanStepStatus.PENDING.value).strip().lower()
            if status not in valid_statuses:
                status = PlanStepStatus.PENDING.value
            step_id = str(item.get("id") or f"s{idx}").strip()
            steps.append({"id": step_id, "title": title, "status": status})
        return goal, steps

    @staticmethod
    def _format_plan_summary(goal: str, steps: list[dict[str, str]], modified_files: list[str]) -> str | None:
        parts: list[str] = []
        if goal:
            parts.append(f"Goal: {goal}")
        if steps:
            lines = [f"- [{s['status']}] {s['id']}: {s['title']}" for s in steps]
            parts.append("Plan:\n" + "\n".join(lines))
        if modified_files:
            parts.append("Modified files: " + ", ".join(dict.fromkeys(modified_files)))
        return "\n".join(parts) if parts else None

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
        approval_mode: ApprovalMode | str = ApprovalMode.SUGGEST,
        enable_codex_tools: bool = True,
        max_iterations_override: int | None = None,
        on_tool_record: Any = None,
        on_approval_record: Any = None,
        on_message_generated: Any = None,
        on_plan_update: Any = None,
        on_file_diff: Any = None,
        subagent_depth: int = 0,
    ) -> AsyncIterator[AgentEvent]:
        msg_id = message_id or f"msg_{uuid.uuid4().hex[:12]}"
        t_id = trace_id or f"tr_{uuid.uuid4().hex[:10]}"
        effective_max_iter = max_iterations_override if max_iterations_override is not None else self.max_iterations
        mode = approval_mode if isinstance(approval_mode, ApprovalMode) else ApprovalMode(str(approval_mode or "suggest"))

        tools = list(self.mcp_hub.get_llm_tools(allowed_servers))
        if enable_codex_tools:
            if subagent_depth == 0:
                tools.append(_UPDATE_PLAN_SCHEMA)
                tools.append(_DELEGATE_SUBTASK_SCHEMA)
                if self.skill_manager is not None:
                    ws_root_for_tools = self._resolve_workspace_root()
                    if ws_root_for_tools is not None and self.skill_manager.list_skills(ws_root_for_tools, include_disabled=False):
                        tools.append(_LOAD_SKILL_SCHEMA)
        messages = list(history)

        yield AgentEvent(
            event="message_start",
            data={
                "message_id": msg_id,
                "conversation_id": conversation_id,
                "trace_id": t_id,
                "model": model,
                "provider_id": provider_id,
                "approval_mode": mode.value,
            },
        )

        total_prompt_tokens = 0
        total_completion_tokens = 0
        turn_start = time.perf_counter()
        active_plan_goal = ""
        active_plan_steps: list[dict[str, str]] = []
        modified_files: list[str] = []
        last_failed_sig: str | None = None
        consecutive_same_failures = 0

        for iteration in range(1, effective_max_iter + 1):
            pinned = self._format_plan_summary(active_plan_goal, active_plan_steps, modified_files)
            messages = await self.context_manager.fit_window(messages, model, pinned_summary=pinned)
            ctx = {"conversation_id": conversation_id, "iteration": iteration, "trace_id": t_id}
            for hook in self.hooks:
                messages = await hook.before_llm_call(ctx, messages)

            text_buf: list[str] = []
            thinking_buf: list[str] = []
            tool_calls: list[ToolCall] = []

            effective_tools = _select_tools_for_local_llm(tools, messages) if (is_local and tools) else tools

            try:
                async for chunk in provider.stream_chat(
                    messages,
                    model=model,
                    params=params,
                    tools=effective_tools or None,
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
                # 비전 미지원 모델일 경우 이미지 첨부를 제거하고 안내 문구와 함께 1회 자동 재시도
                if _is_vision_unsupported_error(exc) and not text_buf and not thinking_buf and not tool_calls:
                    stripped_msgs, had_images = _strip_image_attachments(messages)
                    if had_images:
                        retry_msgs = [
                            *stripped_msgs,
                            ChatMessage(
                                role=Role.USER,
                                content="[안내] 현재 선택된 모델은 이미지 입력(Vision)을 지원하지 않습니다. 이미지 없이 캡쳐 완료 여부와 파일 경로, 그리고 비전 지원 모델(예: gpt-4o, gemini-2.5-flash, claude-sonnet-4, llava/gemma3)로 전환하면 화면 내용을 분석할 수 있음을 안내해 주세요.",
                            ),
                        ]
                        try:
                            async for chunk in provider.stream_chat(
                                retry_msgs,
                                model=model,
                                params=params,
                                tools=effective_tools or None,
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
                            exc = None  # type: ignore[assignment]
                        except asyncio.CancelledError:
                            raise
                        except Exception as vision_retry_exc:
                            exc = vision_retry_exc
                # 컨텍스트 초과 시 출력 시작 전이라면 축약된 메시지 + 핵심 도구 6개로 1회 자동 재시도
                if exc is not None and _is_context_length_error(exc) and not text_buf and not thinking_buf and not tool_calls:
                    sys_only = [m for m in messages if m.role == Role.SYSTEM][:1]
                    tail_only = [m for m in messages if m.role != Role.SYSTEM][-4:]
                    retry_msgs = [*sys_only, *tail_only]
                    retry_tools = _select_tools_for_local_llm(tools, retry_msgs, max_tools=6) if tools else None
                    try:
                        async for chunk in provider.stream_chat(
                            retry_msgs,
                            model=model,
                            params=params,
                            tools=retry_tools or None,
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
                        exc = None  # type: ignore[assignment]
                    except asyncio.CancelledError:
                        raise
                    except Exception as retry_exc:
                        exc = retry_exc
                if exc is not None:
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
                nonlocal active_plan_goal, active_plan_steps
                for hook in self.hooks:
                    tc = await hook.before_tool_call(ctx, tc)

                # 가상 도구 1: agent__update_plan
                if tc.name == "agent__update_plan":
                    goal, steps = self._normalize_plan(tc.arguments)
                    active_plan_goal = goal or active_plan_goal
                    active_plan_steps = steps
                    updated_at = datetime.now(timezone.utc).isoformat()
                    plan_payload = {
                        "conversation_id": conversation_id,
                        "goal": active_plan_goal,
                        "steps": steps,
                        "updated_at": updated_at,
                    }
                    if on_plan_update is not None:
                        await on_plan_update(plan_payload)
                    await event_queue.put(AgentEvent(event="plan_update", data=plan_payload))
                    res = ToolResult(
                        tool_call_id=tc.id,
                        name=tc.name,
                        is_error=False,
                        content=json.dumps({"updated": True, "step_count": len(steps), "steps": steps}, ensure_ascii=False),
                    )
                    return tc, res

                # 가상 도구 2: agent__delegate_subtask (읽기 전용 탐색 서브에이전트)
                if tc.name == "agent__delegate_subtask":
                    sub_id = f"sub_{uuid.uuid4().hex[:10]}"
                    task_text = str(tc.arguments.get("task") or "").strip()
                    focus = str(tc.arguments.get("focus") or "explore").strip()
                    if subagent_depth >= 1:
                        return tc, ToolResult(
                            tool_call_id=tc.id,
                            name=tc.name,
                            is_error=True,
                            content="SubagentRecursionError: Nested subagent delegation is not allowed.",
                        )
                    await event_queue.put(
                        AgentEvent(
                            event="subagent_start",
                            data={
                                "subagent_id": sub_id,
                                "task": task_text,
                                "focus": focus,
                                "depth": subagent_depth + 1,
                            },
                        )
                    )
                    sub_history = [
                        ChatMessage(
                            role=Role.SYSTEM,
                            content=(
                                f"당신은 읽기 전용 탐색 서브에이전트입니다(focus={focus}). "
                                "파일을 수정하거나 명령을 실행하지 말고 필요한 정보를 신속히 조사해 간결한 요약을 반환하세요."
                            ),
                        ),
                        ChatMessage(role=Role.USER, content=task_text),
                    ]
                    sub_text_parts: list[str] = []
                    sub_error = False
                    sub_iters = 0
                    try:
                        async for sub_ev in self.run_turn(
                            conversation_id=conversation_id,
                            history=sub_history,
                            provider=provider,
                            provider_id=provider_id,
                            model=model,
                            params=params,
                            is_local=is_local,
                            allowed_servers=_READONLY_SUBAGENT_SERVERS,
                            trace_id=t_id,
                            auto_approve_headless=True,
                            approval_mode=ApprovalMode.SUGGEST,
                            enable_codex_tools=False,
                            max_iterations_override=6,
                            subagent_depth=subagent_depth + 1,
                        ):
                            if sub_ev.event == "text_delta":
                                sub_text_parts.append(sub_ev.data.get("delta", ""))
                            elif sub_ev.event == "error":
                                sub_error = True
                                sub_text_parts.append(f"[Error] {sub_ev.data.get('message', '')}")
                            elif sub_ev.event == "done":
                                sub_iters = int(sub_ev.data.get("iterations", 0))
                    except Exception as exc:
                        sub_error = True
                        sub_text_parts.append(f"SubagentError: {exc}")

                    summary = "".join(sub_text_parts).strip() or "(no summary returned)"
                    await event_queue.put(
                        AgentEvent(
                            event="subagent_result",
                            data={
                                "subagent_id": sub_id,
                                "summary": summary[:4000],
                                "is_error": sub_error,
                                "iterations": sub_iters,
                            },
                        )
                    )
                    return tc, ToolResult(
                        tool_call_id=tc.id,
                        name=tc.name,
                        is_error=sub_error,
                        content=summary,
                    )

                # 가상 도구 3: agent__load_skill (Progressive Disclosure 온디맨드 Skill 로더)
                if tc.name == "agent__load_skill":
                    if self.skill_manager is None:
                        return tc, ToolResult(
                            tool_call_id=tc.id,
                            name=tc.name,
                            is_error=True,
                            content="SkillLoadError: SkillManager is not configured.",
                        )
                    ws_root_skill = self._resolve_workspace_root()
                    if ws_root_skill is None:
                        return tc, ToolResult(
                            tool_call_id=tc.id,
                            name=tc.name,
                            is_error=True,
                            content="SkillLoadError: Active workspace root is unavailable.",
                        )
                    skill_name = str(tc.arguments.get("skill_name") or "").strip()
                    include_files = bool(tc.arguments.get("include_files", False))
                    try:
                        loaded = self.skill_manager.load_skill_for_agent(
                            skill_name,
                            ws_root_skill,
                            include_files=include_files,
                        )
                    except ValueError as exc:
                        return tc, ToolResult(
                            tool_call_id=tc.id,
                            name=tc.name,
                            is_error=True,
                            content=f"SkillLoadError: {exc}",
                        )

                    await event_queue.put(
                        AgentEvent(
                            event="skill_loaded",
                            data={
                                "skill_name": loaded["name"],
                                "scope": loaded["scope"],
                                "description": loaded["description"],
                                "char_count": loaded["char_count"],
                                "companion_files": loaded["companion_files"],
                                "source": "agent",
                            },
                        )
                    )
                    parts = [
                        f"[Loaded Skill: {loaded['name']} ({loaded['scope']})]",
                        loaded["body"],
                    ]
                    if loaded["companion_contents"]:
                        parts.append("\n[Companion Files]")
                        for rel_path, file_text in loaded["companion_contents"].items():
                            parts.append(f"\n--- {rel_path} ---\n{file_text}")
                    return tc, ToolResult(
                        tool_call_id=tc.id,
                        name=tc.name,
                        is_error=False,
                        content="\n".join(parts),
                    )

                server_id, orig_tool = split_namespaced_tool_name(tc.name)
                tex_id = f"tex_{uuid.uuid4().hex[:12]}"
                policy, deny_reason = self.policy_engine.evaluate(
                    conversation_id, tc.name, tc.arguments, approval_mode=mode
                )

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

                    diff_preview = (
                        self.snapshot_manager.build_preview_diff(tc.name, pending_req.requested_args)
                        if self.snapshot_manager is not None
                        else None
                    )
                    approval_ev_data: dict[str, Any] = {
                        "approval_id": pending_req.id,
                        "tool_execution_id": tex_id,
                        "namespaced_tool": tc.name,
                        "arguments": pending_req.requested_args,
                        "expires_in_seconds": self.hitl_manager.timeout_seconds,
                    }
                    if diff_preview:
                        approval_ev_data["diff_preview"] = diff_preview

                    await event_queue.put(AgentEvent(event="approval_required", data=approval_ev_data))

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

                # 파일 변경 전 스냅샷 캡처
                snap_op = _SNAPSHOT_TOOL_OPS.get(tc.name)
                snap_rel_path = final_args.get("rel_path") if snap_op else None
                before_state: dict[str, Any] | None = None
                if self.snapshot_manager is not None and snap_op and isinstance(snap_rel_path, str):
                    before_state = self.snapshot_manager.capture_before(snap_rel_path)

                if on_tool_record is not None:
                    await on_tool_record("status", {"id": tex_id, "status": ToolExecStatus.RUNNING.value})

                res = await self.mcp_hub.call_tool(tc.id, tc.name, final_args)
                for hook in self.hooks:
                    new_content = await hook.after_tool_call(ctx, tc, res.content)
                    res = res.model_copy(update={"content": new_content})

                # 파일 변경 성공 시 스냅샷 + Unified Diff 이벤트 발행
                if (
                    not res.is_error
                    and self.snapshot_manager is not None
                    and snap_op
                    and isinstance(snap_rel_path, str)
                    and before_state is not None
                ):
                    try:
                        snap_record = self.snapshot_manager.build_snapshot_record(
                            conversation_id=conversation_id,
                            tool_execution_id=tex_id,
                            operation=snap_op,
                            rel_path=snap_rel_path,
                            before_state=before_state,
                        )
                        modified_files.append(snap_rel_path)
                        if on_file_diff is not None:
                            await on_file_diff(snap_record)
                        await event_queue.put(
                            AgentEvent(
                                event="file_diff",
                                data={
                                    "snapshot_id": snap_record["id"],
                                    "rel_path": snap_record["rel_path"],
                                    "operation": snap_record["operation"],
                                    "unified_diff": snap_record["unified_diff"],
                                    "additions": snap_record["additions"],
                                    "deletions": snap_record["deletions"],
                                    "is_rolled_back": False,
                                },
                            )
                        )
                    except Exception:
                        pass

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
                content = res.content
                if res.is_error:
                    sig = f"{tc.name}:{json.dumps(tc.arguments, sort_keys=True, ensure_ascii=False)}"
                    if sig == last_failed_sig:
                        consecutive_same_failures += 1
                    else:
                        last_failed_sig = sig
                        consecutive_same_failures = 1
                    if consecutive_same_failures >= 3:
                        content += (
                            "\n\n[LoopGuard Warning] 동일한 도구 호출이 3회 연속 실패했습니다. "
                            "같은 인자로 재시도하지 말고, 대상 파일을 다시 읽거나 다른 접근 방식을 사용하거나 사용자에게 상황을 보고하세요."
                        )
                else:
                    last_failed_sig = None
                    consecutive_same_failures = 0

                tool_msg = ChatMessage(role=Role.TOOL, tool_call_id=tc.id, content=content)
                messages.append(tool_msg)
                if on_message_generated is not None:
                    await on_message_generated(tool_msg)

            # 방금 실행된 도구 결과에 캡쳐 이미지가 있으면 Vision 분석용 멀티모달 user 메시지 임시 주입 (DB 미저장)
            ws_root = (
                self.snapshot_manager.workspace_root
                if self.snapshot_manager is not None
                else getattr(self.mcp_hub, "workspace_root", None)
            )
            vision_atts = _extract_screenshot_attachments(batch_results, ws_root)
            if vision_atts and subagent_depth == 0:
                names_str = ", ".join(a.filename for a in vision_atts)
                md_refs = " ".join(f"![{a.filename}](/api/v1/workspace/screenshots/{a.filename})" for a in vision_atts)
                messages.append(
                    ChatMessage(
                        role=Role.USER,
                        content=(
                            f"[자동 첨부된 캡쳐 화면: {names_str}] "
                            "방금 캡쳐된 이미지를 직접 시각적으로 분석하여 어떤 화면인지(주요 UI 요소, 보이는 텍스트, 구성, 현재 상태 등) "
                            f"한국어로 상세히 설명해 주세요. 답변에 캡쳐 이미지 마크다운({md_refs})도 함께 포함해 주세요."
                        ),
                        attachments=vision_atts,
                    )
                )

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
            data={"message_id": msg_id, "finish_reason": "max_iterations", "iterations": effective_max_iter},
        )
