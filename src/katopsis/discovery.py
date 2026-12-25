from __future__ import annotations

import fnmatch
import os
import stat
import subprocess
from pathlib import Path

from katopsis.models import DiscoveredFile

IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".pytest_cache",
        ".pytest_tmp",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        "out",
        "target",
        ".next",
        ".nuxt",
        ".svelte-kit",
        ".turbo",
        ".cache",
        ".gradle",
        ".idea",
        ".vscode",
        "coverage",
        "htmlcov",
        "vendor",
        "Pods",
        ".dart_tool",
        "bin",
        "obj",
        ".worktrees",
        ".worktree",
        "worktrees",
        ".build",
        ".output",
        ".vercel",
        ".netlify",
        ".expo",
        ".terraform",
        ".tmp",
        "tmp",
        "__generated__",
        "third_party",
        "3rdparty",
        ".vite",
        ".parcel-cache",
        "storybook-static",
        ".astro",
    }
)

_IGNORED_REL_PREFIXES: tuple[str, ...] = (
    "bootstrap/cache/",
    "storage/framework/",
    "storage/logs/",
    "storage/debugbar/",
)


def _is_ignored_rel_prefix(rel_path: str, *, has_laravel_artisan: bool = False) -> bool:
    """Return True for path-scoped framework clutter without ignoring generic names."""
    norm = rel_path.replace("\\", "/").lstrip("./")
    if has_laravel_artisan and (norm == "storage" or norm.startswith("storage/")):
        return True
    with_slash = norm if norm.endswith("/") else f"{norm}/"
    return any(with_slash.startswith(p) or f"/{p}" in with_slash for p in _IGNORED_REL_PREFIXES)

IGNORED_FILES: frozenset[str] = frozenset(
    {
        "AI_CODEBASE_MAP.md",
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lockb",
        "bun.lock",
        "Cargo.lock",
        "poetry.lock",
        "uv.lock",
        "Pipfile.lock",
        "composer.lock",
        "Gemfile.lock",
        "pubspec.lock",
        "go.sum",
        "flake.lock",
        ".DS_Store",
        "Thumbs.db",
        "_ide_helper.php",
        "_ide_helper_models.php",
        ".phpstorm.meta.php",
        "next-env.d.ts",
        "auto-imports.d.ts",
        "components.d.ts",
    }
)

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".svg", ".psd",
        ".mp4", ".mov", ".avi", ".mkv", ".webm", ".mp3", ".wav", ".ogg", ".flac",
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
        ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
        ".woff", ".woff2", ".ttf", ".otf", ".eot",
        ".exe", ".dll", ".so", ".dylib", ".bin", ".o", ".a", ".pyc", ".pyo",
        ".class", ".jar", ".war", ".wasm", ".sqlite", ".db", ".sqlite3",
        ".apk", ".ipa", ".aab",
    }
)

EXT_TO_LANGUAGE: dict[str, str] = {
    ".py": "Python",
    ".pyi": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".mts": "TypeScript",
    ".cts": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".cs": "C#",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
    ".hh": "C++",
    ".c": "C",
    ".h": "C/C++",
    ".php": "PHP",
    ".rb": "Ruby",
    ".swift": "Swift",
    ".dart": "Dart",
    ".scala": "Scala",
    ".lua": "Lua",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".ps1": "PowerShell",
    ".sql": "SQL",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".sass": "SCSS",
    ".less": "CSS",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".json": "JSON",
    ".toml": "TOML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".xml": "XML",
    ".md": "Markdown",
    ".mdx": "Markdown",
    ".graphql": "GraphQL",
    ".gql": "GraphQL",
    ".proto": "Protobuf",
    ".prisma": "Prisma",
    ".tf": "Terraform",
}

FILENAME_TO_LANGUAGE: dict[str, str] = {
    "Dockerfile": "Dockerfile",
    "Makefile": "Makefile",
    "GNUmakefile": "Makefile",
    "Justfile": "Justfile",
    "CMakeLists.txt": "CMake",
    "Jenkinsfile": "Groovy",
}

