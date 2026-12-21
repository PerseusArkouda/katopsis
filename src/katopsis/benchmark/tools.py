"""Zero-dependency read-only repository toolkit for paired A/B agent benchmarks."""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Any

SKIP_DIRS = frozenset({
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    ".pytest_cache",
    ".pytest_tmp",
    ".ruff_cache",
    "dist",
    "build",
})

MAP_FILENAME = "AI_CODEBASE_MAP.md"
MAX_READ_LINES = 250
MAX_READ_BYTES = 16_384
MAX_GLOB_LIMIT = 200
MAX_GREP_MATCHES = 100
MAX_GREP_FILE_BYTES = 512_000

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "list_dir",
        "description": "List files and subdirectories inside a repository-relative directory.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository-relative directory path (default '.').",
                },
            },
            "required": [],
        },
    },
    {
        "name": "glob_files",
        "description": "Find repository-relative file paths matching a glob pattern (e.g. '**/*.py').",
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Glob pattern relative to repository root.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of paths to return (default 100, max 200).",
                },
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "grep_text",
        "description": "Case-insensitive literal text search across repository files.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Literal substring to search for.",
                },
                "glob": {
                    "type": "string",
                    "description": "Optional glob pattern restricting searched files.",
                },
                "max_matches": {
                    "type": "integer",
                    "description": "Maximum number of matching lines to return (default 40, max 100).",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_file",
        "description": "Read a line range from a repository-relative text file (capped at 250 lines / 16KB).",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository-relative file path.",
                },
                "start_line": {
                    "type": "integer",
                    "description": "1-based start line (default 1).",
                },
                "end_line": {
                    "type": "integer",
                    "description": "1-based inclusive end line (default 200).",
                },
            },
            "required": ["path"],
        },
    },
]


