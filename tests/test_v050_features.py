from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from katopsis import cache, cli
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.health import analyze_health
from katopsis.models import FileRecord, SymbolInfo
from katopsis.onboarding import ensure_agent_instruction, init_project
from katopsis.renderer import render_json, render_markdown
from katopsis.ui import server


def _init_temp_repo(path: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(path), check=True, capture_output=True)


def _extract_token(html: str) -> str:
    match = re.search(r'name="katopsis-token"\s+content="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def test_incremental_cache_hits_and_invalidates(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "a.py").write_text("def alpha() -> int:\n    return 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("from a import alpha\n\ndef beta() -> int:\n    return alpha()\n", encoding="utf-8")

    # Baseline without cache
    uncached = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=False))
    md_uncached = render_markdown(uncached)
    js_uncached = render_json(uncached)

    # First cached scan populates cache
    first = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=True))
    assert render_markdown(first) == md_uncached
    assert render_json(first) == js_uncached
    assert cache.get_cache_path(tmp_path).is_file()

    # Second cached scan MUST not invoke extract_file
    import katopsis.engine as engine_mod

    def _fail_extract(_item):
        raise AssertionError("Expected incremental cache hit without re-extraction")

    monkeypatch.setattr(engine_mod, "extract_file", _fail_extract)
    second = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=True))
    assert render_markdown(second) == md_uncached
    assert render_json(second) == js_uncached

    # Modify a.py (different size + mtime) -> cache invalidates cleanly for a.py
    monkeypatch.undo()
    (tmp_path / "a.py").write_text(
        "def alpha_renamed() -> int:\n    return 42\n\ndef extra() -> str:\n    return 'x'\n",
        encoding="utf-8",
    )
    os.utime(tmp_path / "a.py", ns=(os.stat(tmp_path / "a.py").st_atime_ns, os.stat(tmp_path / "a.py").st_mtime_ns + 5_000_000))
    third = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=True))
    names = {s.name for f in third.files if f.rel_path == "a.py" for s in f.symbols}
    assert {"alpha_renamed", "extra"}.issubset(names)

    # Stale schema invalidates entire cache gracefully
    cpath = cache.get_cache_path(tmp_path)
    raw = json.loads(cpath.read_text(encoding="utf-8"))
    raw["schema"] = 999
    cpath.write_text(json.dumps(raw), encoding="utf-8")
    assert cache.load_repo_cache(tmp_path) == {}


