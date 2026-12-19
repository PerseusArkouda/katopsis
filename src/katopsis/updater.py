from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from katopsis import __version__

DEFAULT_REPO = "PerseusArkouda/katopsis"
_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)")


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
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    if not url.startswith("https://api.github.com/repos/"):
        raise ValueError("Invalid update endpoint URL.")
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
    data = _fetch_latest_release(repo=repo, timeout=timeout)
    tag = str(data.get("tag_name") or "").strip()
    latest = tag.lstrip("v") or current_version
    release_url = str(data.get("html_url") or f"https://github.com/{repo}/releases/latest")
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
    if getattr(sys, "frozen", False):
        raise RuntimeError(
            "Self-update via pip is not supported for standalone executables. "
            f"Download the latest release from https://github.com/{repo}/releases/latest"
        )
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        f"git+https://github.com/{repo}.git",
    ]
    result = subprocess.run(cmd, check=False)
    return int(result.returncode)
