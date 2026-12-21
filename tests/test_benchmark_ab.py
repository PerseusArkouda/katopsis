from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.run_ab import run_benchmark
from benchmarks.runners import MockRunner
from benchmarks.scoring import (
    TaskSpec,
    TrialResult,
    aggregate_report,
    classify_verdict,
    load_tasks,
    render_report_markdown,
    score_answer,
)
from benchmarks.tools import MAP_FILENAME, RepoToolkit


def test_repo_toolkit_hides_map_and_blocks_traversal(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
    (tmp_path / MAP_FILENAME).write_text("# secret map\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=123\n", encoding="utf-8")
    outside = tmp_path.parent / "outside_secret.txt"
    outside.write_text("outside\n", encoding="utf-8")

    hidden_kit = RepoToolkit(tmp_path, hide_map=True)
    visible_kit = RepoToolkit(tmp_path, hide_map=False)

    assert MAP_FILENAME not in hidden_kit.execute("list_dir", {"path": "."})
    assert MAP_FILENAME in visible_kit.execute("list_dir", {"path": "."})
    assert ".env" not in hidden_kit.execute("list_dir", {"path": "."})

    assert MAP_FILENAME not in hidden_kit.execute("glob_files", {"pattern": "**/*.md"})
    assert MAP_FILENAME in visible_kit.execute("glob_files", {"pattern": "**/*.md"})

    assert "no matches" in hidden_kit.execute("grep_text", {"query": "secret map"})
    assert MAP_FILENAME in visible_kit.execute("grep_text", {"query": "secret map"})

    assert hidden_kit.execute("read_file", {"path": MAP_FILENAME}).startswith("ERROR:")
    assert "secret map" in visible_kit.execute("read_file", {"path": MAP_FILENAME})
    assert hidden_kit.execute("read_file", {"path": ".env"}).startswith("ERROR:")
    assert hidden_kit.execute("read_file", {"path": "../outside_secret.txt"}).startswith("ERROR:")
    assert "def greet" in hidden_kit.execute("read_file", {"path": "src/app.py"})


def test_scoring_and_verdict_classification() -> None:
    task = TaskSpec(
        id="t1",
        category="end_to_end_trace",
        prompt="Trace flow",
        expected_files=("src/app.py", "src/db.py"),
        expected_symbols=("save_item",),
        expected_keywords=("/api/save",),
        min_score=0.75,
    )
    res_full = score_answer("src\\app.py calls save_item via /api/save into src/db.py", task)
    assert res_full["score"] == 1.0
    assert res_full["passed"] is True
    assert res_full["missing"] == []

    res_partial = score_answer("src/app.py calls save_item", task)
    assert res_partial["score"] == 0.5
    assert res_partial["passed"] is False
    assert "file:src/db.py" in res_partial["missing"]
    assert "keyword:/api/save" in res_partial["missing"]

    base = {"score": {"mean": 0.9}, "total_tokens": {"mean": 1000.0}, "total_wall_ms": {"mean": 1000.0}}
    better = {"score": {"mean": 0.9}, "total_tokens": {"mean": 800.0}, "total_wall_ms": {"mean": 900.0}}
    worse_cost = {"score": {"mean": 0.9}, "total_tokens": {"mean": 1200.0}, "total_wall_ms": {"mean": 1300.0}}
    worse_score = {"score": {"mean": 0.7}, "total_tokens": {"mean": 500.0}, "total_wall_ms": {"mean": 500.0}}
    neutral = {"score": {"mean": 0.9}, "total_tokens": {"mean": 1020.0}, "total_wall_ms": {"mean": 980.0}}
    failing_base = {"score": {"mean": 0.0}, "total_tokens": {"mean": 2000.0}, "total_wall_ms": {"mean": 2000.0}}
    rescue = {"score": {"mean": 0.83}, "total_tokens": {"mean": 3500.0}, "total_wall_ms": {"mean": 2500.0}}
    ok_base = {"score": {"mean": 0.80}, "total_tokens": {"mean": 1000.0}, "total_wall_ms": {"mean": 1000.0}}
    quality_tradeoff = {"score": {"mean": 1.00}, "total_tokens": {"mean": 2000.0}, "total_wall_ms": {"mean": 1500.0}}

    assert classify_verdict(base, better) == "NET POSITIVE"
    assert classify_verdict(base, worse_cost) == "NET NEGATIVE"
    assert classify_verdict(base, worse_score) == "NET NEGATIVE"
    assert classify_verdict(base, neutral) == "NEUTRAL / MIXED"
    assert classify_verdict(failing_base, rescue) == "NET POSITIVE"
    assert classify_verdict(ok_base, quality_tradeoff) == "NEUTRAL / MIXED"

    # Cached / uncached token aggregation check
    cached_trials = [
        TrialResult(
            task_id="t1",
            category="end_to_end_trace",
            arm="naked",
            run_index=1,
            answer="ok",
            score=1.0,
            passed=True,
            matched=[],
            total_expected=0,
            missing=[],
            input_tokens=1000,
            output_tokens=100,
            cached_tokens=200,
            total_tokens=1100,
            tool_calls=2,
            turns=2,
            prep_time_ms=0.0,
            llm_wall_ms=500.0,
            total_wall_ms=500.0,
        ),
        TrialResult(
            task_id="t1",
            category="end_to_end_trace",
            arm="katopsis",
            run_index=1,
            answer="ok",
            score=1.0,
            passed=True,
            matched=[],
            total_expected=0,
            missing=[],
            input_tokens=2000,
            output_tokens=100,
            cached_tokens=1600,
            total_tokens=2100,
            tool_calls=1,
            turns=1,
            prep_time_ms=50.0,
            llm_wall_ms=300.0,
            total_wall_ms=350.0,
        ),
    ]
    agg = aggregate_report(
        repo_name="r",
        root_path=".",
        commit_sha="",
        total_files=1,
        total_loc=1,
        runner="mock",
        model="m",
        katopsis_version="0.6.1",
        budget_tokens=1000,
        use_cache=False,
        use_focus=False,
        runs=1,
        tasks=[task],
        trials=cached_trials,
    )
    assert agg["overall"]["naked"]["cached_tokens"]["mean"] == 200.0
    assert agg["overall"]["naked"]["uncached_input_tokens"]["mean"] == 800.0
    assert agg["overall"]["naked"]["effective_tokens"]["mean"] == 900.0
    assert agg["overall"]["katopsis"]["cached_tokens"]["mean"] == 1600.0
    assert agg["overall"]["katopsis"]["uncached_input_tokens"]["mean"] == 400.0
    assert agg["overall"]["katopsis"]["effective_tokens"]["mean"] == 500.0
    assert agg["overall"]["delta_uncached_tokens_pct"] < 0
    assert "efficiency_per_1k_uncached" in agg["overall"]["naked"]
    assert "efficiency_per_1k_uncached" in agg["overall"]["katopsis"]
    assert "delta_efficiency_pct" in agg["overall"]
    md = render_report_markdown(agg)
    assert "Cached Input Tokens" in md
    assert "Effective (Uncached) Tokens" in md
    assert "Efficiency (Score / 1K Uncached)" in md
    assert "—" not in md

    # Zero baseline efficiency renders n/a (baseline 0) and warns on early Arm A exit
    zero_arm_a = [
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
            input_tokens=500,
            output_tokens=20,
            cached_tokens=0,
            total_tokens=520,
            tool_calls=0,
            turns=1,
            prep_time_ms=0.0,
            llm_wall_ms=100.0,
            total_wall_ms=100.0,
        ),
        cached_trials[1],
    ]
    zero_agg = aggregate_report(
        repo_name="r",
        root_path=".",
        commit_sha="",
        total_files=1,
        total_loc=1,
        runner="agy-cli",
        model="default",
        katopsis_version="0.6.1",
        budget_tokens=1000,
        use_cache=False,
        use_focus=False,
        runs=1,
        tasks=[task],
        trials=zero_arm_a,
    )
    assert any("not apples-to-apples" in w for w in zero_agg["warnings"])
    zero_md = render_report_markdown(zero_agg)
    assert "n/a (baseline 0)" in zero_md
    assert "+100.00%" not in zero_md.split("Efficiency (Score / 1K Uncached)")[1].splitlines()[0]


