from __future__ import annotations

import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from katopsis import __version__
from katopsis.benchmark.harness import run_benchmark
from katopsis.benchmark.runners import build_runner, list_provider_models
from katopsis.benchmark.task_gen import generate_auto_tasks
from katopsis.budget import estimate_tokens
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.hooks import (
    MOVE_HOOKS,
    SUPPORTED_HOOKS,
    get_hooks_status,
    install_hooks,
    resolve_katopsis_executable,
    uninstall_hooks,
)
from katopsis.i18n import get_primary_user_locales_dir, load_locales, save_user_locale
from katopsis.onboarding import format_agent_rules, init_project
from katopsis.renderer import render_json, render_markdown
from katopsis.secrets_store import (
    delete_api_key,
    list_saved_providers,
    load_api_key,
    save_api_key,
)
from katopsis.storage import (
    cleanup_legacy_app_profiles,
    get_data_dir,
    get_window_size,
    load_state,
    record_project_prefs,
    record_scanned_project,
    save_state,
)
from katopsis.updater import check_for_update

ALLOWED_SAVE_FILENAME = "AI_CODEBASE_MAP.md"

_STATIC_MIME_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def _resolve_static_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "katopsis" / "ui" / "static"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = _resolve_static_dir()


def _pick_folder_dialog(initial_dir: str) -> str | None:
    """Open a thread-safe native OS folder picker (macOS/Linux/Windows)."""
    resolved = str(Path(initial_dir).expanduser()) if initial_dir else ""

    if sys.platform == "darwin":
        # Tkinter/AppKit crashes off the main thread on macOS; osascript is thread-safe.
        script = 'POSIX path of (choose folder with prompt "Select project folder")'
        if resolved and Path(resolved).is_dir():
            escaped = resolved.replace("\\", "\\\\").replace('"', '\\"')
            script = (
                'POSIX path of (choose folder with prompt "Select project folder" '
                f'default location POSIX file "{escaped}")'
            )
        try:
            proc = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
            if proc.returncode == 0:
                picked = proc.stdout.strip()
                if len(picked) > 1:
                    picked = picked.rstrip("/")
                return picked or None
            return None
        except (OSError, subprocess.SubprocessError):
            return None

    if sys.platform.startswith("linux"):
        if shutil.which("zenity"):
            cmd = [
                "zenity",
                "--file-selection",
                "--directory",
                "--title=Select project folder",
            ]
            if resolved and Path(resolved).is_dir():
                cmd.append(f"--filename={resolved.rstrip('/')}/")
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
                if proc.returncode == 0:
                    return proc.stdout.strip() or None
                return None
            except (OSError, subprocess.SubprocessError):
                pass
        elif shutil.which("kdialog"):
            cmd = ["kdialog", "--getexistingdirectory", resolved or "."]
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
                if proc.returncode == 0:
                    return proc.stdout.strip() or None
                return None
            except (OSError, subprocess.SubprocessError):
                pass

    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(initialdir=resolved or ".")
        root.destroy()
        return selected or None
    except Exception:  # noqa: BLE001
        return None


def _find_chromium_binary() -> str | None:
    """Locate an installed Chromium-based browser that supports --app= mode."""
    if sys.platform == "win32":
        for name in ("msedge", "chrome", "brave", "chromium"):
            found = shutil.which(name)
            if found:
                return found
        roots = [
            os.environ.get("PROGRAMFILES", ""),
            os.environ.get("PROGRAMFILES(X86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_paths = (
            Path("Microsoft/Edge/Application/msedge.exe"),
            Path("Google/Chrome/Application/chrome.exe"),
            Path("BraveSoftware/Brave-Browser/Application/brave.exe"),
        )
        for base in roots:
            if not base:
                continue
            for rel in rel_paths:
                candidate = Path(base) / rel
                if candidate.is_file():
                    return str(candidate)
        return None

    if sys.platform == "darwin":
        mac_paths = (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        )
        for candidate in mac_paths:
            if Path(candidate).is_file():
                return candidate
        return None

    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _launch_app_window(url: str, width: int = 1280, height: int = 820) -> bool:
    """Open the UI in a standalone Chromium --app window; return False if unavailable."""
    browser = _find_chromium_binary()
    if not browser:
        return False

    cmd = [
        browser,
        f"--app={url}",
        f"--window-size={width},{height}",
        "--no-first-run",
        "--no-default-browser-check",
    ]

    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=(sys.platform != "win32"),
        )
        return True
    except OSError:
        return False


_SAFE_HOST_RE = re.compile(r"^[a-z0-9.\-\[\]:]+$")


