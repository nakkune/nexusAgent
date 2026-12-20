from __future__ import annotations

import ipaddress
import socket
from pathlib import Path
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken


class SecretVault:
    """Fernet 기반 API 키 및 민감 헤더 암복호화/마스킹 유틸리티."""

    def __init__(self, secret_key: str) -> None:
        self._fernet = Fernet(secret_key.encode("utf-8"))

    def encrypt(self, plaintext: str | None) -> str | None:
        if not plaintext:
            return None
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, token: str | None) -> str | None:
        if not token:
            return None
        try:
            return self._fernet.decrypt(token.encode("utf-8")).decode("utf-8")
        except InvalidToken:
            return None

    @staticmethod
    def mask(secret: str | None) -> str | None:
        if not secret:
            return None
        if len(secret) <= 8:
            return "*" * len(secret)
        return f"{secret[:4]}***{secret[-4:]}"


def validate_safe_path(workspace_root: Path, rel_path: str) -> Path:
    """Path Traversal 및 민감 파일(.env, .git) 접근을 차단하고 정규화된 경로를 반환한다."""
    root = workspace_root.resolve()
    candidate = (root / rel_path).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError(f"Access denied: '{rel_path}' escapes workspace root.")
    parts = candidate.relative_to(root).parts
    for part in parts:
        lowered = part.lower()
        if lowered == ".git" or lowered == ".env" or lowered.startswith(".env."):
            raise ValueError(f"Access denied: sensitive path '{part}' is protected.")
    return candidate


def _is_blocked_ip(ip_str: str) -> bool:
    ip_obj = ipaddress.ip_address(ip_str)
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_public_url(url: str) -> str:
    """SSRF 방어를 위해 http/https 스킴 및 사설/루프백/메타데이터 IP 대역을 차단한다."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: '{parsed.scheme}'")
    host = parsed.hostname
    if not host:
        raise ValueError("URL must include a hostname.")
    if host.lower() in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "169.254.169.254"):
        raise ValueError(f"SSRF protection blocked host: '{host}'")

    # 직접 IP 리터럴 검사
    try:
        if _is_blocked_ip(host):
            raise ValueError(f"SSRF protection blocked private/loopback IP: '{host}'")
        return url
    except ValueError as exc:
        if "SSRF" in str(exc):
            raise

    # DNS 해석 IP 검사
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise ValueError(f"Failed to resolve host '{host}': {exc}") from exc

    for info in infos:
        addr = info[4][0]
        if _is_blocked_ip(addr):
            raise ValueError(f"SSRF protection blocked resolved IP '{addr}' for '{host}'")
    return url
