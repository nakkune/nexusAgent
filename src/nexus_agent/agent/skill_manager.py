from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any, Literal

import yaml

_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)(.*)\Z", re.DOTALL)
_COMPANION_DIRS = ("scripts", "references", "resources", "examples")
_TEXT_COMPANION_EXTS = {
    ".md",
    ".txt",
    ".py",
    ".js",
    ".ts",
    ".json",
    ".yaml",
    ".yml",
    ".sh",
    ".ps1",
    ".sql",
    ".toml",
    ".html",
    ".css",
}


def validate_skill_name(name: str) -> str:
    """Validate skill slug against strict pattern (prevents path traversal)."""
    cleaned = str(name or "").strip()
    if not _SKILL_NAME_RE.match(cleaned):
        raise ValueError(
            f"Invalid skill name {name!r}. Use lowercase letters, digits, '-' or '_' (1-64 chars, starting with letter/digit)."
        )
    return cleaned


def _validate_scope(scope: str) -> Literal["workspace", "global"]:
    cleaned = str(scope or "").strip().lower()
    if cleaned not in ("workspace", "global"):
        raise ValueError(f"Invalid skill scope {scope!r}. Expected 'workspace' or 'global'.")
    return cleaned  # type: ignore[return-value]


class SkillManager:
    """Progressive Disclosure Skill (SKILL.md) loader and CRUD manager."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root.resolve()

    def _discovery_roots(self, workspace_root: Path) -> list[tuple[Path, Literal["global", "workspace"]]]:
        ws = workspace_root.resolve()
        roots: list[tuple[Path, Literal["global", "workspace"]]] = []
        seen: set[Path] = set()

        global_dir = (self.project_root / "skills").resolve()
        if global_dir != (ws / "skills").resolve():
            roots.append((global_dir, "global"))
            seen.add(global_dir)

        for candidate in (ws / "skills", ws / ".agents" / "skills"):
            resolved = candidate.resolve()
            if resolved not in seen:
                roots.append((resolved, "workspace"))
                seen.add(resolved)
        return roots

    def _parse_skill_file(
        self,
        skill_file: Path,
        scope: Literal["global", "workspace"],
        base_dir: Path,
    ) -> dict[str, Any] | None:
        resolved_file = skill_file.resolve()
        skill_dir = resolved_file.parent
        if not resolved_file.is_relative_to(base_dir.resolve()) or not resolved_file.is_file():
            return None

        raw_markdown = resolved_file.read_text(encoding="utf-8", errors="replace")
        meta: dict[str, Any] = {}
        body = raw_markdown
        match = _FRONTMATTER_RE.match(raw_markdown)
        if match:
            front_raw, body_raw = match.group(1), match.group(2)
            try:
                parsed = yaml.safe_load(front_raw)
                if isinstance(parsed, dict):
                    meta = parsed
            except yaml.YAMLError:
                meta = {}
            body = body_raw

        raw_name = str(meta.get("name") or skill_dir.name).strip()
        try:
            name = validate_skill_name(raw_name)
        except ValueError:
            return None

        body = body.strip()
        description = str(meta.get("description") or "").strip()
        if not description:
            for line in body.splitlines():
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    description = stripped[:160]
                    break

        raw_tags = meta.get("tags")
        if isinstance(raw_tags, list):
            tags = [str(t).strip() for t in raw_tags if str(t).strip()]
        elif isinstance(raw_tags, str):
            tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
        else:
            tags = []

        enabled_val = meta.get("enabled", True)
        if isinstance(enabled_val, bool):
            enabled = enabled_val
        elif isinstance(enabled_val, str):
            enabled = enabled_val.strip().lower() not in ("false", "0", "no", "off")
        else:
            enabled = bool(enabled_val)

        companion_files: list[str] = []
        for sub_name in _COMPANION_DIRS:
            sub_dir = (skill_dir / sub_name).resolve()
            if sub_dir.is_dir() and sub_dir.is_relative_to(skill_dir):
                for p in sorted(sub_dir.rglob("*")):
                    if p.is_file() and p.resolve().is_relative_to(skill_dir):
                        companion_files.append(p.resolve().relative_to(skill_dir).as_posix())
                        if len(companion_files) >= 20:
                            break
            if len(companion_files) >= 20:
                break

        return {
            "name": name,
            "scope": scope,
            "description": description,
            "tags": tags,
            "enabled": enabled,
            "path": str(resolved_file),
            "dir_path": str(skill_dir),
            "companion_files": companion_files,
            "char_count": len(body),
            "overrides_global": False,
            "body": body,
            "raw_markdown": raw_markdown,
        }

    def _discover_all(self, workspace_root: Path) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for base_dir, scope in self._discovery_roots(workspace_root):
            if not base_dir.is_dir():
                continue
            for entry in sorted(base_dir.iterdir()):
                if not entry.is_dir():
                    continue
                skill_file = entry / "SKILL.md"
                if not skill_file.is_file():
                    continue
                parsed = self._parse_skill_file(skill_file, scope, base_dir)
                if parsed is not None:
                    found.append(parsed)
        return found

    @staticmethod
    def _strip_content(skill: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in skill.items() if k not in ("body", "raw_markdown")}

    def list_skills(self, workspace_root: Path, include_disabled: bool = True) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        for item in self._discover_all(workspace_root):
            name = item["name"]
            if name in merged and merged[name]["scope"] == "global" and item["scope"] == "workspace":
                item["overrides_global"] = True
            merged[name] = item

        items = list(merged.values())
        if not include_disabled:
            items = [s for s in items if s["enabled"]]
        items.sort(key=lambda s: (s["scope"] != "workspace", s["name"]))
        return [self._strip_content(s) for s in items]

    def get_skill(
        self,
        name: str,
        workspace_root: Path,
        scope: str | None = None,
    ) -> dict[str, Any] | None:
        valid_name = validate_skill_name(name)
        target_scope = _validate_scope(scope) if scope is not None else None

        match: dict[str, Any] | None = None
        has_global = False
        for item in self._discover_all(workspace_root):
            if item["name"] != valid_name:
                continue
            if item["scope"] == "global":
                has_global = True
            if target_scope is not None and item["scope"] != target_scope:
                continue
            if item["scope"] == "workspace" and has_global:
                item["overrides_global"] = True
            match = item
        return match

    def load_skill_for_agent(
        self,
        name: str,
        workspace_root: Path,
        include_files: bool = False,
    ) -> dict[str, Any]:
        skill = self.get_skill(name, workspace_root)
        if skill is None:
            raise ValueError(f"Skill '{name}' was not found.")
        if not skill["enabled"]:
            raise ValueError(f"Skill '{skill['name']}' is currently disabled.")

        companion_contents: dict[str, str] = {}
        if include_files and skill["companion_files"]:
            skill_dir = Path(skill["dir_path"]).resolve()
            for rel_path in skill["companion_files"]:
                if len(companion_contents) >= 5:
                    break
                target = (skill_dir / rel_path).resolve()
                if not target.is_relative_to(skill_dir) or not target.is_file():
                    continue
                if target.suffix.lower() not in _TEXT_COMPANION_EXTS:
                    continue
                try:
                    companion_contents[rel_path] = target.read_text(encoding="utf-8", errors="replace")[:4000]
                except OSError:
                    continue

        return {
            "name": skill["name"],
            "scope": skill["scope"],
            "description": skill["description"],
            "tags": skill["tags"],
            "path": skill["path"],
            "body": skill["body"],
            "char_count": skill["char_count"],
            "companion_files": skill["companion_files"],
            "companion_contents": companion_contents,
        }

    def save_skill(
        self,
        name: str,
        description: str,
        body: str,
        scope: Literal["workspace", "global"],
        workspace_root: Path,
        tags: list[str] | None = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        valid_name = validate_skill_name(name)
        valid_scope = _validate_scope(scope)
        clean_desc = str(description or "").strip()
        clean_tags = [str(t).strip() for t in (tags or []) if str(t).strip()]
        clean_body = str(body or "").strip()

        base_dir = (
            (workspace_root.resolve() / "skills")
            if valid_scope == "workspace"
            else (self.project_root / "skills")
        ).resolve()
        target_dir = (base_dir / valid_name).resolve()
        if not target_dir.is_relative_to(base_dir):
            raise ValueError("Invalid skill target directory.")

        frontmatter_obj = {
            "name": valid_name,
            "description": clean_desc,
            "tags": clean_tags,
            "enabled": bool(enabled),
        }
        frontmatter_yaml = yaml.safe_dump(
            frontmatter_obj,
            allow_unicode=True,
            sort_keys=False,
        ).strip()
        content = f"---\n{frontmatter_yaml}\n---\n\n{clean_body}\n"

        target_dir.mkdir(parents=True, exist_ok=True)
        skill_file = target_dir / "SKILL.md"
        skill_file.write_text(content, encoding="utf-8", errors="replace")

        parsed = self._parse_skill_file(skill_file, valid_scope, base_dir)
        if parsed is None:
            raise ValueError("Failed to parse saved SKILL.md.")
        return parsed

    def delete_skill(
        self,
        name: str,
        scope: Literal["workspace", "global"],
        workspace_root: Path,
    ) -> dict[str, Any]:
        valid_name = validate_skill_name(name)
        valid_scope = _validate_scope(scope)

        if valid_scope == "workspace":
            ws = workspace_root.resolve()
            candidate_bases = [ws / "skills", ws / ".agents" / "skills"]
        else:
            candidate_bases = [self.project_root / "skills"]

        for base in candidate_bases:
            base_resolved = base.resolve()
            target_dir = (base_resolved / valid_name).resolve()
            if not target_dir.is_relative_to(base_resolved):
                raise ValueError("Invalid skill path.")
            if (target_dir / "SKILL.md").is_file():
                shutil.rmtree(target_dir)
                return {"deleted": True, "name": valid_name, "scope": valid_scope}

        raise FileNotFoundError(f"Skill '{valid_name}' not found in scope '{valid_scope}'.")

    def build_catalog_prompt_block(self, workspace_root: Path, max_skills: int = 25) -> str:
        skills = self.list_skills(workspace_root, include_disabled=False)[:max_skills]
        if not skills:
            return ""
        lines = [
            "[Available Skills — Progressive Disclosure]",
            '아래 Skill은 필요한 작업일 때만 `agent__load_skill(skill_name="<name>")` 도구를 호출해 상세 지침을 로드하세요:',
        ]
        for s in skills:
            desc = s["description"] or "(설명 없음)"
            lines.append(f"- {s['name']} ({s['scope']}): {desc}")
        return "\n".join(lines)
