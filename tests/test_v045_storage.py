from __future__ import annotations

import http.client
import json
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from katopsis import cli
from katopsis.storage import get_data_dir, load_state, record_scanned_project, save_state
from katopsis.ui import server


def _extract_token(html: str) -> str:
    match = re.search(r'name="katopsis-token"\s+content="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def test_storage_roundtrip_and_recent_dedup(tmp_path: Path) -> None:
    state_file = get_data_dir() / "state.json"
    assert load_state(state_file) == {"lang": "", "last_project": "", "recent_paths": []}

    saved = save_state({"lang": "EL", "recent_paths": ["a", "b", "a"]}, state_file)
    assert saved["lang"] == "el"
    assert saved["recent_paths"] == ["a", "b"]

    proj = tmp_path / "demo_repo"
    proj.mkdir()
    after = record_scanned_project(proj, state_file)
    assert after["last_project"] == str(proj.resolve())
    assert after["recent_paths"][0] == str(proj.resolve())


def test_ui_idle_start_remembers_last_project_without_autoscan(tmp_path: Path) -> None:
    proj = tmp_path / "saved_proj"
    proj.mkdir()
    (proj / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")

    save_state({"lang": "el", "last_project": str(proj), "recent_paths": [str(proj)]})

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._make_handler(None))
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/")
        resp = conn.getresponse()
        token = _extract_token(resp.read().decode("utf-8"))

        conn.request("GET", "/api/info", headers={"X-Katopsis-Token": token})
        info_resp = conn.getresponse()
        info = json.loads(info_resp.read().decode("utf-8"))
        assert info_resp.status == 200
        assert info["auto_scan"] is False
        assert info["initial_path"] == ""
        assert info["last_project"] == str(proj)
        assert info["lang"] == "el"

        conn.request(
            "POST",
            "/api/state",
            body=json.dumps({"lang": "en", "recent_paths": []}),
            headers={
                "X-Katopsis-Token": token,
                "Content-Type": "application/json",
            },
        )
        st_resp = conn.getresponse()
        st = json.loads(st_resp.read().decode("utf-8"))
        assert st_resp.status == 200
        assert st["lang"] == "en"
        assert st["recent_paths"] == []
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_frozen_double_click_launches_ui_without_initial_path(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run_ui(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(cli.sys, "frozen", True, raising=False)
    monkeypatch.setattr(cli, "_hide_console_window_if_owned", lambda: True)
    monkeypatch.setattr("katopsis.ui.server.run_ui", fake_run_ui)

    rc = cli.main([])
    assert rc == 0
    assert captured["initial_path"] is None


def test_cleanup_legacy_app_profiles_preserves_locales(tmp_path: Path) -> None:
    from katopsis.storage import cleanup_legacy_app_profiles

    fake_home = tmp_path / "home"
    fake_data = tmp_path / "katopsis_data"

    legacy_profile = fake_home / ".katopsis" / "app-profile"
    legacy_locales = fake_home / ".katopsis" / "locales"
    data_profile = fake_data / "app-profile"

    legacy_profile.mkdir(parents=True)
    (legacy_profile / "cache.bin").write_bytes(b"x" * 64)
    legacy_locales.mkdir(parents=True)
    (legacy_locales / "de.json").write_text("{}", encoding="utf-8")
    data_profile.mkdir(parents=True)
    (data_profile / "cache.bin").write_bytes(b"y" * 64)

    cleanup_legacy_app_profiles(data_dir=fake_data, home_dir=fake_home)

    assert not legacy_profile.exists()
    assert not data_profile.exists()
    assert (legacy_locales / "de.json").is_file()


def test_cleanup_removes_empty_legacy_root(tmp_path: Path) -> None:
    from katopsis.storage import cleanup_legacy_app_profiles

    fake_home = tmp_path / "home"
    fake_data = tmp_path / "katopsis_data"
    legacy_profile = fake_home / ".katopsis" / "app-profile"
    legacy_profile.mkdir(parents=True)
    (legacy_profile / "cache.bin").write_bytes(b"z")

    cleanup_legacy_app_profiles(data_dir=fake_data, home_dir=fake_home)

    assert not (fake_home / ".katopsis").exists()


def test_window_size_persistence_and_clamping(tmp_path: Path) -> None:
    from katopsis.storage import (
        DEFAULT_WINDOW_HEIGHT,
        DEFAULT_WINDOW_WIDTH,
        get_window_size,
    )

    state_file = get_data_dir() / "state.json"
    assert get_window_size(load_state(state_file)) == (DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT)

    # Reject booleans and clamp out-of-range values
    save_state({"window_width": True, "window_height": 900}, state_file)
    assert get_window_size(load_state(state_file)) == (DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT)

    save_state({"window_width": 300, "window_height": 9999}, state_file)
    assert get_window_size(load_state(state_file)) == (720, 2160)

    save_state({"window_width": 1440, "window_height": 900}, state_file)
    assert get_window_size(load_state(state_file)) == (1440, 900)

    # Verify /api/info surfaces saved window size
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._make_handler(None))
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/")
        token = _extract_token(conn.getresponse().read().decode("utf-8"))
        conn.request("GET", "/api/info", headers={"X-Katopsis-Token": token})
        info = json.loads(conn.getresponse().read().decode("utf-8"))
        assert info["window_width"] == 1440
        assert info["window_height"] == 900
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_per_project_prefs_persistence(tmp_path: Path) -> None:
    from katopsis.storage import record_project_prefs

    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    proj_a.mkdir()
    proj_b.mkdir()
    (proj_a / "a.py").write_text("x = 1\n", encoding="utf-8")
    (proj_b / "b.py").write_text("y = 2\n", encoding="utf-8")

    state_file = get_data_dir() / "state.json"
    record_project_prefs(
        proj_a,
        budget=6000,
        ignores="*.gen.ts",
        include_git=False,
        focus="auth",
        state_path=state_file,
    )
    record_project_prefs(
        proj_b,
        budget=99999,  # clamps to 30000
        ignores="",
        include_git=True,
        focus="",
        state_path=state_file,
    )
    loaded = load_state(state_file)
    prefs = loaded["project_prefs"]
    assert prefs[str(proj_a.resolve())] == {
        "budget": 6000,
        "ignores": "*.gen.ts",
        "include_git": False,
        "focus": "auth",
    }
    assert prefs[str(proj_b.resolve())]["budget"] == 30000

    # Verify /api/scan saves prefs and /api/info returns them
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._make_handler(proj_a))
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/")
        token = _extract_token(conn.getresponse().read().decode("utf-8"))
        headers = {"X-Katopsis-Token": token, "Content-Type": "application/json"}

        conn.request(
            "POST",
            "/api/scan",
            body=json.dumps(
                {
                    "path": str(proj_a),
                    "budget": 20000,
                    "ignores": "legacy/*",
                    "include_git": False,
                    "focus": "a.py",
                }
            ),
            headers=headers,
        )
        scan_data = json.loads(conn.getresponse().read().decode("utf-8"))
        assert scan_data["ok"] is True
        saved_a = scan_data["project_prefs"][str(proj_a.resolve())]
        assert saved_a == {
            "budget": 20000,
            "ignores": "legacy/*",
            "include_git": False,
            "focus": "a.py",
        }

        conn.request("GET", "/api/info", headers={"X-Katopsis-Token": token})
        info = json.loads(conn.getresponse().read().decode("utf-8"))
        assert info["project_prefs"][str(proj_a.resolve())]["budget"] == 20000
    finally:
        httpd.shutdown()
        httpd.server_close()
