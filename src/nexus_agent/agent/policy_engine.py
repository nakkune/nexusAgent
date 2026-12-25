from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from nexus_agent.domain.enums import ApprovalMode, PolicyAction
from nexus_agent.mcp_hub.converter import split_namespaced_tool_name

_WORKSPACE_EDIT_TOOLS = {
    "workspace_fs__write_file",
    "workspace_fs__edit_file",
    "workspace_fs__apply_patch",
    "workspace_fs__delete_file",
    "workspace_fs__move_file",
}
_VIRTUAL_AGENT_TOOLS = {
    "agent__update_plan",
    "agent__delegate_subtask",
    "agent__load_skill",
}
_CHAINING_RE = re.compile(r"[;&|><`]|\$\(")


class PolicyEngine:
    """3단계 도구 실행 정책 엔진 (인자 패턴 -> 모드/세션 -> 도구별 -> 서버별 -> 전역 기본값)."""

    def __init__(self, policy_file: Path | None = None) -> None:
        self.global_default = PolicyAction.REQUIRE_APPROVAL
        self.deny_patterns: list[tuple[re.Pattern[str], str]] = []
        self.read_only_hints: list[str] = []
        self.safe_command_prefixes: list[str] = []
        self._server_defaults: dict[str, PolicyAction] = {}
        self._tool_overrides: dict[str, PolicyAction] = {}
        self._session_allow: dict[str, set[str]] = {}  # conversation_id -> {namespaced_tool}

        if policy_file and policy_file.exists():
            self._load_policy_file(policy_file)

    def _load_policy_file(self, policy_file: Path) -> None:
        raw = yaml.safe_load(policy_file.read_text(encoding="utf-8")) or {}
        if "global_default_policy" in raw:
            self.global_default = PolicyAction(raw["global_default_policy"])
        for item in raw.get("deny_argument_patterns", []):
            pat = item.get("pattern")
            reason = item.get("reason", "Security policy blocked argument pattern.")
            if pat:
                self.deny_patterns.append((re.compile(pat, re.IGNORECASE), reason))
        self.read_only_hints = list(raw.get("read_only_tool_hints", []))
        self.safe_command_prefixes = [str(p).strip().lower() for p in raw.get("safe_command_prefixes", []) if str(p).strip()]

    def register_server_policy(
        self,
        server_id: str,
        default_policy: PolicyAction,
        tool_policies: dict[str, PolicyAction] | None = None,
    ) -> None:
        self._server_defaults[server_id] = default_policy
        prefix = f"{server_id}__"
        self._tool_overrides = {k: v for k, v in self._tool_overrides.items() if not k.startswith(prefix)}
        for tool_name, action in (tool_policies or {}).items():
            ns = tool_name if "__" in tool_name else f"{server_id}__{tool_name}"
            self._tool_overrides[ns] = action

    def allow_for_session(self, conversation_id: str, namespaced_tool: str) -> None:
        self._session_allow.setdefault(conversation_id, set()).add(namespaced_tool)

    def clear_session(self, conversation_id: str) -> None:
        self._session_allow.pop(conversation_id, None)

    def _is_safe_command(self, command: str) -> bool:
        cmd = (command or "").strip()
        if not cmd or _CHAINING_RE.search(cmd):
            return False
        low = cmd.lower()
        return any(low == prefix or low.startswith(prefix + " ") for prefix in self.safe_command_prefixes)

    def evaluate(
        self,
        conversation_id: str,
        namespaced_tool: str,
        arguments: dict[str, Any],
        approval_mode: ApprovalMode | str = ApprovalMode.SUGGEST,
    ) -> tuple[PolicyAction, str | None]:
        # 0순위: 오케스트레이터 내장 가상 도구
        if namespaced_tool in _VIRTUAL_AGENT_TOOLS:
            return PolicyAction.AUTO_ALLOW, None

        # 1순위: 인자 패턴 검사 (모든 모드에서 항상 DENY)
        serialized_args = json.dumps(arguments, ensure_ascii=False)
        for val in self._iter_strings(arguments):
            for regex, reason in self.deny_patterns:
                if regex.search(val):
                    return PolicyAction.DENY, reason
        for regex, reason in self.deny_patterns:
            if regex.search(serialized_args):
                return PolicyAction.DENY, reason

        # 세션 허용 캐시 확인
        if namespaced_tool in self._session_allow.get(conversation_id, set()):
            return PolicyAction.AUTO_ALLOW, None

        mode = approval_mode if isinstance(approval_mode, ApprovalMode) else ApprovalMode(str(approval_mode or "suggest"))
        server_id, tool_name = split_namespaced_tool_name(namespaced_tool)

        # 자율성 모드별 오버라이드
        if mode == ApprovalMode.FULL_AUTO:
            if namespaced_tool in _WORKSPACE_EDIT_TOOLS:
                return PolicyAction.AUTO_ALLOW, None
            if server_id == "code_exec" or namespaced_tool == "git_tools__git_create_branch":
                return PolicyAction.AUTO_ALLOW, None
            if namespaced_tool == "git_tools__git_stage_and_commit":
                return PolicyAction.REQUIRE_APPROVAL, None
        elif mode == ApprovalMode.AUTO_EDIT:
            if namespaced_tool in _WORKSPACE_EDIT_TOOLS:
                return PolicyAction.AUTO_ALLOW, None
            if namespaced_tool == "code_exec__run_command":
                if self._is_safe_command(str(arguments.get("command", ""))):
                    return PolicyAction.AUTO_ALLOW, None
                return PolicyAction.REQUIRE_APPROVAL, None

        # 2순위: 도구별 명시 정책
        if namespaced_tool in self._tool_overrides:
            return self._tool_overrides[namespaced_tool], None

        # 3순위: 서버 기본 정책
        if server_id in self._server_defaults:
            return self._server_defaults[server_id], None

        # 4순위: 읽기 전용 힌트 또는 전역 기본 정책
        if any(tool_name.startswith(h) for h in self.read_only_hints):
            return PolicyAction.AUTO_ALLOW, None
        return self.global_default, None

    @classmethod
    def _iter_strings(cls, value: Any) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            out: list[str] = []
            for v in value.values():
                out.extend(cls._iter_strings(v))
            return out
        if isinstance(value, list):
            out = []
            for v in value:
                out.extend(cls._iter_strings(v))
            return out
        return []
