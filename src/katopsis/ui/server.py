from __future__ import annotations

import hmac
import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from katopsis import __version__
from katopsis.budget import estimate_tokens
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.hooks import (
    get_hook_status,
    install_pre_commit_hook,
    uninstall_pre_commit_hook,
)
from katopsis.i18n import get_primary_user_locales_dir, load_locales
from katopsis.onboarding import init_project
from katopsis.renderer import render_json, render_markdown
from katopsis.storage import (
    cleanup_legacy_app_profiles,
    get_data_dir,
    get_window_size,
    load_state,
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


def _make_handler(
    initial_path: Path | None = None,
    auto_shutdown: bool = False,
) -> type[BaseHTTPRequestHandler]:
    resolved_initial = initial_path.resolve() if initial_path is not None else None
    session_token = secrets.token_urlsafe(32)
    scanned_dirs: set[Path] = {resolved_initial} if resolved_initial is not None else set()
    scanned_lock = threading.Lock()
    shutdown_lock = threading.Lock()
    shutdown_timer: list[threading.Timer | None] = [None]

    def _safe_hook_status(target_dir: Path) -> dict[str, Any]:
        try:
            hook_path, installed = get_hook_status(target_dir)
            return {"is_git_repo": True, "installed": installed, "hook_path": str(hook_path)}
        except RuntimeError:
            return {"is_git_repo": False, "installed": False, "hook_path": ""}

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
            return host_header in self._allowed_hosts()

        def _is_same_origin(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip().lower()
            if origin:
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

            if parsed.path == "/api/pick-folder":
                fallback_dir = str(resolved_initial) if resolved_initial is not None else str(Path.home())
                current = str(body.get("current_path") or fallback_dir)
                picked = _pick_folder_dialog(current)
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
                    updated_state = record_scanned_project(target_dir)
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
                        install_pre_commit_hook(
                            target_dir,
                            budget=budget_val if budget_val and budget_val != 10_000 else None,
                            lang=lang_val,
                            extra_ignores=ignores_list or None,
                        )
                    else:
                        uninstall_pre_commit_hook(target_dir)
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
) -> None:
    """Start the local Katopsis UI server (app window, browser, or optional pywebview)."""
    threading.Thread(target=cleanup_legacy_app_profiles, daemon=True).start()
    use_app_window = open_browser and not desktop and app_window and _find_chromium_binary() is not None
    handler_cls = _make_handler(initial_path.resolve() if initial_path is not None else None, auto_shutdown=use_app_window)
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
