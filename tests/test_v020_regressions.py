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


def test_v021_self_import_venv_ci_and_java_suffix(tmp_path: Path) -> None:
    app = tmp_path / "metis_toolbox"
    (app / "tools").mkdir(parents=True)
    (tmp_path / "java_src").mkdir()
    (tmp_path / ".github" / "workflows").mkdir(parents=True)

    (app / "tools" / "__init__.py").write_text("", encoding="utf-8")
    (app / "tools" / "artemis.py").write_text(
        "from tools import artemis as self\n\ndef run():\n    return self\n",
        encoding="utf-8",
    )
    (tmp_path / "java_src" / "latest.java").write_text("class latest {}\n", encoding="utf-8")
    (tmp_path / "java_src" / "ArtemisTest.java").write_text("class ArtemisTest {}\n", encoding="utf-8")
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text(
        "name: CI\njobs:\n  test:\n    steps:\n"
        "      - name: Run tests\n"
        "        working-directory: metis_toolbox\n"
        "        run: .\\.venv\\Scripts\\python.exe -m unittest discover -s tests\n",
        encoding="utf-8",
    )

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    assert ("metis_toolbox/tools/artemis.py", "metis_toolbox/tools/__init__.py") not in set(
        cmap.dependency_edges
    )

    latest_rec = next(f for f in cmap.files if f.rel_path == "java_src/latest.java")
    test_rec = next(f for f in cmap.files if f.rel_path == "java_src/ArtemisTest.java")
    assert latest_rec.is_test is False
    assert test_rec.is_test is True

    ci_matches = [
        (cmd, desc) for cmd, desc in cmap.stack.commands.items() if "unittest discover" in cmd
    ]
    assert len(ci_matches) == 1
    assert "dir: metis_toolbox" in ci_matches[0][1]


def test_v022_ui_static_js_and_css_mime_types(tmp_path: Path) -> None:
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    from katopsis.ui.server import _make_handler

    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(tmp_path))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/static/app.js", timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type", "").startswith("application/javascript")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/static/styles.css", timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type", "").startswith("text/css")
    finally:
        server.shutdown()
        server.server_close()
