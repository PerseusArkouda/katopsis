from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from katopsis import __version__

DEFAULT_REPO = "PerseusArkouda/katopsis"
_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _validate_repo(repo: str) -> str:
    """Validate that repo strictly matches 'owner/name' without path traversal."""
    cleaned = repo.strip()
    if not _REPO_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid GitHub repository format: {repo!r}. Expected 'owner/name'.")
    owner, name = cleaned.split("/", 1)
    if owner in {".", ".."} or name in {".", ".."}:
        raise ValueError(f"Invalid GitHub repository format: {repo!r}. Expected 'owner/name'.")
    return cleaned


def _safe_https_url(url: str, fallback: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme == "https" and bool(parsed.netloc):
        return url.strip()
    return fallback


@dataclass(frozen=True)
class UpdateInfo:
    current_version: str
    latest_version: str
    update_available: bool
    release_url: str
    is_frozen: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "update_available": self.update_available,
            "release_url": self.release_url,
            "is_frozen": self.is_frozen,
        }


def parse_version(version_str: str) -> tuple[int, int, int]:
    """Parse a semantic version string like 'v0.2.4' into a 3-int tuple."""
    match = _VERSION_RE.match(version_str.strip())
    if not match:
        return (0, 0, 0)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _fetch_latest_release(repo: str, timeout: float = 5.0) -> dict[str, Any]:
    validated = _validate_repo(repo)
    url = f"https://api.github.com/repos/{validated}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"katopsis/{__version__}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise TypeError("Unexpected response format from GitHub Releases API.")
    return data


def check_for_update(
    repo: str = DEFAULT_REPO,
    current_version: str = __version__,
    timeout: float = 5.0,
) -> UpdateInfo:
    """Opt-in check against GitHub Releases API. Never called during scans."""
    validated = _validate_repo(repo)
    data = _fetch_latest_release(repo=validated, timeout=timeout)
    tag = str(data.get("tag_name") or "").strip()
    latest = tag.lstrip("v") or current_version
    fallback_url = f"https://github.com/{validated}/releases/latest"
    release_url = _safe_https_url(str(data.get("html_url") or ""), fallback_url)
    update_available = parse_version(latest) > parse_version(current_version)
    return UpdateInfo(
        current_version=current_version,
        latest_version=latest,
        update_available=update_available,
        release_url=release_url,
        is_frozen=bool(getattr(sys, "frozen", False)),
    )


def apply_pip_update(repo: str = DEFAULT_REPO) -> int:
    """Run shell-free pip upgrade from the GitHub repository."""
    validated = _validate_repo(repo)
    if getattr(sys, "frozen", False):
        raise RuntimeError(
            "Self-update via pip is not supported for standalone executables. "
            f"Download the latest release from https://github.com/{validated}/releases/latest"
        )
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        f"git+https://github.com/{validated}.git",
    ]
    result = subprocess.run(cmd, check=False)
    return int(result.returncode)
