from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from katopsis import updater
from katopsis.cli import main as cli_main
from katopsis.ui.server import _make_handler


def test_parse_version_and_comparison() -> None:
    assert updater.parse_version("v0.2.3") == (0, 2, 3)
    assert updater.parse_version("0.2.10") > updater.parse_version("0.2.3")
    assert updater.parse_version("1.0.0-beta.1") == (1, 0, 0)
    assert updater.parse_version("invalid") == (0, 0, 0)


def test_check_for_update_detects_newer_release(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        updater,
        "_fetch_latest_release",
        lambda repo, timeout=5.0: {
            "tag_name": "v9.9.9",
            "html_url": f"https://github.com/{repo}/releases/tag/v9.9.9",
        },
    )
    info = updater.check_for_update(current_version="0.2.3")
    assert info.update_available is True
    assert info.latest_version == "9.9.9"
    assert info.release_url.endswith("/releases/tag/v9.9.9")


def test_cli_update_command_offline_mock(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        updater,
        "_fetch_latest_release",
        lambda repo, timeout=5.0: {
            "tag_name": "v9.9.9",
            "html_url": f"https://github.com/{repo}/releases/tag/v9.9.9",
        },
    )
    rc = cli_main(["update"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Update available:" in out
    assert "v9.9.9" in out


def test_ui_check_update_endpoint_requires_token_and_returns_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fake_check(*args: Any, **kwargs: Any) -> updater.UpdateInfo:
        return updater.UpdateInfo(
            current_version="0.2.3",
            latest_version="0.2.4",
            update_available=True,
            release_url="https://github.com/example/katopsis/releases/tag/v0.2.4",
            is_frozen=False,
        )

    monkeypatch.setattr("katopsis.ui.server.check_for_update", _fake_check)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(tmp_path))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Without session token -> 403
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/check-update", timeout=5)
        assert exc_info.value.code == 403

        # Fetch session token from index.html
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
        m = re.search(r'name="katopsis-token" content="([^"]+)"', html)
        assert m is not None
        token = m.group(1)

        # With valid token -> 200 JSON
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/check-update",
            headers={"X-Katopsis-Token": token},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 200
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["ok"] is True
        assert payload["update_available"] is True
        assert payload["latest_version"] == "0.2.4"
    finally:
        server.shutdown()
        server.server_close()
