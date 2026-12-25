from __future__ import annotations

import http.client
import json
import os
import re
import stat
import subprocess
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from katopsis import cli
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.hooks import (
    HOOK_MARKER_END,
    HOOK_MARKER_START,
    MOVE_HOOKS,
    SUPPORTED_HOOKS,
    get_hooks_status,
    hook_markers,
)
from katopsis.models import CodebaseMap, GitContext, StackInfo
from katopsis.renderer import parse_git_header, render_json, render_markdown
from katopsis.ui import server


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    merged_env.setdefault("GIT_AUTHOR_NAME", "Test User")
    merged_env.setdefault("GIT_AUTHOR_EMAIL", "test@example.com")
    merged_env.setdefault("GIT_COMMITTER_NAME", "Test User")
    merged_env.setdefault("GIT_COMMITTER_EMAIL", "test@example.com")
    if env:
        merged_env.update(env)
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        env=merged_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )


def _init_repo_with_commit(repo: Path) -> str:
    _git(repo, "init")
    _git(repo, "branch", "-M", "main")
    (repo / "a.py").write_text("def alpha() -> int:\n    return 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return _git(repo, "rev-parse", "--short", "HEAD").stdout.strip()


def _create_stub_katopsis(stub_dir: Path, log_file: Path) -> Path:
    stub = stub_dir / "stub-katopsis"
    log_posix = log_file.resolve().as_posix()
    script = (
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{log_posix}"\n'
        'printf "stub-map\\n" > AI_CODEBASE_MAP.md\n'
    )
    stub.write_text(script, encoding="utf-8", newline="\n")
    try:
        os.chmod(stub, os.stat(stub).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass
    return stub


def test_post_checkout_skips_file_checkout_and_runs_on_branch_switch(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    stub_dir = tmp_path / "bin"
    repo.mkdir()
    stub_dir.mkdir()
    _init_repo_with_commit(repo)
    (repo / ".gitignore").write_text("AI_CODEBASE_MAP.md\n", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-m", "ignore map")
    _git(repo, "checkout", "-b", "feature")
    (repo / "b.py").write_text("def beta() -> int:\n    return 2\n", encoding="utf-8")
    _git(repo, "add", "b.py")
    _git(repo, "commit", "-m", "add b")
    _git(repo, "checkout", "main")

    log_file = tmp_path / "hook.log"
    stub = _create_stub_katopsis(stub_dir, log_file)

    assert cli.main(["hook", "install", str(repo), "--binary", str(stub), "--refresh-on-move"]) == 0
    for name in SUPPORTED_HOOKS:
        hook_path = repo / ".git" / "hooks" / name
        assert hook_path.is_file()
        raw = hook_path.read_bytes()
        assert b"\r\n" not in raw
        start_m, end_m = hook_markers(name)
        text = raw.decode("utf-8")
        assert start_m in text
        assert end_m in text

    # Re-install is idempotent (single marker block per hook)
    assert cli.main(["hook", "install", str(repo), "--binary", str(stub), "--refresh-on-move"]) == 0
    for name in SUPPORTED_HOOKS:
        start_m, end_m = hook_markers(name)
        text = (repo / ".git" / "hooks" / name).read_text(encoding="utf-8")
        assert text.count(start_m) == 1
        assert text.count(end_m) == 1

    # File checkout ($3 == 0) MUST NOT invoke katopsis
    (repo / "a.py").write_text("def alpha() -> int:\n    return 99\n", encoding="utf-8")
    _git(repo, "checkout", "--", "a.py")
    assert not log_file.exists()

    # Branch checkout ($3 == 1) MUST invoke katopsis
    _git(repo, "checkout", "feature")
    assert log_file.is_file()
    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert lines == ["scan ."]

    # KATOPSIS_SKIP_HOOK=1 skips hook execution
    log_file.unlink()
    _git(repo, "checkout", "main", env={"KATOPSIS_SKIP_HOOK": "1"})
    assert not log_file.exists()


def test_post_merge_coexists_with_custom_hook_and_uninstalls_cleanly(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    stub_dir = tmp_path / "bin"
    repo.mkdir()
    stub_dir.mkdir()
    _init_repo_with_commit(repo)
    (repo / ".gitignore").write_text("AI_CODEBASE_MAP.md\n", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-m", "ignore map")

    _git(repo, "checkout", "-b", "topic")
    (repo / "topic.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "topic.py")
    _git(repo, "commit", "-m", "topic commit")
    _git(repo, "checkout", "main")

    custom_log = tmp_path / "custom.log"
    custom_log_posix = custom_log.resolve().as_posix()
    post_merge_path = repo / ".git" / "hooks" / "post-merge"
    post_merge_path.parent.mkdir(parents=True, exist_ok=True)
    post_merge_path.write_text(
        f'#!/bin/sh\necho "custom-post-merge" >> "{custom_log_posix}"\n',
        encoding="utf-8",
        newline="\n",
    )

    kat_log = tmp_path / "kat.log"
    stub = _create_stub_katopsis(stub_dir, kat_log)

    assert cli.main(["hook", "install", str(repo), "--binary", str(stub), "--refresh-on-move"]) == 0
    _git(repo, "merge", "--no-ff", "topic", "-m", "merge topic")

    assert custom_log.read_text(encoding="utf-8").strip() == "custom-post-merge"
    assert kat_log.read_text(encoding="utf-8").splitlines() == ["scan ."]

    # Uninstall --move-only removes move hooks, keeps pre-commit, preserves custom post-merge
    assert cli.main(["hook", "uninstall", str(repo), "--move-only"]) == 0
    st = get_hooks_status(repo)
    assert st["pre_commit"] is True
    assert st["post_checkout"] is False
    assert st["post_merge"] is False
    assert not (repo / ".git" / "hooks" / "post-checkout").exists()
    assert post_merge_path.is_file()
    pm_after = post_merge_path.read_text(encoding="utf-8")
    assert "custom-post-merge" in pm_after
    start_pm, end_pm = hook_markers("post-merge")
    assert start_pm not in pm_after
    assert end_pm not in pm_after

    # Full uninstall removes pre-commit too
    assert cli.main(["hook", "uninstall", str(repo)]) == 0
    assert not (repo / ".git" / "hooks" / "pre-commit").exists()


def test_move_hooks_auto_skip_when_map_is_tracked(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = tmp_path / "repo"
    stub_dir = tmp_path / "bin"
    repo.mkdir()
    stub_dir.mkdir()
    _init_repo_with_commit(repo)
    (repo / "AI_CODEBASE_MAP.md").write_text("# tracked map\n", encoding="utf-8")
    _git(repo, "add", "AI_CODEBASE_MAP.md")
    _git(repo, "commit", "-m", "track map")

    _git(repo, "checkout", "-b", "branch-b")
    (repo / "b.py").write_text("y = 2\n", encoding="utf-8")
    _git(repo, "add", "b.py")
    _git(repo, "commit", "-m", "add b")
    _git(repo, "checkout", "main")

    log_file = tmp_path / "tracked.log"
    stub = _create_stub_katopsis(stub_dir, log_file)

    assert cli.main(["hook", "install", str(repo), "--binary", str(stub), "--refresh-on-move"]) == 0
    out = capsys.readouterr().out
    assert "tracked in Git" in out

    # Checkout and merge both auto-skip Katopsis so working tree stays clean
    _git(repo, "checkout", "branch-b")
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--no-ff", "branch-b", "-m", "merge branch-b")

    assert not log_file.exists()
    assert _git(repo, "status", "--short").stdout.strip() == ""
    assert (repo / "AI_CODEBASE_MAP.md").read_text(encoding="utf-8") == "# tracked map\n"


def test_dirty_vs_clean_markdown_and_json_metadata(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    head_sha = _init_repo_with_commit(repo)

    # Clean state
    clean_map = scan_codebase(ScanConfig(root=repo, include_git=True, use_cache=False))
    clean_md = render_markdown(clean_map)
    clean_json = json.loads(render_json(clean_map))
    assert f"- **Git:** branch `main` @ `{head_sha}` (clean)" in clean_md
    assert clean_json["git"]["is_dirty"] is False
    assert clean_json["git"]["dirty"] is False
    assert clean_json["git"]["head_sha"] == head_sha
    assert clean_json["git"]["base_commit"] == head_sha
    assert clean_json["git"]["exact_commit_match"] is True
    assert clean_json["git"]["uncommitted_count"] == 0

    # 1 uncommitted change -> singular, no "@ `<sha>`" in Git line
    (repo / "a.py").write_text("def alpha() -> int:\n    return 2\n", encoding="utf-8")
    dirty1_map = scan_codebase(ScanConfig(root=repo, include_git=True, use_cache=False))
    dirty1_md = render_markdown(dirty1_map)
    dirty1_git_line = next(line for line in dirty1_md.splitlines() if line.startswith("- **Git:**"))
    assert dirty1_git_line == f"- **Git:** branch `main` - dirty (1 uncommitted change; base `{head_sha}`)"
    assert f"@ `{head_sha}`" not in dirty1_git_line

    dirty1_json = json.loads(render_json(dirty1_map))
    assert dirty1_json["git"]["is_dirty"] is True
    assert dirty1_json["git"]["dirty"] is True
    assert dirty1_json["git"]["head_sha"] == head_sha
    assert dirty1_json["git"]["base_commit"] == head_sha
    assert dirty1_json["git"]["exact_commit_match"] is False
    assert dirty1_json["git"]["uncommitted_count"] == 1

    # 2 uncommitted changes -> plural
    (repo / "b.py").write_text("def beta() -> int:\n    return 3\n", encoding="utf-8")
    dirty2_map = scan_codebase(ScanConfig(root=repo, include_git=True, use_cache=False))
    dirty2_md = render_markdown(dirty2_map)
    assert f"- **Git:** branch `main` - dirty (2 uncommitted changes; base `{head_sha}`)" in dirty2_md
    assert json.loads(render_json(dirty2_map))["git"]["uncommitted_count"] == 2

    # Non-git / --no-git
    nogit_map = scan_codebase(ScanConfig(root=repo, include_git=False, use_cache=False))
    nogit_json = json.loads(render_json(nogit_map))
    assert nogit_json["git"]["dirty"] is False
    assert nogit_json["git"]["base_commit"] == ""
    assert nogit_json["git"]["exact_commit_match"] is False


def test_parse_git_header_and_check_compatibility(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert parse_git_header("- **Git:** branch `main` @ `abc1234` (clean)") == ("abc1234", False)
    assert parse_git_header("- **Git:** branch `main` - dirty (3 uncommitted changes; base `abc1234`)") == (
        "abc1234",
        True,
    )
    assert parse_git_header("- **Git:** branch `main` — dirty (1 uncommitted change; base `def5678`)") == (
        "def5678",
        True,
    )
    assert parse_git_header("- **Git:** branch `main` | dirty (2 uncommitted changes; base `9876543`)") == (
        "9876543",
        True,
    )
    assert parse_git_header("- **Git:** branch `main` @ `abc1234` (dirty (2 changes))") == ("abc1234", True)
    assert parse_git_header("- **Git:** not a git repository") is None
    assert parse_git_header("- **Git:** branch `(unborn)` @ `(unborn)` (clean)") is None

    repo = tmp_path / "repo"
    repo.mkdir()
    head_sha = _init_repo_with_commit(repo)

    # Clean map + clean tree -> OK (fast)
    assert cli.main(["scan", str(repo), "--no-cache"]) == 0
    assert cli.main(["check", str(repo), "--fast"]) == 0
    assert "OK (fast):" in capsys.readouterr().out

    # Clean map + dirty tree -> STALE
    (repo / "a.py").write_text("def alpha() -> int:\n    return 10\n", encoding="utf-8")
    assert cli.main(["check", str(repo), "--fast"]) == 1
    assert "STALE:" in capsys.readouterr().err

    # Fresh scan on dirty tree: full check passes, fast check reports STALE
    assert cli.main(["scan", str(repo), "--no-cache"]) == 0
    assert cli.main(["check", str(repo), "--no-cache"]) == 0
    capsys.readouterr()
    assert cli.main(["check", str(repo), "--fast"]) == 1
    assert "uncommitted change(s)" in capsys.readouterr().err

    # Dirty map + clean tree -> STALE (dirty-vs-clean mismatch caught!)
    _git(repo, "checkout", "--", "a.py")
    assert cli.main(["check", str(repo), "--fast"]) == 1
    err = capsys.readouterr().err
    assert "dirty working tree" in err
    assert f"base {head_sha}" in err

    # Dirty map + HEAD moved -> STALE (HEAD moved)
    (repo / "a.py").write_text("def alpha() -> int:\n    return 11\n", encoding="utf-8")
    assert cli.main(["scan", str(repo), "--no-cache"]) == 0
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-m", "advance head")
    assert cli.main(["check", str(repo), "--fast"]) == 1
    assert "HEAD moved" in capsys.readouterr().err

    # Legacy dirty header + clean tree -> STALE
    live_sha = _git(repo, "rev-parse", "--short", "HEAD").stdout.strip()
    (repo / "AI_CODEBASE_MAP.md").write_text(
        f"- **Git:** branch `main` @ `{live_sha}` (dirty (1 changes))\n",
        encoding="utf-8",
    )
    assert cli.main(["check", str(repo), "--fast"]) == 1
    assert "dirty working tree" in capsys.readouterr().err


def test_ui_move_hooks_and_locale_parity(tmp_path: Path) -> None:
    locales_dir = Path(__file__).resolve().parent.parent / "src" / "katopsis" / "ui" / "static" / "locales"
    en = json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))
    el = json.loads((locales_dir / "el.json").read_text(encoding="utf-8"))
    fr = json.loads((locales_dir / "fr.json").read_text(encoding="utf-8"))
    assert set(en.keys()) == set(el.keys()) == set(fr.keys())
    for key in (
        "lbl_hook_refresh_on_move",
        "lbl_hook_refresh_on_move_title",
        "hook_active_move",
        "status_hooks_enabled_move",
    ):
        assert key in en and key in el and key in fr

    proj = tmp_path / "proj"
    proj.mkdir()
    _init_repo_with_commit(proj)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), server._make_handler(proj))
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/")
        html = conn.getresponse().read().decode("utf-8")
        m = re.search(r'name="katopsis-token"\s+content="([^"]+)"', html)
        assert m is not None
        headers = {"X-Katopsis-Token": m.group(1), "Content-Type": "application/json"}

        # Enable with refresh_on_move=True
        conn.request(
            "POST",
            "/api/hook-toggle",
            body=json.dumps({"path": str(proj), "enable": True, "refresh_on_move": True}),
            headers=headers,
        )
        on_move = json.loads(conn.getresponse().read().decode("utf-8"))
        assert on_move["ok"] is True
        assert on_move["installed"] is True
        assert on_move["refresh_on_move"] is True
        for name in SUPPORTED_HOOKS:
            assert on_move["hooks"][name]["installed"] is True

        # Switch refresh_on_move=False while keeping pre-commit enabled
        conn.request(
            "POST",
            "/api/hook-toggle",
            body=json.dumps({"path": str(proj), "enable": True, "refresh_on_move": False}),
            headers=headers,
        )
        off_move = json.loads(conn.getresponse().read().decode("utf-8"))
        assert off_move["ok"] is True
        assert off_move["installed"] is True
        assert off_move["refresh_on_move"] is False
        for name in MOVE_HOOKS:
            assert off_move["hooks"][name]["installed"] is False

        # Init project with refresh_on_move=True installs all 3 hooks
        conn.request(
            "POST",
            "/api/init-project",
            body=json.dumps({"path": str(proj), "refresh_on_move": True}),
            headers=headers,
        )
        init_res = json.loads(conn.getresponse().read().decode("utf-8"))
        assert init_res["ok"] is True
        assert init_res["hook"]["refresh_on_move"] is True
        assert init_res["hooks_installed"] == list(SUPPORTED_HOOKS)

        # Disable removes all 3 hooks
        conn.request(
            "POST",
            "/api/hook-toggle",
            body=json.dumps({"path": str(proj), "enable": False}),
            headers=headers,
        )
        off_all = json.loads(conn.getresponse().read().decode("utf-8"))
        assert off_all["ok"] is True
        assert off_all["installed"] is False
        assert off_all["refresh_on_move"] is False
    finally:
        srv.shutdown()
        srv.server_close()

    # Keep unused imports silenced cleanly via assertions
    assert HOOK_MARKER_START and HOOK_MARKER_END
    sample_cmap = CodebaseMap(
        repo_name="demo",
        root_path=str(proj),
        total_files=0,
        total_loc=0,
        budget_tokens=10_000,
        detail_tier="full",
        git=GitContext(is_git_repo=True, branch="main", head_sha="abc1234", is_dirty=True, uncommitted_count=5),
        stack=StackInfo(),
    )
    assert "5 uncommitted changes; base `abc1234`" in render_markdown(sample_cmap)
