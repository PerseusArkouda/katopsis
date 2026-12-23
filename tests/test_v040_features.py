from __future__ import annotations

import http.client
import json
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from katopsis.cli import main
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.i18n import get_builtin_locales_dir, load_locales, resolve_ai_language
from katopsis.renderer import render_markdown
from katopsis.ui import server


def test_dropin_locale_discovery_and_english_fallback(tmp_path: Path) -> None:
    user_dir = tmp_path / "locales"
    user_dir.mkdir()
    (user_dir / "de.json").write_text(
        json.dumps(
            {
                "_meta": {"code": "de", "name": "Deutsch", "ai_language_name": "German"},
                "btn_scan": "Projekt scannen",
            }
        ),
        encoding="utf-8",
    )

    locales = load_locales(user_dirs=[user_dir])
    assert "en" in locales
    assert "el" in locales
    assert "fr" in locales
    assert "de" in locales
    assert locales["de"]["btn_scan"] == "Projekt scannen"
    assert locales["de"]["btn_browse"] == locales["en"]["btn_browse"]
    assert resolve_ai_language("fr", locales) == "French (fr)"
    assert resolve_ai_language("de", locales) == "German (de)"
    assert resolve_ai_language("en", locales) == ""


def test_builtin_locales_key_and_placeholder_parity() -> None:
    builtin_dir = get_builtin_locales_dir()
    raw_packs: dict[str, dict[str, object]] = {}
    for path in sorted(builtin_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        meta = data.get("_meta")
        assert isinstance(meta, dict)
        assert meta.get("code") == path.stem
        assert isinstance(meta.get("name"), str) and meta["name"].strip()
        assert isinstance(meta.get("ai_language_name"), str) and meta["ai_language_name"].strip()
        raw_packs[path.stem] = data

    assert {"en", "el", "fr"}.issubset(raw_packs)
    en_pack = raw_packs["en"]
    en_keys = {k for k in en_pack if k != "_meta"}
    placeholder_re = re.compile(r"\{[a-z_]+\}")

    for code, pack in raw_packs.items():
        pack_keys = {k for k in pack if k != "_meta"}
        assert pack_keys == en_keys, f"Locale '{code}' key mismatch with en.json"
        for key in en_keys:
            val = pack[key]
            assert isinstance(val, str) and val.strip(), f"Empty value for {code}.{key}"
            en_ph = set(placeholder_re.findall(str(en_pack[key])))
            val_ph = set(placeholder_re.findall(val))
            assert val_ph == en_ph, f"Placeholder mismatch for {code}.{key}: {val_ph} != {en_ph}"


def test_ai_response_language_rendered_in_markdown_and_cli(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")

    cmap_default = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    md_default = render_markdown(cmap_default)
    assert "AI Response Language" not in md_default

    cmap_el = scan_codebase(ScanConfig(root=tmp_path, include_git=False, lang="el"))
    md_el = render_markdown(cmap_el)
    assert "**AI Response Language:** Greek (`el`)" in md_el

    cmap_fr = scan_codebase(ScanConfig(root=tmp_path, include_git=False, lang="fr"))
    md_fr = render_markdown(cmap_fr)
    assert "**AI Response Language:** French (`fr`)" in md_fr

    assert main(["scan", str(tmp_path), "--no-git", "--lang", "el"]) == 0
    saved = (tmp_path / "AI_CODEBASE_MAP.md").read_text(encoding="utf-8")
    assert "**AI Response Language:** Greek (`el`)" in saved


def test_ui_locales_endpoint_requires_token_and_returns_packs(tmp_path: Path) -> None:
    handler_cls = server._make_handler(tmp_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/locales")
        assert conn.getresponse().status == 403

        conn.request("GET", "/")
        html = conn.getresponse().read().decode("utf-8")
        m = re.search(r'<meta name="katopsis-token" content="([^"]+)"', html)
        assert m is not None
        token = m.group(1)

        conn.request("GET", "/api/locales", headers={"X-Katopsis-Token": token})
        resp = conn.getresponse()
        assert resp.status == 200
        payload = json.loads(resp.read().decode("utf-8"))
        assert payload["ok"] is True
        assert "en" in payload["locales"]
        assert "el" in payload["locales"]
        assert "fr" in payload["locales"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_launch_app_window_uses_chromium_app_flag() -> None:
    with (
        patch.object(server, "_find_chromium_binary", return_value="/usr/bin/chromium"),
        patch.object(server.subprocess, "Popen") as mock_popen,
    ):
        assert server._launch_app_window("http://127.0.0.1:8765") is True
        cmd = mock_popen.call_args.args[0]
        assert cmd[0] == "/usr/bin/chromium"
        assert cmd[1] == "--app=http://127.0.0.1:8765"


def test_cli_help_subcommand(capsys) -> None:
    assert main(["help"]) == 0
    out = capsys.readouterr().out
    assert "Examples:" in out
    assert "katopsis scan ." in out

    assert main(["help", "scan"]) == 0
    out_scan = capsys.readouterr().out
    assert "--lang" in out_scan
    assert "--budget" in out_scan


def test_hide_console_window_only_when_owned(monkeypatch) -> None:
    import ctypes
    from types import SimpleNamespace

    from katopsis import cli

    shown: list[tuple[int, int]] = []

    def _make_windll(pids: list[int]):
        class _Kernel32:
            def GetConsoleWindow(self) -> int:
                return 12345

            def GetConsoleProcessList(self, buf, size: int) -> int:
                for i, pid in enumerate(pids):
                    buf[i] = pid
                return len(pids)

        class _User32:
            def ShowWindow(self, hwnd: int, cmd: int) -> int:
                shown.append((hwnd, cmd))
                return 1

        return SimpleNamespace(kernel32=_Kernel32(), user32=_User32())

    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(cli.os, "getpid", lambda: 200)
    monkeypatch.setattr(cli.os, "getppid", lambda: 100)

    # Case 1: Double-clicked PyInstaller --onefile (child + bootloader only) -> hide
    monkeypatch.setattr(ctypes, "windll", _make_windll([200, 100]), raising=False)
    assert cli._hide_console_window_if_owned() is True
    assert shown == [(12345, 0)]

    # Case 2: Launched from PowerShell/CMD (shell PID 50 also attached) -> keep visible
    shown.clear()
    monkeypatch.setattr(ctypes, "windll", _make_windll([200, 100, 50]), raising=False)
    assert cli._hide_console_window_if_owned() is False
    assert shown == []


def test_save_user_locale_and_api_endpoint(tmp_path: Path) -> None:
    import pytest

    from katopsis.i18n import save_user_locale

    user_dir = tmp_path / "custom_locales"
    for bad in (
        "{not json",
        json.dumps({"_meta": {"code": "../evil"}, "btn_scan": "x"}),
        json.dumps({"_meta": {"code": "de"}}),
    ):
        with pytest.raises(ValueError):
            save_user_locale(bad, user_dir=user_dir)

    valid_json = json.dumps(
        {
            "_meta": {"code": "fr", "name": "Français", "ai_language_name": "French"},
            "btn_scan": "Analyser le projet",
        }
    )
    code, path = save_user_locale(valid_json, user_dir=user_dir)
    assert code == "fr"
    assert path.is_file()

    # Verify POST /api/locales requires CSRF token and saves cleanly into isolated KATOPSIS_DATA_DIR
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server._make_handler(tmp_path))
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/api/locales",
            body=json.dumps({"json_text": valid_json}),
            headers={"Content-Type": "application/json"},
        )
        unauth = conn.getresponse()
        unauth.read()
        assert unauth.status == 403

        conn.request("GET", "/")
        token = re.search(r'name="katopsis-token"\s+content="([^"]+)"', conn.getresponse().read().decode("utf-8")).group(1)
        conn.request(
            "POST",
            "/api/locales",
            body=json.dumps({"json_text": valid_json}),
            headers={"X-Katopsis-Token": token, "Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        payload = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 200
        assert payload["ok"] is True
        assert payload["code"] == "fr"
        assert payload["locales"]["fr"]["btn_scan"] == "Analyser le projet"
    finally:
        srv.shutdown()
        srv.server_close()
