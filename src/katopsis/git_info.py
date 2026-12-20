from __future__ import annotations

import subprocess
from collections import Counter
from pathlib import Path

from katopsis.models import GitCommit, GitContext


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
) -> GitContext:
    """Collect deterministic git state: branch, HEAD, dirty files, recent commits, churn."""
    root = root.resolve()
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
            if cleaned and "AI_CODEBASE_MAP.md" not in cleaned:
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
            if rel and rel != "AI_CODEBASE_MAP.md":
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
        recent_commits=commits,
        churn_hotspots=hotspots,
    )