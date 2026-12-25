from __future__ import annotations

import os
import subprocess
from collections import Counter
from pathlib import Path

from katopsis.models import GitCommit, GitContext


def _normalize_rel_set(paths: set[str] | None) -> set[str]:
    return {p.replace("\\", "/").lstrip("./") for p in (paths or set()) if p}


def is_excluded_status_line(
    status_line: str,
    excluded_rel_paths: set[str] | None = None,
    prefix: str = "",
    root: Path | None = None,
) -> bool:
    """Return True if a `git status --short` line refers only to excluded map paths."""
    excluded = _normalize_rel_set(excluded_rel_paths)
    raw = status_line[3:].strip() if len(status_line) > 3 else status_line.strip()
    if not raw:
        return True
    parts = raw.split(" -> ")
    norm_prefix = prefix.replace("\\", "/")
    extracted: list[str] = []
    for part in parts:
        cleaned = part.strip().strip('"').replace("\\", "/").lstrip("./")
        if norm_prefix and cleaned.startswith(norm_prefix):
            cleaned = cleaned[len(norm_prefix) :]
        if cleaned:
            extracted.append(cleaned)
    if not extracted:
        return True
    for p in extracted:
        if os.path.basename(p) == "AI_CODEBASE_MAP.md" or p in excluded:
            continue
        if status_line.startswith("?? ") and p.endswith("/") and root is not None and excluded:
            dir_prefix = p
            if any(ex.startswith(dir_prefix) for ex in excluded):
                untracked_out = _run_git(
                    root,
                    ["ls-files", "--others", "--exclude-standard", "--", p],
                    timeout=5,
                )
                if untracked_out is not None:
                    entries = [
                        line.strip().replace("\\", "/").lstrip("./")
                        for line in untracked_out.splitlines()
                        if line.strip()
                    ]
                    if entries and all(
                        os.path.basename(e) == "AI_CODEBASE_MAP.md" or e in excluded
                        for e in entries
                    ):
                        continue
        return False
    return True


def _run_git(root: Path, args: list[str], timeout: int = 10) -> str | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return proc.stdout
    except (OSError, subprocess.SubprocessError):
        return None


def collect_git_context(
    root: Path,
    recent_limit: int = 8,
    churn_commits: int = 50,
    top_churn: int = 8,
    exclude_rel_paths: set[str] | None = None,
) -> GitContext:
    """Collect deterministic git state: branch, HEAD, dirty files, recent commits, churn."""
    root = root.resolve()
    excluded = _normalize_rel_set(exclude_rel_paths)
    check = _run_git(root, ["rev-parse", "--is-inside-work-tree"])
    if not check or check.strip() != "true":
        return GitContext(is_git_repo=False)

    branch_out = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch_out.strip() if branch_out else ""

    sha_out = _run_git(root, ["rev-parse", "--short", "HEAD"])
    head_sha = sha_out.strip() if sha_out else "(unborn)"

    prefix_out = _run_git(root, ["rev-parse", "--show-prefix"])
    prefix = (prefix_out or "").strip().replace("\\", "/")

    status_args = ["status", "--short", "--untracked-files=normal"]
    if prefix:
        status_args.extend(["--", "."])
    status_out = _run_git(root, status_args)
    uncommitted: list[str] = []
    if status_out:
        for line in status_out.splitlines():
            cleaned = line.rstrip()
            if cleaned and not is_excluded_status_line(cleaned, excluded, prefix=prefix, root=root):
                uncommitted.append(cleaned)
    uncommitted.sort()

    commits: list[GitCommit] = []
    log_out = _run_git(
        root,
        ["log", f"-n{recent_limit}", "--date=short", "--pretty=format:%h\t%ad\t%s"],
    )
    if log_out:
        for line in log_out.splitlines():
            parts = line.split("\t", 2)
            if len(parts) == 3:
                commits.append(GitCommit(sha=parts[0], date=parts[1], subject=parts[2]))

    churn_counter: Counter[str] = Counter()
    churn_args = ["log", f"-n{churn_commits}", "--name-only", "--pretty=format:"]
    if prefix:
        churn_args.extend(["--", "."])
    churn_out = _run_git(root, churn_args)
    if churn_out:
        for line in churn_out.splitlines():
            rel = line.strip().replace("\\", "/")
            if not rel:
                continue
            if prefix:
                if not rel.startswith(prefix):
                    continue
                rel = rel[len(prefix) :]
            if (
                rel
                and os.path.basename(rel) != "AI_CODEBASE_MAP.md"
                and rel not in excluded
            ):
                churn_counter[rel] += 1

    # Deterministic tie-breaking: count desc, then path asc
    hotspots = sorted(
        ((p, c) for p, c in churn_counter.items() if c >= 2),
        key=lambda kv: (-kv[1], kv[0]),
    )[:top_churn]

    return GitContext(
        is_git_repo=True,
        branch=branch,
        head_sha=head_sha,
        is_dirty=bool(uncommitted),
        uncommitted_changes=uncommitted[:30],
        uncommitted_count=len(uncommitted),
        recent_commits=commits,
        churn_hotspots=hotspots,
    )