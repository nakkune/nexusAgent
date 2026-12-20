from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastmcp import FastMCP

mcp = FastMCP(
    name="local_sqlite_utils",
    instructions="시간/해시/JSON 포매팅 및 읽기 전용 SQLite 질의 유틸리티",
)

ROOT_DIR = Path(os.environ.get("WORKSPACE_ROOT", "./workspace")).resolve()


@mcp.tool()
def current_time(tz_name: str = "Asia/Seoul") -> dict:
    """지정 타임존 기준 현재 시각을 ISO 형식으로 반환한다."""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
        tz_name = "UTC"
    now = datetime.now(tz)
    return {"timezone": tz_name, "iso": now.isoformat(), "unix": int(now.timestamp())}


@mcp.tool()
def format_json(raw_json: str, indent: int = 2) -> str:
    """JSON 문자열을 검증하고 보기 좋게 포매팅한다."""
    parsed = json.loads(raw_json)
    return json.dumps(parsed, ensure_ascii=False, indent=indent)


@mcp.tool()
def compute_hash(text: str, algorithm: str = "sha256") -> dict:
    """문자열의 해시(sha256, md5, sha1)를 계산한다."""
    algo = algorithm.lower()
    if algo not in ("sha256", "md5", "sha1", "sha512"):
        raise ValueError(f"Unsupported hash algorithm: {algorithm}")
    digest = hashlib.new(algo, text.encode("utf-8")).hexdigest()
    return {"algorithm": algo, "digest": digest}


@mcp.tool()
def query_sqlite_readonly(db_rel_path: str, sql: str, max_rows: int = 100) -> dict:
    """워크스페이스 내 SQLite 파일에 읽기 전용(SELECT/PRAGMA) 질의를 실행한다."""
    ROOT_DIR.mkdir(parents=True, exist_ok=True)
    db_path = (ROOT_DIR / db_rel_path).resolve()
    if not db_path.is_relative_to(ROOT_DIR):
        raise ValueError("Access denied: db_rel_path escapes WORKSPACE_ROOT.")
    if not db_path.is_file():
        raise ValueError(f"SQLite file not found: {db_rel_path}")

    normalized = sql.strip().lstrip("(").upper()
    if not (normalized.startswith("SELECT") or normalized.startswith("PRAGMA") or normalized.startswith("WITH")):
        raise ValueError("Only SELECT, WITH, and PRAGMA read-only queries are permitted.")

    uri = f"file:{db_path.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute(sql)
        rows = [dict(r) for r in cur.fetchmany(max_rows)]
        return {"row_count": len(rows), "rows": rows}


if __name__ == "__main__":
    mcp.run()