class RepoToolkit:
    """Sandboxed, deterministic read-only file toolkit scoped to a repository root."""

    def __init__(self, root: Path, *, hide_map: bool = False) -> None:
        self.root = root.resolve()
        self.hide_map = hide_map

    def _is_hidden_map(self, rel_posix: str) -> bool:
        if not self.hide_map:
            return False
        name = rel_posix.rsplit("/", 1)[-1]
        return rel_posix == MAP_FILENAME or name == MAP_FILENAME

    def _is_sensitive_env(self, rel_posix: str) -> bool:
        name = rel_posix.rsplit("/", 1)[-1].lower()
        return name == ".env" or (name.startswith(".env.") and name != ".env.example")

    def _resolve_safe(self, rel_path: str) -> tuple[Path, str]:
        raw = (rel_path or ".").replace("\\", "/").strip()
        if not raw:
            raw = "."
        if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
            raise ValueError(f"Absolute paths are not allowed: {rel_path}")
        candidate = (self.root / raw).resolve()
        try:
            rel_obj = candidate.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(f"Path escapes repository root: {rel_path}") from exc
        rel_posix = rel_obj.as_posix()
        if self._is_sensitive_env(rel_posix):
            raise ValueError(f"Access denied for sensitive file: {rel_posix}")
        if rel_posix != "." and self._is_hidden_map(rel_posix):
            raise ValueError(f"Access denied: {rel_posix} is hidden in this arm")
        return candidate, rel_posix

    def _iter_repo_files(self) -> list[tuple[Path, str]]:
        results: list[tuple[Path, str]] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            base = Path(dirpath)
            for fname in sorted(filenames):
                full = base / fname
                try:
                    rel_posix = full.resolve().relative_to(self.root).as_posix()
                except ValueError:
                    continue
                if self._is_sensitive_env(rel_posix) or self._is_hidden_map(rel_posix):
                    continue
                results.append((full, rel_posix))
        results.sort(key=lambda item: item[1])
        return results

    def execute(self, name: str, args: dict[str, Any] | None = None) -> str:
        params = args or {}
        try:
            if name == "list_dir":
                return self._list_dir(str(params.get("path", ".")))
            if name == "glob_files":
                return self._glob_files(
                    str(params.get("pattern", "")),
                    int(params.get("limit", 100)),
                )
            if name == "grep_text":
                return self._grep_text(
                    str(params.get("query", "")),
                    str(params.get("glob", "")),
                    int(params.get("max_matches", 40)),
                )
            if name == "read_file":
                return self._read_file(
                    str(params.get("path", "")),
                    int(params.get("start_line", 1)),
                    int(params.get("end_line", 200)),
                )
        except (ValueError, TypeError, OSError) as exc:
            return f"ERROR: {exc}"
        return f"ERROR: Unknown tool '{name}'"

    def _list_dir(self, path: str) -> str:
        target, rel_posix = self._resolve_safe(path)
        if not target.is_dir():
            return f"ERROR: Directory not found: {rel_posix}"
        entries: list[str] = []
        for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name)):
            if child.name in SKIP_DIRS:
                continue
            try:
                child_rel = child.resolve().relative_to(self.root).as_posix()
            except ValueError:
                continue
            if self._is_sensitive_env(child_rel) or self._is_hidden_map(child_rel):
                continue
            suffix = "/" if child.is_dir() else ""
            entries.append(f"{child.name}{suffix}")
        if not entries:
            return "(empty directory)"
        return "\n".join(entries)

    def _glob_files(self, pattern: str, limit: int) -> str:
        pat = pattern.replace("\\", "/").strip()
        if not pat:
            return "ERROR: 'pattern' is required"
        capped_limit = max(1, min(MAX_GLOB_LIMIT, limit))
        matches: list[str] = []
        for _, rel_posix in self._iter_repo_files():
            if _match_glob(rel_posix, pat):
                matches.append(rel_posix)
                if len(matches) >= capped_limit:
                    break
        if not matches:
            return "(no matches)"
        return "\n".join(matches)

    def _grep_text(self, query: str, glob_pat: str, max_matches: int) -> str:
        if not query:
            return "ERROR: 'query' is required"
        needle = query.lower()
        pat = glob_pat.replace("\\", "/").strip()
        capped = max(1, min(MAX_GREP_MATCHES, max_matches))
        hits: list[str] = []
        for full, rel_posix in self._iter_repo_files():
            if pat and not _match_glob(rel_posix, pat):
                continue
            try:
                if full.stat().st_size > MAX_GREP_FILE_BYTES:
                    continue
                raw = full.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:4096]:
                continue
            text = raw.decode("utf-8", errors="replace")
            for idx, line in enumerate(text.splitlines(), start=1):
                if needle in line.lower():
                    snippet = line.strip()[:180]
                    hits.append(f"{rel_posix}:{idx}: {snippet}")
                    if len(hits) >= capped:
                        return "\n".join(hits)
        if not hits:
            return "(no matches)"
        return "\n".join(hits)

    def _read_file(self, path: str, start_line: int, end_line: int) -> str:
        if not path.strip():
            return "ERROR: 'path' is required"
        target, rel_posix = self._resolve_safe(path)
        if not target.is_file():
            return f"ERROR: File not found: {rel_posix}"
        raw = target.read_bytes()
        if b"\x00" in raw[:4096]:
            return f"ERROR: Binary file cannot be read as text: {rel_posix}"
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        total = len(lines)
        start = max(1, start_line)
        end = min(total, max(start, end_line), start + MAX_READ_LINES - 1)
        out_lines: list[str] = []
        total_bytes = 0
        truncated_bytes = False
        for idx in range(start, end + 1):
            entry = f"{idx}: {lines[idx - 1]}"
            encoded_len = len(entry.encode("utf-8")) + 1
            if out_lines and total_bytes + encoded_len > MAX_READ_BYTES:
                truncated_bytes = True
                break
            out_lines.append(entry)
            total_bytes += encoded_len
        header = f"# {rel_posix} (lines {start}-{start + len(out_lines) - 1} of {total})"
        if truncated_bytes:
            header += " [truncated at 16KB]"
        return header + "\n" + "\n".join(out_lines) if out_lines else f"# {rel_posix} (empty)"


def _match_glob(rel_posix: str, pattern: str) -> bool:
    """Match a POSIX relative path against simple glob patterns including '**/'."""
    if fnmatch.fnmatch(rel_posix, pattern):
        return True
    if pattern.startswith("**/"):
        return fnmatch.fnmatch(rel_posix, pattern[3:]) or fnmatch.fnmatch(
            rel_posix.rsplit("/", 1)[-1],
            pattern[3:],
        )
    return False
