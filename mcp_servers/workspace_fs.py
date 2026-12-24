from __future__ import annotations

import ast
import difflib
import fnmatch
import os
import re
import shutil
from pathlib import Path

from fastmcp import FastMCP

mcp = FastMCP(
    name="workspace_fs",
    instructions="지정된 WORKSPACE_ROOT 내 파일을 안전하게 조회·검색·정밀 패치·작성·리포맵 분석하는 도구 모음",
)

ROOT_DIR = Path(os.environ.get("WORKSPACE_ROOT", "./workspace")).resolve()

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


def _is_protected_name(name: str) -> bool:
    low = name.lower()
    return low == ".git" or low == ".env" or low.startswith(".env.") or low.endswith(".key") or low.endswith(".pem")


def _safe_resolve(rel_path: str) -> Path:
    ROOT_DIR.mkdir(parents=True, exist_ok=True)
    target = (ROOT_DIR / rel_path).resolve()
    if not target.is_relative_to(ROOT_DIR):
        raise ValueError(f"Access denied: '{rel_path}' escapes WORKSPACE_ROOT.")
    for part in target.relative_to(ROOT_DIR).parts:
        if _is_protected_name(part):
            raise ValueError(f"Access denied: protected path '{part}'.")
    return target


def _compute_unified_diff(rel_path: str, before: str, after: str) -> tuple[str, int, int]:
    before_lines = before.splitlines(keepends=True)
    after_lines = after.splitlines(keepends=True)
    diff_lines = list(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
        )
    )
    additions = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    deletions = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
    return "".join(diff_lines), additions, deletions


def _iter_workspace_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS and not _is_protected_name(d))
        for fname in sorted(filenames):
            if _is_protected_name(fname):
                continue
            out.append(Path(dirpath) / fname)
    return out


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
def read_file_range(rel_path: str, start_line: int = 1, end_line: int = 200) -> dict:
    """워크스페이스 내 파일의 지정된 줄 범위를 1-based 줄 번호와 함께 읽는다."""
    target = _safe_resolve(rel_path)
    if not target.is_file():
        raise ValueError(f"File not found: {rel_path}")
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    total_lines = len(lines)
    s = max(1, int(start_line))
    e = min(total_lines, max(s, int(end_line))) if total_lines else 0
    selected = lines[s - 1 : e] if total_lines else []
    numbered = "\n".join(f"{idx:4d} | {line}" for idx, line in enumerate(selected, start=s))
    return {
        "rel_path": rel_path,
        "start_line": s if total_lines else 0,
        "end_line": e,
        "total_lines": total_lines,
        "truncated": e < total_lines,
        "content": numbered,
    }


