from __future__ import annotations

import os
import re

from katopsis.extractors.base import BaseExtractor, ExtractionResult, line_number_at
from katopsis.models import SymbolInfo

_MD_HEADING_RE = re.compile(r"^(#{1,2})\s+(.+)$", re.MULTILINE)
_SQL_CREATE_RE = re.compile(
    r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?(TABLE|VIEW|FUNCTION|PROCEDURE|INDEX)\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z0-9_.\"`]+)",
    re.IGNORECASE | re.MULTILINE,
)
_GQL_DEF_RE = re.compile(
    r"^\s*(type|interface|input|enum|union|scalar)\s+([A-Za-z_]\w*)",
    re.MULTILINE,
)
_PROTO_DEF_RE = re.compile(
    r"^\s*(message|service|enum|rpc)\s+([A-Za-z_]\w*)",
    re.MULTILINE,
)
_ENV_KEY_RE = re.compile(r"^([A-Z][A-Z0-9_]{1,})\s*=", re.MULTILINE)


class GenericExtractor(BaseExtractor):
    """Fallback extractor for Markdown, SQL, GraphQL, Protobuf, and safe .env templates."""

    languages = frozenset({"Markdown", "SQL", "GraphQL", "Protobuf", "Other"})

    def extract(self, content: str, rel_path: str, language: str) -> ExtractionResult:
        symbols: list[SymbolInfo] = []
        name = os.path.basename(rel_path).lower()

        # Only read keys from explicit template env files (never real .env files)
        if name in {".env.example", ".env.sample", ".env.template"}:
            for m in _ENV_KEY_RE.finditer(content):
                key = m.group(1)
                symbols.append(SymbolInfo(key, "const", f"ENV {key}", line_number_at(content, m.start())))
            return ExtractionResult(symbols=symbols[:30])

        if language == "Markdown":
            for m in _MD_HEADING_RE.finditer(content):
                heading = m.group(2).strip()[:70]
                symbols.append(SymbolInfo(heading, "type", f"{m.group(1)} {heading}", line_number_at(content, m.start())))
            return ExtractionResult(symbols=symbols[:12])

        if language == "SQL":
            for m in _SQL_CREATE_RE.finditer(content):
                kind = m.group(1).lower()
                obj = m.group(2).strip('"`')
                symbols.append(SymbolInfo(obj, kind, f"CREATE {kind.upper()} {obj}", line_number_at(content, m.start())))
            return ExtractionResult(symbols=symbols)

        if language == "GraphQL":
            for m in _GQL_DEF_RE.finditer(content):
                symbols.append(SymbolInfo(m.group(2), m.group(1), f"{m.group(1)} {m.group(2)}", line_number_at(content, m.start())))
            return ExtractionResult(symbols=symbols)

        if language == "Protobuf":
            for m in _PROTO_DEF_RE.finditer(content):
                symbols.append(SymbolInfo(m.group(2), m.group(1), f"{m.group(1)} {m.group(2)}", line_number_at(content, m.start())))
            return ExtractionResult(symbols=symbols)

        return ExtractionResult()