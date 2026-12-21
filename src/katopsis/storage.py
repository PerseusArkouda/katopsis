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
MAX_PROJECT_PREFS = 25
DEFAULT_WINDOW_WIDTH = 1280
DEFAULT_WINDOW_HEIGHT = 820
_MIN_WIN_W = 720
_MAX_WIN_W = 3840
_MIN_WIN_H = 540
_MAX_WIN_H = 2160
_MIN_BUDGET = 2_000
_MAX_BUDGET = 30_000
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



def _normalize_project_prefs(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, dict[str, Any]] = {}
    for key, val in raw.items():
        if not isinstance(key, str) or not isinstance(val, dict):
            continue
        cleaned_key = key.strip()
        if not cleaned_key:
            continue
        raw_budget = val.get("budget", 10_000)
        if isinstance(raw_budget, int) and not isinstance(raw_budget, bool):
            budget = max(_MIN_BUDGET, min(_MAX_BUDGET, raw_budget))
        else:
            budget = 10_000
        ignores = val.get("ignores")
        ignores_str = ignores.strip()[:500] if isinstance(ignores, str) else ""
        include_git = bool(val.get("include_git", True))
        focus = val.get("focus")
        focus_str = focus.strip()[:300] if isinstance(focus, str) else ""
        normalized[cleaned_key] = {
            "budget": budget,
            "ignores": ignores_str,
            "include_git": include_git,
            "focus": focus_str,
        }
    if len(normalized) > MAX_PROJECT_PREFS:
        keys = list(normalized.keys())[-MAX_PROJECT_PREFS:]
        normalized = {k: normalized[k] for k in keys}
    return normalized


_VALID_BENCH_RUNNERS: frozenset[str] = frozenset(
    {"gemini", "openai", "anthropic", "agy-cli", "claude-cli", "codex-cli", "mock"}
)


def _normalize_bench_prefs(raw: Any) -> dict[str, Any]:
    """Normalize persisted Benchmark UI preferences (never stores raw API keys)."""
    if not isinstance(raw, dict):
        return {}
    runner = raw.get("runner")
    runner_str = runner.strip().lower() if isinstance(runner, str) else ""
    if runner_str not in _VALID_BENCH_RUNNERS:
        return {}
    model = raw.get("model")
    model_str = model.strip()[:200] if isinstance(model, str) else ""
    base_url = raw.get("base_url")
    base_url_str = base_url.strip()[:300] if isinstance(base_url, str) else ""
    raw_runs = raw.get("runs", 1)
    if isinstance(raw_runs, int) and not isinstance(raw_runs, bool):
        runs = max(1, min(5, raw_runs))
    else:
        runs = 1
    return {
        "runner": runner_str,
        "model": model_str,
        "base_url": base_url_str,
        "runs": runs,
        "use_focus": bool(raw.get("use_focus", False)),
        "use_cache": bool(raw.get("use_cache", False)),
        "isolate_cli_map": bool(raw.get("isolate_cli_map", True)),
        "remember_key": bool(raw.get("remember_key", True)),
    }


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

    result: dict[str, Any] = {
        "lang": lang_str,
        "last_project": last_str,
        "recent_paths": recent_paths,
    }

    win_w = raw.get("window_width")
    win_h = raw.get("window_height")
    if (
        isinstance(win_w, int)
        and not isinstance(win_w, bool)
        and isinstance(win_h, int)
        and not isinstance(win_h, bool)
    ):
        result["window_width"] = max(_MIN_WIN_W, min(_MAX_WIN_W, win_w))
        result["window_height"] = max(_MIN_WIN_H, min(_MAX_WIN_H, win_h))

    project_prefs = _normalize_project_prefs(raw.get("project_prefs"))
    if project_prefs:
        result["project_prefs"] = project_prefs

    bench_prefs = _normalize_bench_prefs(raw.get("bench_prefs"))
    if bench_prefs:
        result["bench_prefs"] = bench_prefs

    return result


def get_window_size(state: dict[str, Any] | None = None) -> tuple[int, int]:
    """Return persisted (width, height) clamped to safe bounds, or sensible defaults."""
    data = state if state is not None else load_state()
    w = data.get("window_width")
    h = data.get("window_height")
    if (
        isinstance(w, int)
        and not isinstance(w, bool)
        and isinstance(h, int)
        and not isinstance(h, bool)
    ):
        return (
            max(_MIN_WIN_W, min(_MAX_WIN_W, w)),
            max(_MIN_WIN_H, min(_MAX_WIN_H, h)),
        )
    return DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT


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
        for key in (
            "lang",
            "last_project",
            "recent_paths",
            "window_width",
            "window_height",
            "project_prefs",
            "bench_prefs",
        ):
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


def record_project_prefs(
    project_path: Path,
    *,
    budget: int = 10_000,
    ignores: str = "",
    include_git: bool = True,
    focus: str = "",
    state_path: Path | None = None,
) -> dict[str, Any]:
    """Persist per-project scan preferences (budget, ignores, include_git, focus)."""
    resolved = str(project_path.resolve())
    with _STATE_LOCK:
        current = load_state(state_path)
        prefs = dict(current.get("project_prefs") or {})
        prefs.pop(resolved, None)
        prefs[resolved] = {
            "budget": budget,
            "ignores": ignores,
            "include_git": include_git,
            "focus": focus,
        }
        if len(prefs) > MAX_PROJECT_PREFS:
            keys = list(prefs.keys())[-MAX_PROJECT_PREFS:]
            prefs = {k: prefs[k] for k in keys}
        return save_state({"project_prefs": prefs}, state_path=state_path)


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
