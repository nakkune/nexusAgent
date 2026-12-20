from __future__ import annotations

import ipaddress
import re
import socket
from html import unescape
from urllib.parse import urlparse

import httpx
from fastmcp import FastMCP

mcp = FastMCP(
    name="web_tools",
    instructions="SSRF 방어가 적용된 안전한 웹 페이지 및 JSON API 조회 도구 모음",
)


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
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: '{parsed.scheme}'")
    host = parsed.hostname
    if not host:
        raise ValueError("URL must contain a hostname.")
    if host.lower() in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "169.254.169.254"):
        raise ValueError(f"SSRF protection blocked host: '{host}'")

    try:
        if _is_blocked_ip(host):
            raise ValueError(f"SSRF protection blocked private/loopback IP: '{host}'")
        return url
    except ValueError as exc:
        if "SSRF" in str(exc):
            raise

    infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    for info in infos:
        addr = info[4][0]
        if _is_blocked_ip(addr):
            raise ValueError(f"SSRF protection blocked resolved IP '{addr}' for '{host}'")
    return url


def _html_to_text(html: str) -> str:
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<br\s*/?>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"</(p|div|li|h[1-6]|tr)>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = unescape(cleaned)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln)


@mcp.tool()
async def fetch_url_markdown(url: str, max_chars: int = 12000) -> str:
    """공개 웹 페이지를 안전하게 가져와 정제된 텍스트로 반환한다."""
    safe_url = validate_public_url(url)
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=False) as client:
        resp = await client.get(safe_url, headers={"User-Agent": "NexusAgent/0.1"})
        resp.raise_for_status()
        text = _html_to_text(resp.text)
        if len(text) > max_chars:
            return text[:max_chars] + f"\n\n... [truncated: total {len(text)} chars]"
        return text


@mcp.tool()
async def fetch_json(url: str) -> dict | list:
    """공개 JSON API를 GET으로 조회한다."""
    safe_url = validate_public_url(url)
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=False) as client:
        resp = await client.get(safe_url, headers={"User-Agent": "NexusAgent/0.1", "Accept": "application/json"})
        resp.raise_for_status()
        return resp.json()


if __name__ == "__main__":
    mcp.run()
