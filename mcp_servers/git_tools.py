from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path

from fastmcp import FastMCP

mcp = FastMCP(
    name="git_tools",
    instructions="WORKSPACE_ROOT 내 Git 저장소의 상태, Diff, 로그, 브랜치, 안전 커밋을 수행하는 도구 모음",
)

_BRANCH_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]{0,100}$")


def _get_root_dir() -> Path:
    root = Path(os.environ.get("WORKSPACE_ROOT", "./workspace")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _is_secret_path(path_str: str) -> bool:
    for part in Path(path_str.replace("\\", "/")).parts:
        low = part.lower()
        if low == ".env" or low.startswith(".env.") or low.endswith(".key") or low.endswith(".pem"):
            return True
    return False


async def _run_git(args: list[str], timeout: int = 30) -> dict:
    root = _get_root_dir()
    started = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        "git",
        *args,
        cwd=str(root),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=float(timeout))
        exit_code = proc.returncode if proc.returncode is not None else -1
        timed_out = False
    except asyncio.TimeoutError:
        timed_out = True
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        stdout_b, stderr_b = b"", b""
        exit_code = -1

    return {
        "command": "git " + " ".join(args),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "stdout": stdout_b.decode("utf-8", errors="replace"),
        "stderr": stderr_b.decode("utf-8", errors="replace"),
        "success": (not timed_out) and exit_code == 0,
    }


@mcp.tool()
async def git_status() -> dict:
    """현재 Git 브랜치와 변경/추적 안 된 파일 목록을 조회한다."""
    res = await _run_git(["status", "--short", "--branch"])
    lines = res["stdout"].splitlines()
    branch = lines[0][3:].strip() if lines and lines[0].startswith("## ") else ""
    files = lines[1:] if lines and lines[0].startswith("## ") else lines
    return {
        "success": res["success"],
        "branch": branch,
        "changes": files,
        "raw": res["stdout"],
        "stderr": res["stderr"],
    }


@mcp.tool()
async def git_diff(staged: bool = False, rel_path: str = "", max_chars: int = 15000) -> dict:
    """작업 트리 또는 staged 상태의 unified diff를 반환한다."""
    args = ["diff"]
    if staged:
        args.append("--staged")
    if rel_path:
        root = _get_root_dir()
        target = (root / rel_path).resolve()
        if not target.is_relative_to(root):
            raise ValueError(f"Access denied: '{rel_path}' escapes WORKSPACE_ROOT.")
        args.extend(["--", rel_path])
    res = await _run_git(args)
    diff_text = res["stdout"]
    truncated = len(diff_text) > max_chars
    if truncated:
        diff_text = diff_text[:max_chars] + f"\n\n... [truncated: total {len(res['stdout'])} chars]"
    return {
        "success": res["success"],
        "staged": staged,
        "truncated": truncated,
        "diff": diff_text,
        "stderr": res["stderr"],
    }


@mcp.tool()
async def git_log(limit: int = 10) -> dict:
    """최근 커밋 히스토리를 조회한다."""
    n = max(1, min(int(limit), 100))
    res = await _run_git(["log", f"-n{n}", "--oneline", "--decorate"])
    commits = [ln for ln in res["stdout"].splitlines() if ln.strip()]
    return {
        "success": res["success"],
        "commits": commits,
        "raw": res["stdout"],
        "stderr": res["stderr"],
    }


@mcp.tool()
async def git_branch_list() -> dict:
    """로컬 Git 브랜치 목록과 현재 브랜치를 조회한다."""
    res = await _run_git(["branch", "--list"])
    branches: list[str] = []
    current = ""
    for line in res["stdout"].splitlines():
        clean = line.strip()
        if not clean:
            continue
        if clean.startswith("* "):
            current = clean[2:].strip()
            branches.append(current)
        else:
            branches.append(clean)
    return {
        "success": res["success"],
        "current": current,
        "branches": branches,
        "stderr": res["stderr"],
    }


@mcp.tool()
async def git_create_branch(branch_name: str, checkout: bool = True) -> dict:
    """검증된 브랜치명으로 새 Git 브랜치를 생성한다."""
    if not _BRANCH_NAME_RE.match(branch_name) or ".." in branch_name:
        raise ValueError(f"Invalid branch name: '{branch_name}'")
    args = ["checkout", "-b", branch_name] if checkout else ["branch", branch_name]
    return await _run_git(args)


@mcp.tool()
async def git_stage_and_commit(message: str, paths: list[str] | None = None) -> dict:
    """지정된 파일(또는 변경 전체)을 스테이징 후 커밋한다(.env/키 파일 자동 차단)."""
    if not message or not message.strip():
        raise ValueError("Commit message must not be empty.")
    root = _get_root_dir()

    if paths:
        for p in paths:
            if _is_secret_path(p):
                raise ValueError(f"SecurityError: Refusing to stage secret file '{p}'.")
            target = (root / p).resolve()
            if not target.is_relative_to(root):
                raise ValueError(f"Access denied: '{p}' escapes WORKSPACE_ROOT.")
        stage_res = await _run_git(["add", "--", *paths])
    else:
        status_res = await _run_git(["status", "--porcelain"])
        candidate_files: list[str] = []
        for line in status_res["stdout"].splitlines():
            if len(line) < 4:
                continue
            fpath = line[3:].strip()
            if " -> " in fpath:
                fpath = fpath.split(" -> ", 1)[1].strip()
            if _is_secret_path(fpath):
                raise ValueError(f"SecurityError: Refusing to stage secret file '{fpath}'.")
            candidate_files.append(fpath)
        if not candidate_files:
            return {"success": False, "stdout": "", "stderr": "No changes to commit.", "exit_code": 1}
        stage_res = await _run_git(["add", "--", *candidate_files])

    if not stage_res["success"]:
        return stage_res

    commit_res = await _run_git(["commit", "-m", message.strip()])
    return commit_res


if __name__ == "__main__":
    mcp.run()