def test_ab_harness_end_to_end_and_anonymize(tmp_path: Path) -> None:
    repo = tmp_path / "private_corp_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "main.py").write_text(
        "def run_pipeline():\n    return '/api/run'\n",
        encoding="utf-8",
    )
    tasks = [
        TaskSpec(
            id="task_pos",
            category="end_to_end_trace",
            prompt="SENSITIVE_PROMPT_ALPHA",
            expected_files=("src/main.py",),
            expected_symbols=("run_pipeline",),
            expected_keywords=("/api/run",),
        ),
        TaskSpec(
            id="task_neg",
            category="bug_localization",
            prompt="SENSITIVE_PROMPT_BETA",
            expected_files=("src/main.py",),
            expected_symbols=("run_pipeline",),
            expected_keywords=(),
        ),
    ]
    runner = MockRunner(negative_tasks={"task_neg"})
    out_dir = tmp_path / "out"

    report_full = run_benchmark(
        repo=repo,
        tasks=tasks,
        runner=runner,
        runs=2,
        budget_tokens=2000,
        use_cache=False,
        anonymize=False,
        out_dir=out_dir,
    )
    assert (out_dir / "benchmark_report.json").is_file()
    assert (out_dir / "benchmark_report.md").is_file()

    by_id = {t["task_id"]: t for t in report_full["tasks"]}
    assert by_id["task_pos"]["verdict"] == "NET POSITIVE"
    assert by_id["task_neg"]["verdict"] == "NET NEGATIVE"
    assert by_id["task_pos"]["katopsis"]["prep_time_ms"]["mean"] > 0
    for trial in by_id["task_pos"]["trials"]:
        if trial["arm"] == "katopsis":
            assert trial["total_wall_ms"] == round(trial["prep_time_ms"] + trial["llm_wall_ms"], 2)
        else:
            assert trial["prep_time_ms"] == 0.0

    report_anon = run_benchmark(
        repo=repo,
        tasks=tasks,
        runner=runner,
        runs=2,
        budget_tokens=2000,
        use_cache=False,
        anonymize=True,
        out_dir=tmp_path / "out_anon",
    )
    assert report_full["methodology"]["arm_b_map_role"] == "supplemental_orientation_not_sole_source_of_truth"
    full_md = render_report_markdown(report_full)
    anon_json = json.dumps(report_anon)
    anon_md = render_report_markdown(report_anon)

    for marker in (
        "## Methodology & Metric Definitions",
        "Map Size (est. tokens)",
        "LLM Turns",
        "Uncached Tokens (A -> B)",
    ):
        assert marker in full_md
        assert marker in anon_md
    assert "## Diagnostic Details (Full Mode)" in full_md
    assert "## Diagnostic Details (Full Mode)" not in anon_md
    assert "SENSITIVE_PROMPT_ALPHA" in full_md
    assert "Matched:" in full_md
    assert "[MOCK OFFLINE ANSWER" in full_md
    assert "—" not in full_md
    assert "—" not in anon_md

    for secret in (
        "private_corp_repo",
        "SENSITIVE_PROMPT_ALPHA",
        "SENSITIVE_PROMPT_BETA",
        "src/main.py",
        "run_pipeline",
        "/api/run",
        str(repo),
    ):
        assert secret not in anon_json
        assert secret not in anon_md

    assert report_anon["anonymized"] is True
    assert len(report_anon["metrics_hash"]) == 64
    assert report_anon["metadata"]["total_files"] == 1

    # On identical trials, anonymized and full reports must share the exact same metrics_hash.
    sample_trials = [
        TrialResult(
            task_id="task_pos",
            category="end_to_end_trace",
            arm="naked",
            run_index=1,
            answer="secret answer",
            score=1.0,
            passed=True,
            matched=["file:src/main.py"],
            total_expected=1,
            missing=[],
            input_tokens=100,
            output_tokens=20,
            cached_tokens=0,
            total_tokens=120,
            tool_calls=3,
            turns=3,
            prep_time_ms=0.0,
            llm_wall_ms=500.0,
            total_wall_ms=500.0,
        ),
    ]
    full_det = aggregate_report(
        repo_name="private_corp_repo",
        root_path=str(repo),
        commit_sha="abc123",
        total_files=1,
        total_loc=2,
        runner="mock",
        model="mock-v1",
        katopsis_version="0.6.1",
        budget_tokens=2000,
        use_cache=False,
        use_focus=False,
        runs=1,
        tasks=tasks[:1],
        trials=sample_trials,
        anonymize=False,
    )
    anon_det = aggregate_report(
        repo_name="private_corp_repo",
        root_path=str(repo),
        commit_sha="abc123",
        total_files=1,
        total_loc=2,
        runner="mock",
        model="mock-v1",
        katopsis_version="0.6.1",
        budget_tokens=2000,
        use_cache=False,
        use_focus=False,
        runs=1,
        tasks=tasks[:1],
        trials=sample_trials,
        anonymize=True,
    )
    assert full_det["metrics_hash"] == anon_det["metrics_hash"]


