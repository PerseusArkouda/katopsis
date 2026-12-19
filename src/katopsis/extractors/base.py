from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from katopsis.models import RouteInfo, SymbolInfo


@dataclass
class ExtractionResult:
    symbols: list[SymbolInfo] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    routes: list[RouteInfo] = field(default_factory=list)


class BaseExtractor(ABC):
    """Base interface for all language extractors."""

    languages: frozenset[str] = frozenset()

    @abstractmethod
    def extract(self, content: str, rel_path: str, language: str) -> ExtractionResult:
        """Extract deterministic symbols, imports, and routes from file content."""


def mask_comments_and_strings(
    text: str,
    *,
    c_style: bool = True,
    hash_style: bool = False,
    sql_style: bool = False,
    backtick_strings: bool = True,
) -> str:
    """Replace comment and string-literal interiors with spaces, preserving line numbers."""
    out: list[str] = []
    n = len(text)
    i = 0

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        # Line comments: //
        if c_style and ch == "/" and nxt == "/":
            out.append("  ")
            i += 2
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue

        # Block comments: /* ... */
        if (c_style or sql_style) and ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    out.append("  ")
                    i += 2
                    break
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            continue

        # Line comments: #
        if hash_style and ch == "#":
            out.append(" ")
            i += 1
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue

        # Line comments: --
        if sql_style and ch == "-" and nxt == "-":
            out.append("  ")
            i += 2
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue

        # String literals: '...', "...", `...`
        if ch in ('"', "'") or (backtick_strings and ch == "`"):
            quote = ch
            out.append(quote)
            i += 1
            while i < n:
                c = text[i]
                if c == "\\" and quote != "`" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                if c == quote:
                    out.append(quote)
                    i += 1
                    break
                out.append("\n" if c == "\n" else " ")
                i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def line_number_at(text: str, offset: int) -> int:
    """Return 1-based line number for a character offset."""
    return text.count("\n", 0, offset) + 1