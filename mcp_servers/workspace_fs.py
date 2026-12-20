from __future__ import annotations

import os
from pathlib import Path

from fastmcp import FastMCP

mcp = FastMCP(
    name="workspace_fs",
    instructions="지정된 WORKSPACE_ROOT 내 파일을 안전하게 조회·검색·작성하는 도구 모음",
)

ROOT_DIR = Path(os.environ.get("WORKSPACE_ROOT", "./workspace")).resolve()


def _safe_resolve(rel_path: str) -> Path:
    ROOT_DIR.mkdir(parents=True, exist_ok=True)
    target = (ROOT_DIR / rel_path).resolve()
    if not target.is_relative_to(ROOT_DIR):
        raise ValueError(f"Access denied: '{rel_path}' escapes WORKSPACE_ROOT.")
    for part in target.relative_to(ROOT_DIR).parts:
        low = part.lower()
        if low == ".git" or low == ".env" or low.startswith(".env."):
            raise ValueError(f"Access denied: protected path '{part}'.")
    return target


@mcp.tool()
def get_workspace_info() -> dict:
    """현재 에이전트가 접근 중인 워크스페이스의 절대 경로와 상태를 반환한다."""
    ROOT_DIR.mkdir(parents=True, exist_ok=True)
    return {
        "workspace_root": str(ROOT_DIR),
        "cwd": str(Path.cwd().resolve()),
        "exists": ROOT_DIR.exists(),
    }


@mcp.tool()
def list_dir(rel_path: str = ".") -> list[dict]:
    """워크스페이스 내 디렉토리 항목을 조회한다."""
    target = _safe_resolve(rel_path)
    if not target.is_dir():
        raise ValueError(f"Not a directory: {rel_path}")
    items = []
    for p in sorted(target.iterdir()):
        if p.name.lower() in (".git", ".env") or p.name.lower().startswith(".env."):
            continue
        items.append(
            {
                "name": p.name,
                "is_dir": p.is_dir(),
                "size": p.stat().st_size if p.is_file() else 0,
            }
        )
    return items


@mcp.tool()
def read_file(rel_path: str, max_chars: int = 12000) -> str:
    """워크스페이스 내 텍스트 파일 내용을 읽는다."""
    target = _safe_resolve(rel_path)
    if not target.is_file():
        raise ValueError(f"File not found: {rel_path}")
    content = target.read_text(encoding="utf-8", errors="replace")
    if len(content) > max_chars:
        return content[:max_chars] + f"\n\n... [truncated: total {len(content)} chars]"
    return content


@mcp.tool()
def write_file(rel_path: str, content: str) -> str:
    """워크스페이스 내 파일을 생성하거나 덮어쓴다."""
    target = _safe_resolve(rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Successfully wrote {len(content.encode('utf-8'))} bytes to {rel_path}"


@mcp.tool()
def search_text(query: str, rel_path: str = ".", max_matches: int = 50) -> list[dict]:
    """워크스페이스 내 텍스트 파일에서 문자열을 검색한다."""
    root = _safe_resolve(rel_path)
    if not query:
        return []
    matches: list[dict] = []
    for file in sorted(root.rglob("*")):
        if not file.is_file():
            continue
        if any(part.lower() in (".git", ".env") for part in file.relative_to(ROOT_DIR).parts):
            continue
        try:
            text = file.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if query in line:
                matches.append(
                    {
                        "file": str(file.relative_to(ROOT_DIR)).replace("\\", "/"),
                        "line": lineno,
                        "text": line[:200],
                    }
                )
                if len(matches) >= max_matches:
                    return matches
    return matches


@mcp.resource("workspace://readme")
def get_workspace_readme() -> str:
    """워크스페이스 README 문서를 리소스로 제공한다."""
    readme = ROOT_DIR / "README.md"
    if readme.exists():
        return readme.read_text(encoding="utf-8", errors="replace")
    return "No README.md found in workspace."


@mcp.prompt()
def summarize_workspace(focus: str = "overview") -> str:
    """워크스페이스 분석용 프롬프트 템플릿."""
    return (
        f"workspace_fs 도구를 사용해 작업 디렉토리의 파일을 조사하고 '{focus}' 관점에서 "
        "구조와 핵심 내용을 한국어로 요약해 주세요."
    )


if __name__ == "__main__":
    mcp.run()