def test_builtin_task_packs_valid() -> None:
    tasks_dir = REPO_ROOT / "benchmarks" / "tasks"
    for filename in ("template.json", "katopsis.json", "fastapi.json"):
        pack = load_tasks(tasks_dir / filename)
        assert len(pack) >= 4
        categories = {t.category for t in pack}
        assert {"end_to_end_trace", "blast_radius", "bug_localization", "onboarding"} <= categories

    katopsis_pack = load_tasks(tasks_dir / "katopsis.json")
    for task in katopsis_pack:
        for rel in task.expected_files:
            assert (REPO_ROOT / rel).is_file(), f"Missing ground-truth file in katopsis.json: {rel}"


def test_auto_task_generation_grounded_in_repo() -> None:
    from katopsis.benchmark.task_gen import generate_auto_tasks
    from katopsis.engine import ScanConfig, scan_codebase

    cmap = scan_codebase(ScanConfig(root=REPO_ROOT, budget_tokens=10_000, include_git=False, use_cache=False))
    tasks = generate_auto_tasks(cmap)
    assert len(tasks) >= 3
    categories = {t.category for t in tasks}
    assert "onboarding" in categories
    assert "blast_radius" in categories
    by_id = {t.id: t for t in tasks}
    assert by_id["auto_onboarding"].expected_symbols == ()
    if "auto_symbol_localization" in by_id:
        assert len(by_id["auto_symbol_localization"].expected_symbols) == 1
    for task in tasks:
        assert task.id
        assert task.prompt
        for rel in task.expected_files:
            assert (REPO_ROOT / rel).is_file(), f"Auto task {task.id} referenced missing file: {rel}"