CONFIG_EXTENSIONS: frozenset[str] = frozenset({".json", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".xml"})
ENTRYPOINT_BASENAMES: frozenset[str] = frozenset(
    {
        "main.py", "app.py", "server.py", "cli.py", "manage.py", "wsgi.py", "asgi.py", "__main__.py",
        "index.ts", "index.tsx", "main.ts", "main.tsx", "app.ts", "app.tsx", "server.ts",
        "index.js", "main.js", "app.js", "server.js",
        "main.go", "main.rs", "lib.rs", "main.dart", "Program.cs", "Main.java", "Application.java",
        "index.php", "artisan",
        "layout.tsx", "page.tsx",
    }
)


def _inspect_file(path: Path) -> tuple[bool, int, str | None]:
    """Return (is_binary, loc, decoded_text) in a single file read."""
    try:
        data = path.read_bytes()
    except OSError:
        return True, 0, None
    if not data:
        return False, 0, ""
    if b"\x00" in data[:8192]:
        return True, 0, None
    loc = data.count(b"\n") + (0 if data.endswith(b"\n") else 1)
    return False, loc, data.decode("utf-8", errors="replace")


def _detect_language(rel_path: str) -> str:
    name = os.path.basename(rel_path)
    if name in FILENAME_TO_LANGUAGE:
        return FILENAME_TO_LANGUAGE[name]
    if name.startswith("Dockerfile."):
        return "Dockerfile"
    ext = os.path.splitext(name)[1].lower()
    return EXT_TO_LANGUAGE.get(ext, "Other")


_ALLOWED_ENV_TEMPLATES: frozenset[str] = frozenset(
    {".env.example", ".env.sample", ".env.template"}
)


def _is_secret_env_file(name: str) -> bool:
    lower = name.lower()
    if lower == ".env":
        return True
    return lower.startswith(".env.") and lower not in _ALLOWED_ENV_TEMPLATES


_GENERATED_SUFFIXES: tuple[str, ...] = (
    ".pb.go",
    "_pb2.py",
    "_pb2_grpc.py",
    ".g.dart",
    ".freezed.dart",
    ".generated.ts",
    ".generated.js",
    ".gen.go",
    ".designer.cs",
    ".g.cs",
)
_GENERATED_HEADER_MARKERS: tuple[str, ...] = (
    "@generated",
    "code generated by",
    "auto-generated",
    "do not edit",
)


def _is_generated_file(name: str, content: str | None) -> bool:
    """Detect generated source files via filename suffixes or leading header comments."""
    if name.lower().endswith(_GENERATED_SUFFIXES):
        return True
    if not content:
        return False
    seen = 0
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        seen += 1
        if seen > 5:
            break
        if line.startswith(("//", "#", "/*", "*", "--", "<!--")):
            lower = line.lower()
            if any(marker in lower for marker in _GENERATED_HEADER_MARKERS):
                return True
    return False


def _is_minified(name: str) -> bool:
    return name.lower().endswith(
        (".min.js", ".min.mjs", ".min.cjs", ".min.css", ".bundle.js", ".chunk.js", ".map")
    )


DOC_EXTENSIONS: frozenset[str] = frozenset({".md", ".mdx", ".rst", ".txt", ".adoc"})
_DOC_EXTENSIONS = DOC_EXTENSIONS

AUXILIARY_DIRS: frozenset[str] = frozenset(
    {
        "docs",
        "doc",
        "documentation",
        "docs_src",
        "examples",
        "example",
        "samples",
        "sample",
        "tutorials",
        "tutorial",
        "demos",
        "demo",
        "benchmarks",
        "benchmark",
        "proof",
        "proofs",
        ".agents",
        ".agent",
        ".claude",
        ".cursor",
        ".codex",
    }
)


def is_auxiliary_path(rel_path: str) -> bool:
    """Return True for docs, tutorials, examples, benchmarks, and proof scripts."""
    parts = rel_path.lower().split("/")
    if any(p in AUXILIARY_DIRS for p in parts[:-1]):
        return True
    stem = os.path.splitext(parts[-1])[0]
    return stem.startswith("proof_") or stem.endswith("_proof")


