from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class AgentPresetORM(Base):
    __tablename__ = "agent_presets"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    default_provider_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    default_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    model_params: Mapped[dict] = mapped_column(JSON, default=dict)
    allowed_mcp_servers: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class LLMProviderORM(Base):
    __tablename__ = "llm_providers"

    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    provider_type: Mapped[str] = mapped_column(String(50), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    encrypted_api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    available_models: Mapped[list] = mapped_column(JSON, default=list)
    model_capabilities: Mapped[dict] = mapped_column(JSON, default=dict)
    extra_params: Mapped[dict] = mapped_column(JSON, default=dict)
    is_local: Mapped[bool] = mapped_column(Boolean, default=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=240)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class MCPServerORM(Base):
    __tablename__ = "mcp_servers"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    transport: Mapped[str] = mapped_column(String(50), nullable=False)
    connection_config: Mapped[dict] = mapped_column(JSON, default=dict)
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    default_policy: Mapped[str] = mapped_column(String(50), default="REQUIRE_APPROVAL")
    tool_policies: Mapped[dict] = mapped_column(JSON, default=dict)
    health_status: Mapped[str] = mapped_column(String(50), default="disconnected")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ConversationORM(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        Index("idx_conv_updated", "is_archived", "is_pinned", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=new_uuid)
    title: Mapped[str] = mapped_column(String(300), default="New Chat")
    preset_id: Mapped[str | None] = mapped_column(
        String(100), ForeignKey("agent_presets.id", ondelete="SET NULL"), nullable=True
    )
    provider_id: Mapped[str | None] = mapped_column(
        String(100), ForeignKey("llm_providers.id", ondelete="SET NULL"), nullable=True
    )
    model_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    model_params: Mapped[dict] = mapped_column(JSON, default=dict)
    approval_mode: Mapped[str] = mapped_column(String(30), default="suggest")
    workspace_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    messages: Mapped[list[MessageORM]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="MessageORM.created_at"
    )
    tool_executions: Mapped[list[ToolExecutionORM]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    task_plan: Mapped[TaskPlanORM | None] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", uselist=False
    )
    file_snapshots: Mapped[list[FileSnapshotORM]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="FileSnapshotORM.created_at"
    )


class MessageORM(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("idx_msg_conv_created", "conversation_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(100), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    content: Mapped[str] = mapped_column(Text, default="")
    thinking_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    tool_calls: Mapped[list] = mapped_column(JSON, default=list)
    tool_call_id: Mapped[str | None] = mapped_column(String(150), nullable=True)
    attachments: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(30), default="completed")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    conversation: Mapped[ConversationORM] = relationship(back_populates="messages")


class ToolExecutionORM(Base):
    __tablename__ = "tool_executions"
    __table_args__ = (
        Index("idx_tool_exec_conv", "conversation_id", "created_at"),
        Index("idx_tool_exec_server", "mcp_server_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(100), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str | None] = mapped_column(
        String(100), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True
    )
    mcp_server_id: Mapped[str] = mapped_column(String(100), nullable=False)
    tool_call_id: Mapped[str] = mapped_column(String(150), nullable=False)
    namespaced_tool: Mapped[str] = mapped_column(String(250), nullable=False)
    arguments: Mapped[dict] = mapped_column(JSON, default=dict)
    result_payload: Mapped[dict | list | str | None] = mapped_column(JSON, nullable=True)
    is_error: Mapped[bool] = mapped_column(Boolean, default=False)
    policy_applied: Mapped[str] = mapped_column(String(50), default="AUTO_ALLOW")
    status: Mapped[str] = mapped_column(String(50), default="pending")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    conversation: Mapped[ConversationORM] = relationship(back_populates="tool_executions")


class ApprovalRequestORM(Base):
    __tablename__ = "approval_requests"
    __table_args__ = (Index("idx_approval_status", "status", "expires_at"),)

    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=new_uuid)
    tool_execution_id: Mapped[str] = mapped_column(
        String(100), ForeignKey("tool_executions.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[str] = mapped_column(
        String(100), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    namespaced_tool: Mapped[str] = mapped_column(String(250), nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="pending")
    requested_args: Mapped[dict] = mapped_column(JSON, default=dict)
    resolved_args: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UsageLogORM(Base):
    __tablename__ = "usage_logs"
    __table_args__ = (Index("idx_usage_created", "created_at", "model_name"),)

    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str | None] = mapped_column(
        String(100), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    provider_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class TaskPlanORM(Base):
    __tablename__ = "task_plans"

    conversation_id: Mapped[str] = mapped_column(
        String(100), ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    goal: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    conversation: Mapped[ConversationORM] = relationship(back_populates="task_plan")


class FileSnapshotORM(Base):
    __tablename__ = "file_snapshots"
    __table_args__ = (Index("idx_file_snap_conv", "conversation_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(100), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    tool_execution_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    rel_path: Mapped[str] = mapped_column(String(500), nullable=False)
    operation: Mapped[str] = mapped_column(String(30), nullable=False)
    existed_before: Mapped[bool] = mapped_column(Boolean, default=False)
    before_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    unified_diff: Mapped[str] = mapped_column(Text, default="")
    additions: Mapped[int] = mapped_column(Integer, default=0)
    deletions: Mapped[int] = mapped_column(Integer, default=0)
    is_rolled_back: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    conversation: Mapped[ConversationORM] = relationship(back_populates="file_snapshots")
