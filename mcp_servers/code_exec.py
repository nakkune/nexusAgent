from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import sys
import time
from pathlib import Path

from fastmcp import FastMCP

mcp = FastMCP(
    name="code_exec",
    instructions="WORKSPACE_ROOT 내에서 안전하게 셸 명령, 테스트, 린터를 실행하는 샌드박스 도구 모음",
)

_DANGEROUS_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\brm\s+-[a-z]*r[a-z]*f?\s+(/|\\|[a-z]:\\?\s*$|\*)", re.IGNORECASE), "위험한 재귀 삭제 명령이 차단되었습니다."),
    (re.compile(r"\bdel\s+/[fsq].*\s+([a-z]:\\|\*)", re.IGNORECASE), "위험한 Windows 일괄 삭제 명령이 차단되었습니다."),
    (re.compile(r"\brmdir\s+/s\s+/q\s+([a-z]:\\|/)", re.IGNORECASE), "위험한 디렉토리 삭제 명령이 차단되었습니다."),
    (re.compile(r"\bformat\s+[a-z]:", re.IGNORECASE), "디스크 포맷 명령이 차단되었습니다."),
    (re.compile(r"\b(shutdown|reboot|halt|poweroff)\b", re.IGNORECASE), "시스템 전원 제어 명령이 차단되었습니다."),
    (re.compile(r"\bmkfs(\.\w+)?\b", re.IGNORECASE), "파일시스템 생성 명령이 차단되었습니다."),
    (re.compile(r"\bdd\s+if=", re.IGNORECASE), "로우 디스크 복사 명령이 차단되었습니다."),
    (re.compile(r":\(\)\s*\{"), "포크 폭탄 패턴이 차단되었습니다."),
    (re.compile(r"(curl|wget)\b.*\|\s*(sh|bash|zsh|pwsh|powershell)", re.IGNORECASE), "원격 스크립트 파이프 실행이 차단되었습니다."),
    (re.compile(r"\biex\s*\(\s*(irm|iwr|invoke-restmethod|invoke-webrequest)", re.IGNORECASE), "원격 PowerShell 스크립트 실행이 차단되었습니다."),
    (re.compile(r"(^|[\s'\"/\\])\.env($|[\s'\"\.])", re.IGNORECASE), ".env 시크릿 파일 접근 명령이 차단되었습니다."),
]


def _get_root_dir() -> Path:
    root = Path(os.environ.get("WORKSPACE_ROOT", "./workspace")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_cwd(rel_cwd: str = ".") -> Path:
    root = _get_root_dir()
    target = (root / rel_cwd).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Access denied: cwd '{rel_cwd}' escapes WORKSPACE_ROOT.")
    if not target.exists() or not target.is_dir():
        raise ValueError(f"Working directory does not exist: '{rel_cwd}'")
    return target


def _validate_command(command: str) -> None:
    if not command or not command.strip():
        raise ValueError("Command must not be empty.")
    for regex, reason in _DANGEROUS_PATTERNS:
        if regex.search(command):
            raise ValueError(f"CommandBlockedError: {reason}")


def _truncate_head_tail(text: str, max_chars: int = 12000) -> str:
    if len(text) <= max_chars:
        return text
    head_len = max_chars // 3
    tail_len = max_chars - head_len
    omitted = len(text) - max_chars
    return (
        f"{text[:head_len]}\n\n"
        f"... [truncated {omitted} chars — preserving head & tail] ...\n\n"
        f"{text[-tail_len:]}"
    )


async def _exec_shell(command: str, cwd: Path, timeout_seconds: int) -> dict:
    started = time.perf_counter()
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = await asyncio.create_subprocess_shell(
        command,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    timed_out = False
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=float(timeout_seconds))
        exit_code = proc.returncode if proc.returncode is not None else -1
    except asyncio.TimeoutError:
        timed_out = True
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=5.0)
        except Exception:
            stdout_b, stderr_b = b"", b""
        exit_code = -1

    duration_ms = int((time.perf_counter() - started) * 1000)
    stdout = _truncate_head_tail(stdout_b.decode("utf-8", errors="replace"))
    stderr = _truncate_head_tail(stderr_b.decode("utf-8", errors="replace"))
    return {
        "command": command,
        "cwd": str(cwd),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": duration_ms,
        "stdout": stdout,
        "stderr": stderr,
        "success": (not timed_out) and exit_code == 0,
    }


