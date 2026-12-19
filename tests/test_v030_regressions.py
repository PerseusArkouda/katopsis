from __future__ import annotations

import subprocess
from pathlib import Path

from katopsis import _read_pyproject_version
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.git_info import collect_git_context
from katopsis.renderer import render_markdown


def test_pyproject_version_fallback_is_not_dev() -> None:
    ver = _read_pyproject_version()
    assert ver is not None
    assert ver != "0.0.0-dev"
    assert ver.count(".") == 2


def test_filtered_lockfiles_listed_in_omitted_files_and_markdown(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (tmp_path / "package-lock.json").write_text("{}\n", encoding="utf-8")

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    assert "uv.lock" in cmap.omitted_files
    assert "package-lock.json" in cmap.omitted_files

    md = render_markdown(cmap)
    assert "Filtered / Omitted Files:" in md
    assert "`uv.lock`" in md
    assert "`package-lock.json`" in md


def test_versioned_siblings_collapse_and_latest_survives_tight_budget(tmp_path: Path) -> None:
    for v in range(7, 21):
        (tmp_path / f"pane-v{v}.py").write_text(
            f"def render_pane_{v}():\n    return {v}\n"
            "def shared_helper(x: int) -> int:\n    return x + 1\n",
            encoding="utf-8",
        )

    cmap = scan_codebase(ScanConfig(root=tmp_path, budget_tokens=2000, include_git=False))
    by_path = {f.rel_path: f for f in cmap.files}
    assert by_path["pane-v20.py"].centrality > by_path["pane-v7.py"].centrality

    md = render_markdown(cmap)
    assert "**`pane-v20.py`**" in md
    assert "older versions collapsed: `pane-v7.py`..`pane-v19.py`, 13 files" in md
    assert "**`pane-v7.py`**" not in md


def test_single_commit_repo_suppresses_all_ones_churn_hotspots(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=str(tmp_path),
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=str(tmp_path),
        check=True,
        capture_output=True,
    )
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("y = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=str(tmp_path), check=True, capture_output=True)

    git_ctx = collect_git_context(tmp_path)
    assert git_ctx.is_git_repo is True
    assert git_ctx.churn_hotspots == []

    # Second commit touching a.py -> now a.py has churn 2 and should appear
    (tmp_path / "a.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.py"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "update a"], cwd=str(tmp_path), check=True, capture_output=True)

    git_ctx2 = collect_git_context(tmp_path)
    assert git_ctx2.churn_hotspots == [("a.py", 2)]


def test_test_and_proof_imports_do_not_inflate_hub_score(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "proofs").mkdir()
    (tmp_path / "src/core.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    (tmp_path / "src/helper.py").write_text("def aid():\n    return 2\n", encoding="utf-8")
    (tmp_path / "src/app.py").write_text(
        "from src.core import run\nfrom src.helper import aid\n",
        encoding="utf-8",
    )
    for i in range(4):
        (tmp_path / f"tests/test_helper_{i}.py").write_text(
            "from src.helper import aid\n",
            encoding="utf-8",
        )
    (tmp_path / "proofs/proof_helper.py").write_text(
        "from src.helper import aid\n",
        encoding="utf-8",
    )

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    by_path = {f.rel_path: f for f in cmap.files}

    # Both core.py and helper.py are imported by 1 production file (src/app.py)
    assert by_path["src/core.py"].in_degree == 1
    assert by_path["src/helper.py"].in_degree == 1
    # Dependency edges from tests are still preserved in the graph
    assert ("tests/test_helper_0.py", "src/helper.py") in cmap.dependency_edges
