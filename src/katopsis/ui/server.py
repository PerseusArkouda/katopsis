from __future__ import annotations

import json
import mimetypes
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
from katopsis.renderer import render_json, render_markdown


def _resolve_static_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "katopsis" / "ui" / "static"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = _resolve_static_dir()


def _pick_folder_dialog(initial_dir: str) -> str | None:
    """Open native OS folder picker if tkinter is available."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(initialdir=initial_dir or ".")
        root.destroy()
        return selected or None
    except Exception:  # noqa: BLE001
        return None


def _make_handler(initial_path: Path) -> type[BaseHTTPRequestHandler]:
    class KatopsisHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 2_000_000:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                return {}

        def _serve_static(self, rel_name: str) -> None:
            safe_name = Path(rel_name).name
            target = (STATIC_DIR / safe_name).resolve()
            if not target.is_file() or target.parent != STATIC_DIR.resolve():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in {"/", "/index.html"}:
                self._serve_static("index.html")
                return
            if parsed.path.startswith("/static/"):
                self._serve_static(parsed.path[len("/static/") :])
                return
            if parsed.path == "/api/info":
                self._send_json(
                    {
                        "version": __version__,
                        "initial_path": str(initial_path),
                    }
                )
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            body = self._read_json_body()

            if parsed.path == "/api/pick-folder":
                current = str(body.get("current_path") or initial_path)
                picked = _pick_folder_dialog(current)
                self._send_json({"path": picked})
                return

            if parsed.path == "/api/scan":
                raw_path = str(body.get("path") or initial_path).strip()
                budget = int(body.get("budget") or 10_000)
                include_git = bool(body.get("include_git", True))
                ignores_raw = str(body.get("ignores") or "")
                extra_ignores = {p.strip() for p in ignores_raw.split(",") if p.strip()}

                try:
                    target_dir = Path(raw_path).expanduser().resolve()
                    cmap = scan_codebase(
                        ScanConfig(
                            root=target_dir,
                            budget_tokens=budget,
                            extra_ignores=extra_ignores,
                            include_git=include_git,
                        )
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
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/save":
                raw_path = str(body.get("path") or "").strip()
                filename = str(body.get("filename") or "AI_CODEBASE_MAP.md").strip()
                content = str(body.get("content") or "")
                if not raw_path or not content:
                    self._send_json(
                        {"ok": False, "error": "Missing path or content."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                try:
                    target_dir = Path(raw_path).expanduser().resolve()
                    if not target_dir.is_dir():
                        raise FileNotFoundError(f"Directory not found: {target_dir}")
                    out_file = target_dir / Path(filename).name
                    out_file.write_text(content, encoding="utf-8", newline="\n")
                    self._send_json({"ok": True, "saved_to": str(out_file)})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return KatopsisHandler


def run_ui(
    initial_path: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    desktop: bool = False,
) -> None:
    """Start the local Katopsis UI server (browser or optional pywebview desktop window)."""
    handler_cls = _make_handler(initial_path.resolve())
    server = ThreadingHTTPServer((host, port), handler_cls)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"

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
            webview.create_window(f"Katopsis v{__version__}", url, width=1280, height=840)
            webview.start()
        finally:
            server.shutdown()
            server.server_close()
        return

    print(f"Katopsis UI running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Katopsis UI...")
    finally:
        server.server_close()