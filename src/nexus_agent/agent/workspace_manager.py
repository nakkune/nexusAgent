from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexus_agent.agent.snapshot_manager import SnapshotManager
    from nexus_agent.core.config import Settings
    from nexus_agent.mcp_hub.hub_manager import MCPHubManager

_BLOCKED_SYSTEM_DIRS_WIN = {
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
}
_BLOCKED_SYSTEM_DIRS_POSIX = {
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/system",
    "/library",
    "/proc",
    "/sys",
    "/dev",
}
_SKIP_BROWSE_DIRS = {
    "$recycle.bin",
    "system volume information",
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}
_DOCKER_IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,200}$")
_DOCKER_MEMORY_RE = re.compile(r"^\d+[mMgG]$")


class WorkspaceManager:
    """동적 작업공간(WORKSPACE_ROOT) 검증, 디렉토리 탐색, Docker 샌드박스 설정 영속화 및 MCP 재연결 관리자."""

    def __init__(
        self,
        default_root: Path,
        state_file: Path,
        prefer_default: bool = False,
        max_recent: int = 10,
        default_sandbox_config: dict[str, Any] | None = None,
    ) -> None:
        self.default_root = default_root.resolve()
        self.state_file = state_file.resolve()
        self.max_recent = max_recent
        self.current_root: Path = self.default_root
        self.recent_workspaces: list[str] = [str(self.default_root)]
        self.sandbox_config: dict[str, Any] = {
            "mode": "local",
            "docker_image": "python:3.12-slim",
            "docker_network": "none",
            "docker_cpus": 2.0,
            "docker_memory": "1024m",
            "docker_pids_limit": 128,
            "docker_readonly_root": True,
            **(default_sandbox_config or {}),
        }
        self._load_state(prefer_default=prefer_default)

    def _load_state(self, prefer_default: bool = False) -> None:
        if not self.state_file.exists():
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return

        loaded_recent = raw.get("recent_workspaces") or []
        clean_recent: list[str] = []
        for entry in loaded_recent:
            if not isinstance(entry, str) or not entry.strip():
                continue
            p = Path(entry).expanduser()
            if p.exists() and p.is_dir():
                resolved = str(p.resolve())
                if resolved not in clean_recent:
                    clean_recent.append(resolved)

        saved_current = raw.get("current_workspace")
        if not prefer_default and isinstance(saved_current, str) and saved_current.strip():
            cand = Path(saved_current).expanduser()
            if cand.exists() and cand.is_dir():
                try:
                    self.current_root = self.validate_workspace_path(str(cand))
                except ValueError:
                    self.current_root = self.default_root

        saved_sbx = raw.get("sandbox_config")
        if isinstance(saved_sbx, dict):
            try:
                self.sandbox_config = self._validate_sandbox_updates(saved_sbx)
            except ValueError:
                pass

        cur_str = str(self.current_root)
        self.recent_workspaces = [cur_str, *[r for r in clean_recent if r != cur_str]][: self.max_recent]

    def _save_state(self) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "current_workspace": str(self.current_root),
                "recent_workspaces": self.recent_workspaces[: self.max_recent],
                "sandbox_config": self.sandbox_config,
            }
            self.state_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _validate_sandbox_updates(self, updates: dict[str, Any]) -> dict[str, Any]:
        merged = dict(self.sandbox_config)
        if "mode" in updates and updates["mode"] is not None:
            mode = str(updates["mode"]).strip().lower()
            if mode not in {"local", "auto", "docker"}:
                raise ValueError(f"허용되지 않는 샌드박스 모드입니다: '{mode}' (local | auto | docker)")
            merged["mode"] = mode
        if "docker_image" in updates and updates["docker_image"] is not None:
            img = str(updates["docker_image"]).strip()
            if not _DOCKER_IMAGE_RE.match(img):
                raise ValueError(f"유효하지 않은 Docker 이미지명입니다: '{img}'")
            merged["docker_image"] = img
        if "docker_network" in updates and updates["docker_network"] is not None:
            net = str(updates["docker_network"]).strip().lower()
            if net not in {"none", "bridge"}:
                raise ValueError(f"허용되지 않는 Docker 네트워크 모드입니다: '{net}' (none | bridge)")
            merged["docker_network"] = net
        if "docker_cpus" in updates and updates["docker_cpus"] is not None:
            cpus = float(updates["docker_cpus"])
            if not (0.25 <= cpus <= 16.0):
                raise ValueError("docker_cpus는 0.25 ~ 16.0 범위여야 합니다.")
            merged["docker_cpus"] = cpus
        if "docker_memory" in updates and updates["docker_memory"] is not None:
            mem = str(updates["docker_memory"]).strip().lower()
            if not _DOCKER_MEMORY_RE.match(mem):
                raise ValueError(f"유효하지 않은 docker_memory 형식입니다: '{mem}' (예: 512m, 1024m, 2g)")
            merged["docker_memory"] = mem
        if "docker_pids_limit" in updates and updates["docker_pids_limit"] is not None:
            pids = int(updates["docker_pids_limit"])
            if not (16 <= pids <= 2048):
                raise ValueError("docker_pids_limit는 16 ~ 2048 범위여야 합니다.")
            merged["docker_pids_limit"] = pids
        if "docker_readonly_root" in updates and updates["docker_readonly_root"] is not None:
            merged["docker_readonly_root"] = bool(updates["docker_readonly_root"])
        return merged

    def to_sandbox_env(self) -> dict[str, str]:
        return {
            "EXEC_SANDBOX_MODE": str(self.sandbox_config["mode"]),
            "EXEC_DOCKER_IMAGE": str(self.sandbox_config["docker_image"]),
            "EXEC_DOCKER_NETWORK": str(self.sandbox_config["docker_network"]),
            "EXEC_DOCKER_CPUS": str(self.sandbox_config["docker_cpus"]),
            "EXEC_DOCKER_MEMORY": str(self.sandbox_config["docker_memory"]),
            "EXEC_DOCKER_PIDS_LIMIT": str(self.sandbox_config["docker_pids_limit"]),
            "EXEC_DOCKER_READONLY_ROOT": "true" if self.sandbox_config["docker_readonly_root"] else "false",
        }

    def sync_to_settings(self, settings: Settings) -> None:
        settings.exec_sandbox_mode = str(self.sandbox_config["mode"])
        settings.exec_docker_image = str(self.sandbox_config["docker_image"])
        settings.exec_docker_network = str(self.sandbox_config["docker_network"])
        settings.exec_docker_cpus = float(self.sandbox_config["docker_cpus"])
        settings.exec_docker_memory = str(self.sandbox_config["docker_memory"])
        settings.exec_docker_pids_limit = int(self.sandbox_config["docker_pids_limit"])
        settings.exec_docker_readonly_root = bool(self.sandbox_config["docker_readonly_root"])

    def get_sandbox_summary(self) -> dict[str, Any]:
        return {
            **self.sandbox_config,
            "workspace_root": str(self.current_root),
            "workspace_mount": f"{self.current_root}:/workspace",
        }

    def _check_docker_health_sync(self) -> dict[str, Any]:
        docker_bin = shutil.which("docker")
        image = str(self.sandbox_config["docker_image"])
        if not docker_bin:
            return {
                "docker_installed": False,
                "docker_available": False,
                "docker_version": None,
                "docker_error": "Docker CLI가 설치되어 있지 않습니다.",
                "image_present": False,
            }
        try:
            proc = subprocess.run(
                [docker_bin, "info", "--format", "{{.ServerVersion}}"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3.0,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                err = (proc.stderr or proc.stdout or "Docker daemon unreachable").strip()
                return {
                    "docker_installed": True,
                    "docker_available": False,
                    "docker_version": None,
                    "docker_error": err[:240],
                    "image_present": False,
                }
            version = proc.stdout.strip().splitlines()[0]
        except Exception as exc:
            return {
                "docker_installed": True,
                "docker_available": False,
                "docker_version": None,
                "docker_error": f"{type(exc).__name__}: {exc}",
                "image_present": False,
            }

        img_present = False
        try:
            insp = subprocess.run(
                [docker_bin, "image", "inspect", image],
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            img_present = insp.returncode == 0
        except Exception:
            img_present = False

        return {
            "docker_installed": True,
            "docker_available": True,
            "docker_version": version,
            "docker_error": None,
            "image_present": img_present,
        }

    async def get_sandbox_status(self) -> dict[str, Any]:
        health = await asyncio.to_thread(self._check_docker_health_sync)
        mode = self.sandbox_config["mode"]
        if mode == "local":
            effective = "local"
        elif mode == "docker":
            effective = "docker" if health["docker_available"] else "unavailable"
        else:
            effective = "docker" if health["docker_available"] else "local"
        return {
            **self.get_sandbox_summary(),
            **health,
            "effective_backend": effective,
        }

    async def update_sandbox_config(
        self,
        updates: dict[str, Any],
        settings: Settings,
        mcp_hub: MCPHubManager,
    ) -> dict[str, Any]:
        validated = self._validate_sandbox_updates(updates)
        self.sandbox_config = validated
        self.sync_to_settings(settings)
        mcp_hub.sandbox_env = self.to_sandbox_env()
        self._save_state()
        reconnected = await mcp_hub.reconnect_server_by_id("code_exec")
        status = await self.get_sandbox_status()
        status["code_exec_reconnected"] = reconnected
        return status

    @staticmethod
    def _is_blocked_system_path(target: Path) -> bool:
        if target.parent == target:
            return True
        if sys.platform == "win32":
            parts = target.parts
            if len(parts) >= 2 and parts[1].lower() in _BLOCKED_SYSTEM_DIRS_WIN:
                return True
        else:
            norm = str(target).rstrip("/")
            if norm in _BLOCKED_SYSTEM_DIRS_POSIX:
                return True
        return False

    def validate_workspace_path(self, raw_path: str, create_if_missing: bool = False) -> Path:
        cleaned = (raw_path or "").strip()
        if not cleaned:
            raise ValueError("작업공간 경로를 입력해 주세요.")
        target = Path(cleaned).expanduser().resolve()
        if self._is_blocked_system_path(target):
            raise ValueError(f"보안상 루트 또는 OS 시스템 디렉토리는 작업공간으로 지정할 수 없습니다: '{target}'")
        if target.exists():
            if not target.is_dir():
                raise ValueError(f"파일이 아닌 디렉토리 경로를 지정해 주세요: '{target}'")
            return target
        if create_if_missing:
            target.mkdir(parents=True, exist_ok=True)
            return target
        raise ValueError(f"존재하지 않는 디렉토리입니다: '{target}'")

    @staticmethod
    def _list_windows_drives() -> list[str]:
        if sys.platform != "win32":
            return []
        drives: list[str] = []
        for code in range(ord("A"), ord("Z") + 1):
            drv = f"{chr(code)}:\\"
            if os.path.exists(drv):
                drives.append(drv)
        return drives

    def browse_directory(self, raw_path: str | None = None) -> dict[str, Any]:
        if raw_path and raw_path.strip():
            target = Path(raw_path.strip()).expanduser().resolve()
        else:
            target = self.current_root
        if not target.exists() or not target.is_dir():
            raise ValueError(f"탐색할 수 없는 디렉토리입니다: '{target}'")

        directories: list[dict[str, Any]] = []
        try:
            entries = sorted(target.iterdir(), key=lambda p: p.name.lower())
        except (PermissionError, OSError) as exc:
            raise ValueError(f"디렉토리 접근 권한이 없습니다: '{target}' ({exc})") from exc

        for entry in entries:
            try:
                if not entry.is_dir():
                    continue
                if entry.name.lower() in _SKIP_BROWSE_DIRS:
                    continue
                has_git = (entry / ".git").exists()
                has_agents_md = (entry / "AGENTS.md").is_file()
                directories.append(
                    {
                        "name": entry.name,
                        "path": str(entry),
                        "has_git": has_git,
                        "has_agents_md": has_agents_md,
                    }
                )
            except (PermissionError, OSError):
                continue

        parent_path = str(target.parent) if target.parent != target else None
        return {
            "current_path": str(target),
            "parent_path": parent_path,
            "drives": self._list_windows_drives(),
            "directories": directories,
        }

    def get_state(self) -> dict[str, Any]:
        return {
            "workspace_root": str(self.current_root),
            "name": self.current_root.name or str(self.current_root),
            "default_workspace": str(self.default_root),
            "recent_workspaces": list(self.recent_workspaces),
            "sandbox": self.get_sandbox_summary(),
        }

    async def switch_workspace(
        self,
        raw_path: str,
        settings: Settings,
        mcp_hub: MCPHubManager,
        snapshot_manager: SnapshotManager | None = None,
        create_if_missing: bool = False,
    ) -> dict[str, Any]:
        new_root = self.validate_workspace_path(raw_path, create_if_missing=create_if_missing)
        self.current_root = new_root
        settings.workspace_root = str(new_root)
        if snapshot_manager is not None:
            snapshot_manager.workspace_root = new_root
        mcp_hub.workspace_root = new_root
        reconnected = await mcp_hub.reconnect_workspace_servers()

        cur_str = str(new_root)
        self.recent_workspaces = [cur_str, *[r for r in self.recent_workspaces if r != cur_str]][: self.max_recent]
        self._save_state()

        return {
            **self.get_state(),
            "reconnected_servers": reconnected,
        }
