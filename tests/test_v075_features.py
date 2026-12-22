"""Tests for nested agent rules, Codex 32 KiB chain check, runner metadata, pricing, staleness, and CLI tips."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from katopsis import cli
from katopsis.benchmark.harness import _compute_stale_drift, _extract_stale_snapshot, run_benchmark
from katopsis.benchmark.runners import (
    AgyCliRunner,
    CodexCliRunner,
    MockRunner,
    _probe_cli_version,
    _read_codex_config_defaults,
    build_runner,
)
from katopsis.benchmark.scoring import (
    TaskSpec,
    TrialResult,
    aggregate_report,
    render_report_markdown,
)
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.renderer import render_markdown
from katopsis.stack import CODEX_DOC_MAX_BYTES


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=str(repo),
        check=True,
        capture_output=True,
        text=True,
    )


def test_nested_agent_rules_and_codex_32k_override_semantics(tmp_path: Path) -> None:
    # Root files: CLAUDE.md + README.md are large (>32 KiB) but must NOT count toward Codex chain.
    (tmp_path / "README.md").write_text("r" * 40_000, encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text("c" * 40_000, encoding="utf-8")
    # Root AGENTS.md is huge (35 KiB), but AGENTS.override.md (1 KiB) replaces it for Codex!
    (tmp_path / "AGENTS.md").write_text("a" * 35_000, encoding="utf-8")
    (tmp_path / "AGENTS.override.md").write_text("o" * 1_000, encoding="utf-8")
    # .github/copilot-instructions.md must still be detected as root instruction file.
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "copilot-instructions.md").write_text("copilot rules\n", encoding="utf-8")

    # Nested rules in production packages
    (tmp_path / "packages" / "api").mkdir(parents=True)
    (tmp_path / "packages" / "api" / "AGENTS.md").write_text("x" * 2_000, encoding="utf-8")
    (tmp_path / "packages" / "api" / "CLAUDE.md").write_text("y" * 500, encoding="utf-8")
    (tmp_path / "packages" / "big").mkdir(parents=True)
    (tmp_path / "packages" / "big" / "AGENTS.md").write_text("b" * CODEX_DOC_MAX_BYTES, encoding="utf-8")

    # Ignored auxiliary / test fixtures must NOT appear in nested_instruction_files
    (tmp_path / "tests" / "fixtures").mkdir(parents=True)
    (tmp_path / "tests" / "fixtures" / "AGENTS.md").write_text("fixture\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "AGENTS.md").write_text("doc rule\n", encoding="utf-8")

    (tmp_path / "app.py").write_text("def run() -> None:\n    pass\n", encoding="utf-8")

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=False))
    assert "AGENTS.md" in cmap.stack.instruction_files
    assert "AGENTS.override.md" in cmap.stack.instruction_files
    assert ".github/copilot-instructions.md" in cmap.stack.instruction_files
    assert cmap.stack.nested_instruction_files == [
        "packages/api/AGENTS.md",
        "packages/api/CLAUDE.md",
        "packages/big/AGENTS.md",
    ]
    # Root override (1000) + packages/api/AGENTS.md (2000) = 3000 <= 32768 -> NO warning
    # Root override (1000) + packages/big/AGENTS.md (32768) = 33768 > 32768 -> WARNING
    assert [p for p, _ in cmap.stack.codex_doc_chain_warnings] == ["packages/big/AGENTS.md"]
    assert cmap.stack.codex_doc_chain_warnings[0][1] == 1_000 + CODEX_DOC_MAX_BYTES

    md = render_markdown(cmap)
    assert "**Nested Agent Rules:**" in md
    assert "`packages/api/AGENTS.md`" in md
    assert "`tests/fixtures/AGENTS.md`" not in md
    assert "**Codex Rules Size Warning (>32 KiB):**" in md
    assert "`packages/big/AGENTS.md`" in md


def test_codex_config_strict_allowlist_and_cli_version_fallback(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        'model = "gpt-test-1"\n'
        'model_reasoning_effort = "medium"\n'
        'openai_api_key = "sk-should-never-be-read"\n'
        'bearer_token = "secret"\n',
        encoding="utf-8",
    )
    model, effort = _read_codex_config_defaults(cfg)
    assert (model, effort) == ("gpt-test-1", "medium")
    assert _read_codex_config_defaults(tmp_path / "missing.toml") == ("", "")

    with (
        patch("katopsis.benchmark.runners.shutil.which", return_value="/usr/bin/fake"),
        patch(
            "katopsis.benchmark.runners.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="fake", timeout=5),
        ),
    ):
        assert _probe_cli_version("fake", timeout=5) == ""


def test_cli_runners_only_pass_effort_when_explicit(tmp_path: Path) -> None:
    from katopsis.benchmark.tools import RepoToolkit

    tk = RepoToolkit(tmp_path)
    captured_cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], cwd: str, *, stdin_text=None, timeout=300):
        del cwd, stdin_text, timeout
        captured_cmds.append(list(cmd))
        if cmd[0] == "agy":
            return '{"event":"result","result":{"status":"OK","response":"hi","model":"g-test","usage":{"input_tokens":10,"output_tokens":5}}}\n', "", 0, 12.0
        return '{"type":"turn.completed","model":"c-test","usage":{"input_tokens":10,"output_tokens":5}}\n', "", 0, 15.0

    with (
        patch("katopsis.benchmark.runners._run_cli_command", side_effect=_fake_run),
        patch("katopsis.benchmark.runners._probe_cli_version", return_value="1.0.0"),
    ):
        agy_default = build_runner("agy-cli", model="alias-a")
        assert isinstance(agy_default, AgyCliRunner)
        res = agy_default.run_task("q", tk)
        assert "--effort" not in captured_cmds[-1]
        assert res.resolved_model == "g-test"

        agy_eff = build_runner("agy-cli", model="alias-a", effort="high")
        agy_eff.run_task("q", tk)
        assert "--effort" in captured_cmds[-1] and "high" in captured_cmds[-1]

        codex_eff = build_runner("codex-cli", model="m1", effort="medium")
        assert isinstance(codex_eff, CodexCliRunner)
        res_c = codex_eff.run_task("q", tk)
        assert 'model_reasoning_effort="medium"' in captured_cmds[-1]
        assert res_c.resolved_model == "c-test"


def test_pricing_and_zero_passed_guard() -> None:
    task = TaskSpec(id="t1", category="onboarding", prompt="p", expected_files=("a.py",))
    trials = [
        TrialResult(
            task_id="t1",
            category="onboarding",
            arm="naked",
            run_index=1,
            answer="",
            score=0.0,
            passed=False,
            matched=[],
            total_expected=1,
            missing=["file:a.py"],
            input_tokens=100_000,
            output_tokens=10_000,
            cached_tokens=20_000,
            total_tokens=110_000,
            tool_calls=5,
            turns=5,
            prep_time_ms=0.0,
            llm_wall_ms=1000.0,
            total_wall_ms=1000.0,
        ),
        TrialResult(
            task_id="t1",
            category="onboarding",
            arm="katopsis",
            run_index=1,
            answer="a.py",
            score=1.0,
            passed=True,
            matched=["file:a.py"],
            total_expected=1,
            missing=[],
            input_tokens=50_000,
            output_tokens=5_000,
            cached_tokens=30_000,
            total_tokens=55_000,
            tool_calls=1,
            turns=1,
            prep_time_ms=100.0,
            llm_wall_ms=400.0,
            total_wall_ms=500.0,
            map_tokens=2000,
        ),
    ]
    pricing = {"input_per_1m": 1.0, "cached_per_1m": 0.1, "output_per_1m": 4.0}
    report = aggregate_report(
        repo_name="r",
        root_path="/r",
        commit_sha="abc",
        total_files=10,
        total_loc=100,
        runner="openai",
        model="m",
        resolved_model="m-resolved",
        effort="medium",
        cli_version="1.2.3",
        katopsis_version="0.7.3",
        budget_tokens=10_000,
        use_cache=False,
        use_focus=False,
        runs=1,
        tasks=[task],
        trials=trials,
        pricing=pricing,
    )
    assert report["metadata"]["resolved_model"] == "m-resolved"
    assert report["metadata"]["effort"] == "medium"
    assert report["metadata"]["cli_version"] == "1.2.3"
    assert report["overall"]["naked"]["uncached_tokens_per_passed_task"] is None
    assert report["overall"]["naked"]["cost_per_passed_task_usd"] is None
    assert report["overall"]["katopsis"]["uncached_tokens_per_passed_task"] == 25_000.0
    # Naked: (80k * 1 + 20k * 0.1 + 10k * 4) / 1M = 0.08 + 0.002 + 0.04 = 0.122
    assert report["overall"]["naked"]["cost_usd"]["total"] == pytest.approx(0.122)
    # Katopsis: (20k * 1 + 30k * 0.1 + 5k * 4) / 1M = 0.02 + 0.003 + 0.02 = 0.043
    assert report["overall"]["katopsis"]["cost_usd"]["total"] == pytest.approx(0.043)
    assert report["overall"]["katopsis"]["cost_per_passed_task_usd"] == pytest.approx(0.043)

    md = render_report_markdown(report)
    assert "**Resolved Model:** `m-resolved`" in md
    assert "**Effort:** `medium`" in md
    assert "**CLI Version:** `1.2.3`" in md
    assert "n/a (0 passed)" in md
    assert "Cost / Passed Task (USD)" in md


def test_stale_ref_git_archive_and_rename_drift(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "old_auth.py").write_text(
        "def authenticate_user(token: str) -> bool:\n"
        "    return bool(token and token.strip())\n"
        "def verify_session(session_id: str) -> bool:\n"
        "    return len(session_id) > 8\n",
        encoding="utf-8",
    )
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "initial")

    # Rename file in HEAD so HEAD~1 has old_auth.py and HEAD has new_auth.py
    _git(tmp_path, "mv", "pkg/old_auth.py", "pkg/new_auth.py")
    _git(tmp_path, "commit", "-m", "rename auth module")

    snap = tmp_path.parent / f"{tmp_path.name}_snap"
    snap.mkdir()
    sha = _extract_stale_snapshot(tmp_path, "HEAD~1", snap)
    assert sha
    assert (snap / "pkg" / "old_auth.py").is_file()
    assert not (snap / "pkg" / "new_auth.py").exists()

    tasks = [
        TaskSpec(
            id="auth",
            category="bug_localization",
            prompt="Find auth",
            expected_files=("pkg/new_auth.py",),
        )
    ]
    drift = _compute_stale_drift(tmp_path, "HEAD~1", sha, tasks)
    assert drift["renamed"] == 1
    assert drift["expected_files_affected"] == 1
    assert drift["git_context_omitted"] is True
    assert drift["working_tree_dirty"] is False

    report = run_benchmark(
        repo=tmp_path,
        tasks=tasks,
        runner=MockRunner(),
        runs=1,
        stale_ref="HEAD~1",
    )
    assert report["metadata"]["staleness"]["renamed"] == 1
    assert (tmp_path / "pkg" / "new_auth.py").is_file()
    assert not (tmp_path / "pkg" / "old_auth.py").exists()


def test_large_repo_cli_tip_only_on_interactive_stderr(tmp_path: Path, capsys) -> None:
    # Create a small repo and force hierarchical via small budget? budget >= 1000, so mock scan_codebase.
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=False))
    cmap.detail_tier = "hierarchical"

    with patch("katopsis.cli.scan_codebase", return_value=cmap):
        with patch("sys.stderr.isatty", return_value=False):
            rc = cli.main(["scan", str(tmp_path), "--no-git", "--no-cache"])
            assert rc == 0
            assert "Tip:" not in capsys.readouterr().err

        with patch("sys.stderr.isatty", return_value=True):
            rc = cli.main(["scan", str(tmp_path), "--no-git", "--no-cache", "--stdout"])
            assert rc == 0
            assert "Tip:" not in capsys.readouterr().err

            rc = cli.main(["scan", str(tmp_path), "--no-git", "--no-cache", "--focus", "a"])
            assert rc == 0
            assert "Tip:" not in capsys.readouterr().err

            rc = cli.main(["scan", str(tmp_path), "--no-git", "--no-cache"])
            assert rc == 0
            assert "Tip: Large repo detected" in capsys.readouterr().err


def test_codex_root_only_exceeds_32k_warning(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("a" * (CODEX_DOC_MAX_BYTES + 100), encoding="utf-8")
    (tmp_path / "main.py").write_text("def main() -> None:\n    pass\n", encoding="utf-8")

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False, use_cache=False))
    assert cmap.stack.nested_instruction_files == []
    assert cmap.stack.codex_doc_chain_warnings == [("AGENTS.md", CODEX_DOC_MAX_BYTES + 100)]
    md = render_markdown(cmap)
    assert "**Codex Rules Size Warning (>32 KiB):** `AGENTS.md`" in md


def test_pricing_cached_default_vs_explicit_zero() -> None:
    task = TaskSpec(id="t1", category="onboarding", prompt="p", expected_files=("a.py",))
    # 100k total input (60k uncached + 40k cached), 10k output -> no double charging
    trials = [
        TrialResult(
            task_id="t1",
            category="onboarding",
            arm="katopsis",
            run_index=1,
            answer="a.py",
            score=1.0,
            passed=True,
            matched=["file:a.py"],
            total_expected=1,
            missing=[],
            input_tokens=100_000,
            output_tokens=10_000,
            cached_tokens=40_000,
            total_tokens=110_000,
            tool_calls=1,
            turns=1,
            prep_time_ms=0.0,
            llm_wall_ms=100.0,
            total_wall_ms=100.0,
        )
    ]

    # Omitted cached_per_1m (None) -> defaults to input_per_1m (2.0)
    r_default = aggregate_report(
        repo_name="r",
        root_path="/r",
        commit_sha="abc",
        total_files=1,
        total_loc=10,
        runner="openai",
        model="m",
        katopsis_version="0.7.3",
        budget_tokens=10_000,
        use_cache=False,
        use_focus=False,
        runs=1,
        tasks=[task],
        trials=trials,
        pricing={"input_per_1m": 2.0, "cached_per_1m": None, "output_per_1m": 4.0},
    )
    assert r_default["metadata"]["pricing"] == {
        "input_per_1m": 2.0,
        "cached_per_1m": 2.0,
        "output_per_1m": 4.0,
        "cached_defaulted_to_input": True,
    }
    # (60k * 2 + 40k * 2 + 10k * 4) / 1M = 0.24 (not 0.32!)
    assert r_default["overall"]["katopsis"]["cost_usd"]["total"] == pytest.approx(0.24)

    # Explicit cached_per_1m=0.0 -> bills cached tokens at $0.00
    r_zero = aggregate_report(
        repo_name="r",
        root_path="/r",
        commit_sha="abc",
        total_files=1,
        total_loc=10,
        runner="openai",
        model="m",
        katopsis_version="0.7.3",
        budget_tokens=10_000,
        use_cache=False,
        use_focus=False,
        runs=1,
        tasks=[task],
        trials=trials,
        pricing={"input_per_1m": 2.0, "cached_per_1m": 0.0, "output_per_1m": 4.0},
    )
    assert r_zero["metadata"]["pricing"] == {
        "input_per_1m": 2.0,
        "cached_per_1m": 0.0,
        "output_per_1m": 4.0,
        "cached_defaulted_to_input": False,
    }
    # (60k * 2 + 40k * 0 + 10k * 4) / 1M = 0.16
    assert r_zero["overall"]["katopsis"]["cost_usd"]["total"] == pytest.approx(0.16)

    # Re-aggregating an existing pricing dict preserves cached_defaulted_to_input=True
    r_reagg = aggregate_report(
        repo_name="r",
        root_path="/r",
        commit_sha="abc",
        total_files=1,
        total_loc=10,
        runner="openai",
        model="m",
        katopsis_version="0.7.3",
        budget_tokens=10_000,
        use_cache=False,
        use_focus=False,
        runs=1,
        tasks=[task],
        trials=trials,
        pricing=r_default["metadata"]["pricing"],
    )
    assert r_reagg["metadata"]["pricing"]["cached_defaulted_to_input"] is True


def test_anthropic_and_claude_cli_usage_normalization(tmp_path: Path) -> None:
    import json

    from katopsis.benchmark.runners import AnthropicRunner, ClaudeCliRunner
    from katopsis.benchmark.scoring import _trial_cost_usd
    from katopsis.benchmark.tools import RepoToolkit

    tk = RepoToolkit(tmp_path)
    # Anthropic API: 100 uncached + 50 cache_creation + 200 cache_read -> total input=350, cached=200
    fake_api_resp = (
        {
            "model": "claude-test",
            "usage": {
                "input_tokens": 100,
                "cache_creation_input_tokens": 50,
                "cache_read_input_tokens": 200,
                "output_tokens": 40,
            },
            "content": [{"type": "text", "text": "done"}],
        },
        0.0,
    )
    with patch("katopsis.benchmark.runners._http_post_json", return_value=fake_api_resp):
        res_api = AnthropicRunner(model="claude-alias", api_key="k").run_task("q", tk)
    assert res_api.input_tokens == 350
    assert res_api.cached_tokens == 200
    assert res_api.output_tokens == 40
    assert res_api.total_tokens == 390
    assert res_api.resolved_model == "claude-test"

    # Claude CLI: same usage semantics
    cli_stdout = json.dumps(
        {
            "model": "claude-cli-test",
            "result": "done",
            "num_turns": 2,
            "usage": {
                "input_tokens": 100,
                "cache_creation_input_tokens": 50,
                "cache_read_input_tokens": 200,
                "output_tokens": 40,
            },
        }
    )
    with (
        patch("katopsis.benchmark.runners._run_cli_command", return_value=(cli_stdout, "", 0, 10.0)),
        patch("katopsis.benchmark.runners._probe_cli_version", return_value="1.0.0"),
    ):
        res_cli = ClaudeCliRunner(model="claude-alias").run_task("q", tk)
    assert res_cli.input_tokens == 350
    assert res_cli.cached_tokens == 200
    assert res_cli.output_tokens == 40
    assert res_cli.total_tokens == 390

    # _trial_cost_usd must bill (150 uncached * 2 + 200 cached * 0.2 + 40 out * 10) / 1M
    trial = TrialResult(
        task_id="t",
        category="c",
        arm="katopsis",
        run_index=1,
        answer="done",
        score=1.0,
        passed=True,
        matched=[],
        total_expected=0,
        missing=[],
        input_tokens=res_api.input_tokens,
        output_tokens=res_api.output_tokens,
        cached_tokens=res_api.cached_tokens,
        total_tokens=res_api.total_tokens,
        tool_calls=0,
        turns=1,
        prep_time_ms=0.0,
        llm_wall_ms=10.0,
        total_wall_ms=10.0,
    )
    cost = _trial_cost_usd(
        trial,
        {"input_per_1m": 2.0, "cached_per_1m": 0.2, "output_per_1m": 10.0},
    )
    assert cost == pytest.approx((150 * 2.0 + 200 * 0.2 + 40 * 10.0) / 1_000_000.0)
