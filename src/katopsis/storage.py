from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

MAX_RECENT_PATHS = 5
_STATE_LOCK = threading.RLock()


def get_data_dir() -> Path:
    """Return the centralized katopsis_data directory for the current OS."""
    override = os.environ.get("KATOPSIS_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA", "").strip()
        if base:
            return Path(base) / "katopsis_data"
        return Path.home() / "AppData" / "Local" / "katopsis_data"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "katopsis_data"
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg:
        return Path(xdg).expanduser() / "katopsis_data"
    return Path.home() / ".local" / "share" / "katopsis_data"


def get_state_path() -> Path:
    return get_data_dir() / "state.json"



def _normalize_state(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}

    lang = raw.get("lang")
    lang_str = lang.strip().lower() if isinstance(lang, str) else ""

    last_project = raw.get("last_project")
    last_str = last_project.strip() if isinstance(last_project, str) else ""

    recents_raw = raw.get("recent_paths")
    recent_paths: list[str] = []
    if isinstance(recents_raw, list):
        for item in recents_raw:
            if isinstance(item, str):
                cleaned = item.strip()
                if cleaned and cleaned not in recent_paths:
                    recent_paths.append(cleaned)
            if len(recent_paths) >= MAX_RECENT_PATHS:
                break

    return {
        "lang": lang_str,
        "last_project": last_str,
        "recent_paths": recent_paths,
    }


def load_state(state_path: Path | None = None) -> dict[str, Any]:
    """Load persisted UI state from state.json, returning safe defaults on error."""
    path = state_path if state_path is not None else get_state_path()
    if not path.is_file():
        return _normalize_state({})
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return _normalize_state({})
    return _normalize_state(raw)


def save_state(patch: dict[str, Any], state_path: Path | None = None) -> dict[str, Any]:
    """Merge patch into state.json using an atomic write protected by a lock."""
    path = state_path if state_path is not None else get_state_path()
    with _STATE_LOCK:
        current = load_state(path)
        merged = dict(current)
        for key in ("lang", "last_project", "recent_paths"):
            if key in patch:
                merged[key] = patch[key]
        normalized = _normalize_state(merged)

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix="state_", suffix=".tmp", dir=str(path.parent))
            fh = None
            try:
                fh = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
                with fh:
                    json.dump(normalized, fh, ensure_ascii=False, indent=2)
                    fh.write("\n")
                os.replace(tmp_name, path)
            except OSError:
                if fh is None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
        except OSError:
            pass
        return normalized


def record_scanned_project(project_path: Path, state_path: Path | None = None) -> dict[str, Any]:
    """Persist the last scanned project and move it to the top of recent_paths."""
    resolved = str(project_path.resolve())
    with _STATE_LOCK:
        current = load_state(state_path)
        recents = [resolved, *[p for p in current["recent_paths"] if p != resolved]][:MAX_RECENT_PATHS]
        return save_state(
            {"last_project": resolved, "recent_paths": recents},
            state_path=state_path,
        )


def cleanup_legacy_app_profiles(
    *,
    data_dir: Path | None = None,
    home_dir: Path | None = None,
) -> None:
    """Remove legacy Chromium --user-data-dir caches left by older Katopsis versions."""
    d_dir = data_dir if data_dir is not None else get_data_dir()
    h_dir = home_dir if home_dir is not None else Path.home()
    legacy_root = h_dir / ".katopsis"

    for target in (legacy_root / "app-profile", d_dir / "app-profile"):
        try:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target, ignore_errors=True)
        except OSError:
            pass

    # Remove ~/.katopsis only if completely empty (never touch custom locales).
    try:
        if legacy_root.is_dir() and not legacy_root.is_symlink() and not any(legacy_root.iterdir()):
            legacy_root.rmdir()
    except OSError:
        pass
