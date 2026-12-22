from __future__ import annotations

import http.client
import json
import re
import subprocess
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from katopsis import cli
from katopsis.diff_mode import build_diff_map, render_diff_markdown
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.renderer import render_markdown
from katopsis.slicer import expand_neighborhood, find_focus_seeds
from katopsis.ui import server


def _git(path: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=str(path),
        check=True,
        capture_output=True,
    )


def _create_layered_repo(root: Path) -> None:
    (root / "auth").mkdir()
    (root / "billing").mkdir()
    (root / "auth" / "tokens.py").write_text(
        "def verify_token(tok: str) -> bool:\n    return bool(tok)\n",
        encoding="utf-8",
    )
    (root / "auth" / "service.py").write_text(
        "from auth.tokens import verify_token\n\n"
        "@app.post('/auth/login')\n"
        "def login(tok: str) -> bool:\n"
        "    return verify_token(tok)\n",
        encoding="utf-8",
    )
    (root / "api.py").write_text(
        "from auth.service import login\n\n"
        "def handle_request(tok: str) -> bool:\n"
        "    return login(tok)\n",
        encoding="utf-8",
    )
    (root / "billing" / "invoice.py").write_text(
        "def create_invoice(amount: int) -> int:\n    return amount\n",
        encoding="utf-8",
    )


def test_focus_slicer_and_neighborhood(tmp_path: Path) -> None:
    _create_layered_repo(tmp_path)
    full = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=False))

    # Match by symbol name, route path, and multi-term query
    assert find_focus_seeds(full.files, "verify_token") == ["auth/tokens.py"]
    assert find_focus_seeds(full.files, "/auth/login") == ["auth/service.py"]
    assert find_focus_seeds(full.files, "tokens, invoice") == ["auth/tokens.py", "billing/invoice.py"]

    # Expand 1-hop vs 2-hop upstream blast radius from auth/tokens.py
    up1, down1, inc1 = expand_neighborhood({"auth/tokens.py"}, full.dependency_edges, hops=1)
    assert up1 == {"auth/service.py"}
    assert down1 == set()
    assert inc1 == {"auth/tokens.py", "auth/service.py"}

    up2, _, inc2 = expand_neighborhood({"auth/tokens.py"}, full.dependency_edges, hops=2)
    assert up2 == {"api.py", "auth/service.py"}
    assert "billing/invoice.py" not in inc2

    # Focused scan reduces scope deterministically and adds metadata
    focused1 = scan_codebase(
        ScanConfig(root=tmp_path, include_git=False, use_cache=False, focus="verify_token", focus_hops=1)
    )
    focused2 = scan_codebase(
        ScanConfig(root=tmp_path, include_git=False, use_cache=False, focus="verify_token", focus_hops=1)
    )
    md1 = render_markdown(focused1)
    assert md1 == render_markdown(focused2)
    assert focused1.focus_query == "verify_token"
    assert focused1.focus_matched == ["auth/tokens.py"]
    assert {f.rel_path for f in focused1.files} == {"auth/tokens.py", "auth/service.py"}
    assert "Focus Slice:" in md1
    assert "Focus Dependency Graph (exact imports):" in md1
    assert "used by:" in md1 or "imports:" in md1
    assert "billing/invoice.py" not in md1


def test_tiered_focus_precision_and_full_map_dep_edges(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "budget.py").write_text(
        "class BudgetPlan:\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg" / "runner.py").write_text(
        "from pkg.budget import BudgetPlan\n\n"
        "def run_scan(budget_tokens: int) -> BudgetPlan:\n"
        "    del budget_tokens\n"
        "    return BudgetPlan()\n",
        encoding="utf-8",
    )
    (tmp_path / "cli.py").write_text(
        "from pkg.runner import run_scan\n\n"
        "def main() -> None:\n"
        "    run_scan(1000)\n",
        encoding="utf-8",
    )
    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=False))

    # Exact stem match wins over parameter substring `budget_tokens` in runner.py
    assert find_focus_seeds(cmap.files, "budget") == ["pkg/budget.py"]

    full_md = render_markdown(cmap)
    assert "used by:" in full_md
    assert "Key File Dependencies (Entry Points & Routes):" in full_md
    assert "`cli.py`" in full_md
    assert "`pkg/runner.py`" in full_md