@mcp.tool()
def write_file(rel_path: str, content: str) -> str:
    """워크스페이스 내 파일을 생성하거나 덮어쓴다."""
    target = _safe_resolve(rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Successfully wrote {len(content.encode('utf-8'))} bytes to {rel_path}"


@mcp.tool()
def edit_file(rel_path: str, target: str, replacement: str, replace_all: bool = False) -> dict:
    """파일 내 정확한 문자열 블록(target)을 replacement로 부분 치환하고 unified diff를 반환한다."""
    if not target:
        raise ValueError("target must not be empty.")
    file_path = _safe_resolve(rel_path)
    if not file_path.is_file():
        raise ValueError(f"File not found: {rel_path}")
    before = file_path.read_text(encoding="utf-8", errors="replace")
    count = before.count(target)
    if count == 0:
        raise ValueError(f"target text not found in '{rel_path}'.")
    if count > 1 and not replace_all:
        raise ValueError(
            f"target text matched {count} locations in '{rel_path}'. Provide more context or set replace_all=True."
        )
    after = before.replace(target, replacement) if replace_all else before.replace(target, replacement, 1)
    replacements = count if replace_all else 1
    file_path.write_text(after, encoding="utf-8")
    diff_str, additions, deletions = _compute_unified_diff(rel_path, before, after)
    return {
        "rel_path": rel_path,
        "replacements": replacements,
        "additions": additions,
        "deletions": deletions,
        "unified_diff": diff_str,
    }


_HUNK_RE = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")


def _apply_unified_diff_text(original: str, patch_text: str) -> tuple[str, int]:
    """Unified diff hunk들을 파싱하고 ±3줄 오프셋 보정을 지원하며 원자적으로 적용한다."""
    orig_lines = original.splitlines(keepends=True)
    has_trailing_nl = original.endswith("\n") if original else True
    patch_lines = patch_text.splitlines(keepends=True)

    hunks: list[tuple[int, list[str]]] = []
    i = 0
    while i < len(patch_lines):
        line = patch_lines[i]
        m = _HUNK_RE.match(line)
        if m:
            old_start = int(m.group(1))
            body: list[str] = []
            i += 1
            while i < len(patch_lines):
                bl = patch_lines[i]
                if _HUNK_RE.match(bl) or bl.startswith("diff --git "):
                    break
                if bl.startswith("\\ No newline"):
                    i += 1
                    continue
                if bl.startswith((" ", "+", "-")):
                    body.append(bl)
                i += 1
            hunks.append((old_start, body))
        else:
            i += 1

    if not hunks:
        raise ValueError("No valid unified diff hunks (@@ -a,b +c,d @@) found.")

    def _norm(s: str) -> str:
        return s.rstrip("\r\n")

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
            candidates = [0, -1, 1, -2, 2, -3, 3]
            for delta in candidates:
                pos = base_idx + delta
                if pos < 0 or pos + len(expected_old) > len(result):
                    continue
                if all(_norm(result[pos + k]) == _norm(expected_old[k]) for k in range(len(expected_old))):
                    matched_idx = pos
                    break
        if matched_idx is None:
            raise ValueError(f"Hunk at line {old_start} failed to match target file content.")

        # Preserve trailing newline consistency
        fixed_new: list[str] = []
        for idx, nline in enumerate(replacement_new):
            if not nline.endswith(("\n", "\r\n")) and (idx < len(replacement_new) - 1 or has_trailing_nl):
                fixed_new.append(nline + "\n")
            else:
                fixed_new.append(nline)

        result[matched_idx : matched_idx + len(expected_old)] = fixed_new
        running_offset += len(fixed_new) - len(expected_old)

    return "".join(result), len(hunks)


@mcp.tool()
def apply_patch(rel_path: str, unified_diff: str) -> dict:
    """Unified diff 패치를 대상 파일에 원자적으로 적용한다."""
    file_path = _safe_resolve(rel_path)
    if not file_path.is_file():
        raise ValueError(f"File not found: {rel_path}")
    before = file_path.read_text(encoding="utf-8", errors="replace")
    after, hunks_applied = _apply_unified_diff_text(before, unified_diff)
    file_path.write_text(after, encoding="utf-8")
    diff_str, additions, deletions = _compute_unified_diff(rel_path, before, after)
    return {
        "rel_path": rel_path,
        "hunks_applied": hunks_applied,
        "additions": additions,
        "deletions": deletions,
        "unified_diff": diff_str,
    }


@mcp.tool()
def delete_file(rel_path: str) -> dict:
    """워크스페이스 내 단일 파일을 삭제한다."""
    target = _safe_resolve(rel_path)
    if not target.exists():
        raise ValueError(f"File not found: {rel_path}")
    if target.is_dir():
        raise ValueError(f"Refusing to delete directory with delete_file: {rel_path}")
    size = target.stat().st_size
    target.unlink()
    return {"rel_path": rel_path, "deleted": True, "size_bytes": size}


@mcp.tool()
def move_file(src_path: str, dst_path: str) -> dict:
    """워크스페이스 내 파일을 이동하거나 이름을 변경한다."""
    src = _safe_resolve(src_path)
    dst = _safe_resolve(dst_path)
    if not src.exists():
        raise ValueError(f"Source not found: {src_path}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return {"src_path": src_path, "dst_path": dst_path, "moved": True}


@mcp.tool()
def glob_files(pattern: str = "**/*", rel_path: str = ".", max_results: int = 200) -> list[str]:
    """워크스페이스 내 파일을 glob 패턴으로 탐색한다(.git, .venv, node_modules 등 자동 제외)."""
    root = _safe_resolve(rel_path)
    if not root.is_dir():
        raise ValueError(f"Not a directory: {rel_path}")
    results: list[str] = []
    limit = max(1, min(int(max_results), 1000))
    for file in _iter_workspace_files(root):
        rel_to_root = str(file.relative_to(root)).replace("\\", "/")
        rel_to_ws = str(file.relative_to(ROOT_DIR)).replace("\\", "/")
        matched = (
            fnmatch.fnmatch(rel_to_root, pattern)
            or fnmatch.fnmatch(file.name, pattern)
            or (pattern.startswith("**/") and fnmatch.fnmatch(rel_to_root, pattern[3:]))
        )
        if matched:
            results.append(rel_to_ws)
            if len(results) >= limit:
                break
    return results


@mcp.tool()
def grep_code(
    pattern: str,
    rel_path: str = ".",
    file_glob: str = "*",
    regex: bool = True,
    context_lines: int = 1,
    max_matches: int = 80,
) -> list[dict]:
    """워크스페이스 코드에서 정규식 또는 문자열 패턴을 검색하고 전후 문맥을 함께 반환한다."""
    if not pattern:
        return []
    root = _safe_resolve(rel_path)
    compiled = re.compile(pattern) if regex else None
    ctx = max(0, min(int(context_lines), 5))
    limit = max(1, min(int(max_matches), 300))
    matches: list[dict] = []

    files = [root] if root.is_file() else _iter_workspace_files(root)
    for file in files:
        if file_glob and file_glob != "*" and not fnmatch.fnmatch(file.name, file_glob):
            continue
        try:
            lines = file.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            continue
        rel_ws = str(file.relative_to(ROOT_DIR)).replace("\\", "/")
        for idx, line in enumerate(lines):
            hit = bool(compiled.search(line)) if compiled is not None else (pattern in line)
            if hit:
                entry: dict = {
                    "file": rel_ws,
                    "line": idx + 1,
                    "text": line[:240],
                }
                if ctx > 0:
                    entry["before"] = [lines[j][:200] for j in range(max(0, idx - ctx), idx)]
                    entry["after"] = [lines[j][:200] for j in range(idx + 1, min(len(lines), idx + 1 + ctx))]
                matches.append(entry)
                if len(matches) >= limit:
                    return matches
    return matches


def _extract_python_symbols(file_path: Path) -> list[str]:
    try:
        src = file_path.read_text(encoding="utf-8", errors="ignore")
        tree = ast.parse(src, filename=str(file_path))
    except Exception:
        return []
    symbols: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))][:8]
            suffix = f"({', '.join(methods)})" if methods else ""
            symbols.append(f"class {node.name}{suffix}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
            symbols.append(f"{prefix} {node.name}()")
    return symbols[:20]


@mcp.tool()
def repo_map(rel_path: str = ".", max_depth: int = 3, include_symbols: bool = True, max_files: int = 120) -> dict:
    """디렉토리 트리와 Python AST 최상위 심볼(클래스/함수) 요약을 생성한다."""
    root = _safe_resolve(rel_path)
    if not root.is_dir():
        raise ValueError(f"Not a directory: {rel_path}")

    depth_limit = max(1, min(int(max_depth), 6))
    file_limit = max(10, min(int(max_files), 300))
    tree_lines: list[str] = []
    symbols_map: dict[str, list[str]] = {}
    file_count = 0

    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        depth = 0 if str(rel_dir) == "." else len(rel_dir.parts)
        if depth >= depth_limit:
            dirnames[:] = []
        else:
            dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS and not _is_protected_name(d))
        indent = "  " * depth
        if depth > 0:
            tree_lines.append(f"{indent}{Path(dirpath).name}/")
        for fname in sorted(filenames):
            if _is_protected_name(fname):
                continue
            file_count += 1
            if file_count > file_limit:
                break
            fpath = Path(dirpath) / fname
            rel_ws = str(fpath.relative_to(ROOT_DIR)).replace("\\", "/")
            tree_lines.append(f"{indent}  {fname}" if depth > 0 else fname)
            if include_symbols and fpath.suffix == ".py":
                syms = _extract_python_symbols(fpath)
                if syms:
                    symbols_map[rel_ws] = syms
        if file_count > file_limit:
            tree_lines.append("... [repo_map truncated]")
            break

    return {
        "root": str(root.relative_to(ROOT_DIR)).replace("\\", "/") if root != ROOT_DIR else ".",
        "file_count": min(file_count, file_limit),
        "truncated": file_count > file_limit,
        "tree": "\n".join(tree_lines),
        "python_symbols": symbols_map,
    }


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
