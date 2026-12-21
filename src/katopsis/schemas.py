from __future__ import annotations

import ast
import re

from katopsis.extractors.base import line_number_at, mask_comments_and_strings
from katopsis.models import DataModelInfo

_MAX_FIELDS = 8

SCHEMA_LANGUAGES: frozenset[str] = frozenset(
    {"Python", "Prisma", "SQL", "TypeScript", "JavaScript", "GraphQL", "Protobuf"}
)

_PRISMA_MODEL_RE = re.compile(r"^\s*model\s+([A-Za-z_]\w*)\s*\{([\s\S]*?)^\s*\}", re.MULTILINE)
_SQL_TABLE_RE = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z0-9_.\"`]+)\s*\(([\s\S]*?)\)\s*;",
    re.IGNORECASE,
)
_SQL_SKIP_PREFIXES = (
    "PRIMARY KEY",
    "FOREIGN KEY",
    "CONSTRAINT",
    "UNIQUE",
    "INDEX",
    "CHECK",
    "KEY ",
)
_DRIZZLE_RE = re.compile(
    r"(?:export\s+)?const\s+([A-Za-z_$][\w$]*)\s*=\s*(?:pgTable|mysqlTable|sqliteTable)\s*\(\s*[\"'][^\"']+[\"']\s*,\s*\{([\s\S]*?)\}",
)
_TYPEORM_RE = re.compile(
    r"@Entity\s*(?:\([^)]*\))?\s*(?:export\s+)?class\s+([A-Za-z_$][\w$]*)",
)
_GQL_MODEL_RE = re.compile(
    r"^\s*(?:type|input)\s+([A-Za-z_]\w*)[^{]*\{([\s\S]*?)^\s*\}",
    re.MULTILINE,
)
_PROTO_MSG_RE = re.compile(
    r"^\s*message\s+([A-Za-z_]\w*)\s*\{([\s\S]*?)^\s*\}",
    re.MULTILINE,
)