def _detect_lan_ip() -> str:
    """Return the primary non-loopback IPv4 address via kernel routing lookup (no packets sent)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = str(sock.getsockname()[0])
    except OSError:
        return ""
    finally:
        sock.close()
    return "" if _is_loopback_addr(ip) else ip


def _is_loopback_addr(addr: str) -> bool:
    """Return True if the client IP string refers to a loopback address."""
    cleaned = addr.strip()
    if cleaned.lower().startswith("::ffff:"):
        cleaned = cleaned[7:]
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def _make_handler(
    initial_path: Path | None = None,
    auto_shutdown: bool = False,
    allow_network: bool = False,
) -> type[BaseHTTPRequestHandler]:
    resolved_initial = initial_path.resolve() if initial_path is not None else None
    session_token = secrets.token_urlsafe(32)
    scanned_dirs: set[Path] = {resolved_initial} if resolved_initial is not None else set()
    scanned_lock = threading.Lock()
    shutdown_lock = threading.Lock()
    shutdown_timer: list[threading.Timer | None] = [None]
    bench_lock = threading.Lock()
    bench_cancel = threading.Event()
    bench_session_keys: dict[str, str] = {}
    bench_state: dict[str, Any] = {
        "status": "idle",
        "job_id": "",
        "repo_path": "",
        "repo_name": "",
        "runner": "",
        "model": "",
        "step": 0,
        "total_steps": 0,
        "percent": 0,
        "current_task": "",
        "current_arm": "",
        "current_message": "",
        "started_at": 0.0,
        "elapsed_ms": 0.0,
        "log": [],
        "error": "",
        "report": None,
        "markdown": "",
        "anonymized_report": None,
        "anonymized_markdown": "",
    }
    _valid_bench_runners = frozenset(
        {"gemini", "openai", "anthropic", "agy-cli", "claude-cli", "codex-cli", "mock"}
    )
    _api_runner_env = {
        "gemini": "GEMINI_API_KEY",
        "openai": "OPENAI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
    }

    def _env_api_keys_status() -> dict[str, bool]:
        return {
            name: bool(os.environ.get(env_name, "").strip())
            for name, env_name in _api_runner_env.items()
        }

    def _public_bench_snapshot() -> dict[str, Any]:
        with bench_lock:
            snap = dict(bench_state)
            snap["log"] = list(bench_state["log"])
            if snap["status"] == "running" and snap["started_at"]:
                snap["elapsed_ms"] = round((time.perf_counter() - float(snap["started_at"])) * 1000.0, 1)
        snap.pop("started_at", None)
        snap["env_keys"] = _env_api_keys_status()
        snap["saved_keys"] = list_saved_providers()
        return snap

    def _append_bench_log(line: str) -> None:
        with bench_lock:
            logs = bench_state["log"]
            logs.append(line)
            if len(logs) > 80:
                del logs[:-80]

    def _safe_hook_status(target_dir: Path) -> dict[str, Any]:
        try:
            st = get_hooks_status(target_dir)
            return {
                "is_git_repo": True,
                "installed": st["pre_commit"],
                "hook_path": st["hooks"]["pre-commit"]["path"],
                "refresh_on_move": st["refresh_on_move"],
                "hooks": st["hooks"],
                "map_tracked": st["map_tracked"],
            }
        except RuntimeError:
            return {
                "is_git_repo": False,
                "installed": False,
                "hook_path": "",
                "refresh_on_move": False,
                "hooks": {},
                "map_tracked": False,
            }

    def _cancel_shutdown() -> None:
        with shutdown_lock:
            if shutdown_timer[0] is not None:
                shutdown_timer[0].cancel()
                shutdown_timer[0] = None

    class KatopsisHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _allowed_hosts(self) -> set[str]:
            bind_host, bind_port = self.server.server_address[:2]
            return {
                f"127.0.0.1:{bind_port}",
                f"localhost:{bind_port}",
                f"[::1]:{bind_port}",
                f"{bind_host}:{bind_port}",
            }

        def _is_valid_host(self) -> bool:
            host_header = (self.headers.get("Host") or "").strip().lower()
            if not allow_network:
                return host_header in self._allowed_hosts()
            return bool(host_header) and len(host_header) <= 255 and bool(_SAFE_HOST_RE.match(host_header))

        def _is_same_origin(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip().lower()
            if origin:
                if allow_network:
                    host_header = (self.headers.get("Host") or "").strip().lower()
                    allowed_origins = (
                        {f"http://{host_header}", f"https://{host_header}"}
                        if host_header and len(host_header) <= 255 and _SAFE_HOST_RE.match(host_header)
                        else set()
                    )
                else:
                    allowed_origins = {f"http://{h}" for h in self._allowed_hosts()}
                if origin not in allowed_origins:
                    return False
            fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            return not (fetch_site and fetch_site not in {"same-origin", "none"})

        def _has_valid_token(self) -> bool:
            provided = (self.headers.get("X-Katopsis-Token") or "").strip()
            return bool(provided) and hmac.compare_digest(provided, session_token)

        def _authorize_api(self, require_json: bool = False) -> bool:
            if not self._is_valid_host() or not self._is_same_origin():
                self._send_json(
                    {"ok": False, "error": "Forbidden cross-origin or invalid host request."},
                    status=HTTPStatus.FORBIDDEN,
                )
                return False
            if require_json:
                ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ctype != "application/json":
                    self._send_json(
                        {"ok": False, "error": "Content-Type must be application/json."},
                        status=HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    )
                    return False
            if not self._has_valid_token():
                self._send_json(
                    {"ok": False, "error": "Invalid or missing session token."},
                    status=HTTPStatus.FORBIDDEN,
                )
                return False
            return True

        def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return {}
            if length <= 0 or length > 2_000_000:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                return {}

        def _serve_static(self, rel_name: str, inject_token: bool = False) -> None:
            safe_name = Path(rel_name).name
            target = (STATIC_DIR / safe_name).resolve()
            if not target.is_file() or target.parent != STATIC_DIR.resolve():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            content_type = _STATIC_MIME_TYPES.get(target.suffix.lower())
            if content_type is None:
                mime, _ = mimetypes.guess_type(str(target))
                content_type = mime or "application/octet-stream"
            if inject_token:
                html = target.read_text(encoding="utf-8")
                meta_tag = f'  <meta name="katopsis-token" content="{session_token}" />\n</head>'
                html = html.replace("</head>", meta_tag, 1)
                data = html.encode("utf-8")
            else:
                data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if inject_token:
                self.send_header("X-Frame-Options", "DENY")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                    "base-uri 'none'; frame-ancestors 'none'",
                )
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if not self._is_valid_host():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            parsed = urlparse(self.path)
            if parsed.path in {"/", "/index.html"}:
                _cancel_shutdown()
                self._serve_static("index.html", inject_token=True)
                return
            if parsed.path == "/favicon.ico":
                self._serve_static("katopsis.ico")
                return
            if parsed.path.startswith("/static/"):
                self._serve_static(parsed.path[len("/static/") :])
                return
            if parsed.path == "/api/info":
                if not self._authorize_api():
                    return
                _cancel_shutdown()
                persisted = load_state()
                last_proj = persisted["last_project"]
                if last_proj and not Path(last_proj).is_dir():
                    last_proj = ""
                win_w, win_h = get_window_size(persisted)
                cli_cmd = resolve_katopsis_executable()
                self._send_json(
                    {
                        "version": __version__,
                        "initial_path": str(resolved_initial) if resolved_initial is not None else "",
                        "auto_scan": resolved_initial is not None,
                        "last_project": last_proj,
                        "recent_paths": persisted["recent_paths"],
                        "lang": persisted["lang"],
                        "data_dir": str(get_data_dir()),
                        "app_window": auto_shutdown,
                        "window_width": win_w,
                        "window_height": win_h,
                        "project_prefs": persisted.get("project_prefs", {}),
                        "bench_prefs": persisted.get("bench_prefs", {}),
                        "saved_keys": list_saved_providers(),
                        "cli_command": cli_cmd,
                        "agent_rules_snippet": format_agent_rules("katopsis"),
                        "agent_rules_snippet_local": format_agent_rules(cli_cmd),
                    }
                )
                return
            if parsed.path == "/api/state":
                if not self._authorize_api():
                    return
                self._send_json({"ok": True, **load_state()})
                return
            if parsed.path == "/api/locales":
                if not self._authorize_api():
                    return
                self._send_json(
                    {
                        "ok": True,
                        "locales": load_locales(),
                        "user_locales_dir": str(get_primary_user_locales_dir()),
                    }
                )
                return
            if parsed.path == "/api/benchmark/status":
                if not self._authorize_api():
                    return
                self._send_json({"ok": True, **_public_bench_snapshot()})
                return
            if parsed.path == "/api/check-update":
                if not self._authorize_api():
                    return
                try:
                    info = check_for_update()
                    self._send_json({"ok": True, **info.to_dict()})
                except Exception as exc:  # noqa: BLE001
                    self._send_json(
                        {"ok": False, "error": f"Update check failed: {exc}"},
                        status=HTTPStatus.BAD_GATEWAY,
                    )
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api/"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if not self._authorize_api(require_json=True):
                return

            body = self._read_json_body()

            if parsed.path == "/api/shutdown":
                if auto_shutdown:
                    with shutdown_lock:
                        if shutdown_timer[0] is not None:
                            shutdown_timer[0].cancel()
                        timer = threading.Timer(2.0, self.server.shutdown)
                        timer.daemon = True
                        shutdown_timer[0] = timer
                        timer.start()
                self._send_json({"ok": True})
                return

            if parsed.path == "/api/state":
                updated = save_state(body)
                self._send_json({"ok": True, **updated})
                return

            if parsed.path == "/api/locales":
                raw_json = str(body.get("json_text") or "").strip()
                if not raw_json:
                    self._send_json(
                        {"ok": False, "error": "Please paste a locale JSON object first."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                try:
                    code, saved_path = save_user_locale(raw_json)
                    self._send_json(
                        {
                            "ok": True,
                            "code": code,
                            "saved_to": str(saved_path),
                            "locales": load_locales(),
                        }
                    )
                except (ValueError, TypeError, PermissionError, OSError) as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/benchmark/clear-key":
                runner_name = str(body.get("runner") or "").strip().lower()
                if runner_name not in _api_runner_env:
                    self._send_json(
                        {"ok": False, "error": f"Unsupported API provider: {runner_name}"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                with bench_lock:
                    bench_session_keys.pop(runner_name, None)
                delete_api_key(runner_name)
                self._send_json({"ok": True, "saved_keys": list_saved_providers()})
                return

            if parsed.path == "/api/benchmark/models":
                runner_name = str(body.get("runner") or "gemini").strip().lower()
                if runner_name not in _valid_bench_runners:
                    self._send_json(
                        {"ok": False, "connected": False, "error": f"Unsupported runner: {runner_name}"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                base_url_val = str(body.get("base_url") or "").strip()
                use_saved = bool(body.get("use_saved_session_key", True))
                remember_key = bool(body.get("remember_key", True))
                key_val = str(body.get("api_key") or "").strip()
                if runner_name in _api_runner_env:
                    if not key_val and use_saved:
                        with bench_lock:
                            key_val = bench_session_keys.get(runner_name, "")
                        if not key_val:
                            key_val = load_api_key(runner_name)
                    if not key_val:
                        self._send_json(
                            {"ok": False, "connected": False, "error": "Please enter an API key first."},
                            status=HTTPStatus.BAD_REQUEST,
                        )
                        return
                try:
                    models = list_provider_models(runner_name, api_key=key_val, base_url=base_url_val)
                    if runner_name in _api_runner_env:
                        with bench_lock:
                            bench_session_keys[runner_name] = key_val
                        if remember_key:
                            save_api_key(runner_name, key_val)
                        else:
                            delete_api_key(runner_name)
                    existing_prefs = load_state().get("bench_prefs", {})
                    if not isinstance(existing_prefs, dict):
                        existing_prefs = {}
                    same_runner = existing_prefs.get("runner") == runner_name
                    save_state(
                        {
                            "bench_prefs": {
                                **existing_prefs,
                                "runner": runner_name,
                                "model": existing_prefs.get("model", "") if same_runner else "",
                                "base_url": base_url_val,
                                "remember_key": remember_key,
                            }
                        }
                    )
                    self._send_json(
                        {
                            "ok": True,
                            "connected": True,
                            "runner": runner_name,
                            "models": models,
                            "saved_keys": list_saved_providers(),
                        }
                    )
                except (ValueError, RuntimeError, OSError) as exc:
                    if runner_name in _api_runner_env:
                        with bench_lock:
                            bench_session_keys.pop(runner_name, None)
                    self._send_json(
                        {"ok": False, "connected": False, "error": str(exc)},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                return

            if parsed.path == "/api/benchmark/cancel":
                with bench_lock:
                    was_running = bench_state["status"] == "running"
                    if was_running:
                        bench_state["current_message"] = "Cancelling after current call..."
                if was_running:
                    bench_cancel.set()
                self._send_json({"ok": True, "status": "cancelling" if was_running else bench_state["status"]})
                return

            if parsed.path == "/api/benchmark/start":
                raw_path = str(body.get("path") or "").strip()
                if not raw_path:
                    self._send_json(
                        {"ok": False, "error": "Please select a project folder first."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                target_dir = Path(raw_path).expanduser().resolve()
                if not target_dir.is_dir():
                    self._send_json(
                        {"ok": False, "error": f"Directory not found: {target_dir}"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                runner_name = str(body.get("runner") or "gemini").strip().lower()
                if runner_name not in _valid_bench_runners:
                    self._send_json(
                        {"ok": False, "error": f"Unsupported runner: {runner_name}"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                api_key_in_mem = str(body.get("api_key") or "").strip()
                if not api_key_in_mem and runner_name in _api_runner_env:
                    with bench_lock:
                        api_key_in_mem = bench_session_keys.get(runner_name, "")
                    if not api_key_in_mem:
                        api_key_in_mem = load_api_key(runner_name)
                env_var = _api_runner_env.get(runner_name)
                if env_var and not api_key_in_mem and not os.environ.get(env_var, "").strip():
                    self._send_json(
                        {"ok": False, "error": "Please enter an API key and click Connect first."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                try:
                    raw_runs = body.get("runs")
                    runs_val = max(1, min(5, 1 if raw_runs in (None, "") else int(raw_runs)))
                    raw_budget = body.get("budget")
                    budget_val = max(1000, min(50_000, 10_000 if raw_budget in (None, "") else int(raw_budget)))
                except (TypeError, ValueError):
                    self._send_json(
                        {"ok": False, "error": "Invalid numeric benchmark parameter."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                model_val = str(body.get("model") or "").strip()
                base_url_val = str(body.get("base_url") or "").strip()
                use_focus_val = bool(body.get("use_focus", False))
                use_cache_val = bool(body.get("use_cache", False))
                isolate_map_val = bool(body.get("isolate_cli_map", False))
                remember_key_val = bool(body.get("remember_key", True))
                save_state(
                    {
                        "bench_prefs": {
                            "runner": runner_name,
                            "model": model_val,
                            "base_url": base_url_val,
                            "runs": runs_val,
                            "use_focus": use_focus_val,
                            "use_cache": use_cache_val,
                            "isolate_cli_map": isolate_map_val,
                            "remember_key": remember_key_val,
                        }
                    }
                )
                record_scanned_project(target_dir)

                with bench_lock:
                    if bench_state["status"] == "running":
                        self._send_json(
                            {"ok": False, "error": "A benchmark is already running."},
                            status=HTTPStatus.CONFLICT,
                        )
                        return
                    job_id = secrets.token_hex(6)
                    bench_cancel.clear()
                    bench_state.update(
                        {
                            "status": "running",
                            "job_id": job_id,
                            "repo_path": str(target_dir),
                            "repo_name": target_dir.name,
                            "runner": runner_name,
                            "model": model_val,
                            "step": 0,
                            "total_steps": 0,
                            "percent": 0,
                            "current_task": "",
                            "current_arm": "",
                            "current_message": "Scanning repository & generating ground-truth tasks...",
                            "started_at": time.perf_counter(),
                            "elapsed_ms": 0.0,
                            "log": [f"Starting {runner_name} benchmark on {target_dir.name}..."],
                            "error": "",
                            "report": None,
                            "markdown": "",
                            "anonymized_report": None,
                            "anonymized_markdown": "",
                        }
                    )

                def _on_progress(event: dict[str, Any]) -> None:
                    kind = event.get("event")
                    with bench_lock:
                        if bench_state["job_id"] != job_id:
                            return
                        if "step" in event:
                            bench_state["step"] = int(event["step"])
                        if "total_steps" in event:
                            bench_state["total_steps"] = int(event["total_steps"])
                        if "percent" in event:
                            bench_state["percent"] = int(event["percent"])
                        if kind == "start":
                            model_lbl = event.get("model") or "default"
                            bench_state["model"] = str(model_lbl)
                            bench_state["current_message"] = (
                                f"Running {event['task_count']} tasks x {event['runs']} run(s) "
                                f"({event['total_steps']} steps) via {event['runner']} / {model_lbl}"
                            )
                        elif kind == "step_start":
                            arm_lbl = "Arm A (Naked)" if event.get("arm") == "naked" else "Arm B (Katopsis)"
                            bench_state["current_task"] = str(event.get("task_id") or "")
                            bench_state["current_arm"] = str(event.get("arm") or "")
                            bench_state["current_message"] = (
                                f"Step {event['step']}/{event['total_steps']}: {event['task_id']} - {arm_lbl}"
                            )
                        elif kind == "step_done":
                            arm_lbl = "Arm A (Naked)" if event.get("arm") == "naked" else "Arm B (Katopsis)"
                            err_suffix = f" | ERROR: {str(event['error'])[:80]}" if event.get("error") else ""
                            prep_suffix = (
                                f" (prep {event['prep_time_ms']:.0f}ms)"
                                if event.get("arm") == "katopsis"
                                else ""
                            )
                            bench_state["log"].append(
                                f"[{event['step']}/{event['total_steps']}] {event['task_id']} | {arm_lbl}: "
                                f"{event['wall_ms']:,.0f}ms{prep_suffix}, "
                                f"{event['total_tokens']:,} tok ({event['uncached_tokens']:,} uncached), "
                                f"{event['tool_calls']} tools, score {event['score']:.2f}{err_suffix}"
                            )
                            if len(bench_state["log"]) > 80:
                                del bench_state["log"][:-80]

                def _worker(secret_key: str) -> None:
                    try:
                        cmap = scan_codebase(
                            ScanConfig(
                                root=target_dir,
                                budget_tokens=budget_val,
                                include_git=False,
                                use_cache=use_cache_val,
                            )
                        )
                        tasks = generate_auto_tasks(cmap)
                        if not tasks:
                            raise RuntimeError("Could not generate any benchmark tasks for this repository.")
                        _append_bench_log(
                            f"Generated {len(tasks)} grounded tasks: " + ", ".join(t.id for t in tasks)
                        )
                        runner_obj = build_runner(
                            runner_name,
                            model=model_val,
                            base_url=base_url_val,
                            api_key=secret_key,
                        )
                        bundle = run_benchmark(
                            repo=target_dir,
                            tasks=tasks,
                            runner=runner_obj,
                            runs=runs_val,
                            budget_tokens=budget_val,
                            use_cache=use_cache_val,
                            use_focus=use_focus_val,
                            out_dir=None,
                            progress_callback=_on_progress,
                            cancel_event=bench_cancel,
                            return_bundle=True,
                            isolate_cli_map=isolate_map_val,
                        )
                        with bench_lock:
                            if bench_state["job_id"] != job_id:
                                return
                            bench_state["elapsed_ms"] = round(
                                (time.perf_counter() - float(bench_state["started_at"])) * 1000.0, 1
                            )
                            if bundle.get("cancelled"):
                                bench_state["status"] = "cancelled"
                                bench_state["current_message"] = "Benchmark cancelled."
                                bench_state["log"].append("Cancelled by user.")
                            else:
                                bench_state["status"] = "done"
                                bench_state["percent"] = 100
                                bench_state["report"] = bundle["report"]
                                bench_state["markdown"] = bundle["markdown"]
                                bench_state["anonymized_report"] = bundle["anonymized_report"]
                                bench_state["anonymized_markdown"] = bundle["anonymized_markdown"]
                                verdict = bundle["report"]["overall"]["verdict"]
                                bench_state["current_message"] = f"Complete: {verdict}"
                                bench_state["log"].append(f"Benchmark complete - Verdict: {verdict}")
                    except Exception as exc:  # noqa: BLE001
                        with bench_lock:
                            if bench_state["job_id"] != job_id:
                                return
                            bench_state["elapsed_ms"] = round(
                                (time.perf_counter() - float(bench_state["started_at"])) * 1000.0, 1
                            )
                            bench_state["status"] = "error"
                            bench_state["error"] = str(exc)
                            bench_state["current_message"] = f"Error: {exc}"
                            bench_state["log"].append(f"ERROR: {exc}")

                worker = threading.Thread(target=_worker, args=(api_key_in_mem,), daemon=True)
                api_key_in_mem = ""
                worker.start()
                self._send_json({"ok": True, "job_id": job_id}, status=HTTPStatus.ACCEPTED)
                return

            if parsed.path == "/api/pick-folder":
                client_ip = self.client_address[0] if self.client_address else ""
                if allow_network and not _is_loopback_addr(client_ip):
                    self._send_json(
                        {
                            "ok": False,
                            "error": (
                                "Native folder picker is only available on the local machine. "
                                "Type or paste the folder path on the server instead."
                            ),
                        },
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                fallback_dir = str(resolved_initial) if resolved_initial is not None else str(Path.home())
                current = str(body.get("current_path") or fallback_dir)
                picked = _pick_folder_dialog(current)
                if picked and Path(picked).is_dir():
                    record_scanned_project(Path(picked))
                self._send_json({"path": picked})
                return

            if parsed.path == "/api/scan":
                fallback_scan = str(resolved_initial) if resolved_initial is not None else ""
                raw_path = str(body.get("path") or fallback_scan).strip()
                if not raw_path:
                    self._send_json(
                        {"ok": False, "error": "Please select a project folder first."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                try:
                    raw_budget = body.get("budget")
                    budget = 10_000 if raw_budget in (None, "") else int(raw_budget)
                    include_git = bool(body.get("include_git", True))
                    ignores_raw = str(body.get("ignores") or "")
                    extra_ignores = {p.strip() for p in ignores_raw.split(",") if p.strip()}
                    lang = str(body.get("lang") or "").strip()
                    focus = str(body.get("focus") or "").strip()
                    raw_hops = body.get("hops")
                    focus_hops = 1 if raw_hops in (None, "") else max(0, int(raw_hops))

                    target_dir = Path(raw_path).expanduser().resolve()
                    cmap = scan_codebase(
                        ScanConfig(
                            root=target_dir,
                            budget_tokens=budget,
                            extra_ignores=extra_ignores,
                            include_git=include_git,
                            lang=lang,
                            focus=focus,
                            focus_hops=focus_hops,
                        )
                    )
                    with scanned_lock:
                        scanned_dirs.add(target_dir)
                    record_scanned_project(target_dir)
                    updated_state = record_project_prefs(
                        target_dir,
                        budget=budget,
                        ignores=ignores_raw.strip(),
                        include_git=include_git,
                        focus=focus,
                    )
                    md = render_markdown(cmap)
                    js = render_json(cmap)
                    self._send_json(
                        {
                            "ok": True,
                            "markdown": md,
                            "json_text": js,
                            "estimated_tokens": estimate_tokens(md),
                            "data": cmap.to_dict(),
                            "recent_paths": updated_state["recent_paths"],
                            "last_project": updated_state["last_project"],
                            "project_prefs": updated_state.get("project_prefs", {}),
                            "hook": _safe_hook_status(target_dir),
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/hook-status":
                raw_path = str(body.get("path") or "").strip()
                if not raw_path:
                    self._send_json(
                        {"ok": False, "error": "Missing path."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                target_dir = Path(raw_path).expanduser().resolve()
                with scanned_lock:
                    is_allowed_dir = target_dir in scanned_dirs
                if not is_allowed_dir:
                    self._send_json(
                        {"ok": False, "error": "Target directory must be scanned first."},
                        status=HTTPStatus.FORBIDDEN,
                    )
                    return
                self._send_json({"ok": True, **_safe_hook_status(target_dir)})
                return

            if parsed.path == "/api/hook-toggle":
                raw_path = str(body.get("path") or "").strip()
                if not raw_path:
                    self._send_json(
                        {"ok": False, "error": "Missing path."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                enable = bool(body.get("enable"))
                try:
                    target_dir = Path(raw_path).expanduser().resolve()
                    with scanned_lock:
                        is_allowed_dir = target_dir in scanned_dirs
                    if not is_allowed_dir:
                        self._send_json(
                            {"ok": False, "error": "Target directory must be scanned before updating hooks."},
                            status=HTTPStatus.FORBIDDEN,
                        )
                        return
                    if enable:
                        raw_budget = body.get("budget")
                        budget_val = None if raw_budget in (None, "") else int(raw_budget)
                        lang_val = str(body.get("lang") or "").strip()
                        ignores_raw = str(body.get("ignores") or "")
                        ignores_list = [p.strip() for p in ignores_raw.split(",") if p.strip()]
                        refresh_on_move = bool(body.get("refresh_on_move", False))
                        hook_names = ("pre-commit", *MOVE_HOOKS) if refresh_on_move else ("pre-commit",)
                        install_hooks(
                            target_dir,
                            hook_names=hook_names,
                            budget=budget_val if budget_val and budget_val != 10_000 else None,
                            lang=lang_val,
                            extra_ignores=ignores_list or None,
                        )
                        if not refresh_on_move:
                            uninstall_hooks(target_dir, hook_names=MOVE_HOOKS)
                    else:
                        uninstall_hooks(target_dir, hook_names=SUPPORTED_HOOKS)
                    self._send_json({"ok": True, **_safe_hook_status(target_dir)})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/init-project":
                raw_path = str(body.get("path") or "").strip()
                if not raw_path:
                    self._send_json(
                        {"ok": False, "error": "Missing path."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                try:
                    target_dir = Path(raw_path).expanduser().resolve()
                    with scanned_lock:
                        is_allowed_dir = target_dir in scanned_dirs
                    if not is_allowed_dir:
                        self._send_json(
                            {"ok": False, "error": "Target directory must be scanned before auto-setup."},
                            status=HTTPStatus.FORBIDDEN,
                        )
                        return
                    raw_budget = body.get("budget")
                    budget_val = 10_000 if raw_budget in (None, "") else int(raw_budget)
                    include_git = bool(body.get("include_git", True))
                    ignores_raw = str(body.get("ignores") or "")
                    extra_ignores = {p.strip() for p in ignores_raw.split(",") if p.strip()}
                    lang_val = str(body.get("lang") or "").strip()
                    summary = init_project(
                        target_dir,
                        budget_tokens=budget_val,
                        lang=lang_val,
                        include_git=include_git,
                        extra_ignores=extra_ignores,
                        install_hook=bool(body.get("install_hook", True)),
                        add_agent_rule=bool(body.get("add_agent_rule", True)),
                        refresh_on_move=bool(body.get("refresh_on_move", False)),
                    )
                    self._send_json({"ok": True, **summary, "hook": _safe_hook_status(target_dir)})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/save":
                raw_path = str(body.get("path") or "").strip()
                filename = str(body.get("filename") or ALLOWED_SAVE_FILENAME).strip()
                content = str(body.get("content") or "")
                if not raw_path or not content:
                    self._send_json(
                        {"ok": False, "error": "Missing path or content."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                if filename != ALLOWED_SAVE_FILENAME:
                    self._send_json(
                        {"ok": False, "error": f"Only {ALLOWED_SAVE_FILENAME} can be saved."},
                        status=HTTPStatus.FORBIDDEN,
                    )
                    return
                try:
                    target_dir = Path(raw_path).expanduser().resolve()
                    with scanned_lock:
                        is_allowed_dir = target_dir in scanned_dirs
                    if not is_allowed_dir:
                        self._send_json(
                            {
                                "ok": False,
                                "error": "Target directory must be scanned before saving.",
                            },
                            status=HTTPStatus.FORBIDDEN,
                        )
                        return
                    if not target_dir.is_dir():
                        raise FileNotFoundError(f"Directory not found: {target_dir}")
                    out_file = target_dir / ALLOWED_SAVE_FILENAME
                    if out_file.is_symlink():
                        self._send_json(
                            {"ok": False, "error": "Refusing to overwrite a symbolic link."},
                            status=HTTPStatus.FORBIDDEN,
                        )
                        return
                    out_file.write_text(content, encoding="utf-8", newline="\n")
                    self._send_json({"ok": True, "saved_to": str(out_file)})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return KatopsisHandler


class _ExclusiveHTTPServer(ThreadingHTTPServer):
    # On Windows, SO_REUSEADDR lets a second server bind to the same port silently.
    allow_reuse_address = sys.platform != "win32"


def _bind_server(
    host: str,
    port: int,
    handler_cls: type[BaseHTTPRequestHandler],
) -> ThreadingHTTPServer:
    """Bind to (host, port), falling back to nearby ports or an ephemeral port if occupied."""
    try:
        return _ExclusiveHTTPServer((host, port), handler_cls)
    except OSError:
        if port == 0:
            raise
    for offset in range(1, 16):
        candidate = port + offset
        if candidate > 65535:
            break
        try:
            return _ExclusiveHTTPServer((host, candidate), handler_cls)
        except OSError:
            continue
    return _ExclusiveHTTPServer((host, 0), handler_cls)


def run_ui(
    initial_path: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    desktop: bool = False,
    app_window: bool = True,
    network_access: bool = False,
) -> None:
    """Start the local Katopsis UI server (app window, browser, network, or optional pywebview)."""
    threading.Thread(target=cleanup_legacy_app_profiles, daemon=True).start()
    allow_network = bool(network_access or host in {"0.0.0.0", "::"})
    use_app_window = (
        (not allow_network)
        and open_browser
        and not desktop
        and app_window
        and _find_chromium_binary() is not None
    )
    handler_cls = _make_handler(
        initial_path.resolve() if initial_path is not None else None,
        auto_shutdown=use_app_window,
        allow_network=allow_network,
    )
    server = _bind_server(host, port, handler_cls)
    actual_port = server.server_address[1]
    connect_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    url = f"http://{connect_host}:{actual_port}"
    win_w, win_h = get_window_size(load_state())

    if desktop:
        try:
            import webview
        except ImportError:
            server.server_close()
            raise SystemExit(
                "Desktop mode requires pywebview. Install with: pip install 'katopsis[desktop]'"
            ) from None

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            webview.create_window(f"Katopsis v{__version__}", url, width=win_w, height=win_h)
            webview.start()
        finally:
            server.shutdown()
            server.server_close()
        return

    if allow_network:
        net_host = _detect_lan_ip() if host in {"0.0.0.0", "::"} else host
        print("Katopsis UI running on local network (Ctrl+C to stop):")
        print(f"  Local:   http://127.0.0.1:{actual_port}")
        if net_host:
            print(f"  Network: http://{net_host}:{actual_port}")
        print("  Warning: Exposed on the network. Use only on a trusted LAN, VPN, or Tailscale.")
    else:
        print(f"Katopsis UI running at {url}  (Ctrl+C to stop)")
    if open_browser:
        def _open_ui() -> None:
            if not (use_app_window and _launch_app_window(url, width=win_w, height=win_h)):
                webbrowser.open(url)

        threading.Timer(0.4, _open_ui).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Katopsis UI...")
    finally:
        server.server_close()
