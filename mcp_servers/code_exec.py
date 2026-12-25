from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

mcp = FastMCP(
    name="code_exec",
    instructions="WORKSPACE_ROOT 내에서 안전하게 셸 명령, 테스트, 린터를 실행하는 샌드박스 도구 모음 (local / auto / docker 컨테이너 격리 지원)",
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


def _parse_bool(val: str | None, default: bool = True) -> bool:
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _get_sandbox_config() -> dict[str, Any]:
    mode = (os.environ.get("EXEC_SANDBOX_MODE") or "local").strip().lower()
    if mode not in ("local", "auto", "docker"):
        mode = "local"
    network = (os.environ.get("EXEC_DOCKER_NETWORK") or "none").strip().lower()
    if network not in ("none", "bridge"):
        network = "none"
    try:
        cpus = float(os.environ.get("EXEC_DOCKER_CPUS") or "2.0")
    except ValueError:
        cpus = 2.0
    try:
        pids_limit = int(os.environ.get("EXEC_DOCKER_PIDS_LIMIT") or "128")
    except ValueError:
        pids_limit = 128
    return {
        "mode": mode,
        "docker_image": (os.environ.get("EXEC_DOCKER_IMAGE") or "python:3.12-slim").strip(),
        "docker_network": network,
        "docker_cpus": max(0.25, min(cpus, 16.0)),
        "docker_memory": (os.environ.get("EXEC_DOCKER_MEMORY") or "1024m").strip(),
        "docker_pids_limit": max(16, min(pids_limit, 2048)),
        "docker_readonly_root": _parse_bool(os.environ.get("EXEC_DOCKER_READONLY_ROOT"), default=True),
    }


def _check_docker_daemon_sync(timeout: float = 3.0) -> tuple[bool, str]:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return False, "Docker CLI가 설치되어 있지 않습니다."
    try:
        proc = subprocess.run(
            [docker_bin, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return True, proc.stdout.strip().splitlines()[0]
        err = (proc.stderr or proc.stdout or "Docker daemon unreachable").strip()
        return False, err[:240]
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _build_docker_run_args(
    command: str,
    root: Path,
    cwd: Path,
    cfg: dict[str, Any],
    container_name: str,
) -> list[str]:
    rel_cwd = cwd.relative_to(root).as_posix()
    container_workdir = "/workspace" if rel_cwd in ("", ".") else f"/workspace/{rel_cwd}"
    args = [
        "docker",
        "run",
        "--rm",
        "--init",
        "--name",
        container_name,
        "--network",
        cfg["docker_network"],
        "--cpus",
        str(cfg["docker_cpus"]),
        "--memory",
        cfg["docker_memory"],
        "--pids-limit",
        str(cfg["docker_pids_limit"]),
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
    ]
    if cfg.get("docker_readonly_root", True):
        args.extend(["--read-only", "--tmpfs", "/tmp:rw,nosuid,size=256m"])
    args.extend(
        [
            "-v",
            f"{str(root)}:/workspace:rw",
            "-w",
            container_workdir,
            "-e",
            "PYTHONIOENCODING=utf-8",
            "-e",
            "PYTHONUTF8=1",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            cfg["docker_image"],
            "sh",
            "-lc",
            command,
        ]
    )
    return args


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
    except TimeoutError:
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
        "sandbox_backend": "local",
    }


async def _exec_docker(
    command: str,
    root: Path,
    cwd: Path,
    timeout_seconds: int,
    cfg: dict[str, Any],
) -> dict:
    started = time.perf_counter()
    container_name = f"nexus_sbx_{uuid.uuid4().hex[:10]}"
    args = _build_docker_run_args(command, root, cwd, cfg, container_name)
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    timed_out = False
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=float(timeout_seconds))
        exit_code = proc.returncode if proc.returncode is not None else -1
    except TimeoutError:
        timed_out = True
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        try:
            rm_proc = await asyncio.create_subprocess_exec(
                "docker",
                "rm",
                "-f",
                container_name,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(rm_proc.wait(), timeout=5.0)
        except Exception:
            pass
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=3.0)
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
        "sandbox_backend": "docker",
        "docker_image": cfg["docker_image"],
        "docker_network": cfg["docker_network"],
        "workspace_mount": f"{root}:/workspace",
    }


async def _resolve_effective_backend(cfg: dict[str, Any]) -> tuple[str, str | None]:
    mode = cfg["mode"]
    if mode == "local":
        return "local", None
    ok, info = await asyncio.to_thread(_check_docker_daemon_sync)
    if mode == "docker":
        if not ok:
            raise RuntimeError(f"DockerSandboxUnavailableError: Docker 데몬에 연결할 수 없습니다 ({info})")
        return "docker", info
    # auto mode
    if ok:
        return "docker", info
    return "local", info


async def _exec_sandboxed(
    command: str,
    root: Path,
    cwd: Path,
    timeout_seconds: int,
    cfg: dict[str, Any] | None = None,
    backend_override: tuple[str, str | None] | None = None,
) -> dict:
    sbx_cfg = cfg or _get_sandbox_config()
    backend, info = backend_override if backend_override is not None else await _resolve_effective_backend(sbx_cfg)
    if backend == "docker":
        return await _exec_docker(command, root, cwd, timeout_seconds, sbx_cfg)
    res = await _exec_shell(command, cwd, timeout_seconds)
    if sbx_cfg["mode"] == "auto" and info:
        res["fallback_reason"] = f"Docker 미사용으로 로컬 샌드박스로 실행됨: {info}"
    return res


