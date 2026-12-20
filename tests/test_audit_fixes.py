from __future__ import annotations

import http.client
import json
import re
import threading
from pathlib import Path

import pytest

from katopsis import stack, updater
from katopsis.discovery import discover_files_detailed
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.extractors.lexical import LexicalExtractor
from katopsis.extractors.python_ast import PythonAstExtractor
from katopsis.i18n import load_locales
from katopsis.models import CodebaseMap, FileRecord, GitContext, StackInfo
from katopsis.renderer import render_markdown
from katopsis.storage import load_state, record_scanned_project, save_state
from katopsis.ui import server


def test_rust_lifetimes_and_char_literals_preserve_symbols() -> None:
    src = (
        "pub fn first<'a>(x: &'a str, sep: char) -> &'a str {\n"
        "    if sep == '\"' { return x; }\n"
        "    if sep == '\\'' { return x; }\n"
        "    if sep == '\\n' { return x; }\n"
        "    x\n"
        "}\n"
        "pub struct Holder<'static_like> { pub v: i32 }\n"
        "pub fn trailing(a: i32) -> i32 { a }\n"
    )
    res = LexicalExtractor().extract(src, "lib.rs", "Rust")
    names = {s.name for s in res.symbols}
    assert {"first", "Holder", "trailing"}.issubset(names)


def test_commented_imports_and_routes_ignored_polyglot() -> None:
    ext = LexicalExtractor()

    js = (
        "// import { fake1 } from './commented';\n"
        "/* app.get('/dead-route', handler); */\n"
        "import { real } from './real';\n"
        "export {\n"
        "  alpha,\n"
        "  beta,\n"
        "} from './reexport';\n"
        "export const url = 'https://example.com/a//b';\n"
        "app.post('/live', real);\n"
    )
    js_res = ext.extract(js, "src/app.ts", "TypeScript")
    assert js_res.imports == ["./real", "./reexport"]
    assert [(r.method, r.path) for r in js_res.routes] == [("POST", "/live")]

    # Ensure export without 'from' does not bleed into a later unrelated import string
    js_no_bleed = (
        "export const cfg = { a: 1 };\n"
        "const msg = 'hello from world';\n"
        "export function ok() { return msg; }\n"
    )
    js_nb_res = ext.extract(js_no_bleed, "src/cfg.ts", "TypeScript")
    assert js_nb_res.imports == []

    go = (
        '// import "fake/pkg"\n'
        '/* r.GET("/dead", h) */\n'
        'import "fmt"\n'
        'func main() { r.GET("/live", h) }\n'
    )
    go_res = ext.extract(go, "main.go", "Go")
    assert go_res.imports == ["fmt"]
    assert [(r.method, r.path) for r in go_res.routes] == [("GET", "/live")]

    rs = (
        '// #[get("/dead")]\n'
        '#[get("/live")]\n'
        "pub fn live() {}\n"
    )
    rs_res = ext.extract(rs, "routes.rs", "Rust")
    assert [(r.method, r.path) for r in rs_res.routes] == [("GET", "/live")]

    php = (
        "// Route::get('/dead', 'Dead@index');\n"
        "# Route::post('/dead2', 'Dead@store');\n"
        "Route::get('/live', 'Live@index');\n"
    )
    php_res = ext.extract(php, "routes/web.php", "PHP")
    assert [(r.method, r.path) for r in php_res.routes] == [("GET", "/live")]


def test_python_django_routes_and_annotated_constants() -> None:
    non_django = (
        "MAX_ITEMS: int = 10\n"
        "def demo(cfg):\n"
        "    return cfg.path('database.url', 'sqlite://')\n"
    )
    res_nd = PythonAstExtractor().extract(non_django, "cfg.py", "Python")
    assert res_nd.routes == []
    assert any(s.name == "MAX_ITEMS" and s.kind == "const" for s in res_nd.symbols)

    django_urls = (
        "from django.urls import path\n"
        "urlpatterns = [\n"
        "    path('users/', list_users),\n"
        "]\n"
    )
    res_dj = PythonAstExtractor().extract(django_urls, "urls.py", "Python")
    assert [(r.method, r.path) for r in res_dj.routes] == [("ANY", "users/")]

    django_urls_no_import = (
        "urlpatterns = [\n"
        "    path('health/', health),\n"
        "]\n"
    )
    res_dj2 = PythonAstExtractor().extract(django_urls_no_import, "urls.py", "Python")
    assert [(r.method, r.path) for r in res_dj2.routes] == [("ANY", "health/")]