def test_focus_prefers_source_over_docs_and_agent_dirs(tmp_path: Path) -> None:
    (tmp_path / "pkg" / "dependencies").mkdir(parents=True)
    (tmp_path / "pkg" / "dependencies" / "utils.py").write_text(
        "def solve_dependencies() -> None:\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg" / ".agents" / "references").mkdir(parents=True)
    (tmp_path / "pkg" / ".agents" / "references" / "dependencies.md").write_text(
        "# Dependencies\nReference doc.\n",
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text(
        "# Repo\n\n## Dependencies\nDetails.\n",
        encoding="utf-8",
    )
    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=False))

    # Source package files must win over .agents/ markdown docs and README headings
    assert find_focus_seeds(cmap.files, "dependencies") == ["pkg/dependencies/utils.py"]
    # Docs remain reachable when no source file matches (tier4 fallback)
    assert find_focus_seeds(cmap.files, "nonexistent_ref_xyz") == []
    assert "README.md" in find_focus_seeds(cmap.files, "readme")


def test_cli_scan_focus(tmp_path: Path, capsys) -> None:
    _create_layered_repo(tmp_path)
    rc = cli.main(["scan", str(tmp_path), "--no-git", "--no-cache", "--focus", "invoice", "--stdout"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Focus: `invoice`" in out
    assert "billing/invoice.py" in out
    assert "auth/tokens.py" not in out


def test_diff_mode_and_cli(tmp_path: Path, capsys) -> None:
    _create_layered_repo(tmp_path)
    _git(tmp_path, "init")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "initial")

    # Modify auth/tokens.py -> upstream blast radius should include auth/service.py (1-hop) and api.py (2-hop)
    (tmp_path / "auth" / "tokens.py").write_text(
        "def verify_token(tok: str) -> bool:\n    return len(tok) > 5\n",
        encoding="utf-8",
    )
    diff_cmap, meta = build_diff_map(tmp_path, hops=1, use_cache=False)
    assert meta["label"] == "working tree diff"
    assert meta["changed_files"] == ["auth/tokens.py"]
    assert meta["upstream_blast_radius"] == ["auth/service.py"]
    md = render_diff_markdown(diff_cmap, meta)
    assert "## Blast Radius Summary" in md
    assert "`auth/tokens.py`" in md
    assert "`auth/service.py`" in md
    assert "billing/invoice.py" not in md

    # Commit the change and verify --base HEAD~1 with CLI JSON output
    _git(tmp_path, "add", "auth/tokens.py")
    _git(tmp_path, "commit", "-m", "tighten token check")
    rc = cli.main(["diff", str(tmp_path), "--base", "HEAD~1", "--hops", "2", "--no-cache", "--format", "json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["diff"]["changed_files"] == ["auth/tokens.py"]
    assert payload["diff"]["upstream_blast_radius"] == ["api.py", "auth/service.py"]


def test_ui_scan_supports_focus_slice(tmp_path: Path) -> None:
    _create_layered_repo(tmp_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server._make_handler(tmp_path))
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/")
        html = conn.getresponse().read().decode("utf-8")
        token = re.search(r'name="katopsis-token"\s+content="([^"]+)"', html).group(1)

        conn.request(
            "POST",
            "/api/scan",
            body=json.dumps({"path": str(tmp_path), "focus": "invoice", "hops": 1}),
            headers={"X-Katopsis-Token": token, "Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 200
        assert data["ok"] is True
        assert data["data"]["focus_query"] == "invoice"
        assert data["data"]["focus_matched"] == ["billing/invoice.py"]
        assert [f["rel_path"] for f in data["data"]["files"]] == ["billing/invoice.py"]
    finally:
        srv.shutdown()
        srv.server_close()