def _is_test_path(rel_path: str) -> bool:
    orig_name = os.path.basename(rel_path)
    lower = rel_path.lower()
    parts = lower.split("/")
    name = parts[-1]
    if os.path.splitext(name)[1] in _DOC_EXTENSIONS:
        return False
    if any(p in {"test", "tests", "__tests__", "spec", "specs", "e2e"} for p in parts[:-1]):
        return True
    return (
        name.startswith("test_")
        or name.endswith(("_test.py", "_test.go"))
        or orig_name.endswith(("Test.java", "Tests.java", "Test.cs", "Tests.cs", "Test.php"))
        or ".test." in name
        or ".spec." in name
    )


def _classify_role(rel_path: str, is_test: bool, is_config: bool, is_entrypoint: bool) -> str:
    if is_entrypoint:
        return "entrypoint"
    if is_test:
        return "test"
    lower = rel_path.lower()
    parts = set(lower.split("/")[:-1])
    if parts & {"routes", "router", "routers", "controllers", "endpoints", "api"}:
        return "routes"
    if parts & {"models", "schemas", "entities", "domain"}:
        return "models"
    if parts & {"services", "usecases", "core", "engine"}:
        return "core"
    if parts & {"ui", "components", "views", "pages", "screens", "templates"}:
        return "ui"
    if parts & {"docs", "documentation"} or lower.endswith(".md"):
        return "docs"
    if is_config:
        return "config"
    return ""


def _git_ls_files(root: Path) -> list[str] | None:
    if not (root / ".git").exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=str(root),
            capture_output=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            return None
        raw = proc.stdout.decode("utf-8", errors="replace")
        paths = [p.replace("\\", "/") for p in raw.split("\x00") if p]
        return paths
    except (OSError, subprocess.SubprocessError):
        return None


def _load_root_gitignore(root: Path) -> list[str]:
    gi = root / ".gitignore"
    if not gi.is_file():
        return []
    patterns: list[str] = []
    try:
        for line in gi.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "!")):
                continue
            patterns.append(stripped.rstrip("/"))
    except OSError:
        return []
    return patterns


def _matches_gitignore(rel_path: str, patterns: list[str]) -> bool:
    name = os.path.basename(rel_path)
    parts = rel_path.split("/")
    for pat in patterns:
        if "/" in pat:
            if fnmatch.fnmatch(rel_path, pat.lstrip("/")):
                return True
        else:
            if fnmatch.fnmatch(name, pat) or any(fnmatch.fnmatch(p, pat) for p in parts):
                return True
    return False


def _walk_fallback(root: Path) -> list[str]:
    root_patterns = _load_root_gitignore(root)
    has_laravel_artisan = (root / "artisan").is_file()
    results: list[str] = []

    def _scan(current: Path, rel_prefix: str, active_patterns: list[str]) -> None:
        # Delegate nested git repositories directly to git ls-files
        if rel_prefix and (current / ".git").exists():
            nested = _git_ls_files(current)
            if nested is not None:
                for p in nested:
                    results.append(f"{rel_prefix}/{p}")
                return

        patterns = active_patterns
        if rel_prefix and (current / ".gitignore").is_file():
            local_pats = _load_root_gitignore(current)
            if local_pats:
                patterns = [*active_patterns, *local_pats]

        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
            if entry.is_dir(follow_symlinks=False):
                if (
                    entry.name in IGNORED_DIRS
                    or _is_ignored_rel_prefix(rel, has_laravel_artisan=has_laravel_artisan)
                    or _matches_gitignore(rel, patterns)
                ):
                    continue
                _scan(Path(entry.path), rel, patterns)
            elif entry.is_file(follow_symlinks=False):
                if _matches_gitignore(rel, patterns):
                    continue
                results.append(rel)

    _scan(root, "", root_patterns)
    return results


_KATOPSIS_HEADER_PREFIX = "<!-- AUTO-GENERATED by katopsis"


def _is_katopsis_generated_md(path: Path, content: str | None) -> bool:
    """Return True if a markdown file starts with Katopsis's auto-generated marker."""
    if content is not None:
        first_line = content.lstrip("\ufeff").split("\n", 1)[0].strip()
        return first_line.startswith(_KATOPSIS_HEADER_PREFIX)
    try:
        with path.open("rb") as fh:
            head = fh.read(96).decode("utf-8", errors="replace")
    except OSError:
        return False
    first_line = head.lstrip("\ufeff").split("\n", 1)[0].strip()
    return first_line.startswith(_KATOPSIS_HEADER_PREFIX)