@mcp.tool()
async def run_command(command: str, rel_cwd: str = ".", timeout_seconds: int = 60) -> dict:
    """WORKSPACE_ROOT 내부의 안전한 디렉토리에서 셸 명령을 실행하고 결과를 반환한다."""
    _validate_command(command)
    cwd = _safe_cwd(rel_cwd)
    timeout = max(1, min(int(timeout_seconds), 300))
    return await _exec_shell(command, cwd, timeout)


@mcp.tool()
async def run_tests(
    runner: str = "auto",
    target: str = ".",
    extra_args: str = "",
    timeout_seconds: int = 120,
) -> dict:
    """프로젝트 테스트를 자동 감지(pytest/unittest/npm test)하여 실행한다."""
    root = _get_root_dir()
    target_path = (root / target).resolve()
    if not target_path.is_relative_to(root):
        raise ValueError(f"Access denied: target '{target}' escapes WORKSPACE_ROOT.")

    if runner == "auto":
        if (root / "package.json").exists() and not list(root.glob("**/test_*.py")):
            chosen = "npm"
        elif importlib.util.find_spec("pytest") is not None:
            chosen = "pytest"
        else:
            chosen = "unittest"
    else:
        chosen = runner.lower()

    if chosen == "pytest":
        cmd = f'"{sys.executable}" -m pytest -p no:cacheprovider -q "{target}" {extra_args}'.strip()
    elif chosen == "unittest":
        cmd = f'"{sys.executable}" -m unittest discover -s "{target}" {extra_args}'.strip()
    elif chosen == "npm":
        cmd = f"npm test {extra_args}".strip()
    else:
        raise ValueError(f"Unsupported test runner: {runner}")

    _validate_command(cmd)
    result = await _exec_shell(cmd, root, max(1, min(int(timeout_seconds), 300)))
    result["runner"] = chosen
    return result


@mcp.tool()
async def run_linter(tool: str = "auto", target: str = ".", timeout_seconds: int = 60) -> dict:
    """코드 린터/구문 검사(ruff 우선, 미설치 시 py_compile 폴백)를 실행한다."""
    root = _get_root_dir()
    target_path = (root / target).resolve()
    if not target_path.is_relative_to(root):
        raise ValueError(f"Access denied: target '{target}' escapes WORKSPACE_ROOT.")

    chosen = tool.lower()
    if chosen == "auto":
        chosen = "ruff" if importlib.util.find_spec("ruff") is not None else "py_compile"

    timeout = max(1, min(int(timeout_seconds), 180))
    if chosen == "ruff":
        cmd = f'"{sys.executable}" -m ruff check "{target}"'
        _validate_command(cmd)
        result = await _exec_shell(cmd, root, timeout)
        result["tool"] = "ruff"
        return result

    if chosen == "py_compile":
        py_files = [target_path] if target_path.is_file() else sorted(target_path.rglob("*.py"))
        py_files = [
            f
            for f in py_files
            if not any(part in {".git", ".venv", "venv", "node_modules", "__pycache__"} for part in f.relative_to(root).parts)
        ]
        if not py_files:
            return {
                "tool": "py_compile",
                "command": "py_compile",
                "cwd": str(root),
                "exit_code": 0,
                "timed_out": False,
                "duration_ms": 0,
                "stdout": "No Python files found to check.",
                "stderr": "",
                "success": True,
            }
        quoted = " ".join(f'"{f}"' for f in py_files[:200])
        cmd = f'"{sys.executable}" -m py_compile {quoted}'
        result = await _exec_shell(cmd, root, timeout)
        result["tool"] = "py_compile"
        return result

    raise ValueError(f"Unsupported linter tool: {tool}")


if __name__ == "__main__":
    mcp.run()
