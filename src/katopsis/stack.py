from __future__ import annotations

import contextlib
import json
import os
import posixpath
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any

from katopsis.discovery import is_auxiliary_path
from katopsis.models import DiscoveredFile, StackInfo

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]

INSTRUCTION_FILES: tuple[str, ...] = (
    "AGENTS.md",
    "AGENTS.override.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".cursorrules",
    ".windsurfrules",
    ".github/copilot-instructions.md",
    "CONVENTIONS.md",
    "ARCHITECTURE.md",
    "CONTRIBUTING.md",
    "DEVELOPMENT.md",
    "CODING_STANDARDS.md",
    "README.md",
)

NESTED_AGENT_RULE_FILENAMES: frozenset[str] = frozenset(
    {"AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "GEMINI.md"}
)

CODEX_DOC_MAX_BYTES = 32_768

MANIFEST_NAMES: frozenset[str] = frozenset(
    {
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        "setup.py",
        "Cargo.toml",
        "go.mod",
        "composer.json",
        "pubspec.yaml",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "Gemfile",
        "Makefile",
        "Dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
    }
)

JS_FRAMEWORK_MAP: dict[str, str] = {
    "next": "Next.js",
    "react": "React",
    "vue": "Vue",
    "nuxt": "Nuxt",
    "svelte": "Svelte",
    "@angular/core": "Angular",
    "express": "Express",
    "@nestjs/core": "NestJS",
    "fastify": "Fastify",
    "hono": "Hono",
    "electron": "Electron",
    "vite": "Vite",
    "tailwindcss": "Tailwind CSS",
    "prisma": "Prisma",
    "drizzle-orm": "Drizzle ORM",
}

PY_FRAMEWORK_MAP: dict[str, str] = {
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "starlette": "Starlette",
    "aiohttp": "aiohttp",
    "tornado": "Tornado",
    "sqlalchemy": "SQLAlchemy",
    "pydantic": "Pydantic",
    "celery": "Celery",
    "pytest": "pytest",
    "streamlit": "Streamlit",
    "typer": "Typer",
    "click": "Click",
}

RUST_FRAMEWORK_MAP: dict[str, str] = {
    "axum": "Axum",
    "actix-web": "Actix Web",
    "rocket": "Rocket",
    "tokio": "Tokio",
    "tauri": "Tauri",
    "serde": "Serde",
}

GO_FRAMEWORK_MAP: dict[str, str] = {
    "github.com/gin-gonic/gin": "Gin",
    "github.com/gofiber/fiber": "Fiber",
    "github.com/labstack/echo": "Echo",
    "github.com/go-chi/chi": "Chi",
}

PHP_FRAMEWORK_MAP: dict[str, str] = {
    "laravel/framework": "Laravel",
    "symfony/framework-bundle": "Symfony",
    "slim/slim": "Slim",
}


def _strip_toml_comment(line: str) -> str:
    """Strip inline # comment outside single- or double-quoted strings."""
    quote = ""
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if quote:
            if ch == "\\" and quote == '"' and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = ""
        else:
            if ch in ('"', "'"):
                quote = ch
            elif ch == "#":
                return line[:i]
        i += 1
    return line


def _parse_toml_minimal(text: str) -> dict[str, Any]:
    """Minimal deterministic TOML reader for Python 3.10 fallback."""
    if tomllib is not None:
        with contextlib.suppress(ValueError, TypeError):
            return tomllib.loads(text)

    data: dict[str, Any] = {}
    current_section: dict[str, Any] = data
    lines = text.splitlines()
    idx = 0
    while idx < len(lines):
        line = _strip_toml_comment(lines[idx]).strip()
        idx += 1
        if not line:
            continue
        if line.startswith("[") and line.endswith("]") and not line.startswith("[["):
            section_path = [p.strip().strip('"').strip("'") for p in line[1:-1].split(".")]
            target = data
            for part in section_path:
                nxt = target.setdefault(part, {})
                if not isinstance(nxt, dict):
                    nxt = {}
                    target[part] = nxt
                target = nxt
            current_section = target
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            key = k.strip().strip('"').strip("'")
            val = v.strip()
            if val.startswith("[") and not val.endswith("]"):
                parts = [val]
                while idx < len(lines) and not parts[-1].endswith("]"):
                    nxt_line = _strip_toml_comment(lines[idx]).strip()
                    idx += 1
                    if nxt_line:
                        parts.append(nxt_line)
                val = " ".join(parts)
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                current_section[key] = val[1:-1]
            elif val.startswith("[") and val.endswith("]"):
                items = re.findall(r'["\']([^"\']+)["\']', val)
                current_section[key] = items
            else:
                current_section[key] = val
    return data


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _detect_js_package_manager(
    pkg_dir: Path,
    repo_root: Path | None,
    data: dict[str, Any],
) -> str:
    """Detect JS/TS package manager from lockfiles (package dir, then repo root)."""
    dirs = [pkg_dir]
    if repo_root is not None and repo_root != pkg_dir:
        dirs.append(repo_root)
    for d in dirs:
        if (d / "pnpm-lock.yaml").is_file():
            return "pnpm"
        if (d / "yarn.lock").is_file():
            return "yarn"
        if (d / "bun.lock").is_file() or (d / "bun.lockb").is_file():
            return "bun"
        if (d / "package-lock.json").is_file():
            return "npm"
    pm_field = str(data.get("packageManager") or "").strip().lower()
    for pm in ("pnpm", "yarn", "bun"):
        if pm_field.startswith(f"{pm}@"):
            return pm
    return "npm"


def _format_js_script_cmd(pm: str, name: str) -> str:
    if pm == "pnpm":
        return "pnpm test" if name == "test" else f"pnpm run {name}"
    if pm == "yarn":
        return f"yarn {name}"
    if pm == "bun":
        return f"bun run {name}"
    return f"npm run {name}"


def _parse_package_json(
    path: Path,
    frameworks: set[str],
    workspaces: set[str],
    commands: dict[str, str],
    repo_root: Path | None = None,
) -> None:
    try:
        data = json.loads(_read_text(path))
    except json.JSONDecodeError:
        return
    if not isinstance(data, dict):
        return

    deps: dict[str, Any] = {}
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        section = data.get(key)
        if isinstance(section, dict):
            deps.update(section)

    for pkg, label in JS_FRAMEWORK_MAP.items():
        if pkg in deps:
            frameworks.add(label)

    ws = data.get("workspaces")
    if isinstance(ws, list):
        for item in ws:
            if isinstance(item, str):
                workspaces.add(item)
    elif isinstance(ws, dict) and isinstance(ws.get("packages"), list):
        for item in ws["packages"]:
            if isinstance(item, str):
                workspaces.add(item)

    pm = _detect_js_package_manager(path.parent, repo_root, data)
    scripts = data.get("scripts")
    if isinstance(scripts, dict):
        for name in ("dev", "start", "build", "test", "lint", "typecheck", "format"):
            if name in scripts:
                desc = str(scripts[name])
                if name == "test" and "error: no test specified" in desc.lower():
                    continue
                commands.setdefault(_format_js_script_cmd(pm, name), desc)


def _parse_requirements_txt(path: Path, frameworks: set[str]) -> None:
    raw = _read_text(path)
    for line in raw.splitlines():
        cleaned = line.split("#", 1)[0].strip().lower()
        if not cleaned or cleaned.startswith(("-", "git+", "http://", "https://")):
            continue
        pkg = re.split(r"[\s\[=<>!~;@]", cleaned, maxsplit=1)[0]
        if pkg in PY_FRAMEWORK_MAP:
            frameworks.add(PY_FRAMEWORK_MAP[pkg])


def _parse_pyproject(path: Path, frameworks: set[str], commands: dict[str, str]) -> None:
    raw = _read_text(path)
    data = _parse_toml_minimal(raw)
    lower_raw = raw.lower()
    for pkg, label in PY_FRAMEWORK_MAP.items():
        if re.search(rf'["\']{re.escape(pkg)}(?:\[|[>=<!~;,"\'\s]|$)', lower_raw):
            frameworks.add(label)

    project = data.get("project")
    if isinstance(project, dict):
        scripts = project.get("scripts")
        if isinstance(scripts, dict):
            for cmd, entry in sorted(scripts.items()):
                commands[cmd] = f"python entry ({entry})"

    tool = data.get("tool")
    if isinstance(tool, dict):
        if "pytest" in tool:
            commands.setdefault("pytest", "Run Python test suite")
        if "ruff" in tool:
            commands.setdefault("ruff check .", "Run Ruff linter")


def _parse_cargo_toml(path: Path, frameworks: set[str], workspaces: set[str], commands: dict[str, str]) -> None:
    raw = _read_text(path)
    data = _parse_toml_minimal(raw)
    for crate, label in RUST_FRAMEWORK_MAP.items():
        if re.search(rf"^\s*{re.escape(crate)}\s*=", raw, re.MULTILINE):
            frameworks.add(label)
    ws = data.get("workspace")
    if isinstance(ws, dict) and isinstance(ws.get("members"), list):
        for m in ws["members"]:
            if isinstance(m, str):
                workspaces.add(m)
    commands.setdefault("cargo build", "Build Rust project")
    commands.setdefault("cargo test", "Run Rust tests")


def _parse_go_mod(path: Path, frameworks: set[str], commands: dict[str, str]) -> None:
    raw = _read_text(path)
    for mod, label in GO_FRAMEWORK_MAP.items():
        if mod in raw:
            frameworks.add(label)
    commands.setdefault("go test ./...", "Run Go tests")
    commands.setdefault("go build ./...", "Build Go packages")


def _parse_composer_json(path: Path, frameworks: set[str], commands: dict[str, str]) -> None:
    try:
        data = json.loads(_read_text(path))
    except json.JSONDecodeError:
        return
    if not isinstance(data, dict):
        return
    all_deps: dict[str, Any] = {}
    for section_key in ("require", "require-dev"):
        section = data.get(section_key, {})
        if isinstance(section, dict):
            all_deps.update(section)
    for pkg, label in PHP_FRAMEWORK_MAP.items():
        if pkg in all_deps:
            frameworks.add(label)
    scripts = data.get("scripts", {})
    if isinstance(scripts, dict):
        for k in ("test", "lint", "dev", "build"):
            if k in scripts:
                val = scripts[k]
                if isinstance(val, list):
                    desc = " && ".join(
                        item.strip() for item in val if isinstance(item, str) and item.strip()
                    )
                else:
                    desc = str(val).strip()
                if desc:
                    commands.setdefault(f"composer {k}", desc)

    if "composer test" not in commands:
        pkg_dir = path.parent
        has_artisan = (pkg_dir / "artisan").is_file()
        has_phpunit_xml = (pkg_dir / "phpunit.xml").is_file() or (pkg_dir / "phpunit.xml.dist").is_file()
        has_tests_dir = (pkg_dir / "tests").is_dir()
        has_pest = "pestphp/pest" in all_deps
        has_phpunit = "phpunit/phpunit" in all_deps
        if has_artisan and (has_pest or has_phpunit or has_phpunit_xml or has_tests_dir):
            commands.setdefault("php artisan test", "Run Laravel test suite")
        elif has_pest:
            commands.setdefault("./vendor/bin/pest", "Run Pest test suite")
        elif has_phpunit_xml or has_phpunit:
            commands.setdefault("./vendor/bin/phpunit", "Run PHPUnit test suite")


def _parse_pubspec_yaml(path: Path, frameworks: set[str], commands: dict[str, str]) -> None:
    raw = _read_text(path)
    if re.search(r"^\s*flutter\s*:", raw, re.MULTILINE):
        frameworks.add("Flutter")
        commands.setdefault("flutter test", "Run Flutter tests")
        commands.setdefault("flutter build", "Build Flutter app")
    else:
        commands.setdefault("dart test", "Run Dart tests")


def _parse_makefile(path: Path, commands: dict[str, str]) -> None:
    raw = _read_text(path)
    targets = re.findall(r"^([a-zA-Z0-9_-]+)\s*:(?!=)", raw, re.MULTILINE)
    interesting = {"dev", "run", "build", "test", "lint", "fmt", "format", "check", "clean", "all"}
    for t in targets:
        if t in interesting:
            commands.setdefault(f"make {t}", f"Makefile target '{t}'")


def _parse_pom_xml(path: Path, frameworks: set[str], commands: dict[str, str]) -> None:
    try:
        tree = ET.parse(path)
        text = ET.tostring(tree.getroot(), encoding="unicode")
        if "spring-boot" in text:
            frameworks.add("Spring Boot")
        commands.setdefault("mvn test", "Run Maven tests")
    except (ET.ParseError, OSError):
        return


_CI_CMD_RE = re.compile(
    r"^(?:"
    r"(?:(?:[A-Za-z]:)?[\w./\\-]+[/\\])?(?:python3?(?:\.exe)?|py(?:\.exe)?)\s+(?:-(?!m\b)[A-Za-z0-9_]+(?:\s+[^-\s]+)?\s+)*-m\s+(?:pytest|unittest|ruff|mypy|flake8)\b"
    r"|pytest\b"
    r"|ruff\s+check\b"
    r"|mypy\b"
    r"|npm\s+(?:test|run\s+(?:test|lint|build|typecheck))\b"
    r"|pnpm\s+(?:test|run\s+(?:test|lint|build|typecheck))\b"
    r"|yarn\s+(?:test|lint|build|typecheck)\b"
    r"|bun\s+(?:test|run\s+(?:test|lint|build|typecheck))\b"
    r"|(?:npx\s+)?(?:vitest|jest)\b"
    r"|php\s+artisan\s+test\b"
    r"|(?:\./)?vendor/bin/(?:pest|phpunit)\b"
    r"|composer\s+(?:run-script\s+)?test\b"
    r"|cargo\s+(?:test|clippy|build)\b"
    r"|go\s+(?:test|vet|build)\b"
    r"|dotnet\s+(?:test|build)\b"
    r"|mvn\s+test\b"
    r")"
)


def _parse_github_workflow(path: Path, commands: dict[str, str]) -> None:
    """Extract verified test/lint/build commands from GitHub Actions workflow files."""
    raw = _read_text(path)
    if not raw:
        return
    candidates: list[tuple[str, str]] = []
    lines = raw.splitlines()
    step_wd = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        if re.match(r"^\s*-\s+", line):
            step_wd = ""
        m_wd = re.match(r"^\s*(?:-\s+)?working-directory\s*:\s*(.+)$", line)
        if m_wd:
            step_wd = m_wd.group(1).strip().strip("'\"")
        m = re.match(r"^(\s*)(?:-\s+)?run\s*:\s*(.*)$", line)
        if m:
            base_indent = len(m.group(1))
            rest = m.group(2).strip()
            if rest in {"|", "|-", "|+", ">", ">-", ">+"}:
                i += 1
                while i < len(lines):
                    sub = lines[i]
                    if sub.strip() and (len(sub) - len(sub.lstrip(" "))) <= base_indent:
                        break
                    candidates.append((sub.strip(), step_wd))
                    i += 1
                continue
            if rest:
                candidates.append((rest, step_wd))
        i += 1

    added = 0
    for cand, wd in candidates:
        if added >= 5 or "${{" in cand:
            continue
        cleaned = cand.split(" #", 1)[0].strip()
        if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
            cleaned = cleaned[1:-1].strip()
        label = f"CI workflow ({path.name}, dir: {wd})" if wd else f"CI workflow ({path.name})"
        for part in re.split(r"\s*(?:&&|\|\||;)\s*", cleaned):
            cmd = part.strip()
            if cmd and len(cmd) <= 120 and _CI_CMD_RE.match(cmd):
                commands.setdefault(cmd, label)
                added += 1
                if added >= 5:
                    break


def detect_stack(root: Path, files: list[DiscoveredFile]) -> StackInfo:
    """Detect languages, frameworks, workspaces, verified commands, and human instruction files."""
    root = root.resolve()

    lang_loc: Counter[str] = Counter()
    manifests: list[str] = []
    instruction_files: list[str] = []
    frameworks: set[str] = set()
    workspaces: set[str] = set()
    commands: dict[str, str] = {}

    file_set = {f.rel_path for f in files}
    size_by_rel = {f.rel_path: f.size_bytes for f in files}
    for inst in INSTRUCTION_FILES:
        if inst in file_set or (root / inst).is_file():
            instruction_files.append(inst)
            if inst not in size_by_rel:
                with contextlib.suppress(OSError):
                    size_by_rel[inst] = (root / inst).stat().st_size

    _test_dir_names = {"test", "tests", "__tests__", "spec", "specs", "e2e", "fixtures"}
    nested_instruction_files: list[str] = sorted(
        {
            f.rel_path
            for f in files
            if "/" in f.rel_path
            and posixpath.basename(f.rel_path) in NESTED_AGENT_RULE_FILENAMES
            and not f.is_test
            and not is_auxiliary_path(f.rel_path)
            and not (set(f.rel_path.lower().split("/")[:-1]) & _test_dir_names)
        }
    )

    # Codex project_doc_max_bytes (32 KiB) applies strictly to the root-to-dir chain
    # of AGENTS.override.md / AGENTS.md (one active file per dir; override wins).
    codex_active_by_dir: dict[str, tuple[str, int]] = {}
    codex_candidates = [
        p
        for p in (*instruction_files, *nested_instruction_files)
        if posixpath.basename(p) in {"AGENTS.md", "AGENTS.override.md"}
    ]
    for rel_path in codex_candidates:
        dir_rel = posixpath.dirname(rel_path)
        name = posixpath.basename(rel_path)
        size = size_by_rel.get(rel_path, 0)
        existing = codex_active_by_dir.get(dir_rel)
        if existing is None or (
            name == "AGENTS.override.md" and posixpath.basename(existing[0]) != "AGENTS.override.md"
        ):
            codex_active_by_dir[dir_rel] = (rel_path, size)

    codex_doc_chain_warnings: list[tuple[str, int]] = []
    for dir_rel, (active_path, active_size) in codex_active_by_dir.items():
        chain_bytes = active_size
        if dir_rel:
            parts = dir_rel.split("/")
            for depth in range(len(parts)):
                ancestor_dir = "/".join(parts[:depth])
                anc = codex_active_by_dir.get(ancestor_dir)
                if anc is not None:
                    chain_bytes += anc[1]
        if chain_bytes > CODEX_DOC_MAX_BYTES:
            codex_doc_chain_warnings.append((active_path, chain_bytes))
    codex_doc_chain_warnings.sort(key=lambda item: (-item[1], item[0]))

    for f in files:
        if f.language != "Other" and not f.is_config and f.language != "Markdown":
            lang_loc[f.language] += max(f.loc, 1)
        name = os.path.basename(f.rel_path)
        if name in MANIFEST_NAMES or name.endswith(".csproj"):
            manifests.append(f.rel_path)
            # Only parse root-level or top-level workspace manifests for commands
            depth = f.rel_path.count("/")
            full = Path(f.abs_path)
            if name == "package.json" and depth <= 1:
                _parse_package_json(full, frameworks, workspaces, commands, repo_root=root)
                if depth == 1:
                    workspaces.add(os.path.dirname(f.rel_path))
            elif name == "pyproject.toml" and depth <= 1:
                _parse_pyproject(full, frameworks, commands)
                if depth == 1:
                    workspaces.add(os.path.dirname(f.rel_path))
            elif name == "requirements.txt" and depth <= 2:
                _parse_requirements_txt(full, frameworks)
            elif name == "Cargo.toml" and depth <= 1:
                _parse_cargo_toml(full, frameworks, workspaces, commands)
            elif name == "go.mod" and depth <= 1:
                _parse_go_mod(full, frameworks, commands)
            elif name == "composer.json" and depth <= 1:
                _parse_composer_json(full, frameworks, commands)
            elif name == "pubspec.yaml" and depth <= 1:
                _parse_pubspec_yaml(full, frameworks, commands)
            elif name == "Makefile" and depth == 0:
                _parse_makefile(full, commands)
            elif name == "pom.xml" and depth <= 1:
                _parse_pom_xml(full, frameworks, commands)
            elif name == "Dockerfile" and depth == 0:
                frameworks.add("Docker")
            elif name.endswith(".csproj") and depth <= 1:
                frameworks.add(".NET")
                commands.setdefault("dotnet test", "Run .NET tests")
        elif f.rel_path.startswith(".github/workflows/") and name.endswith((".yml", ".yaml")):
            _parse_github_workflow(Path(f.abs_path), commands)
        elif name in {"pytest.ini", "tox.ini"} and f.rel_path.count("/") <= 1 or (
            name == "setup.cfg"
            and f.rel_path.count("/") <= 1
            and "[tool:pytest]" in _read_text(Path(f.abs_path))
        ):
            commands.setdefault("pytest", "Run Python test suite")

    if (
        ((root / "phpunit.xml").is_file() or (root / "phpunit.xml.dist").is_file())
        and not any(
            k in commands
            for k in ("composer test", "php artisan test", "./vendor/bin/pest", "./vendor/bin/phpunit")
        )
    ):
        if (root / "artisan").is_file():
            commands.setdefault("php artisan test", "Run Laravel test suite")
        else:
            commands.setdefault("./vendor/bin/phpunit", "Run PHPUnit test suite")

    total_code_loc = sum(lang_loc.values()) or 1
    languages = [
        (lang, loc, round((loc / total_code_loc) * 100.0, 1))
        for lang, loc in sorted(lang_loc.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    return StackInfo(
        languages=languages,
        frameworks=sorted(frameworks),
        workspaces=sorted(workspaces),
        commands=dict(sorted(commands.items())),
        manifests=sorted(manifests),
        instruction_files=sorted(set(instruction_files)),
        nested_instruction_files=nested_instruction_files,
        codex_doc_chain_warnings=codex_doc_chain_warnings,
    )