def discover_files_detailed(
    root: Path,
    max_file_size: int = 512_000,
    extra_ignores: set[str] | None = None,
    cache_entries: dict[str, dict] | None = None,
    exclude_rel_paths: set[str] | None = None,
) -> tuple[list[DiscoveredFile], list[str]]:
    """Deterministically discover source/config files and record filtered/omitted files."""
    root = root.resolve()
    raw_paths = _git_ls_files(root)
    if raw_paths is None:
        raw_paths = _walk_fallback(root)

    extra = extra_ignores or set()
    excluded = {p.replace("\\", "/").lstrip("./") for p in (exclude_rel_paths or set()) if p}
    has_laravel_artisan = (root / "artisan").is_file()
    discovered: list[DiscoveredFile] = []
    omitted: list[str] = []

    for rel_path in sorted(set(raw_paths)):
        parts = rel_path.split("/")
        if any(p in IGNORED_DIRS for p in parts[:-1]):
            continue
        if _is_ignored_rel_prefix(rel_path, has_laravel_artisan=has_laravel_artisan):
            continue
        if rel_path in excluded:
            continue
        name = parts[-1]
        if _is_secret_env_file(name):
            continue
        if name in IGNORED_FILES or _is_minified(name):
            if name != "AI_CODEBASE_MAP.md":
                omitted.append(rel_path)
            continue
        if any(fnmatch.fnmatch(rel_path, pat) or fnmatch.fnmatch(name, pat) for pat in extra):
            omitted.append(rel_path)
            continue

        ext = os.path.splitext(name)[1].lower()
        if ext in BINARY_EXTENSIONS:
            continue

        abs_path = root / rel_path
        try:
            st = os.stat(abs_path)
            if not stat.S_ISREG(st.st_mode):
                continue
            size_bytes = st.st_size
            mtime_ns = st.st_mtime_ns
        except OSError:
            continue
        if size_bytes > max_file_size:
            omitted.append(rel_path)
            continue

        cached = cache_entries.get(rel_path) if cache_entries else None
        if (
            isinstance(cached, dict)
            and cached.get("size") == size_bytes
            and cached.get("mtime_ns") == mtime_ns
            and isinstance(cached.get("loc"), int)
            and isinstance(cached.get("symbols"), list)
            and isinstance(cached.get("imports"), list)
            and isinstance(cached.get("routes"), list)
        ):
            loc = int(cached["loc"])
            content: str | None = None
            if ext in {".md", ".mdx"} and _is_katopsis_generated_md(abs_path, None):
                continue
            is_generated = bool(cached.get("is_generated", False)) or name.lower().endswith(
                _GENERATED_SUFFIXES
            )
        else:
            is_bin, loc, content = _inspect_file(abs_path)
            if is_bin:
                continue
            if ext in {".md", ".mdx"} and _is_katopsis_generated_md(abs_path, content):
                continue
            is_generated = _is_generated_file(name, content)

        language = _detect_language(rel_path)
        is_test = _is_test_path(rel_path)
        is_config = ext in CONFIG_EXTENSIONS or name in {"Dockerfile", "Makefile", ".env.example"}
        is_entrypoint = (not is_test) and (
            name in ENTRYPOINT_BASENAMES
            or rel_path in {"src/main.py", "src/index.ts", "src/index.js", "cmd/main.go"}
        )
        role = _classify_role(rel_path, is_test, is_config, is_entrypoint)

        discovered.append(
            DiscoveredFile(
                rel_path=rel_path,
                abs_path=str(abs_path),
                language=language,
                size_bytes=size_bytes,
                loc=loc,
                is_test=is_test,
                is_config=is_config,
                is_entrypoint=is_entrypoint,
                is_generated=is_generated,
                role=role,
                mtime_ns=mtime_ns,
                content=content,
            )
        )

    return discovered, omitted


def discover_files(
    root: Path,
    max_file_size: int = 512_000,
    extra_ignores: set[str] | None = None,
) -> list[DiscoveredFile]:
    """Deterministically discover relevant source/config files in a repository."""
    discovered, _ = discover_files_detailed(
        root,
        max_file_size=max_file_size,
        extra_ignores=extra_ignores,
    )
    return discovered