def test_run_benchmark_progress_callback_and_cancel(tmp_path: Path) -> None:
    import threading

    repo = tmp_path / "prog_repo"
    repo.mkdir()
    (repo / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    tasks = [
        TaskSpec(
            id="t1",
            category="onboarding",
            prompt="Check app",
            expected_files=("app.py",),
            expected_symbols=("run",),
        ),
        TaskSpec(
            id="t2",
            category="bug_localization",
            prompt="Find run",
            expected_files=("app.py",),
            expected_symbols=("run",),
        ),
    ]
    events: list[dict] = []
    bundle = run_benchmark(
        repo=repo,
        tasks=tasks,
        runner=MockRunner(),
        runs=1,
        progress_callback=events.append,
        return_bundle=True,
    )
    assert bundle["cancelled"] is False
    kinds = [e["event"] for e in events]
    assert kinds[0] == "start"
    assert kinds.count("step_start") == 4
    assert kinds.count("step_done") == 4
    assert kinds[-1] == "complete"
    assert bundle["anonymized_report"]["anonymized"] is True
    assert "prog_repo" not in bundle["anonymized_markdown"]

    cancel_evt = threading.Event()
    cancel_events: list[dict] = []

    def _cancel_after_first(evt: dict) -> None:
        cancel_events.append(evt)
        if evt.get("event") == "step_done":
            cancel_evt.set()

    cancelled_bundle = run_benchmark(
        repo=repo,
        tasks=tasks,
        runner=MockRunner(),
        runs=1,
        progress_callback=_cancel_after_first,
        cancel_event=cancel_evt,
        return_bundle=True,
    )
    assert cancelled_bundle["cancelled"] is True
    assert any(e["event"] == "cancelled" for e in cancel_events)


def test_ui_benchmark_endpoints_security_and_flow(monkeypatch, tmp_path: Path) -> None:
    import re
    import threading
    import time
    import urllib.error
    import urllib.request

    from katopsis.ui.server import _bind_server, _make_handler

    monkeypatch.setenv("KATOPSIS_DATA_DIR", str(tmp_path / "data"))
    repo = tmp_path / "ui_bench_repo"
    repo.mkdir()
    (repo / "main.py").write_text("def entry():\n    return 'ok'\n", encoding="utf-8")
    (repo / "helper.py").write_text("def assist():\n    return 42\n", encoding="utf-8")

    handler = _make_handler(initial_path=repo, auto_shutdown=False)
    server = _bind_server("127.0.0.1", 0, handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        html = urllib.request.urlopen(f"{base}/").read().decode("utf-8")
        m = re.search(r'meta name="katopsis-token" content="([^"]+)"', html)
        assert m is not None
        token = m.group(1)

        # Missing token must be rejected
        try:
            urllib.request.urlopen(f"{base}/api/benchmark/status")
            raise AssertionError("Expected 403 without token")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403

        # Status succeeds with token
        req_status = urllib.request.Request(
            f"{base}/api/benchmark/status",
            headers={"X-Katopsis-Token": token},
        )
        status_data = json.loads(urllib.request.urlopen(req_status).read().decode("utf-8"))
        assert status_data["ok"] is True
        assert status_data["status"] == "idle"
        assert set(status_data["env_keys"].keys()) == {"gemini", "openai", "anthropic"}

        # Missing API key returns 400 for openai when env unset
        bad_req = urllib.request.Request(
            f"{base}/api/benchmark/start",
            data=json.dumps({"path": str(repo), "runner": "invalid_runner"}).encode("utf-8"),
            headers={"X-Katopsis-Token": token, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(bad_req)
            raise AssertionError("Expected 400 for invalid runner")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400

        # Valid mock benchmark run completes cleanly and provides full + anonymized bundles
        start_req = urllib.request.Request(
            f"{base}/api/benchmark/start",
            data=json.dumps(
                {
                    "path": str(repo),
                    "runner": "mock",
                    "runs": 1,
                    "budget": 4000,
                    "api_key": "SHOULD_NEVER_LEAK",
                }
            ).encode("utf-8"),
            headers={"X-Katopsis-Token": token, "Content-Type": "application/json"},
            method="POST",
        )
        start_resp = urllib.request.urlopen(start_req)
        assert start_resp.status == 202
        start_data = json.loads(start_resp.read().decode("utf-8"))
        assert start_data["ok"] is True

        final_data = {}
        for _ in range(50):
            req_poll = urllib.request.Request(
                f"{base}/api/benchmark/status",
                headers={"X-Katopsis-Token": token},
            )
            final_data = json.loads(urllib.request.urlopen(req_poll).read().decode("utf-8"))
            if final_data["status"] != "running":
                break
            time.sleep(0.05)

        assert final_data["status"] == "done"
        assert final_data["percent"] == 100
        assert final_data["report"] is not None
        assert final_data["anonymized_report"]["anonymized"] is True
        assert "SHOULD_NEVER_LEAK" not in json.dumps(final_data)
        assert "ui_bench_repo" not in final_data["anonymized_markdown"]
        assert "ui_bench_repo" in final_data["markdown"]

        # Starting a benchmark also persists last_project in state.json
        info_req = urllib.request.Request(
            f"{base}/api/info",
            headers={"X-Katopsis-Token": token},
        )
        info_data = json.loads(urllib.request.urlopen(info_req).read().decode("utf-8"))
        assert info_data["last_project"] == str(repo.resolve())

        # /api/benchmark/models rejects missing API key with 400
        missing_key_req = urllib.request.Request(
            f"{base}/api/benchmark/models",
            data=json.dumps({"runner": "gemini", "api_key": ""}).encode("utf-8"),
            headers={"X-Katopsis-Token": token, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(missing_key_req)
            raise AssertionError("Expected 400 for missing API key")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400

        # /api/benchmark/models works for mock immediately
        mock_models_req = urllib.request.Request(
            f"{base}/api/benchmark/models",
            data=json.dumps({"runner": "mock"}).encode("utf-8"),
            headers={"X-Katopsis-Token": token, "Content-Type": "application/json"},
            method="POST",
        )
        mock_models_data = json.loads(urllib.request.urlopen(mock_models_req).read().decode("utf-8"))
        assert mock_models_data["ok"] is True
        assert mock_models_data["connected"] is True
        assert mock_models_data["models"][0]["id"] == "mock-v1"
    finally:
        server.shutdown()
        server.server_close()


def test_list_provider_models_parsing_and_session_cache(monkeypatch) -> None:
    import re
    import threading
    import urllib.request

    from katopsis.benchmark import runners as bench_runners
    from katopsis.ui.server import _bind_server, _make_handler

    def fake_get_json(url: str, headers: dict[str, str], timeout: int = 20) -> dict:
        del timeout
        if "generativelanguage.googleapis.com" in url:
            assert headers["x-goog-api-key"] == "gem-secret"
            return {
                "models": [
                    {
                        "name": "models/text-embedding-004",
                        "displayName": "Embedding",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                    {
                        "name": "models/gemini-2.5-flash",
                        "displayName": "Gemini 2.5 Flash",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/gemini-3.1-flash-lite",
                        "displayName": "Gemini 3.1 Flash-Lite",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                ]
            }
        if "api.openai.com" in url:
            assert headers["Authorization"] == "Bearer oa-secret"
            return {
                "data": [
                    {"id": "whisper-1"},
                    {"id": "gpt-4o"},
                    {"id": "gpt-4o-mini"},
                    {"id": "text-embedding-3-small"},
                ]
            }
        if "api.anthropic.com" in url:
            assert headers["x-api-key"] == "ant-secret"
            return {
                "data": [
                    {"id": "claude-sonnet-4-20250514", "display_name": "Claude Sonnet 4"},
                    {"id": "claude-3-5-haiku-20241022", "display_name": "Claude Haiku"},
                ]
            }
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(bench_runners, "_http_get_json", fake_get_json)

    gem_models = bench_runners.list_provider_models("gemini", api_key="gem-secret")
    assert [m["id"] for m in gem_models] == ["gemini-3.1-flash-lite", "gemini-2.5-flash"]

    oa_models = bench_runners.list_provider_models("openai", api_key="oa-secret")
    assert [m["id"] for m in oa_models] == ["gpt-4o-mini", "gpt-4o"]

    ant_models = bench_runners.list_provider_models("anthropic", api_key="ant-secret")
    assert [m["id"] for m in ant_models] == ["claude-3-5-haiku-20241022", "claude-sonnet-4-20250514"]

    # Verify UI server caches validated key strictly in memory for refresh without echoing it
    handler = _make_handler(initial_path=None, auto_shutdown=False)
    server = _bind_server("127.0.0.1", 0, handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        html = urllib.request.urlopen(f"{base}/").read().decode("utf-8")
        m = re.search(r'meta name="katopsis-token" content="([^"]+)"', html)
        assert m is not None
        token = m.group(1)

        req1 = urllib.request.Request(
            f"{base}/api/benchmark/models",
            data=json.dumps({"runner": "gemini", "api_key": "gem-secret"}).encode("utf-8"),
            headers={"X-Katopsis-Token": token, "Content-Type": "application/json"},
            method="POST",
        )
        raw1 = urllib.request.urlopen(req1).read().decode("utf-8")
        assert "gem-secret" not in raw1
        data1 = json.loads(raw1)
        assert data1["connected"] is True
        assert data1["models"][0]["id"] == "gemini-3.1-flash-lite"

        # Refresh using saved in-memory session key (api_key omitted)
        req2 = urllib.request.Request(
            f"{base}/api/benchmark/models",
            data=json.dumps({"runner": "gemini", "api_key": "", "use_saved_session_key": True}).encode("utf-8"),
            headers={"X-Katopsis-Token": token, "Content-Type": "application/json"},
            method="POST",
        )
        data2 = json.loads(urllib.request.urlopen(req2).read().decode("utf-8"))
        assert data2["connected"] is True
        assert len(data2["models"]) == 2
    finally:
        server.shutdown()
        server.server_close()


def test_fail_fast_aborts_on_runner_error_and_error_verdict_guard(tmp_path: Path) -> None:
    import pytest

    from katopsis.benchmark.runners import BaseRunner, RunnerResult

    class FailingRunner(BaseRunner):
        name = "failing"
        model = "bad"

        def __init__(self) -> None:
            self.calls = 0

        def run_task(self, prompt, toolkit, *, max_turns=15, task=None, has_map=False, cancel_event=None):
            del prompt, toolkit, max_turns, task, has_map, cancel_event
            self.calls += 1
            return RunnerResult("", 0, 0, 0, 0, 0, 0, 0.0, error="[WinError 2] File not found")

    repo = tmp_path / "fail_repo"
    repo.mkdir()
    (repo / "app.py").write_text("def x():\n    return 1\n", encoding="utf-8")
    tasks = [
        TaskSpec(id="t1", category="onboarding", prompt="p1", expected_files=("app.py",)),
        TaskSpec(id="t2", category="bug_localization", prompt="p2", expected_files=("app.py",)),
    ]
    runner = FailingRunner()
    events: list[dict] = []
    with pytest.raises(RuntimeError, match="Benchmark aborted at step 1/4"):
        run_benchmark(repo=repo, tasks=tasks, runner=runner, runs=1, progress_callback=events.append)

    assert runner.calls == 1
    assert any(e["event"] == "error" for e in events)
    assert not any(e["event"] == "complete" for e in events)

    err_arm = {"count": 2, "error_count": 2, "score": {"mean": 0.0}, "total_tokens": {"mean": 0.0}, "total_wall_ms": {"mean": 0.0}}
    ok_arm = {"count": 2, "error_count": 0, "score": {"mean": 0.5}, "total_tokens": {"mean": 100.0}, "total_wall_ms": {"mean": 100.0}}
    assert classify_verdict(err_arm, ok_arm) == "ERROR / INVALID"
    assert classify_verdict(ok_arm, err_arm) == "ERROR / INVALID"


def test_cli_runner_resolves_windows_cmd_and_uses_stdin(monkeypatch, tmp_path: Path) -> None:
    import subprocess
    from types import SimpleNamespace

    from katopsis.benchmark import runners as bench_runners

    captured: dict = {}

    def fake_which(name: str) -> str | None:
        if name == "codex":
            return r"C:\Program Files\nodejs\codex.CMD"
        return None

    def fake_run(cmd, cwd, input=None, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, check=False):
        del capture_output, text, encoding, errors, timeout, check
        captured["cmd"] = cmd
        captured["cwd"] = cwd
        captured["input"] = input
        stdout = (
            '{"type":"item.completed","item":{"type":"command_execution","command":"rg foo"}}\n'
            '{"type":"item.completed","item":{"type":"agent_message","text":"app.py defines run"}}\n'
            '{"type":"turn.completed","usage":{"input_tokens":120,"output_tokens":30,"cached_input_tokens":20}}\n'
        )
        return SimpleNamespace(stdout=stdout, stderr="", returncode=0)

    monkeypatch.setattr(bench_runners.shutil, "which", fake_which)
    monkeypatch.setattr(subprocess, "run", fake_run)

    runner = bench_runners.CodexCliRunner()
    kit = RepoToolkit(tmp_path)
    res = runner.run_task("Long prompt with map", kit)

    assert captured["cmd"][0] == r"C:\Program Files\nodejs\codex.CMD"
    assert "--skip-git-repo-check" in captured["cmd"]
    assert captured["cmd"][-1] == "-"
    assert captured["input"] == "Long prompt with map"
    assert res.error == ""
    assert res.answer == "app.py defines run"
    assert res.tool_calls == 1
    assert res.input_tokens == 120
    assert res.output_tokens == 30
    assert res.cached_tokens == 20


def test_isolate_cli_map_hides_recreates_and_restores_safely(tmp_path: Path) -> None:
    import pytest

    from katopsis.benchmark.runners import BaseRunner, RunnerResult

    repo = tmp_path / "cli_iso_repo"
    repo.mkdir()
    (repo / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    map_path = repo / MAP_FILENAME
    original_map = "<!-- AUTO-GENERATED by katopsis v0.6.1 | DO NOT EDIT MANUALLY -->\nORIGINAL_CONTENT\n"
    map_path.write_text(original_map, encoding="utf-8")

    seen: list[tuple[bool, bool, str]] = []

    class FakeCodexRunner(BaseRunner):
        name = "codex-cli"
        model = "fake"

        def __init__(self, *, fail_arm_a: bool = False) -> None:
            self.fail_arm_a = fail_arm_a

        def run_task(self, prompt, toolkit, *, max_turns=15, task=None, has_map=False, cancel_event=None):
            del prompt, toolkit, max_turns, task, cancel_event
            exists = map_path.exists()
            text = map_path.read_text(encoding="utf-8") if exists else ""
            seen.append((has_map, exists, text))
            if not has_map and self.fail_arm_a:
                return RunnerResult("", 0, 0, 0, 0, 0, 0, 0.0, error="boom")
            return RunnerResult("app.py run", 100, 20, 0, 120, 1, 1, 100.0)

    tasks = [TaskSpec(id="t1", category="onboarding", prompt="p1", expected_files=("app.py",), expected_symbols=("run",))]

    # 1. Katopsis map is hidden for Arm A, freshly written for Arm B, restored after finish, with no warning
    report = run_benchmark(repo=repo, tasks=tasks, runner=FakeCodexRunner(), isolate_cli_map=True)
    assert seen[0][0] is False and seen[0][1] is False
    assert seen[1][0] is True and seen[1][1] is True and "ORIGINAL_CONTENT" not in seen[1][2]
    assert map_path.read_text(encoding="utf-8") == original_map
    assert not any("contamination" in w.lower() for w in report["warnings"])

    # 2. Restored even when Arm A fails fast
    with pytest.raises(RuntimeError, match="boom"):
        run_benchmark(repo=repo, tasks=tasks, runner=FakeCodexRunner(fail_arm_a=True), isolate_cli_map=True)
    assert map_path.read_text(encoding="utf-8") == original_map

    # 3. Non-Katopsis file is NEVER deleted and triggers contamination warning
    foreign = "# Hand-written notes\n"
    map_path.write_text(foreign, encoding="utf-8")
    seen.clear()
    report_foreign = run_benchmark(repo=repo, tasks=tasks, runner=FakeCodexRunner(), isolate_cli_map=True)
    assert seen[0][1] is True
    assert map_path.read_text(encoding="utf-8") == foreign
    assert any("contamination" in w.lower() for w in report_foreign["warnings"])


def test_secrets_store_roundtrip_encryption_and_delete(tmp_path: Path) -> None:
    from katopsis.secrets_store import (
        _decrypt_v1,
        _encrypt_v1,
        delete_api_key,
        get_secrets_path,
        list_saved_providers,
        load_api_key,
        save_api_key,
    )

    data_dir = tmp_path / "sec_data"
    secret = "super-secret-123-xyz"
    save_api_key("gemini", secret, data_dir=data_dir)
    raw_file = get_secrets_path(data_dir).read_text(encoding="utf-8")
    assert secret not in raw_file
    assert load_api_key("gemini", data_dir=data_dir) == secret
    assert list_saved_providers(data_dir=data_dir) == {"gemini": True, "openai": False, "anthropic": False}

    # Test POSIX authenticated v1 cipher directly + tamper detection
    v1_token = _encrypt_v1(secret.encode("utf-8"), data_dir=data_dir)
    assert secret not in v1_token
    assert _decrypt_v1(v1_token, data_dir=data_dir).decode("utf-8") == secret
    parts = v1_token.split(":")
    tampered = ":".join([parts[0], parts[1], parts[2], "AAAA" + parts[3][4:]])
    try:
        _decrypt_v1(tampered, data_dir=data_dir)
        raise AssertionError("Expected integrity failure on tampered ciphertext")
    except ValueError:
        pass

    assert delete_api_key("gemini", data_dir=data_dir) is True
    assert load_api_key("gemini", data_dir=data_dir) == ""
    assert list_saved_providers(data_dir=data_dir)["gemini"] is False


def test_bench_prefs_persistence_and_clear_key_endpoint(monkeypatch, tmp_path: Path) -> None:
    import re
    import threading
    import urllib.request

    from katopsis.benchmark import runners as bench_runners
    from katopsis.secrets_store import get_secrets_path
    from katopsis.storage import load_state
    from katopsis.ui.server import _bind_server, _make_handler

    monkeypatch.setenv("KATOPSIS_DATA_DIR", str(tmp_path / "kdata"))

    def fake_get_json(url: str, headers: dict[str, str], timeout: int = 20) -> dict:
        del url, timeout
        assert headers["x-goog-api-key"] == "gem-persisted-key"
        return {
            "models": [
                {
                    "name": "models/gemini-3.1-flash-lite",
                    "displayName": "Gemini 3.1 Flash-Lite",
                    "supportedGenerationMethods": ["generateContent"],
                }
            ]
        }

    monkeypatch.setattr(bench_runners, "_http_get_json", fake_get_json)

    def _start_server():
        handler = _make_handler(initial_path=None, auto_shutdown=False)
        server = _bind_server("127.0.0.1", 0, handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        html = urllib.request.urlopen(f"{base}/").read().decode("utf-8")
        token = re.search(r'meta name="katopsis-token" content="([^"]+)"', html).group(1)
        return server, base, token

    # First server session: connect with remember_key=True
    srv1, base1, tok1 = _start_server()
    try:
        req = urllib.request.Request(
            f"{base1}/api/benchmark/models",
            data=json.dumps({"runner": "gemini", "api_key": "gem-persisted-key", "remember_key": True}).encode("utf-8"),
            headers={"X-Katopsis-Token": tok1, "Content-Type": "application/json"},
            method="POST",
        )
        data = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))
        assert data["connected"] is True
        assert data["saved_keys"]["gemini"] is True
    finally:
        srv1.shutdown()
        srv1.server_close()

    # Plaintext key MUST NOT appear in state.json or bench_secrets.json
    st = load_state()
    assert st["bench_prefs"]["runner"] == "gemini"
    assert "gem-persisted-key" not in json.dumps(st)
    assert "gem-persisted-key" not in get_secrets_path().read_text(encoding="utf-8")

    # Fresh server session: auto-reports saved_keys, reconnects with empty api_key, then clears it
    srv2, base2, tok2 = _start_server()
    try:
        info_req = urllib.request.Request(f"{base2}/api/info", headers={"X-Katopsis-Token": tok2})
        info = json.loads(urllib.request.urlopen(info_req).read().decode("utf-8"))
        assert info["saved_keys"]["gemini"] is True
        assert info["bench_prefs"]["runner"] == "gemini"
        assert "gem-persisted-key" not in json.dumps(info)

        reconnect_req = urllib.request.Request(
            f"{base2}/api/benchmark/models",
            data=json.dumps({"runner": "gemini", "api_key": "", "use_saved_session_key": True}).encode("utf-8"),
            headers={"X-Katopsis-Token": tok2, "Content-Type": "application/json"},
            method="POST",
        )
        rec = json.loads(urllib.request.urlopen(reconnect_req).read().decode("utf-8"))
        assert rec["connected"] is True
        assert rec["models"][0]["id"] == "gemini-3.1-flash-lite"

        clear_req = urllib.request.Request(
            f"{base2}/api/benchmark/clear-key",
            data=json.dumps({"runner": "gemini"}).encode("utf-8"),
            headers={"X-Katopsis-Token": tok2, "Content-Type": "application/json"},
            method="POST",
        )
        cleared = json.loads(urllib.request.urlopen(clear_req).read().decode("utf-8"))
        assert cleared["ok"] is True
        assert cleared["saved_keys"]["gemini"] is False
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_agy_cli_runner_and_model_list(monkeypatch, tmp_path: Path) -> None:
    import subprocess
    from types import SimpleNamespace

    from katopsis.benchmark import runners as bench_runners

    monkeypatch.setattr(
        bench_runners.shutil,
        "which",
        lambda name: r"C:\Users\Test\agy.EXE" if name == "agy" else None,
    )

    def fake_run(cmd, cwd=None, input=None, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, check=False):
        del cwd, input, capture_output, text, encoding, errors, timeout, check
        if cmd[1] == "models":
            return SimpleNamespace(
                stdout="Fetching available models...\ngemini-4-neon-high\tGemini Neon (High)\nclaude-sonnet-5-5-medium\tClaude Sonnet 5.5 (Medium)\n",
                stderr="",
                returncode=0,
            )
        assert "--output-format" in cmd and "stream-json" in cmd
        assert "--disable-slash-commands" in cmd
        assert "--add-dir" in cmd and str(tmp_path) in cmd
        assert "plan" not in cmd
        assert "--model" in cmd and "gemini-4-neon-high" in cmd
        assert "Do NOT call run_command" in cmd[-1]
        stream_lines = [
            json.dumps({"event": "init", "init": {"cwd": str(tmp_path)}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE"}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "tool", "state": "ACTIVE"}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "tool", "state": "DONE"}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE"}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "tool", "state": "DONE"}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE"}}),
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "status": "SUCCESS",
                        "response": "src/app.py defines main",
                        "num_turns": 1,
                        "usage": {
                            "input_tokens": 500,
                            "output_tokens": 80,
                            "cache_read_tokens": 200,
                            "total_tokens": 580,
                        },
                    },
                }
            ),
        ]
        return SimpleNamespace(stdout="\n".join(stream_lines), stderr="", returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    models = bench_runners.list_provider_models("agy-cli")
    assert [m["id"] for m in models] == ["", "gemini-4-neon-high", "claude-sonnet-5-5-medium"]

    runner = bench_runners.build_runner("agy-cli", model="gemini-4-neon-high")
    kit = RepoToolkit(tmp_path)
    res = runner.run_task("Find main", kit)
    assert res.error == ""
    assert res.answer == "src/app.py defines main"
    assert res.input_tokens == 700
    assert res.output_tokens == 80
    assert res.cached_tokens == 200
    assert res.total_tokens == 780
    assert res.tool_calls == 2
    assert res.turns == 3

    # Verify denied_actions on a 1-turn response populates res.error
    def fake_denied(cmd, cwd=None, input=None, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, check=False):
        del cmd, cwd, input, capture_output, text, encoding, errors, timeout, check
        denied_evt = json.dumps(
            {
                "event": "result",
                "result": {
                    "status": "SUCCESS",
                    "response": "I will run a command.",
                    "num_turns": 1,
                    "denied_actions": [{"action": "command", "display_name": "Bash"}],
                    "usage": {"input_tokens": 300, "output_tokens": 20, "cache_read_tokens": 0},
                },
            }
        )
        return SimpleNamespace(stdout=denied_evt, stderr="", returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_denied)
    denied_res = runner.run_task("Find main", kit)
    assert "denied_actions" in denied_res.error
    assert "Bash" in denied_res.error

    # Verify Windows >28,000-char fallback uses the anti-over-verification wording
    (tmp_path / "AI_CODEBASE_MAP.md").write_text("# map", encoding="utf-8")
    captured_cmds: list[list[str]] = []

    def fake_capture(cmd, cwd=None, input=None, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, check=False):
        del cwd, input, capture_output, text, encoding, errors, timeout, check
        captured_cmds.append(list(cmd))
        ok_evt = json.dumps(
            {
                "event": "result",
                "result": {
                    "status": "SUCCESS",
                    "response": "ok",
                    "num_turns": 1,
                    "usage": {"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 0},
                },
            }
        )
        return SimpleNamespace(stdout=ok_evt, stderr="", returncode=0)

    monkeypatch.setattr(bench_runners.sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", fake_capture)
    from katopsis.benchmark.scoring import TaskSpec

    big_task = TaskSpec(id="big", category="onboarding", prompt="Explain repo")
    runner.run_task("x" * 30_000, kit, task=big_task, has_map=True)
    assert captured_cmds
    assert "Answer directly from AI_CODEBASE_MAP.md" in captured_cmds[0][-1]
    assert "verify key details" not in captured_cmds[0][-1]

    import pytest

    with pytest.raises(ValueError, match="Unknown runner"):
        bench_runners.build_runner("gemini-cli")