def test_health_detects_cycles_god_files_and_orphans(tmp_path: Path) -> None:
    sym = [SymbolInfo("f", "function", "def f()", 1)]
    files = [
        FileRecord("a.py", "Python", 100, 20, symbols=sym, in_degree=1, out_degree=1),
        FileRecord("b.py", "Python", 100, 20, symbols=sym, in_degree=1, out_degree=1),
        FileRecord("c.py", "Python", 100, 20, symbols=sym, in_degree=1, out_degree=1),
        FileRecord("huge.py", "Python", 5000, 750, symbols=sym, in_degree=2, out_degree=1),
        FileRecord("d.py", "Python", 100, 20, symbols=sym, in_degree=1, out_degree=1),
        FileRecord("e.py", "Python", 100, 20, symbols=sym, in_degree=1, out_degree=0),
        FileRecord("orphan.py", "Python", 100, 30, symbols=sym, in_degree=0, out_degree=0),
        FileRecord("tests/test_x.py", "Python", 100, 20, is_test=True, symbols=sym, in_degree=0, out_degree=0),
    ]
    edges = [
        ("a.py", "b.py"),
        ("b.py", "c.py"),
        ("c.py", "a.py"),
        ("huge.py", "d.py"),
        ("d.py", "e.py"),
        ("tests/test_x.py", "a.py"),
    ]
    report = analyze_health(files, edges)
    assert report.cycles == [["a.py", "b.py", "c.py", "a.py"]]
    assert report.god_files == [("huge.py", 750, 2, 1)]
    assert report.orphan_files == ["orphan.py"]

    # End-to-end markdown renders Watchouts when present and omits when clean
    (tmp_path / "m1.py").write_text("from m2 import g\n\ndef f():\n    return g()\n", encoding="utf-8")
    (tmp_path / "m2.py").write_text("from m1 import f\n\ndef g():\n    return f()\n", encoding="utf-8")
    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=False))
    md = render_markdown(cmap)
    assert "**Architecture Watchouts:**" in md
    assert "m1.py -> m2.py -> m1.py" in md

    clean_dir = tmp_path / "clean"
    clean_dir.mkdir()
    (clean_dir / "solo.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    clean_map = scan_codebase(ScanConfig(root=clean_dir, include_git=False, use_cache=False))
    assert "**Architecture Watchouts:**" not in render_markdown(clean_map)


def test_onboarding_init_and_idempotency(tmp_path: Path, monkeypatch) -> None:
    _init_temp_repo(tmp_path)
    (tmp_path / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")

    # 1. Creates AGENTS.md, AI_CODEBASE_MAP.md, and hook
    from katopsis.onboarding import format_agent_rules

    res = init_project(tmp_path, executable="katopsis", include_git=False, use_cache=False)
    assert (tmp_path / "AI_CODEBASE_MAP.md").is_file()
    assert (tmp_path / "AGENTS.md").is_file()
    agents_text = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "Read `AI_CODEBASE_MAP.md` first." not in agents_text
    assert "once" in agents_text.lower()
    assert "skip" in agents_text.lower()
    assert "subagents" in agents_text.lower()
    assert "--focus <term> --hops 2 --stdout" in agents_text
    assert "`katopsis scan . --workspaces`" in agents_text
    assert "if no git hook" in agents_text.lower()
    assert "diff . --stdout" in agents_text
    assert "check ." in agents_text
    map_text = (tmp_path / "AI_CODEBASE_MAP.md").read_text(encoding="utf-8")
    assert "**Agent Usage:**" in map_text
    assert "optional" in map_text.split("**Agent Usage:**", 1)[1].splitlines()[0].lower()
    assert "once" in map_text.split("**Agent Usage:**", 1)[1].splitlines()[0].lower()
    assert "skip" in map_text.split("**Agent Usage:**", 1)[1].splitlines()[0].lower()
    assert "katopsis scan . --focus <term> --hops 2 --stdout" in map_text
    quoted_rules = format_agent_rules(r"C:\My Tools\katopsis.exe")
    assert '"C:\\My Tools\\katopsis.exe" scan .' in quoted_rules
    assert res["rule_status"] == "created"
    assert res["hook_status"] == "installed"
    assert (tmp_path / ".git" / "hooks" / "pre-commit").is_file()

    # 2. Second run is idempotent
    res2 = init_project(tmp_path, executable="katopsis", include_git=False, use_cache=False)
    assert res2["rule_status"] == "already_present"
    assert res2["hook_status"] == "updated"

    # 3. Existing CLAUDE.md gets appended without overwriting existing instructions
    other = tmp_path / "other"
    other.mkdir()
    claude = other / "CLAUDE.md"
    claude.write_text("# Team Rules\nAlways write tests.\n", encoding="utf-8")
    rp, status = ensure_agent_instruction(other)
    assert rp == claude.resolve()
    assert status == "updated"
    content = claude.read_text(encoding="utf-8")
    assert "Always write tests." in content
    assert "AI_CODEBASE_MAP.md" in content
    assert "--focus <term> --hops 2 --stdout" in content
    assert "diff . --stdout" in content

    # 4. CLI init works on non-git repo gracefully
    non_git = tmp_path / "nongit"
    non_git.mkdir()
    (non_git / "x.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    rc = cli.main(["init", str(non_git), "--no-git", "--no-cache"])
    assert rc == 0
    assert (non_git / "AI_CODEBASE_MAP.md").is_file()
    assert (non_git / "AGENTS.md").is_file()

    # 5. Explicit/local binary path goes into the Git hook only, never committed AGENTS.md
    portable = tmp_path / "portable"
    portable.mkdir()
    _init_temp_repo(portable)
    (portable / "main.py").write_text("x = 1\n", encoding="utf-8")
    exe_path = "C:/Users/Demo/Desktop/katopsis.exe"
    init_project(
        portable,
        executable=exe_path,
        include_git=False,
        install_hook=True,
        use_cache=False,
    )
    portable_agents = (portable / "AGENTS.md").read_text(encoding="utf-8")
    assert exe_path not in portable_agents
    assert "C:/Users/" not in portable_agents
    assert "`katopsis scan .`" in portable_agents
    assert "`katopsis scan . --focus <term> --hops 2 --stdout`" in portable_agents
    hook_text = (portable / ".git" / "hooks" / "pre-commit").read_text(encoding="utf-8")
    assert exe_path in hook_text


def test_ui_hook_and_init_endpoints_security_and_flow(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    other = tmp_path / "other"
    proj.mkdir()
    other.mkdir()
    _init_temp_repo(proj)
    (proj / "main.py").write_text("def hello():\n    return 'hi'\n", encoding="utf-8")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), server._make_handler(proj))
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

        # Missing token rejected
        conn.request("POST", "/api/hook-toggle", body="{}", headers={"Content-Type": "application/json"})
        unauth_resp = conn.getresponse()
        unauth_resp.read()
        assert unauth_resp.status == 403

        conn.request("GET", "/")
        token = _extract_token(conn.getresponse().read().decode("utf-8"))
        headers = {"X-Katopsis-Token": token, "Content-Type": "application/json"}

        # /api/info exposes cli_command, portable agent_rules_snippet, and local snippet
        conn.request("GET", "/api/info", headers=headers)
        info_data = json.loads(conn.getresponse().read().decode("utf-8"))
        assert info_data["cli_command"]
        snippet = info_data["agent_rules_snippet"]
        assert "AI_CODEBASE_MAP.md" in snippet
        assert "once" in snippet.lower()
        assert "skip" in snippet.lower()
        assert "subagents" in snippet.lower()
        assert "--focus" in snippet
        assert "`katopsis scan .`" in snippet
        if info_data["cli_command"] != "katopsis":
            assert info_data["cli_command"] not in snippet
        assert "agent_rules_snippet_local" in info_data
        assert info_data["cli_command"] in info_data["agent_rules_snippet_local"]

        # Unscanned directory rejected for hook-status, hook-toggle, and init-project
        for ep in ("/api/hook-status", "/api/hook-toggle", "/api/init-project"):
            conn.request("POST", ep, body=json.dumps({"path": str(other), "enable": True}), headers=headers)
            resp = conn.getresponse()
            resp.read()
            assert resp.status == 403

        # /api/scan includes hook status
        conn.request("POST", "/api/scan", body=json.dumps({"path": str(proj)}), headers=headers)
        scan_resp = conn.getresponse()
        scan_data = json.loads(scan_resp.read().decode("utf-8"))
        assert scan_resp.status == 200
        assert scan_data["hook"]["is_git_repo"] is True
        assert scan_data["hook"]["installed"] is False

        # Enable hook via /api/hook-toggle
        conn.request("POST", "/api/hook-toggle", body=json.dumps({"path": str(proj), "enable": True}), headers=headers)
        tog_on = json.loads(conn.getresponse().read().decode("utf-8"))
        assert tog_on["ok"] is True
        assert tog_on["installed"] is True

        # Disable hook via /api/hook-toggle
        conn.request("POST", "/api/hook-toggle", body=json.dumps({"path": str(proj), "enable": False}), headers=headers)
        tog_off = json.loads(conn.getresponse().read().decode("utf-8"))
        assert tog_off["ok"] is True
        assert tog_off["installed"] is False

        # 1-Click Auto-Setup via /api/init-project
        conn.request("POST", "/api/init-project", body=json.dumps({"path": str(proj)}), headers=headers)
        init_data = json.loads(conn.getresponse().read().decode("utf-8"))
        assert init_data["ok"] is True
        assert init_data["hook"]["installed"] is True
        assert (proj / "AI_CODEBASE_MAP.md").is_file()
        assert (proj / "AGENTS.md").is_file()
    finally:
        srv.shutdown()
        srv.server_close()
