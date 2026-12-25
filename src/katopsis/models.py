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


@dataclass(frozen=True)
class DataModelInfo:
    name: str
    kind: str  # pydantic, sqlalchemy, dataclass, prisma, table, drizzle, typeorm, graphql, protobuf
    file: str
    line: int
    fields: tuple[str, ...] = ()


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
    is_generated: bool = False
    role: str = ""
    mtime_ns: int = 0
    content: str | None = field(default=None, repr=False)


@dataclass
class FileRecord:
    rel_path: str
    language: str
    size_bytes: int
    loc: int
    is_test: bool = False
    is_config: bool = False
    is_entrypoint: bool = False
    is_generated: bool = False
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
    uncommitted_count: int = 0
    recent_commits: list[GitCommit] = field(default_factory=list)
    churn_hotspots: list[tuple[str, int]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.uncommitted_count = max(self.uncommitted_count, len(self.uncommitted_changes))

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["dirty"] = self.is_dirty
        data["base_commit"] = self.head_sha
        data["exact_commit_match"] = bool(
            self.is_git_repo
            and self.head_sha
            and self.head_sha != "(unborn)"
            and not self.is_dirty
        )
        return data


@dataclass
class StackInfo:
    languages: list[tuple[str, int, float]] = field(default_factory=list)  # (lang, loc, pct)
    frameworks: list[str] = field(default_factory=list)
    workspaces: list[str] = field(default_factory=list)
    commands: dict[str, str] = field(default_factory=dict)
    manifests: list[str] = field(default_factory=list)
    instruction_files: list[str] = field(default_factory=list)
    nested_instruction_files: list[str] = field(default_factory=list)
    codex_doc_chain_warnings: list[tuple[str, int]] = field(default_factory=list)


@dataclass(frozen=True)
class HealthReport:
    cycles: list[list[str]] = field(default_factory=list)
    god_files: list[tuple[str, int, int, int]] = field(default_factory=list)
    orphan_files: list[str] = field(default_factory=list)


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
    health: HealthReport = field(default_factory=HealthReport)
    focus_query: str = ""
    focus_matched: list[str] = field(default_factory=list)
    focus_omitted_count: int = 0
    data_models: list[DataModelInfo] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["git"] = self.git.to_dict()
        return data