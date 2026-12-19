from __future__ import annotations

from pathlib import Path

from katopsis.cli import main
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.extractors.base import mask_comments_and_strings
from katopsis.renderer import render_json, render_markdown


def _create_sample_repo(root: Path) -> None:
    (root / "AGENTS.md").write_text("# Human Rules\nDo not break APIs.\n", encoding="utf-8")
    (root / "package.json").write_text(
        '{"name": "demo", "dependencies": {"express": "^4.18.0"}, "scripts": {"test": "vitest"}}\n',
        encoding="utf-8",
    )
    (root / "src").mkdir()
    (root / "src" / "models.py").write_text(
        "class User:\n    def get_name(self) -> str:\n        return 'a'\n",
        encoding="utf-8",
    )
    (root / "src" / "main.py").write_text(
        "from models import User\n\n"
        "@app.get('/users')\n"
        "def list_users() -> list[User]:\n"
        "    return []\n",
        encoding="utf-8",
    )
    (root / "src" / "api.ts").write_text(
        "// export function fakeCommented() {}\n"
        "import { helper } from './helper';\n"
        "export interface Item { id: string }\n"
        "export function fetchItems(limit: number) { return helper(limit); }\n"
        "app.post('/items', fetchItems);\n",
        encoding="utf-8",
    )
    (root / "src" / "helper.ts").write_text(
        "export function helper(n: number) { return n; }\n",
        encoding="utf-8",
    )


def test_comment_and_string_masker_preserves_lines() -> None:
    src = "// export function fake() {}\nconst s = 'export class Fake {}';\nexport function real() {}\n"
    masked = mask_comments_and_strings(src)
    assert masked.count("\n") == src.count("\n")
    assert "fake" not in masked
    assert "Fake" not in masked
    assert "export function real()" in masked


def test_deterministic_polyglot_scan(tmp_path: Path) -> None:
    _create_sample_repo(tmp_path)

    cmap1 = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    cmap2 = scan_codebase(ScanConfig(root=tmp_path, include_git=False))

    md1, md2 = render_markdown(cmap1), render_markdown(cmap2)
    assert md1 == md2
    assert render_json(cmap1) == render_json(cmap2)

    assert "AGENTS.md" in cmap1.stack.instruction_files
    assert "Express" in cmap1.stack.frameworks
    assert any(r.path == "/users" and r.method == "GET" for r in cmap1.routes)
    assert any(r.path == "/items" and r.method == "POST" for r in cmap1.routes)
    assert "fakeCommented" not in md1
    assert ("src/api.ts", "src/helper.ts") in cmap1.dependency_edges


def test_budget_enforcement(tmp_path: Path) -> None:
    _create_sample_repo(tmp_path)
    for i in range(40):
        (tmp_path / "src" / f"mod_{i:02d}.py").write_text(
            "\n".join(f"def func_{i}_{j}(x: int) -> int:\n    return x\n" for j in range(10)),
            encoding="utf-8",
        )

    cmap = scan_codebase(ScanConfig(root=tmp_path, budget_tokens=1500, include_git=False))
    md = render_markdown(cmap)
    assert len(md) <= 1500 * 4 + 120


def test_cli_scan_and_check_drift(tmp_path: Path) -> None:
    _create_sample_repo(tmp_path)

    assert main(["scan", str(tmp_path), "--no-git"]) == 0
    map_file = tmp_path / "AI_CODEBASE_MAP.md"
    assert map_file.is_file()
    assert main(["check", str(tmp_path), "--no-git"]) == 0

    # Introduce drift
    (tmp_path / "src" / "extra.py").write_text("def added() -> None:\n    pass\n", encoding="utf-8")
    assert main(["check", str(tmp_path), "--no-git"]) == 1


def test_nextjs_routes_requirements_and_tree_compression(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text("fastapi>=0.110.0\n# comment\n", encoding="utf-8")
    route_dir = tmp_path / "app" / "api" / "(v1)" / "generate"
    route_dir.mkdir(parents=True)
    (route_dir / "route.ts").write_text(
        "// export async function DELETE() {}\n"
        "export async function POST(req: Request) { return new Response(); }\n",
        encoding="utf-8",
    )

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    md = render_markdown(cmap)

    assert "FastAPI" in cmap.stack.frameworks
    assert any(r.method == "POST" and r.path == "/api/generate" for r in cmap.routes)
    assert not any(r.method == "DELETE" for r in cmap.routes)
    assert "app/api/(v1)/generate/route.ts [routes]" in md
    assert "1 files" not in md
    assert "(POST)" not in md


def test_tsconfig_path_aliases_and_symbol_priority(tmp_path: Path) -> None:
    (tmp_path / "tsconfig.json").write_text(
        '{\n'
        '  // path alias with glob patterns that contain /* and */\n'
        '  "compilerOptions": { "paths": { "@/*": ["./*"] } },\n'
        '  "include": ["**/*.ts", "**/*.tsx"],\n'
        '}\n',
        encoding="utf-8",
    )
    (tmp_path / "lib").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "lib" / "core.ts").write_text("export function runCore() {}\n", encoding="utf-8")
    (tmp_path / "app" / "page.tsx").write_text(
        "import { runCore } from '@/lib/core';\nexport default function Page() { return runCore(); }\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "svc.py").write_text(
        "A_CONST = 1\nB_CONST = 2\ndef real_fn() -> int:\n    return 1\n",
        encoding="utf-8",
    )

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    md = render_markdown(cmap)

    assert ("app/page.tsx", "lib/core.ts") in cmap.dependency_edges
    assert md.index("def real_fn()") < md.index("A_CONST")


