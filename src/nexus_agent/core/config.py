from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from cryptography.fernet import Fernet
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """계층적 설정 로더: 환경변수(.env) > configs/config.yaml > 기본값."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "NexusAgent"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    log_level: str = "INFO"
    offline_mode: bool = False

    app_secret_key: str = ""
    workspace_root: str = "./workspace"
    auth_enabled: bool = False
    auth_token: str = ""

    database_url: str = "sqlite+aiosqlite:///./data/nexus_agent.db"

    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434/v1"
    lmstudio_base_url: str = "http://localhost:1234/v1"
    vllm_base_url: str = "http://localhost:8000/v1"
    llamacpp_base_url: str = "http://localhost:8080/v1"
    local_llm_read_timeout: int = 240

    max_iterations: int = 12
    approval_timeout_seconds: int = 300
    context_compaction_ratio: float = 0.8
    preserve_recent_turns: int = 6

    exec_sandbox_mode: str = "local"
    exec_docker_image: str = "python:3.12-slim"
    exec_docker_network: str = "none"
    exec_docker_cpus: float = 2.0
    exec_docker_memory: str = "1024m"
    exec_docker_pids_limit: int = 128
    exec_docker_readonly_root: bool = True

    project_root: Path = Field(default_factory=lambda: Path.cwd())
    yaml_config: dict[str, Any] = Field(default_factory=dict)

    def resolved_workspace_root(self) -> Path:
        root = Path(self.workspace_root)
        if not root.is_absolute():
            root = (self.project_root / root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root

    def resolved_configs_dir(self) -> Path:
        return (self.project_root / "configs").resolve()

    def resolved_static_dir(self) -> Path:
        return (self.project_root / "static").resolve()

    def ensure_secret_key(self) -> str:
        """개발 환경에서 APP_SECRET_KEY 미설정 시 로컬 키 파일을 생성·재사용한다."""
        if self.app_secret_key and "CHANGE_ME" not in self.app_secret_key:
            return self.app_secret_key
        key_file = (self.project_root / "data" / ".secret.key").resolve()
        key_file.parent.mkdir(parents=True, exist_ok=True)
        if key_file.exists():
            key = key_file.read_text(encoding="utf-8").strip()
            if key:
                self.app_secret_key = key
                return key
        generated = Fernet.generate_key().decode("utf-8")
        key_file.write_text(generated, encoding="utf-8")
        self.app_secret_key = generated
        return generated


def _load_yaml_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    project_root = Path.cwd()
    yaml_cfg = _load_yaml_file(project_root / "configs" / "config.yaml")
    app_cfg = yaml_cfg.get("app", {})
    agent_cfg = yaml_cfg.get("agent", {})
    log_cfg = yaml_cfg.get("logging", {})

    settings = Settings(
        project_root=project_root,
        yaml_config=yaml_cfg,
    )
    if "offline_mode" in app_cfg and "OFFLINE_MODE" not in _env_keys():
        settings.offline_mode = bool(app_cfg["offline_mode"])
    if "max_iterations" in agent_cfg:
        settings.max_iterations = int(agent_cfg["max_iterations"])
    if "approval_timeout_seconds" in agent_cfg:
        settings.approval_timeout_seconds = int(agent_cfg["approval_timeout_seconds"])
    if "context_compaction_ratio" in agent_cfg:
        settings.context_compaction_ratio = float(agent_cfg["context_compaction_ratio"])
    if "preserve_recent_turns" in agent_cfg:
        settings.preserve_recent_turns = int(agent_cfg["preserve_recent_turns"])
    if "level" in log_cfg and "LOG_LEVEL" not in _env_keys():
        settings.log_level = str(log_cfg["level"])

    sandbox_cfg = yaml_cfg.get("sandbox", {})
    env_k = _env_keys()
    if "mode" in sandbox_cfg and "EXEC_SANDBOX_MODE" not in env_k:
        settings.exec_sandbox_mode = str(sandbox_cfg["mode"])
    if "docker_image" in sandbox_cfg and "EXEC_DOCKER_IMAGE" not in env_k:
        settings.exec_docker_image = str(sandbox_cfg["docker_image"])
    if "docker_network" in sandbox_cfg and "EXEC_DOCKER_NETWORK" not in env_k:
        settings.exec_docker_network = str(sandbox_cfg["docker_network"])
    if "docker_cpus" in sandbox_cfg and "EXEC_DOCKER_CPUS" not in env_k:
        settings.exec_docker_cpus = float(sandbox_cfg["docker_cpus"])
    if "docker_memory" in sandbox_cfg and "EXEC_DOCKER_MEMORY" not in env_k:
        settings.exec_docker_memory = str(sandbox_cfg["docker_memory"])
    if "docker_pids_limit" in sandbox_cfg and "EXEC_DOCKER_PIDS_LIMIT" not in env_k:
        settings.exec_docker_pids_limit = int(sandbox_cfg["docker_pids_limit"])
    if "docker_readonly_root" in sandbox_cfg and "EXEC_DOCKER_READONLY_ROOT" not in env_k:
        settings.exec_docker_readonly_root = bool(sandbox_cfg["docker_readonly_root"])

    settings.ensure_secret_key()
    return settings


def _env_keys() -> set[str]:
    import os
    return set(os.environ.keys())
