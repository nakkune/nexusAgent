from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import SSETransport, StdioTransport, StreamableHttpTransport

from nexus_agent.core.logging import get_logger
from nexus_agent.domain.enums import ServerHealthStatus, TransportType
from nexus_agent.domain.schemas import MCPServerConfig, ToolResult
from nexus_agent.mcp_hub.converter import to_namespaced_tool_name
from nexus_agent.mcp_hub.process_runner import MCPServerLogBuffer

logger = get_logger(__name__)

_SAFE_SYSTEM_ENV_KEYS = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMDATA",
    "LANG",
    "LC_ALL",
)


class MCPHubManager:
    """다중 FastMCP/MCP 서버 연결 풀, 네임스페이스 라우터, Resource/Prompt 탐색기."""

    def __init__(self, project_root: Path | None = None, workspace_root: Path | None = None) -> None:
        self.project_root = (project_root or Path.cwd()).resolve()
        self.workspace_root = workspace_root.resolve() if workspace_root else None
        self._configs: dict[str, MCPServerConfig] = {}
        self._clients: dict[str, Client] = {}
        self._tool_schemas: dict[str, dict[str, Any]] = {}
        self._resources: dict[str, list[dict[str, Any]]] = {}
        self._prompts: dict[str, list[dict[str, Any]]] = {}
        self._health: dict[str, str] = {}
        self._in_memory_targets: dict[str, Any] = {}
        self.sandbox_env: dict[str, str] = {}
        self.log_buffer = MCPServerLogBuffer()

    def register_in_memory_server(self, server_id: str, fastmcp_instance: Any) -> None:
        """단위/통합 테스트에서 서브프로세스 없이 FastMCP 인스턴스를 직접 연결할 때 사용."""
        self._in_memory_targets[server_id] = fastmcp_instance

    def _isolated_env(self, custom_env: dict[str, str]) -> dict[str, str]:
        env = {k: os.environ[k] for k in _SAFE_SYSTEM_ENV_KEYS if k in os.environ}
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        for k, v in custom_env.items():
            if k == "WORKSPACE_ROOT":
                if self.workspace_root is not None:
                    env[k] = str(self.workspace_root)
                elif not Path(v).is_absolute():
                    env[k] = str((self.project_root / v).resolve())
                else:
                    env[k] = v
            else:
                env[k] = v
        if "WORKSPACE_ROOT" in custom_env and self.sandbox_env:
            env.update(self.sandbox_env)
        return env

    def _build_transport(self, cfg: MCPServerConfig) -> Any:
        if cfg.id in self._in_memory_targets:
            return self._in_memory_targets[cfg.id]

        if cfg.transport == TransportType.STDIO:
            cmd = cfg.command or sys.executable
            if cmd in ("python", "python3"):
                cmd = sys.executable
            args = [
                str((self.project_root / a).resolve()) if a.endswith(".py") and not Path(a).is_absolute() and (self.project_root / a).exists() else a
                for a in cfg.args
            ]
            return StdioTransport(
                command=cmd,
                args=args,
                env=self._isolated_env(cfg.env),
                cwd=str(self.project_root),
            )
        if cfg.transport == TransportType.STREAMABLE_HTTP:
            return StreamableHttpTransport(url=cfg.url or "", headers=cfg.headers or None)
        if cfg.transport == TransportType.SSE:
            return SSETransport(url=cfg.url or "", headers=cfg.headers or None)
        raise ValueError(f"Unsupported transport: {cfg.transport}")

    async def connect_server(self, cfg: MCPServerConfig) -> bool:
        self._configs[cfg.id] = cfg
        if not cfg.is_enabled:
            await self.disconnect_server(cfg.id)
            return False

        await self.disconnect_server(cfg.id)
        try:
            transport = self._build_transport(cfg)
            client = Client(transport)
            await asyncio.wait_for(client.__aenter__(), timeout=max(10, cfg.timeout_seconds))
            self._clients[cfg.id] = client

            tools = await client.list_tools()
            prefix = f"{cfg.id}__"
            self._tool_schemas = {k: v for k, v in self._tool_schemas.items() if not k.startswith(prefix)}
            for t in tools:
                ns_name = to_namespaced_tool_name(cfg.id, t.name)
                self._tool_schemas[ns_name] = {
                    "server_id": cfg.id,
                    "original_name": t.name,
                    "namespaced_name": ns_name,
                    "description": f"[{cfg.display_name}] {t.description or ''}".strip(),
                    "input_schema": getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {"type": "object", "properties": {}},
                }

            try:
                res_list = await client.list_resources()
                self._resources[cfg.id] = [
                    {
                        "server_id": cfg.id,
                        "uri": str(r.uri),
                        "name": getattr(r, "name", str(r.uri)),
                        "description": getattr(r, "description", "") or "",
                        "mime_type": getattr(r, "mime_type", None) or getattr(r, "mimeType", "text/plain"),
                    }
                    for r in res_list
                ]
            except Exception:
                self._resources[cfg.id] = []

            try:
                prompt_list = await client.list_prompts()
                self._prompts[cfg.id] = [
                    {
                        "server_id": cfg.id,
                        "name": p.name,
                        "description": getattr(p, "description", "") or "",
                        "arguments": [
                            {"name": a.name, "required": bool(getattr(a, "required", False)), "description": getattr(a, "description", "")}
                            for a in (getattr(p, "arguments", None) or [])
                        ],
                    }
                    for p in prompt_list
                ]
            except Exception:
                self._prompts[cfg.id] = []

            self._health[cfg.id] = ServerHealthStatus.CONNECTED.value
            self.log_buffer.append(
                cfg.id,
                f"Connected ({cfg.transport.value}): {len(tools)} tools, {len(self._resources[cfg.id])} resources, {len(self._prompts[cfg.id])} prompts",
            )
            return True
        except Exception as exc:
            self._health[cfg.id] = ServerHealthStatus.ERROR.value
            self.log_buffer.append(cfg.id, f"Connection error: {type(exc).__name__}: {exc}")
            logger.warning("mcp_connect_failed", server_id=cfg.id, error=str(exc))
            return False

    async def disconnect_server(self, server_id: str) -> None:
        client = self._clients.pop(server_id, None)
        if client is not None:
            try:
                await client.__aexit__(None, None, None)
            except Exception:
                pass
        prefix = f"{server_id}__"
        self._tool_schemas = {k: v for k, v in self._tool_schemas.items() if not k.startswith(prefix)}
        self._resources.pop(server_id, None)
        self._prompts.pop(server_id, None)
        self._health[server_id] = ServerHealthStatus.DISCONNECTED.value

    async def shutdown(self) -> None:
        for sid in list(self._clients.keys()):
            await self.disconnect_server(sid)

    def list_workspace_bound_server_ids(self) -> list[str]:
        return [
            cfg.id
            for cfg in self._configs.values()
            if cfg.is_enabled and "WORKSPACE_ROOT" in (cfg.env or {})
        ]

    async def reconnect_workspace_servers(self) -> list[str]:
        targets = [
            cfg
            for cfg in self._configs.values()
            if cfg.is_enabled and "WORKSPACE_ROOT" in (cfg.env or {})
        ]
        if not targets:
            return []
        await asyncio.gather(*(self.connect_server(cfg) for cfg in targets))
        return [cfg.id for cfg in targets]

    async def reconnect_server_by_id(self, server_id: str) -> bool:
        cfg = self._configs.get(server_id)
        if cfg is None or not cfg.is_enabled:
            return False
        return await self.connect_server(cfg)

    def get_health(self, server_id: str) -> str:
        return self._health.get(server_id, ServerHealthStatus.DISCONNECTED.value)

    def get_server_tool_count(self, server_id: str) -> int:
        prefix = f"{server_id}__"
        return sum(1 for k in self._tool_schemas if k.startswith(prefix))

    def list_tools_metadata(self, allowed_servers: list[str] | None = None) -> list[dict[str, Any]]:
        out = []
        for meta in self._tool_schemas.values():
            if allowed_servers is not None and meta["server_id"] not in allowed_servers:
                continue
            out.append(meta)
        return out

    def get_llm_tools(self, allowed_servers: list[str] | None = None) -> list[dict[str, Any]]:
        result = []
        for name, meta in self._tool_schemas.items():
            if allowed_servers is not None and meta["server_id"] not in allowed_servers:
                continue
            result.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": meta["description"],
                        "parameters": meta["input_schema"],
                    },
                }
            )
        return result

    def list_all_resources(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for items in self._resources.values():
            out.extend(items)
        return out

    def list_all_prompts(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for items in self._prompts.values():
            out.extend(items)
        return out

    async def read_resource(self, server_id: str, uri: str) -> str:
        client = self._clients.get(server_id)
        if not client:
            raise ValueError(f"MCP server '{server_id}' is not connected.")
        contents = await client.read_resource(uri)
        parts = []
        for item in contents:
            text = getattr(item, "text", None)
            parts.append(text if text is not None else str(item))
        return "\n".join(parts)

    async def render_prompt(self, server_id: str, prompt_name: str, arguments: dict[str, str] | None = None) -> str:
        client = self._clients.get(server_id)
        if not client:
            raise ValueError(f"MCP server '{server_id}' is not connected.")
        res = await client.get_prompt(prompt_name, arguments or {})
        parts = []
        for msg in getattr(res, "messages", []) or []:
            content = getattr(msg, "content", None)
            parts.append(getattr(content, "text", str(content)))
        return "\n".join(parts)

    async def call_tool(self, tool_call_id: str, namespaced_tool: str, arguments: dict[str, Any]) -> ToolResult:
        meta = self._tool_schemas.get(namespaced_tool)
        if not meta:
            return ToolResult(
                tool_call_id=tool_call_id,
                name=namespaced_tool,
                content=f"Error: Unknown MCP tool '{namespaced_tool}'",
                is_error=True,
            )
        server_id = meta["server_id"]
        client = self._clients.get(server_id)
        if not client:
            return ToolResult(
                tool_call_id=tool_call_id,
                name=namespaced_tool,
                content=f"Error: MCP server '{server_id}' is disconnected.",
                is_error=True,
            )

        timeout = self._configs.get(server_id).timeout_seconds if server_id in self._configs else 30
        started = time.perf_counter()
        try:
            res = await asyncio.wait_for(
                client.call_tool(meta["original_name"], arguments),
                timeout=float(timeout),
            )
            duration_ms = int((time.perf_counter() - started) * 1000)
            text_parts = [getattr(c, "text", str(c)) for c in (getattr(res, "content", None) or [])]
            content_str = "\n".join(text_parts) if text_parts else str(getattr(res, "data", "") or "")
            is_err = bool(getattr(res, "isError", False))
            self.log_buffer.append(server_id, f"call_tool {meta['original_name']} -> {'ERR' if is_err else 'OK'} ({duration_ms}ms)")
            return ToolResult(
                tool_call_id=tool_call_id,
                name=namespaced_tool,
                content=content_str,
                is_error=is_err,
                duration_ms=duration_ms,
                raw_payload=getattr(res, "data", None),
            )
        except Exception as exc:
            duration_ms = int((time.perf_counter() - started) * 1000)
            err_msg = f"ToolExecutionError: {type(exc).__name__}: {exc}"
            self.log_buffer.append(server_id, f"call_tool {meta['original_name']} failed: {err_msg}")
            return ToolResult(
                tool_call_id=tool_call_id,
                name=namespaced_tool,
                content=err_msg,
                is_error=True,
                duration_ms=duration_ms,
            )
