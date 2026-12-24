from __future__ import annotations

import difflib
import re
import uuid
from pathlib import Path
from typing import Any

_HUNK_RE = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")


def _apply_patch_preview(original: str, patch_text: str) -> str:
    """원본 파일을 수정하지 않고 unified diff 적용 결과를 미리 계산한다."""
    orig_lines = original.splitlines(keepends=True)
    has_trailing_nl = original.endswith("\n") if original else True
    patch_lines = patch_text.splitlines(keepends=True)
    hunks: list[tuple[int, list[str]]] = []
    i = 0
    while i < len(patch_lines):
        m = _HUNK_RE.match(patch_lines[i])
        if m:
            old_start = int(m.group(1))
            body: list[str] = []
            i += 1
            while i < len(patch_lines):
                bl = patch_lines[i]
                if _HUNK_RE.match(bl) or bl.startswith("diff --git "):
                    break
                if bl.startswith((" ", "+", "-")):
                    body.append(bl)
                i += 1
            hunks.append((old_start, body))
        else:
            i += 1
    if not hunks:
        raise ValueError("No valid unified diff hunks.")

    result = list(orig_lines)
    running_offset = 0
    for old_start, body in hunks:
        expected_old = [ln[1:] for ln in body if ln[0] in (" ", "-")]
        replacement_new = [ln[1:] for ln in body if ln[0] in (" ", "+")]
        base_idx = max(0, (old_start - 1 if old_start > 0 else 0) + running_offset)
        matched_idx: int | None = None
        if not expected_old:
            matched_idx = min(base_idx, len(result))
        else:
            for delta in (0, -1, 1, -2, 2, -3, 3):
                pos = base_idx + delta
                if pos < 0 or pos + len(expected_old) > len(result):
                    continue
                if all(result[pos + k].rstrip("\r\n") == expected_old[k].rstrip("\r\n") for k in range(len(expected_old))):
                    matched_idx = pos
                    break
        if matched_idx is None:
            raise ValueError("Preview hunk mismatch.")
        fixed_new = [
            (n + "\n") if (not n.endswith(("\n", "\r\n")) and (idx < len(replacement_new) - 1 or has_trailing_nl)) else n
            for idx, n in enumerate(replacement_new)
        ]
        result[matched_idx : matched_idx + len(expected_old)] = fixed_new
        running_offset += len(fixed_new) - len(expected_old)
    return "".join(result)


class SnapshotManager:
    """워크스페이스 파일 변경 전후 스냅샷, Unified Diff 생성 및 1-Click 롤백 관리자."""

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = workspace_root.resolve()

    def _safe_resolve(self, rel_path: str) -> Path:
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        target = (self.workspace_root / rel_path).resolve()
        if not target.is_relative_to(self.workspace_root):
            raise ValueError(f"Access denied: '{rel_path}' escapes WORKSPACE_ROOT.")
        for part in target.relative_to(self.workspace_root).parts:
            low = part.lower()
            if low == ".git" or low == ".env" or low.startswith(".env.") or low.endswith((".key", ".pem")):
                raise ValueError(f"Access denied: protected path '{part}'.")
        return target

    def capture_before(self, rel_path: str) -> dict[str, Any]:
        try:
            target = self._safe_resolve(rel_path)
            if target.is_file():
                return {
                    "rel_path": rel_path,
                    "existed": True,
                    "content": target.read_text(encoding="utf-8", errors="replace"),
                }
            return {"rel_path": rel_path, "existed": False, "content": None}
        except Exception:
            return {"rel_path": rel_path, "existed": False, "content": None}

    @staticmethod
    def compute_diff(rel_path: str, before_content: str | None, after_content: str | None) -> tuple[str, int, int]:
        before_lines = (before_content or "").splitlines(keepends=True)
        after_lines = (after_content or "").splitlines(keepends=True)
        diff_lines = list(
            difflib.unified_diff(
                before_lines,
                after_lines,
                fromfile=f"a/{rel_path}" if before_content is not None else "/dev/null",
                tofile=f"b/{rel_path}" if after_content is not None else "/dev/null",
            )
        )
        additions = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        deletions = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        return "".join(diff_lines), additions, deletions

    def build_preview_diff(self, namespaced_tool: str, arguments: dict[str, Any]) -> str | None:
        rel_path = arguments.get("rel_path")
        if not rel_path or not isinstance(rel_path, str):
            return None
        tool_short = namespaced_tool.split("__", 1)[-1]
        if tool_short not in {"write_file", "edit_file", "apply_patch", "delete_file"}:
            return None

        before_state = self.capture_before(rel_path)
        before_text = before_state["content"] if before_state["existed"] else None
        try:
            if tool_short == "write_file":
                after_text = str(arguments.get("content", ""))
                diff_str, _, _ = self.compute_diff(rel_path, before_text, after_text)
                return diff_str or None
            if tool_short == "delete_file":
                if not before_state["existed"]:
                    return None
                diff_str, _, _ = self.compute_diff(rel_path, before_text, None)
                return diff_str or None
            if tool_short == "edit_file":
                if before_text is None:
                    return None
                target = str(arguments.get("target", ""))
                replacement = str(arguments.get("replacement", ""))
                replace_all = bool(arguments.get("replace_all", False))
                if not target or target not in before_text:
                    return None
                after_text = before_text.replace(target, replacement) if replace_all else before_text.replace(target, replacement, 1)
                diff_str, _, _ = self.compute_diff(rel_path, before_text, after_text)
                return diff_str or None
            if tool_short == "apply_patch":
                patch_text = str(arguments.get("unified_diff", ""))
                if before_text is None:
                    return patch_text or None
                try:
                    after_text = _apply_patch_preview(before_text, patch_text)
                    diff_str, _, _ = self.compute_diff(rel_path, before_text, after_text)
                    return diff_str or patch_text or None
                except Exception:
                    return patch_text or None
        except Exception:
            return None
        return None

    def build_snapshot_record(
        self,
        conversation_id: str,
        tool_execution_id: str | None,
        operation: str,
        rel_path: str,
        before_state: dict[str, Any],
    ) -> dict[str, Any]:
        target = self._safe_resolve(rel_path)
        after_content: str | None = None
        if target.is_file():
            after_content = target.read_text(encoding="utf-8", errors="replace")
        before_content = before_state.get("content") if before_state.get("existed") else None
        diff_str, additions, deletions = self.compute_diff(rel_path, before_content, after_content)
        return {
            "id": f"snp_{uuid.uuid4().hex[:12]}",
            "conversation_id": conversation_id,
            "tool_execution_id": tool_execution_id,
            "rel_path": rel_path,
            "operation": operation,
            "existed_before": bool(before_state.get("existed", False)),
            "before_content": before_content,
            "after_content": after_content,
            "unified_diff": diff_str,
            "additions": additions,
            "deletions": deletions,
            "is_rolled_back": False,
        }

    def restore_snapshot(
        self,
        rel_path: str,
        existed_before: bool,
        before_content: str | None,
    ) -> dict[str, Any]:
        target = self._safe_resolve(rel_path)
        if existed_before:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(before_content or "", encoding="utf-8")
            return {"rel_path": rel_path, "restored": True, "action": "restored_content"}
        if target.exists() and target.is_file():
            target.unlink()
            return {"rel_path": rel_path, "restored": True, "action": "deleted_created_file"}
        return {"rel_path": rel_path, "restored": True, "action": "already_absent"}
