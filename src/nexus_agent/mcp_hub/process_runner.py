from __future__ import annotations

from collections import deque
from datetime import datetime, timezone


class MCPServerLogBuffer:
    """MCP 서버별 최근 500줄 로그 링 버퍼."""

    def __init__(self, maxlen: int = 500) -> None:
        self._buffers: dict[str, deque[str]] = {}
        self._maxlen = maxlen

    def append(self, server_id: str, line: str) -> None:
        buf = self._buffers.setdefault(server_id, deque(maxlen=self._maxlen))
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        buf.append(f"[{ts}] {line}")

    def get_logs(self, server_id: str) -> list[str]:
        return list(self._buffers.get(server_id, ()))

    def clear(self, server_id: str) -> None:
        self._buffers.pop(server_id, None)
