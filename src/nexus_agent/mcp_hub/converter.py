from __future__ import annotations

from typing import Any


def to_namespaced_tool_name(server_id: str, tool_name: str) -> str:
    return f"{server_id}__{tool_name}"


def split_namespaced_tool_name(namespaced_tool: str) -> tuple[str, str]:
    if "__" not in namespaced_tool:
        return "", namespaced_tool
    server_id, tool_name = namespaced_tool.split("__", 1)
    return server_id, tool_name


def mcp_tool_to_llm_function(server_id: str, display_name: str, tool: Any) -> dict[str, Any]:
    name = getattr(tool, "name", "")
    description = getattr(tool, "description", "") or ""
    input_schema = getattr(tool, "inputSchema", None) or {"type": "object", "properties": {}}
    return {
        "type": "function",
        "function": {
            "name": to_namespaced_tool_name(server_id, name),
            "description": f"[{display_name}] {description}".strip(),
            "parameters": input_schema,
        },
    }
