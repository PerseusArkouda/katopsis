from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class SymbolInfo:
    name: str
    kind: str  # function, class, method, interface, struct, enum, trait, type, const
    signature: str
    line: int
    exported: bool = True


@dataclass(frozen=True)
class RouteInfo:
    method: str
    path: str
    file: str
    line: int
    handler: str = ""


@dataclass
class DiscoveredFile:
    rel_path: str  # Always POSIX ('/')
    abs_path: str
    language: str
    size_bytes: int
    loc: int
    is_test: bool = False
    is_config: bool = False
    is_entrypoint: bool = False
    role: str = ""


@dataclass
class FileRecord:
    rel_path: str
    language: str
    size_bytes: int
    loc: int
    is_test: bool = False
    is_config: bool = False
    is_entrypoint: bool = False
    role: str = ""
    symbols: list[SymbolInfo] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    routes: list[RouteInfo] = field(default_factory=list)
    in_degree: int = 0
    out_degree: int = 0
    centrality: float = 0.0


@dataclass
class GitCommit:
    sha: str
    date: str
    subject: str


@dataclass
class GitContext:
    is_git_repo: bool = False
    branch: str = ""
    head_sha: str = ""
    is_dirty: bool = False
    uncommitted_changes: list[str] = field(default_factory=list)
    recent_commits: list[GitCommit] = field(default_factory=list)
    churn_hotspots: list[tuple[str, int]] = field(default_factory=list)


@dataclass
class StackInfo:
    languages: list[tuple[str, int, float]] = field(default_factory=list)  # (lang, loc, pct)
    frameworks: list[str] = field(default_factory=list)
    workspaces: list[str] = field(default_factory=list)
    commands: dict[str, str] = field(default_factory=dict)
    manifests: list[str] = field(default_factory=list)
    instruction_files: list[str] = field(default_factory=list)


@dataclass
class CodebaseMap:
    repo_name: str
    root_path: str
    total_files: int
    total_loc: int
    budget_tokens: int
    detail_tier: str  # full, balanced, hierarchical
    git: GitContext
    stack: StackInfo
    files: list[FileRecord] = field(default_factory=list)
    dependency_edges: list[tuple[str, str]] = field(default_factory=list)
    hub_files: list[str] = field(default_factory=list)
    layer_edges: list[tuple[str, str, int]] = field(default_factory=list)
    entrypoints: list[str] = field(default_factory=list)
    routes: list[RouteInfo] = field(default_factory=list)
    omitted_files: list[str] = field(default_factory=list)
    ai_language: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)