@mcp.tool()
async def get_sandbox_status() -> dict:
    """현재 code_exec 샌드박스 모드(local/auto/docker), 작업공간 마운트 및 Docker 데몬 가용 상태를 반환한다."""
    cfg = _get_sandbox_config()
    root = _get_root_dir()
    ok, info = await asyncio.to_thread(_check_docker_daemon_sync)
    effective = "docker" if (cfg["mode"] in ("docker", "auto") and ok) else "local"
    if cfg["mode"] == "docker" and not ok:
        effective = "unavailable"
    return {
        "mode": cfg["mode"],
        "effective_backend": effective,
        "workspace_root": str(root),
        "workspace_mount": f"{root}:/workspace",
        "docker_available": ok,
        "docker_version_or_error": info,
        "docker_image": cfg["docker_image"],
        "docker_network": cfg["docker_network"],
        "docker_cpus": cfg["docker_cpus"],
        "docker_memory": cfg["docker_memory"],
        "docker_pids_limit": cfg["docker_pids_limit"],
        "docker_readonly_root": cfg["docker_readonly_root"],
    }


@mcp.tool()
async def run_command(command: str, rel_cwd: str = ".", timeout_seconds: int = 60) -> dict:
    """WORKSPACE_ROOT 내부의 안전한 디렉토리(또는 Docker 컨테이너 마운트)에서 셸 명령을 실행한다."""
    _validate_command(command)
    root = _get_root_dir()
    cwd = _safe_cwd(rel_cwd)
    timeout = max(1, min(int(timeout_seconds), 300))
    return await _exec_sandboxed(command, root, cwd, timeout)


@mcp.tool()
async def run_tests(
    runner: str = "auto",
    target: str = ".",
    extra_args: str = "",
    timeout_seconds: int = 120,
) -> dict:
    """프로젝트 테스트를 자동 감지(pytest/unittest/npm test)하여 현재 샌드박스 백엔드에서 실행한다."""
    root = _get_root_dir()
    target_path = (root / target).resolve()
    if not target_path.is_relative_to(root):
        raise ValueError(f"Access denied: target '{target}' escapes WORKSPACE_ROOT.")
    rel_target = target_path.relative_to(root).as_posix() or "."

    sbx_cfg = _get_sandbox_config()
    backend, info = await _resolve_effective_backend(sbx_cfg)
    py_exe = "python3" if backend == "docker" else f'"{sys.executable}"'

    if runner == "auto":
        if (root / "package.json").exists() and not list(root.glob("**/test_*.py")):
            chosen = "npm"
        elif backend == "docker" or importlib.util.find_spec("pytest") is not None:
            chosen = "pytest"
        else:
            chosen = "unittest"
    else:
        chosen = runner.lower()

    if chosen == "pytest":
        cmd = f'{py_exe} -m pytest -p no:cacheprovider -q "{rel_target}" {extra_args}'.strip()
    elif chosen == "unittest":
        cmd = f'{py_exe} -m unittest discover -s "{rel_target}" {extra_args}'.strip()
    elif chosen == "npm":
        cmd = f"npm test {extra_args}".strip()
    else:
        raise ValueError(f"Unsupported test runner: {runner}")

    _validate_command(cmd)
    result = await _exec_sandboxed(
        cmd,
        root,
        root,
        max(1, min(int(timeout_seconds), 300)),
        cfg=sbx_cfg,
        backend_override=(backend, info),
    )
    result["runner"] = chosen
    return result


@mcp.tool()
async def run_linter(tool: str = "auto", target: str = ".", timeout_seconds: int = 60) -> dict:
    """코드 린터/구문 검사(ruff 우선, 미설치 시 py_compile 폴백)를 현재 샌드박스 백엔드에서 실행한다."""
    root = _get_root_dir()
    target_path = (root / target).resolve()
    if not target_path.is_relative_to(root):
        raise ValueError(f"Access denied: target '{target}' escapes WORKSPACE_ROOT.")
    rel_target = target_path.relative_to(root).as_posix() or "."

    sbx_cfg = _get_sandbox_config()
    backend, info = await _resolve_effective_backend(sbx_cfg)
    py_exe = "python3" if backend == "docker" else f'"{sys.executable}"'

    chosen = tool.lower()
    if chosen == "auto":
        if backend == "docker":
            chosen = "py_compile"
        else:
            chosen = "ruff" if importlib.util.find_spec("ruff") is not None else "py_compile"

    timeout = max(1, min(int(timeout_seconds), 180))
    if chosen == "ruff":
        cmd = f'{py_exe} -m ruff check "{rel_target}"'
        _validate_command(cmd)
        result = await _exec_sandboxed(cmd, root, root, timeout, cfg=sbx_cfg, backend_override=(backend, info))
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
                "sandbox_backend": backend,
            }
        if backend == "docker":
            quoted = " ".join(f'"{f.relative_to(root).as_posix()}"' for f in py_files[:200])
        else:
            quoted = " ".join(f'"{f}"' for f in py_files[:200])
        cmd = f"{py_exe} -m py_compile {quoted}"
        result = await _exec_sandboxed(cmd, root, root, timeout, cfg=sbx_cfg, backend_override=(backend, info))
        result["tool"] = "py_compile"
        return result

    raise ValueError(f"Unsupported linter tool: {tool}")


if __name__ == "__main__":
    mcp.run()
