from __future__ import annotations

from pathlib import Path

from katopsis.engine import ScanConfig, scan_codebase


def test_custom_python_source_root_submodules_and_lazy_imports(tmp_path: Path) -> None:
    app = tmp_path / "metis_toolbox"
    (app / "tools").mkdir(parents=True)
    (app / "panels").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "specs").mkdir()
    (tmp_path / ".github" / "workflows").mkdir(parents=True)

    (app / "__init__.py").write_text("", encoding="utf-8")
    (app / "tools" / "__init__.py").write_text("", encoding="utf-8")
    (app / "panels" / "__init__.py").write_text("", encoding="utf-8")

    (app / "themis.py").write_text("def load_prefs():\n    return {}\n", encoding="utf-8")
    (app / "tools" / "charon.py").write_text(
        "import themis\n\ndef trash(path):\n    return themis.load_prefs()\n",
        encoding="utf-8",
    )
    (app / "panels" / "home_panel.py").write_text(
        "from tools import charon\n\ndef render():\n    import themis\n    return charon.trash('x')\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "test_charon.py").write_text(
        "from tools import charon\n\ndef test_ok():\n    assert callable(charon.trash)\n",
        encoding="utf-8",
    )
    (tmp_path / "specs" / "architecture.md").write_text("# Spec\n", encoding="utf-8")
    (tmp_path / "CONVENTIONS.md").write_text("# Conventions\n", encoding="utf-8")
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text(
        "name: CI\njobs:\n  test:\n    steps:\n"
        "      - run: python -X utf8 -m unittest discover -s tests -p \"test_*.py\"\n",
        encoding="utf-8",
    )

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    edges = set(cmap.dependency_edges)

    assert ("metis_toolbox/tools/charon.py", "metis_toolbox/themis.py") in edges
    assert ("metis_toolbox/panels/home_panel.py", "metis_toolbox/tools/charon.py") in edges
    assert ("metis_toolbox/panels/home_panel.py", "metis_toolbox/themis.py") in edges
    assert ("tests/test_charon.py", "metis_toolbox/tools/charon.py") in edges
    assert "metis_toolbox/themis.py" in cmap.hub_files
    assert "CONVENTIONS.md" in cmap.stack.instruction_files
    assert any("unittest discover" in cmd for cmd in cmap.stack.commands)

    spec_rec = next(f for f in cmap.files if f.rel_path == "specs/architecture.md")
    assert spec_rec.is_test is False
    assert spec_rec.role == "docs"
