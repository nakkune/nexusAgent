from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

_IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
}
_AGENT_GUIDE_CANDIDATES = ("AGENTS.md", "NEXUS.md", "CLAUDE.md")


class WorkspaceContextBuilder:
    """프로젝트 루트의 AGENTS.md, 디렉토리 트리, Git 상태 요약을 시스템 컨텍스트 블록으로 구성한다."""

    def __init__(self, max_agents_chars: int = 6000, max_tree_entries: int = 60) -> None:
        self.max_agents_chars = max_agents_chars
        self.max_tree_entries = max_tree_entries

    def _build_tree(self, root: Path, max_depth: int = 2) -> str:
        lines: list[str] = []
        count = 0
        for dirpath, dirnames, filenames in os.walk(root):
            rel = Path(dirpath).relative_to(root)
            depth = 0 if str(rel) == "." else len(rel.parts)
            if depth >= max_depth:
                dirnames[:] = []
            else:
                dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS)
            indent = "  " * depth
            if depth > 0:
                lines.append(f"{indent}{Path(dirpath).name}/")
                count += 1
            for fname in sorted(filenames):
                if fname.lower() in (".env",) or fname.lower().startswith(".env."):
                    continue
                lines.append(f"{indent}  {fname}" if depth > 0 else fname)
                count += 1
                if count >= self.max_tree_entries:
                    lines.append("... [tree truncated]")
                    return "\n".join(lines)
        return "\n".join(lines) if lines else "(empty workspace)"

    def _read_git_summary(self, root: Path) -> str:
        try:
            proc = subprocess.run(
                ["git", "status", "--short", "--branch"],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3,
                check=False,
            )
            if proc.returncode != 0:
                return ""
            return proc.stdout.strip()[:1500]
        except Exception:
            return ""

    def build_context(self, workspace_root: Path) -> dict[str, Any]:
        root = workspace_root.resolve()
        root.mkdir(parents=True, exist_ok=True)

        agents_md_path: str | None = None
        agents_md_content = ""
        for candidate in _AGENT_GUIDE_CANDIDATES:
            p = root / candidate
            if p.is_file():
                agents_md_path = candidate
                raw = p.read_text(encoding="utf-8", errors="replace")
                agents_md_content = raw[: self.max_agents_chars]
                if len(raw) > self.max_agents_chars:
                    agents_md_content += "\n... [AGENTS.md truncated]"
                break

        tree_preview = self._build_tree(root, max_depth=2)
        git_summary = self._read_git_summary(root)

        parts = [f"## Workspace Context\n- Root: `{root}`"]
        if git_summary:
            parts.append(f"### Git Status\n```\n{git_summary}\n```")
        if tree_preview:
            parts.append(f"### Directory Overview\n```\n{tree_preview}\n```")
        if agents_md_path and agents_md_content:
            parts.append(f"### Project Instructions ({agents_md_path})\n{agents_md_content}")

        return {
            "workspace_root": str(root),
            "agents_md_path": agents_md_path,
            "agents_md_content": agents_md_content,
            "git_summary": git_summary,
            "tree_preview": tree_preview,
            "system_prompt_block": "\n\n".join(parts),
        }
