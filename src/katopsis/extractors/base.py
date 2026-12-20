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


def _is_char_literal(text: str, quote_pos: int) -> bool:
    """Return True if a single quote at quote_pos starts a Rust-style char literal."""
    n = len(text)
    if quote_pos + 2 >= n:
        return False
    nxt = text[quote_pos + 1]
    if nxt == "\n":
        return False
    if nxt == "\\":
        # Escaped char literal like '\n', '\'', '\x41', '\u{1F600}'
        limit = min(n, quote_pos + 13)
        j = quote_pos + 2
        if j < limit and text[j] == "'":
            return j + 1 < limit and text[j + 1] == "'"
        j += 1
        while j < limit:
            c = text[j]
            if c == "\n":
                return False
            if c == "'":
                return True
            j += 1
        return False
    # Simple single-character literal like 'a', '"' (reject '')
    return nxt != "'" and text[quote_pos + 2] == "'"


def mask_comments_and_strings(
    text: str,
    *,
    c_style: bool = True,
    hash_style: bool = False,
    sql_style: bool = False,
    backtick_strings: bool = True,
    mask_strings: bool = True,
    single_quote_strings: bool = True,
) -> str:
    """Replace comment and (optionally) string-literal interiors with spaces, preserving lines."""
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

        # Single quotes when lifetimes are used (Rust)
        if ch == "'" and not single_quote_strings:
            if _is_char_literal(text, i):
                out.append("'")
                i += 1
                while i < n:
                    c = text[i]
                    if c == "\\" and i + 1 < n:
                        out.append("  " if mask_strings else text[i : i + 2])
                        i += 2
                        continue
                    if c == "'":
                        out.append("'")
                        i += 1
                        break
                    out.append("\n" if c == "\n" else (" " if mask_strings else c))
                    i += 1
                continue
            out.append(ch)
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
                    out.append("  " if mask_strings else text[i : i + 2])
                    i += 2
                    continue
                if c == quote:
                    out.append(quote)
                    i += 1
                    break
                out.append("\n" if c == "\n" else (" " if mask_strings else c))
                i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def line_number_at(text: str, offset: int) -> int:
    """Return 1-based line number for a character offset."""
    return text.count("\n", 0, offset) + 1