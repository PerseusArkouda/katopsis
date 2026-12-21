from __future__ import annotations

import json
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from katopsis.ui.server import _make_handler


def _start_test_server(root: Path) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(root))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def _extract_token(base_url: str) -> str:
    with urlopen(f"{base_url}/") as resp:
        html = resp.read().decode("utf-8")
    match = re.search(r'<meta name="katopsis-token" content="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def test_ui_server_blocks_csrf_and_arbitrary_writes(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    other_dir = tmp_path / "other"
    project.mkdir()
    other_dir.mkdir()
    (project / "main.py").write_text("def hello() -> str:\n    return 'hi'\n", encoding="utf-8")

    server, base_url = _start_test_server(project)
    try:
        token = _extract_token(base_url)

        # 1. Spoofed Host header (DNS rebinding) rejected
        req = Request(f"{base_url}/", headers={"Host": "evil.example:8765"})
        with pytest.raises(HTTPError) as exc:
            urlopen(req)
        assert exc.value.code == 403

        # 2. POST without session token rejected
        payload = json.dumps(
            {"path": str(project), "filename": "AI_CODEBASE_MAP.md", "content": "# map"}
        ).encode("utf-8")
        req = Request(
            f"{base_url}/api/save",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            urlopen(req)
        assert exc.value.code == 403

        # 3. Simple text/plain cross-origin POST rejected
        req = Request(
            f"{base_url}/api/save",
            data=payload,
            headers={"Content-Type": "text/plain", "X-Katopsis-Token": token},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            urlopen(req)
        assert exc.value.code == 415

        # 4. Foreign Origin rejected even with valid token
        req = Request(
            f"{base_url}/api/save",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "X-Katopsis-Token": token,
                "Origin": "https://evil.example",
            },
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            urlopen(req)
        assert exc.value.code == 403

        # 5. Disallowed filename rejected
        bad_name = json.dumps(
            {"path": str(project), "filename": "evil.bat", "content": "echo pwned"}
        ).encode("utf-8")
        req = Request(
            f"{base_url}/api/save",
            data=bad_name,
            headers={"Content-Type": "application/json", "X-Katopsis-Token": token},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            urlopen(req)
        assert exc.value.code == 403
        assert not (project / "evil.bat").exists()

        # 6. Unscanned directory rejected
        unscanned = json.dumps(
            {"path": str(other_dir), "filename": "AI_CODEBASE_MAP.md", "content": "# map"}
        ).encode("utf-8")
        req = Request(
            f"{base_url}/api/save",
            data=unscanned,
            headers={"Content-Type": "application/json", "X-Katopsis-Token": token},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            urlopen(req)
        assert exc.value.code == 403
        assert not (other_dir / "AI_CODEBASE_MAP.md").exists()

        # 7. Authorized save to scanned directory succeeds
        req = Request(
            f"{base_url}/api/save",
            data=payload,
            headers={"Content-Type": "application/json", "X-Katopsis-Token": token},
            method="POST",
        )
        with urlopen(req) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["ok"] is True
        assert (project / "AI_CODEBASE_MAP.md").read_text(encoding="utf-8") == "# map"
    finally:
        server.shutdown()
        server.server_close()


def test_ui_server_network_access_allows_lan_host_but_blocks_csrf(tmp_path: Path, monkeypatch) -> None:
    from katopsis import cli
    from katopsis.ui import server as ui_server

    project = tmp_path / "net_proj"
    project.mkdir()
    (project / "app.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")

    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(project, allow_network=True))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    try:
        lan_host = "192.168.1.50:8765"
        req = Request(f"{base_url}/", headers={"Host": lan_host})
        with urlopen(req) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
        match = re.search(r'<meta name="katopsis-token" content="([^"]+)"', html)
        assert match is not None
        token = match.group(1)

        # Matching LAN Host + Origin + valid token succeeds
        req = Request(
            f"{base_url}/api/info",
            headers={
                "Host": lan_host,
                "Origin": f"http://{lan_host}",
                "X-Katopsis-Token": token,
            },
        )
        with urlopen(req) as resp:
            assert resp.status == 200

        payload = json.dumps(
            {"path": str(project), "filename": "AI_CODEBASE_MAP.md", "content": "# net map"}
        ).encode("utf-8")
        req = Request(
            f"{base_url}/api/save",
            data=payload,
            headers={
                "Host": lan_host,
                "Origin": f"http://{lan_host}",
                "Content-Type": "application/json",
                "X-Katopsis-Token": token,
            },
            method="POST",
        )
        with urlopen(req) as resp:
            assert resp.status == 200

        # Tailscale / reverse-proxy https Origin matching Host succeeds
        ts_host = "my-ai-box.ts.net"
        req = Request(
            f"{base_url}/api/info",
            headers={
                "Host": ts_host,
                "Origin": f"https://{ts_host}",
                "X-Katopsis-Token": token,
            },
        )
        with urlopen(req) as resp:
            assert resp.status == 200

        # Foreign Origin is STILL blocked with 403
        req = Request(
            f"{base_url}/api/save",
            data=payload,
            headers={
                "Host": lan_host,
                "Origin": "https://evil.example",
                "Content-Type": "application/json",
                "X-Katopsis-Token": token,
            },
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            urlopen(req)
        assert exc.value.code == 403

        # Missing token is STILL blocked with 403
        req = Request(
            f"{base_url}/api/info",
            headers={"Host": lan_host, "Origin": f"http://{lan_host}"},
        )
        with pytest.raises(HTTPError) as exc:
            urlopen(req)
        assert exc.value.code == 403

        # Malicious Host header rejected
        req = Request(f"{base_url}/", headers={"Host": "evil.example/path"})
        with pytest.raises(HTTPError) as exc:
            urlopen(req)
        assert exc.value.code == 403
    finally:
        server.shutdown()
        server.server_close()

    # Verify CLI --network-access flag wires through to run_ui
    captured: dict = {}

    def fake_run_ui(**kwargs) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(ui_server, "run_ui", fake_run_ui)
    rc = cli.main(["ui", "--network-access"])
    assert rc == 0
    assert captured["host"] == "0.0.0.0"
    assert captured["network_access"] is True
    assert captured["open_browser"] is False