def _unparse_safe(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except (ValueError, TypeError, AttributeError, RecursionError):
        return ""


def _base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return _base_name(node.value)
    return ""


def _decorator_name(dec: ast.expr) -> str:
    if isinstance(dec, ast.Name):
        return dec.id
    if isinstance(dec, ast.Attribute):
        return dec.attr
    if isinstance(dec, ast.Call):
        return _decorator_name(dec.func)
    return ""


def _extract_python_models(content: str, rel_path: str) -> list[DataModelInfo]:
    if "class " not in content or not any(
        tok in content
        for tok in ("BaseModel", "BaseSettings", "__tablename__", "Base", "Model", "dataclass")
    ):
        return []
    try:
        tree = ast.parse(content, filename=rel_path)
    except (SyntaxError, RecursionError, MemoryError, ValueError):
        return []

    models: list[DataModelInfo] = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        bases = {_base_name(b) for b in node.bases}
        decs = {_decorator_name(d) for d in node.decorator_list}

        has_tablename = any(
            isinstance(stmt, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in stmt.targets)
            for stmt in node.body
        )

        kind = ""
        if "BaseModel" in bases or "BaseSettings" in bases:
            kind = "pydantic"
        elif has_tablename or bases & {"Base", "DeclarativeBase", "Model"}:
            kind = "sqlalchemy"
        elif "dataclass" in decs:
            kind = "dataclass"

        if not kind:
            continue

        fields: list[str] = []
        for stmt in node.body:
            if len(fields) >= _MAX_FIELDS:
                break
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                name = stmt.target.id
                if name.startswith("_"):
                    continue
                ann = _unparse_safe(stmt.annotation)
                fields.append(f"{name}: {ann}" if ann else name)
            elif isinstance(stmt, ast.Assign) and kind == "sqlalchemy":
                for target in stmt.targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("_"):
                        fields.append(target.id)
                        break

        models.append(
            DataModelInfo(
                name=node.name,
                kind=kind,
                file=rel_path,
                line=node.lineno,
                fields=tuple(fields),
            )
        )
    return models


def _extract_prisma_models(content: str, rel_path: str) -> list[DataModelInfo]:
    if "model " not in content:
        return []
    models: list[DataModelInfo] = []
    for m in _PRISMA_MODEL_RE.finditer(content):
        name = m.group(1)
        body = m.group(2)
        fields: list[str] = []
        for raw_line in body.splitlines():
            line = raw_line.split("//", 1)[0].strip()
            if not line or line.startswith("@@"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                fields.append(f"{parts[0]}: {parts[1]}")
            if len(fields) >= _MAX_FIELDS:
                break
        models.append(
            DataModelInfo(
                name=name,
                kind="prisma",
                file=rel_path,
                line=line_number_at(content, m.start()),
                fields=tuple(fields),
            )
        )
    return models


def _extract_sql_tables(content: str, rel_path: str) -> list[DataModelInfo]:
    if "table" not in content.lower():
        return []
    cleaned = mask_comments_and_strings(
        content, c_style=False, sql_style=True, backtick_strings=False, mask_strings=False
    )
    models: list[DataModelInfo] = []
    for m in _SQL_TABLE_RE.finditer(cleaned):
        raw_name = m.group(1).strip('"`')
        body = m.group(2)
        fields: list[str] = []
        for raw_line in body.splitlines():
            line = raw_line.strip().rstrip(",")
            if not line:
                continue
            upper = line.upper()
            if upper.startswith(_SQL_SKIP_PREFIXES):
                continue
            col = line.split(None, 1)[0].strip('"`')
            if col and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", col):
                fields.append(col)
            if len(fields) >= _MAX_FIELDS:
                break
        models.append(
            DataModelInfo(
                name=raw_name,
                kind="table",
                file=rel_path,
                line=line_number_at(cleaned, m.start()),
                fields=tuple(fields),
            )
        )
    return models


def _extract_ts_models(content: str, rel_path: str) -> list[DataModelInfo]:
    if not any(tok in content for tok in ("pgTable", "mysqlTable", "sqliteTable", "@Entity")):
        return []
    no_comments = mask_comments_and_strings(
        content, c_style=True, backtick_strings=True, mask_strings=False
    )
    models: list[DataModelInfo] = []
    for m in _DRIZZLE_RE.finditer(no_comments):
        name = m.group(1)
        body = m.group(2)
        fields: list[str] = []
        for fm in re.finditer(r"^\s*([A-Za-z_$][\w$]*)\s*:", body, re.MULTILINE):
            fields.append(fm.group(1))
            if len(fields) >= _MAX_FIELDS:
                break
        models.append(
            DataModelInfo(
                name=name,
                kind="drizzle",
                file=rel_path,
                line=line_number_at(no_comments, m.start()),
                fields=tuple(fields),
            )
        )
    for m in _TYPEORM_RE.finditer(no_comments):
        models.append(
            DataModelInfo(
                name=m.group(1),
                kind="typeorm",
                file=rel_path,
                line=line_number_at(no_comments, m.start()),
            )
        )
    return models


def _extract_gql_models(content: str, rel_path: str) -> list[DataModelInfo]:
    models: list[DataModelInfo] = []
    for m in _GQL_MODEL_RE.finditer(content):
        name = m.group(1)
        if name in {"Query", "Mutation", "Subscription"}:
            continue
        fields: list[str] = []
        for raw_line in m.group(2).splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line:
                continue
            fm = re.match(r"^([A-Za-z_]\w*)", line)
            if fm:
                fields.append(fm.group(1))
            if len(fields) >= _MAX_FIELDS:
                break
        models.append(
            DataModelInfo(
                name=name,
                kind="graphql",
                file=rel_path,
                line=line_number_at(content, m.start()),
                fields=tuple(fields),
            )
        )
    return models


def _extract_proto_models(content: str, rel_path: str) -> list[DataModelInfo]:
    if "message " not in content:
        return []
    no_comments = mask_comments_and_strings(
        content, c_style=True, backtick_strings=False, mask_strings=False
    )
    models: list[DataModelInfo] = []
    for m in _PROTO_MSG_RE.finditer(no_comments):
        name = m.group(1)
        fields: list[str] = []
        for raw_line in m.group(2).splitlines():
            line = raw_line.strip()
            if not line or line.startswith(("option ", "reserved ", "oneof ", "enum ", "message ")):
                continue
            fm = re.match(
                r"^(?:optional|required|repeated)?\s*[A-Za-z0-9_.<> ,]+\s+([A-Za-z_]\w*)\s*=",
                line,
            )
            if fm:
                fields.append(fm.group(1))
            if len(fields) >= _MAX_FIELDS:
                break
        models.append(
            DataModelInfo(
                name=name,
                kind="protobuf",
                file=rel_path,
                line=line_number_at(no_comments, m.start()),
                fields=tuple(fields),
            )
        )
    return models


def extract_data_models(content: str, rel_path: str, language: str) -> list[DataModelInfo]:
    """Extract deterministic data model and schema definitions for supported languages."""
    if not content:
        return []
    if language == "Python":
        models = _extract_python_models(content, rel_path)
    elif language == "Prisma":
        models = _extract_prisma_models(content, rel_path)
    elif language == "SQL":
        models = _extract_sql_tables(content, rel_path)
    elif language in {"TypeScript", "JavaScript"}:
        models = _extract_ts_models(content, rel_path)
    elif language == "GraphQL":
        models = _extract_gql_models(content, rel_path)
    elif language == "Protobuf":
        models = _extract_proto_models(content, rel_path)
    else:
        return []
    models.sort(key=lambda m: (m.line, m.name))
    return models
