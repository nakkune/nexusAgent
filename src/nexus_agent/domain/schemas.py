from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from nexus_agent.domain.enums import (
    ApprovalMode,
    ApprovalStatus,
    PlanStepStatus,
    PolicyAction,
    ProviderType,
    Role,
    TransportType,
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ToolCall(BaseModel):
    id: str
    name: str  # namespaced: "{server_id}__{tool_name}"
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    tool_call_id: str
    name: str
    content: str
    is_error: bool = False
    duration_ms: int = 0
    raw_payload: Any | None = None


class Attachment(BaseModel):
    filename: str
    mime_type: str
    content_base64: str | None = None
    extracted_text: str | None = None


class ChatMessage(BaseModel):
    role: Role
    content: str = ""
    thinking_content: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None
    attachments: list[Attachment] = Field(default_factory=list)


class ModelParams(BaseModel):
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=4096, ge=1, le=200000)
    top_p: float = Field(default=1.0, ge=0.0, le=1.0)
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    extra_body: dict[str, Any] = Field(default_factory=dict)


class LLMProviderConfig(BaseModel):
    id: str
    name: str
    provider_type: ProviderType = ProviderType.OPENAI_COMPAT
    base_url: str | None = None
    api_key: str | None = None
    is_local: bool = False
    timeout_seconds: int = Field(default=240, ge=10, le=1800)
    extra_params: dict[str, Any] = Field(default_factory=dict)
    available_models: list[str] = Field(default_factory=list)
    model_capabilities: dict[str, Any] = Field(default_factory=dict)
    is_default: bool = False
    is_enabled: bool = True


class MCPServerConfig(BaseModel):
    id: str
    display_name: str
    transport: TransportType = TransportType.STDIO
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    is_builtin: bool = False
    is_enabled: bool = True
    default_policy: PolicyAction = PolicyAction.REQUIRE_APPROVAL
    tool_policies: dict[str, PolicyAction] = Field(default_factory=dict)
    timeout_seconds: int = 30


class AgentEvent(BaseModel):
    """SSE 스트림으로 전송되는 표준 이벤트 엔벨로프."""

    event: Literal[
        "message_start",
        "thinking_delta",
        "text_delta",
        "tool_call_start",
        "approval_required",
        "approval_resolved",
        "tool_call_result",
        "plan_update",
        "file_diff",
        "subagent_start",
        "subagent_result",
        "skill_loaded",
        "usage",
        "error",
        "done",
    ]
    data: dict[str, Any]
    timestamp: datetime = Field(default_factory=utc_now)


class PlanStep(BaseModel):
    id: str
    title: str
    status: PlanStepStatus = PlanStepStatus.PENDING


class TaskPlanSchema(BaseModel):
    conversation_id: str
    goal: str = ""
    steps: list[PlanStep] = Field(default_factory=list)
    updated_at: datetime | None = None


class FileSnapshotSchema(BaseModel):
    id: str
    conversation_id: str
    tool_execution_id: str | None = None
    rel_path: str
    operation: str
    existed_before: bool = False
    unified_diff: str = ""
    additions: int = 0
    deletions: int = 0
    is_rolled_back: bool = False
    created_at: datetime | None = None


class RollbackResponse(BaseModel):
    snapshot_id: str
    rel_path: str
    restored: bool
    action: str
    is_rolled_back: bool = True


class ConversationCreate(BaseModel):
    title: str | None = None
    preset_id: str | None = "general_assistant"
    provider_id: str | None = None
    model_name: str | None = None
    model_params: ModelParams = Field(default_factory=ModelParams)
    approval_mode: ApprovalMode = ApprovalMode.SUGGEST
    workspace_path: str | None = None


class ConversationUpdate(BaseModel):
    title: str | None = None
    preset_id: str | None = None
    provider_id: str | None = None
    model_name: str | None = None
    model_params: ModelParams | None = None
    approval_mode: ApprovalMode | None = None
    workspace_path: str | None = None
    is_pinned: bool | None = None
    is_archived: bool | None = None


class ModelOverride(BaseModel):
    provider_id: str | None = None
    model_name: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    top_p: float | None = None
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    extra_body: dict[str, Any] | None = None


class ResourceRef(BaseModel):
    server_id: str
    uri: str


class SendMessageRequest(BaseModel):
    content: str = Field(..., min_length=1)
    model_override: ModelOverride | None = None
    enabled_mcp_servers: list[str] | None = None
    approval_mode: ApprovalMode | None = None
    attached_resources: list[ResourceRef] = Field(default_factory=list)
    attachments: list[Attachment] = Field(default_factory=list)
    selected_skills: list[str] = Field(default_factory=list)


class EditMessageRequest(BaseModel):
    content: str = Field(..., min_length=1)
    model_override: ModelOverride | None = None
    enabled_mcp_servers: list[str] | None = None
    approval_mode: ApprovalMode | None = None
    selected_skills: list[str] = Field(default_factory=list)


class SkillSaveRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    body: str = Field(default="")
    scope: Literal["workspace", "global"] = "workspace"
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["approved_once", "approved_session", "edited", "rejected"]
    modified_arguments: dict[str, Any] | None = None
    reason: str | None = None


class ApprovalDecisionResponse(BaseModel):
    approval_id: str
    status: ApprovalStatus
    resolved_at: datetime


class ProviderCreateRequest(BaseModel):
    id: str | None = None
    name: str
    provider_type: ProviderType = ProviderType.OPENAI_COMPAT
    base_url: str | None = None
    api_key: str | None = None
    is_local: bool = False
    timeout_seconds: int = Field(default=240, ge=10, le=1800)
    extra_params: dict[str, Any] = Field(default_factory=dict)
    available_models: list[str] = Field(default_factory=list)
    is_default: bool = False
    is_enabled: bool = True


class ProviderUpdateRequest(BaseModel):
    name: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    is_local: bool | None = None
    timeout_seconds: int | None = None
    extra_params: dict[str, Any] | None = None
    available_models: list[str] | None = None
    is_default: bool | None = None
    is_enabled: bool | None = None


class MCPServerCreateRequest(BaseModel):
    id: str
    display_name: str
    transport: TransportType = TransportType.STDIO
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    is_enabled: bool = True
    default_policy: PolicyAction = PolicyAction.REQUIRE_APPROVAL
    tool_policies: dict[str, PolicyAction] = Field(default_factory=dict)
    timeout_seconds: int = 30


class MCPServerUpdateRequest(BaseModel):
    display_name: str | None = None
    is_enabled: bool | None = None
    default_policy: PolicyAction | None = None
    tool_policies: dict[str, PolicyAction] | None = None
    timeout_seconds: int | None = None


class ToolExecuteRequest(BaseModel):
    namespaced_tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class PresetCreateRequest(BaseModel):
    id: str
    name: str
    description: str = ""
    system_prompt: str = ""
    default_provider_id: str | None = None
    default_model: str | None = None
    model_params: ModelParams = Field(default_factory=ModelParams)
    allowed_mcp_servers: list[str] | None = None
