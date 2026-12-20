from __future__ import annotations


class NexusAgentError(Exception):
    """NexusAgent 도메인 기본 예외."""

    def __init__(self, message: str, code: str = "INTERNAL_ERROR", recoverable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.recoverable = recoverable


class ProviderNotFoundError(NexusAgentError):
    def __init__(self, provider_id: str) -> None:
        super().__init__(f"LLM provider '{provider_id}' not found or disabled.", "PROVIDER_NOT_FOUND", False)


class ProviderCallError(NexusAgentError):
    def __init__(self, message: str, recoverable: bool = True) -> None:
        super().__init__(message, "PROVIDER_CALL_ERROR", recoverable)


class ConversationNotFoundError(NexusAgentError):
    def __init__(self, conversation_id: str) -> None:
        super().__init__(f"Conversation '{conversation_id}' not found.", "CONVERSATION_NOT_FOUND", False)


class MCPServerNotFoundError(NexusAgentError):
    def __init__(self, server_id: str) -> None:
        super().__init__(f"MCP server '{server_id}' not found.", "MCP_SERVER_NOT_FOUND", False)
