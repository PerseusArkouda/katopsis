from __future__ import annotations

import json
from pathlib import Path

from katopsis import cli
from katopsis.benchmark.scoring import (
    TaskSpec,
    TrialResult,
    aggregate_report,
    render_report_markdown,
)
from katopsis.budget import DEFAULT_FOCUS_BUDGET_TOKENS, estimate_tokens
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.renderer import render_markdown


def test_scan_format_json_defaults_to_stdout_without_writing_file(tmp_path: Path, capsys) -> None:
    (tmp_path / "app.py").write_text("def hello() -> str:\n    return 'hi'\n", encoding="utf-8")

    rc = cli.main(["scan", str(tmp_path), "--format", "json", "--no-git", "--no-cache"])
    assert rc == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["repo_name"] == tmp_path.name
    assert payload["total_files"] == 1
    assert not (tmp_path / "AI_CODEBASE_MAP.md").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["app.py"]

    # Explicit --output still writes to the specified file
    out_file = tmp_path / "map.json"
    rc_out = cli.main(
        ["scan", str(tmp_path), "--format", "json", "--output", str(out_file), "--no-git", "--no-cache"]
    )
    assert rc_out == 0
    assert out_file.is_file()
    assert json.loads(out_file.read_text(encoding="utf-8"))["repo_name"] == tmp_path.name
    assert not (tmp_path / "AI_CODEBASE_MAP.md").exists()


def test_broad_focus_default_cap_omission_hint_and_explicit_budget(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    for i in range(40):
        (pkg / f"widget_{i:02d}.py").write_text(
            f"def widget_handler_{i:02d}(x: int) -> int:\n    return x + {i}\n",
            encoding="utf-8",
        )
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    for i in range(10):
        (tests_dir / f"test_widget_{i:02d}.py").write_text(
            f"def test_widget_handler_{i:02d}():\n    assert True\n",
            encoding="utf-8",
        )

    capped = scan_codebase(
        ScanConfig(root=tmp_path, include_git=False, use_cache=False, focus="widget", focus_hops=1)
    )
    assert capped.budget_tokens == DEFAULT_FOCUS_BUDGET_TOKENS
    assert capped.total_files == 25
    assert capped.focus_omitted_count == 15
    assert all(not f.is_test for f in capped.files)

    capped_md = render_markdown(capped)
    assert estimate_tokens(capped_md) <= DEFAULT_FOCUS_BUDGET_TOKENS + 60
    assert "+15 more matches omitted; narrow --focus or pass --budget" in capped_md

    # Explicit --budget overrides the default focus cap
    expanded = scan_codebase(
        ScanConfig(
            root=tmp_path,
            budget_tokens=20_000,
            include_git=False,
            use_cache=False,
            focus="widget",
            focus_hops=1,
        )
    )
    assert expanded.budget_tokens == 20_000
    assert expanded.total_files == 40
    assert expanded.focus_omitted_count == 0
    expanded_md = render_markdown(expanded)
    assert "more matches omitted" not in expanded_md


def test_scoring_preserves_three_decimal_precision_in_report() -> None:
    def _mk_trial(task_id: str, arm: str, idx: int, score: float) -> TrialResult:
        return TrialResult(
            task_id=task_id,
            category="lookup",
            arm=arm,
            run_index=idx,
            answer="ok",
            score=score,
            passed=score >= 0.8,
            matched=["a.py"] if score >= 0.8 else [],
            total_expected=1,
            missing=[] if score >= 0.8 else ["a.py"],
            input_tokens=1000,
            output_tokens=100,
            cached_tokens=0,
            total_tokens=1100,
            tool_calls=2,
            turns=2,
            prep_time_ms=0.0,
            llm_wall_ms=1000.0,
            total_wall_ms=1000.0,
        )

    naked_scores = [0.5, 1.0, 1.0, 1.0]  # exact mean = 0.875
    katopsis_scores = [0.5, 1.0, 1.0, 0.4]  # exact mean = 0.725
    trials = [
        _mk_trial("t1", "naked", i, s) for i, s in enumerate(naked_scores)
    ] + [
        _mk_trial("t1", "katopsis", i, s) for i, s in enumerate(katopsis_scores)
    ]
    report = aggregate_report(
        repo_name="demo",
        root_path=".",
        commit_sha="abc1234",
        total_files=1,
        total_loc=10,
        runner="demo-runner",
        model="demo-model",
        katopsis_version="0.8.1",
        budget_tokens=10_000,
        use_cache=True,
        use_focus=False,
        runs=4,
        tasks=[
            TaskSpec(
                id="t1",
                category="lookup",
                prompt="Find widget",
                expected_files=("a.py",),
                min_score=0.8,
            )
        ],
        trials=trials,
    )
    assert report["overall"]["naked"]["score"]["mean"] == 0.875
    assert report["overall"]["katopsis"]["score"]["mean"] == 0.725

    md = render_report_markdown(report)
    assert "0.875 / 1.000 | 0.725 / 0.750" in md
    assert "| 0.875 -> 0.725 |" in md
    assert "0.880" not in md
    assert "0.720" not in md


def test_focus_route_substring_does_not_hijack_symbol_or_file_matches() -> None:
    from katopsis.models import FileRecord, RouteInfo, SymbolInfo
    from katopsis.slicer import find_focus_seeds

    files = [
        FileRecord(
            rel_path="routes/web.php",
            language="PHP",
            size_bytes=500,
            loc=30,
            routes=[RouteInfo(method="POST", path="/payments/revolut/webhook", file="routes/web.php", line=10)],
        ),
        FileRecord(
            rel_path="app/Services/RevolutStoreSettings.php",
            language="PHP",
            size_bytes=800,
            loc=50,
            symbols=[SymbolInfo(name="RevolutStoreSettings", kind="class", signature="class RevolutStoreSettings", line=5)],
        ),
        FileRecord(
            rel_path="app/Http/Controllers/CheckoutController.php",
            language="PHP",
            size_bytes=900,
            loc=60,
            symbols=[SymbolInfo(name="CheckoutController", kind="class", signature="class CheckoutController", line=5)],
        ),
    ]
    assert find_focus_seeds(files, "revolut") == [
        "app/Services/RevolutStoreSettings.php",
        "routes/web.php",
    ]
    # Exact route path still matches directly in tier1
    assert find_focus_seeds(files, "/payments/revolut/webhook") == ["routes/web.php"]


def test_composer_json_array_scripts_formatted_cleanly(tmp_path: Path) -> None:
    from katopsis.discovery import discover_files
    from katopsis.stack import detect_stack

    composer = {
        "require": {"laravel/framework": "^11.0"},
        "scripts": {
            "dev": ["Composer\\Config::disableProcessTimeout", "@php artisan dev"],
            "test": ["@php artisan config:clear --ansi", "@php artisan test"],
            "lint": "vendor/bin/pint --test",
        },
    }
    (tmp_path / "composer.json").write_text(json.dumps(composer), encoding="utf-8")
    (tmp_path / "index.php").write_text("<?php echo 'ok';\n", encoding="utf-8")

    stack = detect_stack(tmp_path, discover_files(tmp_path, max_file_size=512_000))
    assert stack.commands["composer dev"] == "Composer\\Config::disableProcessTimeout && @php artisan dev"
    assert stack.commands["composer test"] == "@php artisan config:clear --ansi && @php artisan test"
    assert stack.commands["composer lint"] == "vendor/bin/pint --test"
    assert "['" not in stack.commands["composer dev"]