def test_secret_env_files_skipped_without_reading(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("SECRET_TOKEN=supersecret\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text("DB_PASS=secret\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("API_KEY=changeme\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    discovered, omitted = discover_files_detailed(tmp_path)
    rels = {f.rel_path for f in discovered}
    assert "app.py" in rels
    assert ".env.example" in rels
    assert ".env" not in rels
    assert ".env.local" not in rels
    assert ".env" not in omitted
    assert ".env.local" not in omitted

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    env_ex = next(f for f in cmap.files if f.rel_path == ".env.example")
    assert [s.name for s in env_ex.symbols] == ["API_KEY"]


def test_updater_validates_repo_and_sanitizes_url(monkeypatch: pytest.MonkeyPatch) -> None:
    for bad in ("owner/repo/extra", "../evil", "https://evil.com/a", "owner/.."):
        with pytest.raises(ValueError):
            updater.check_for_update(repo=bad)
        with pytest.raises(ValueError):
            updater.apply_pip_update(repo=bad)

    monkeypatch.setattr(
        updater,
        "_fetch_latest_release",
        lambda repo, timeout=5.0: {
            "tag_name": "v9.9.9",
            "html_url": "javascript:alert(1)",
        },
    )
    info = updater.check_for_update(repo="valid-owner/valid-repo", current_version="0.1.0")
    assert info.release_url == "https://github.com/valid-owner/valid-repo/releases/latest"


def test_stack_root_npm_scripts_preserved_and_multiline_toml(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"test": "root-test", "build": "root-build"}}),
        encoding="utf-8",
    )
    ws = tmp_path / "web"
    ws.mkdir()
    (ws / "package.json").write_text(
        json.dumps({"scripts": {"test": "ws-test", "dev": "ws-dev"}}),
        encoding="utf-8",
    )

    discovered, _ = discover_files_detailed(tmp_path)
    info = stack.detect_stack(tmp_path, discovered)
    assert info.commands["npm run test"] == "root-test"
    assert info.commands["npm run build"] == "root-build"
    assert info.commands["npm run dev"] == "ws-dev"

    # Exercise fallback minimal TOML parser directly on multi-line arrays & hash in string
    toml_text = (
        '[workspace]\n'
        'members = [\n'
        '  "crates/core", # comment\n'
        '  "crates/cli",\n'
        ']\n'
        'note = "keep # hash inside quotes"\n'
    )
    old_tomllib = stack.tomllib
    stack.tomllib = None
    try:
        parsed = stack._parse_toml_minimal(toml_text)
    finally:
        stack.tomllib = old_tomllib
    assert parsed["workspace"]["members"] == ["crates/core", "crates/cli"]
    assert parsed["workspace"]["note"] == "keep # hash inside quotes"


def test_i18n_partial_override_merges_with_builtin(tmp_path: Path) -> None:
    user_dir = tmp_path / "locales"
    user_dir.mkdir()
    (user_dir / "en.json").write_text(
        json.dumps(
            {
                "_meta": {"code": "en", "name": "English (Custom)"},
                "btn_scan": "Scan Now!",
            }
        ),
        encoding="utf-8",
    )
    locales = load_locales(user_dirs=[user_dir])
    assert locales["en"]["btn_scan"] == "Scan Now!"
    assert locales["en"]["_meta"]["name"] == "English (Custom)"
    assert locales["en"]["btn_browse"] == "Browse"
    assert locales["el"]["btn_browse"] != "btn_browse"


def test_storage_concurrent_updates_are_thread_safe(tmp_path: Path) -> None:
    state_file = tmp_path / "state.json"
    proj = tmp_path / "repo"
    proj.mkdir()

    errors: list[Exception] = []

    def _writer(idx: int) -> None:
        try:
            for _ in range(15):
                if idx % 2 == 0:
                    save_state({"lang": "el"}, state_file)
                else:
                    record_scanned_project(proj, state_file)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_writer, args=(i,)) for i in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    assert errors == []
    final = load_state(state_file)
    assert final["lang"] == "el"
    assert final["last_project"] == str(proj.resolve())


def test_ui_server_invalid_budget_csp_and_port_fallback(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "main.py").write_text("x = 1\n", encoding="utf-8")

    handler_cls = server._make_handler(proj)
    occupied = server._ExclusiveHTTPServer(("127.0.0.1", 0), handler_cls)
    busy_port = occupied.server_address[1]
    fallback_srv = None
    thread = None
    try:
        fallback_srv = server._bind_server("127.0.0.1", busy_port, handler_cls)
        assert fallback_srv.server_address[1] != busy_port

        port = fallback_srv.server_address[1]
        thread = threading.Thread(target=fallback_srv.serve_forever, daemon=True)
        thread.start()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/")
        resp = conn.getresponse()
        csp = resp.getheader("Content-Security-Policy") or ""
        html = resp.read().decode("utf-8")
        assert "script-src 'self'" in csp
        assert "frame-ancestors 'none'" in csp

        m = re.search(r'<meta name="katopsis-token" content="([^"]+)"', html)
        assert m is not None
        token = m.group(1)

        conn.request(
            "POST",
            "/api/scan",
            body=json.dumps({"path": str(proj), "budget": "not-a-number"}),
            headers={"X-Katopsis-Token": token, "Content-Type": "application/json"},
        )
        scan_resp = conn.getresponse()
        payload = json.loads(scan_resp.read().decode("utf-8"))
        assert scan_resp.status == 400
        assert payload["ok"] is False
    finally:
        if fallback_srv is not None:
            fallback_srv.shutdown()
            fallback_srv.server_close()
        occupied.server_close()


def test_renderer_truncation_closes_open_fence() -> None:
    files = [
        FileRecord(
            rel_path=f"d_{i:02d}/" + ("x" * 700) + f"_{i:02d}.py",
            language="Python",
            size_bytes=100,
            loc=50,
        )
        for i in range(10)
    ]
    cmap = CodebaseMap(
        repo_name="huge",
        root_path="/tmp/huge",
        total_files=len(files),
        total_loc=500,
        budget_tokens=1000,
        detail_tier="hierarchical",
        git=GitContext(is_git_repo=False),
        stack=StackInfo(),
        files=files,
    )
    md = render_markdown(cmap)
    assert "Truncated to enforce 1,000-token budget" in md
    assert md.count("```") % 2 == 0