def test_php_psr4_and_worktrees_ignored(tmp_path: Path) -> None:
    ws = tmp_path / "production"
    (ws / "app" / "Models").mkdir(parents=True)
    (ws / "app" / "Http" / "Controllers").mkdir(parents=True)
    (ws / ".worktrees" / "dup" / "app").mkdir(parents=True)
    (ws / ".worktrees" / "dup" / "app" / "Fake.php").write_text("<?php class Fake {}", encoding="utf-8")
    (ws / "composer.json").write_text(
        '{"autoload": {"psr-4": {"App\\\\": "app/"}}}',
        encoding="utf-8",
    )
    (ws / "app" / "Models" / "Order.php").write_text("<?php\nclass Order {}\n", encoding="utf-8")
    (ws / "app" / "Http" / "Controllers" / "OrderController.php").write_text(
        "<?php\nuse App\\Models\\Order;\nclass OrderController {}\n",
        encoding="utf-8",
    )

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    assert all(".worktrees" not in f.rel_path for f in cmap.files)
    assert (
        "production/app/Http/Controllers/OrderController.php",
        "production/app/Models/Order.php",
    ) in cmap.dependency_edges
    assert ("production/app/Http", "production/app/Models", 1) in cmap.layer_edges


def test_dart_package_imports_and_top_level_symbols(tmp_path: Path) -> None:
    (tmp_path / "pubspec.yaml").write_text("name: demo_app\n", encoding="utf-8")
    (tmp_path / "lib" / "data").mkdir(parents=True)
    (tmp_path / "lib" / "data" / "providers.dart").write_text(
        "final dbProvider = Provider((ref) => Db());\n"
        "int calcTotal(int a, int b) => a + b;\n",
        encoding="utf-8",
    )
    (tmp_path / "lib" / "main.dart").write_text(
        "import 'package:demo_app/data/providers.dart';\nvoid main() {}\n",
        encoding="utf-8",
    )

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    assert ("lib/main.dart", "lib/data/providers.dart") in cmap.dependency_edges
    prov = next(f for f in cmap.files if f.rel_path == "lib/data/providers.dart")
    names = {s.name for s in prov.symbols}
    assert {"dbProvider", "calcTotal"}.issubset(names)

def test_python_routes_inside_functions_and_classes(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text(
        "def create_app():\n"
        "    app = Flask(__name__)\n"
        "\n"
        "    @app.route('/health', methods=['GET'])\n"
        "    def health():\n"
        "        return 'ok'\n"
        "\n"
        "    if ENABLE_ADMIN:\n"
        "        @app.post('/admin/reset')\n"
        "        def reset():\n"
        "            return 'done'\n"
        "    return app\n"
        "\n"
        "\n"
        "def register_routes(server):\n"
        "    @server.routes.post('/plugin/clear')\n"
        "    async def clear(request):\n"
        "        return None\n"
        "\n"
        "\n"
        "class ItemViews:\n"
        "    @router.get('/items/{item_id}')\n"
        "    def read_item(self, item_id: int):\n"
        "        return item_id\n",
        encoding="utf-8",
    )
    (tmp_path / "test_app.py").write_text(
        "from unittest.mock import patch\n"
        "\n"
        "class TestApp:\n"
        "    @patch('app.create_app', return_value=None)\n"
        "    def test_create(self, mocked):\n"
        "        pass\n",
        encoding="utf-8",
    )

    cmap = scan_codebase(ScanConfig(root=tmp_path, include_git=False))
    found = {(r.method, r.path, r.handler) for r in cmap.routes}

    assert ("GET", "/health", "health") in found
    assert ("POST", "/admin/reset", "reset") in found
    assert ("POST", "/plugin/clear", "clear") in found
    assert ("GET", "/items/{item_id}", "read_item") in found
    # unittest.mock's @patch("dotted.path") is not an HTTP PATCH route.
    assert not any(r.file == "test_app.py" for r in cmap.routes)
    assert len(cmap.routes) == 4

    # Nested handlers are routes, not new public symbols of the module.
    app_file = next(f for f in cmap.files if f.rel_path == "app.py")
    symbol_names = {s.name for s in app_file.symbols}
    assert symbol_names == {"create_app", "register_routes", "ItemViews"}
