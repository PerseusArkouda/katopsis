from __future__ import annotations

import re

from katopsis.extractors.base import (
    BaseExtractor,
    ExtractionResult,
    line_number_at,
    mask_comments_and_strings,
)
from katopsis.models import RouteInfo, SymbolInfo

# --- TypeScript / JavaScript ---
_JS_IMPORT_RE = re.compile(
    r"""(?:^[ \t]*import\s+(?:type\s+)?(?:[^;]{0,400}?\s+from\s+)?|^[ \t]*export\s+(?:type\s+)?(?:\*(?:\s+as\s+[A-Za-z_$][\w$]*)?|\{[^}]{0,600}\})\s+from\s+|\brequire\s*\(\s*)["']([^"']+)["']""",
    re.MULTILINE,
)
_JS_EXPORT_FN_RE = re.compile(
    r"^[ \t]*export\s+(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*(?:<(?:[^<>{};]|<[^<>{};]*>)*>)?\s*(\([^)]*\))",
    re.MULTILINE,
)
_JS_EXPORT_CLASS_RE = re.compile(
    r"^[ \t]*export\s+(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
_JS_EXPORT_TYPE_RE = re.compile(
    r"^[ \t]*export\s+(interface|type|enum)\s+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
_JS_EXPORT_CONST_RE = re.compile(
    r"^[ \t]*export\s+(?:const|let)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\(|function)",
    re.MULTILINE,
)
_JS_ROUTE_RE = re.compile(
    r"""\b(?:app|router|fastify|server)\.(get|post|put|patch|delete|options|all)\s*\(\s*["'`]([^"'`]+)["'`]""",
    re.IGNORECASE,
)
_NEXTJS_ROUTE_FILE_RE = re.compile(r"^(?:.*/)?app(?:/(.*))?/route\.[cm]?[jt]sx?$")
_NEXTJS_HANDLER_RE = re.compile(
    r"^[ \t]*export\s+(?:async\s+)?(?:function|const|let)\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b",
    re.MULTILINE,
)

# --- Go ---
_GO_IMPORT_SINGLE_RE = re.compile(r'^[ \t]*import\s+(?:[\w._]+\s+)?"([^"]+)"', re.MULTILINE)
_GO_IMPORT_BLOCK_RE = re.compile(r"import\s*\(([\s\S]*?)\)")
_GO_FUNC_RE = re.compile(
    r"^func\s+(?:\(([^)]+)\)\s+)?([A-Za-z_]\w*)\s*(\([^)]*\))",
    re.MULTILINE,
)
_GO_TYPE_RE = re.compile(r"^type\s+([A-Za-z_]\w*)\s+(struct|interface)\b", re.MULTILINE)
_GO_ROUTE_RE = re.compile(
    r"""\.\s*(GET|POST|PUT|PATCH|DELETE|Handle|HandleFunc)\s*\(\s*"([^"]+)" """.strip()
)

# --- Rust ---
_RS_USE_RE = re.compile(r"^[ \t]*(?:pub\s+)?use\s+([A-Za-z0-9_:]+)", re.MULTILINE)
_RS_MOD_RE = re.compile(r"^[ \t]*(?:pub\s+)?mod\s+([A-Za-z_]\w*)\s*;", re.MULTILINE)
_RS_FN_RE = re.compile(
    r"^[ \t]*pub(?:\([^)]*\))?\s+(?:async\s+)?fn\s+([A-Za-z_]\w*)(?:<[^>{};]*>)?\s*(\([^)]*\))",
    re.MULTILINE,
)
_RS_TYPE_RE = re.compile(
    r"^[ \t]*pub(?:\([^)]*\))?\s+(struct|enum|trait|type)\s+([A-Za-z_]\w*)",
    re.MULTILINE,
)
_RS_ROUTE_RE = re.compile(
    r"""#\[\s*(get|post|put|patch|delete)\s*\(\s*"([^"]+)"\s*\)\s*\]|\.route\s*\(\s*"([^"]+)" """,
    re.IGNORECASE,
)

# --- Java / Kotlin ---
_JVM_IMPORT_RE = re.compile(r"^[ \t]*import\s+(?:static\s+)?([A-Za-z0-9_.]+)", re.MULTILINE)
_JVM_TYPE_RE = re.compile(
    r"^[ \t]*(?:public\s+|internal\s+)?(?:abstract\s+|final\s+|sealed\s+|data\s+)?(class|interface|enum|record|object)\s+([A-Za-z_]\w*)",
    re.MULTILINE,
)
_JVM_ROUTE_RE = re.compile(
    r"""@(Get|Post|Put|Patch|Delete|Request)Mapping\s*\(\s*(?:value\s*=\s*)?"([^"]+)" """.strip()
)

# --- C# ---
_CS_USING_RE = re.compile(r"^[ \t]*using\s+(?:static\s+)?([A-Za-z0-9_.]+)\s*;", re.MULTILINE)
_CS_TYPE_RE = re.compile(
    r"^[ \t]*public\s+(?:static\s+|abstract\s+|sealed\s+|partial\s+)?(class|interface|struct|record|enum)\s+([A-Za-z_]\w*)",
    re.MULTILINE,
)
_CS_ROUTE_RE = re.compile(
    r"""\[Http(Get|Post|Put|Patch|Delete)\s*\(\s*"([^"]+)"\s*\)\]|\.Map(Get|Post|Put|Patch|Delete)\s*\(\s*"([^"]+)" """.strip()
)

# --- PHP ---
_PHP_USE_RE = re.compile(r"^[ \t]*use\s+([A-Za-z0-9_\\]+)", re.MULTILINE)
_PHP_TYPE_RE = re.compile(
    r"^[ \t]*(?:(?:abstract|final|readonly)\s+)*(class|interface|trait|enum)\s+([A-Za-z_]\w*)",
    re.MULTILINE,
)
_PHP_FN_RE = re.compile(
    r"^[ \t]*(?:public\s+)?(?:static\s+)?function\s+([A-Za-z_]\w*)\s*(\([^)]*\))",
    re.MULTILINE,
)
_PHP_ROUTE_RE = re.compile(
    r"""Route::(get|post|put|patch|delete|any)\s*\(\s*["']([^"']+)["']""",
    re.IGNORECASE,
)

# --- C / C++ ---
_C_INCLUDE_RE = re.compile(r'^[ \t]*#include\s+[<"]([^>"]+)[>"]', re.MULTILINE)
_CPP_TYPE_RE = re.compile(r"^[ \t]*(?:class|struct|enum\s+class)\s+([A-Za-z_]\w*)", re.MULTILINE)
_C_FN_RE = re.compile(
    r"^(?:[A-Za-z_][\w:*&<>\s]+?)\s+([A-Za-z_]\w*)\s*(\([^;{}]*\))\s*(?:const\s*)?\{",
    re.MULTILINE,
)

# --- Dart ---
_DART_IMPORT_RE = re.compile(r"""^[ \t]*import\s+["']([^"']+)["']""", re.MULTILINE)
_DART_TYPE_RE = re.compile(
    r"^[ \t]*(?:abstract\s+|base\s+|final\s+|sealed\s+)?(class|mixin|enum|extension)\s+([A-Za-z_]\w*)",
    re.MULTILINE,
)
_DART_TYPEDEF_RE = re.compile(r"^[ \t]*typedef\s+([A-Za-z_]\w*)", re.MULTILINE)
_DART_TOP_FINAL_RE = re.compile(
    r"^(final|const)\s+(?:[A-Za-z_][\w<>?, ]+?\s+)?([A-Za-z_]\w*)\s*=",
    re.MULTILINE,
)
_DART_TOP_FN_RE = re.compile(
    r"^(?:[A-Za-z_][\w<>?,\s]*?\s+)?([A-Za-z_]\w*)\s*(\([^;{}]*\))\s*(?:async\s*)?(?:\{|=>)",
    re.MULTILINE,
)

# --- Ruby ---
_RB_REQ_RE = re.compile(r"""^[ \t]*require(?:_relative)?\s+["']([^"']+)["']""", re.MULTILINE)
_RB_TYPE_RE = re.compile(r"^[ \t]*(class|module)\s+([A-Za-z_][\w:]*)", re.MULTILINE)
_RB_DEF_RE = re.compile(r"^[ \t]*def\s+(?:self\.)?([A-Za-z_]\w*[!?]?)", re.MULTILINE)


class LexicalExtractor(BaseExtractor):
    """Tier 2: Comment/string-masked lexical extractor for major programming languages."""

    languages = frozenset(
        {
            "TypeScript",
            "JavaScript",
            "Vue",
            "Svelte",
            "Go",
            "Rust",
            "Java",
            "Kotlin",
            "C#",
            "PHP",
            "C",
            "C++",
            "C/C++",
            "Dart",
            "Ruby",
        }
    )

    def extract(self, content: str, rel_path: str, language: str) -> ExtractionResult:
        if language in {"TypeScript", "JavaScript", "Vue", "Svelte"}:
            return self._extract_js_ts(content, rel_path)
        if language == "Go":
            return self._extract_go(content, rel_path)
        if language == "Rust":
            return self._extract_rust(content, rel_path)
        if language in {"Java", "Kotlin"}:
            return self._extract_jvm(content, rel_path)
        if language == "C#":
            return self._extract_csharp(content, rel_path)
        if language == "PHP":
            return self._extract_php(content, rel_path)
        if language in {"C", "C++", "C/C++"}:
            return self._extract_c_cpp(content)
        if language == "Dart":
            return self._extract_dart(content)
        if language == "Ruby":
            return self._extract_ruby(content)
        return ExtractionResult()

    def _extract_js_ts(self, content: str, rel_path: str) -> ExtractionResult:
        masked = mask_comments_and_strings(content, c_style=True, backtick_strings=True)
        no_comments = mask_comments_and_strings(
            content, c_style=True, backtick_strings=True, mask_strings=False
        )
        symbols: list[SymbolInfo] = []
        imports = sorted({m.group(1) for m in _JS_IMPORT_RE.finditer(no_comments)})
        routes: list[RouteInfo] = []

        for m in _JS_EXPORT_CLASS_RE.finditer(masked):
            name = m.group(1)
            symbols.append(SymbolInfo(name, "class", f"export class {name}", line_number_at(masked, m.start())))
        for m in _JS_EXPORT_TYPE_RE.finditer(masked):
            kind, name = m.group(1), m.group(2)
            symbols.append(SymbolInfo(name, kind, f"export {kind} {name}", line_number_at(masked, m.start())))
        for m in _JS_EXPORT_FN_RE.finditer(masked):
            name = m.group(1)
            params = " ".join(m.group(2).split())[:70]
            symbols.append(SymbolInfo(name, "function", f"export function {name}{params}", line_number_at(masked, m.start())))
        for m in _JS_EXPORT_CONST_RE.finditer(masked):
            name = m.group(1)
            symbols.append(SymbolInfo(name, "function", f"export const {name} = (...) => ...", line_number_at(masked, m.start())))

        for m in _JS_ROUTE_RE.finditer(no_comments):
            routes.append(RouteInfo(m.group(1).upper(), m.group(2), rel_path, line_number_at(no_comments, m.start())))

        next_match = _NEXTJS_ROUTE_FILE_RE.match(rel_path)
        if next_match:
            raw_seg = next_match.group(1) or ""
            segs = [
                s for s in raw_seg.split("/")
                if s and not (s.startswith("(") and s.endswith(")"))
            ]
            route_path = "/" + "/".join(segs)
            for hm in _NEXTJS_HANDLER_RE.finditer(masked):
                method = hm.group(1)
                routes.append(
                    RouteInfo(method, route_path, rel_path, line_number_at(masked, hm.start()), handler=method)
                )

        symbols.sort(key=lambda s: (s.line, s.name))
        return ExtractionResult(symbols=symbols, imports=imports, routes=routes)

    def _extract_go(self, content: str, rel_path: str) -> ExtractionResult:
        masked = mask_comments_and_strings(content, c_style=True, backtick_strings=True)
        no_comments = mask_comments_and_strings(
            content, c_style=True, backtick_strings=True, mask_strings=False
        )
        symbols: list[SymbolInfo] = []
        imports: set[str] = {m.group(1) for m in _GO_IMPORT_SINGLE_RE.finditer(no_comments)}
        for blk in _GO_IMPORT_BLOCK_RE.finditer(no_comments):
            for imp in re.findall(r'"([^"]+)"', blk.group(1)):
                imports.add(imp)

        for m in _GO_TYPE_RE.finditer(masked):
            name, kind = m.group(1), m.group(2)
            symbols.append(
                SymbolInfo(name, kind, f"type {name} {kind}", line_number_at(masked, m.start()), exported=name[0].isupper())
            )
        for m in _GO_FUNC_RE.finditer(masked):
            recv, name, params = m.group(1), m.group(2), " ".join(m.group(3).split())[:70]
            sig = f"func ({recv.strip()}) {name}{params}" if recv else f"func {name}{params}"
            symbols.append(
                SymbolInfo(name, "method" if recv else "function", sig, line_number_at(masked, m.start()), exported=name[0].isupper())
            )

        routes = [
            RouteInfo(m.group(1).upper(), m.group(2), rel_path, line_number_at(no_comments, m.start()))
            for m in _GO_ROUTE_RE.finditer(no_comments)
        ]
        symbols.sort(key=lambda s: (s.line, s.name))
        return ExtractionResult(symbols=symbols, imports=sorted(imports), routes=routes)

    def _extract_rust(self, content: str, rel_path: str) -> ExtractionResult:
        masked = mask_comments_and_strings(
            content, c_style=True, backtick_strings=False, single_quote_strings=False
        )
        no_comments = mask_comments_and_strings(
            content,
            c_style=True,
            backtick_strings=False,
            mask_strings=False,
            single_quote_strings=False,
        )
        symbols: list[SymbolInfo] = []
        imports = sorted(
            {m.group(1) for m in _RS_USE_RE.finditer(masked)}
            | {m.group(1) for m in _RS_MOD_RE.finditer(masked)}
        )

        for m in _RS_TYPE_RE.finditer(masked):
            kind, name = m.group(1), m.group(2)
            symbols.append(SymbolInfo(name, kind, f"pub {kind} {name}", line_number_at(masked, m.start())))
        for m in _RS_FN_RE.finditer(masked):
            name, params = m.group(1), " ".join(m.group(2).split())[:70]
            symbols.append(SymbolInfo(name, "function", f"pub fn {name}{params}", line_number_at(masked, m.start())))

        routes: list[RouteInfo] = []
        for m in _RS_ROUTE_RE.finditer(no_comments):
            if m.group(1) and m.group(2):
                routes.append(RouteInfo(m.group(1).upper(), m.group(2), rel_path, line_number_at(no_comments, m.start())))
            elif m.group(3):
                routes.append(RouteInfo("ANY", m.group(3), rel_path, line_number_at(no_comments, m.start())))

        symbols.sort(key=lambda s: (s.line, s.name))
        return ExtractionResult(symbols=symbols, imports=imports, routes=routes)

    def _extract_jvm(self, content: str, rel_path: str) -> ExtractionResult:
        masked = mask_comments_and_strings(content, c_style=True, backtick_strings=False)
        no_comments = mask_comments_and_strings(
            content, c_style=True, backtick_strings=False, mask_strings=False
        )
        imports = sorted({m.group(1) for m in _JVM_IMPORT_RE.finditer(masked)})
        symbols = [
            SymbolInfo(m.group(2), m.group(1), f"{m.group(1)} {m.group(2)}", line_number_at(masked, m.start()))
            for m in _JVM_TYPE_RE.finditer(masked)
        ]
        routes = [
            RouteInfo(m.group(1).upper(), m.group(2), rel_path, line_number_at(no_comments, m.start()))
            for m in _JVM_ROUTE_RE.finditer(no_comments)
        ]
        symbols.sort(key=lambda s: (s.line, s.name))
        return ExtractionResult(symbols=symbols, imports=imports, routes=routes)

    def _extract_csharp(self, content: str, rel_path: str) -> ExtractionResult:
        masked = mask_comments_and_strings(content, c_style=True, backtick_strings=False)
        no_comments = mask_comments_and_strings(
            content, c_style=True, backtick_strings=False, mask_strings=False
        )
        imports = sorted({m.group(1) for m in _CS_USING_RE.finditer(masked)})
        symbols = [
            SymbolInfo(m.group(2), m.group(1), f"public {m.group(1)} {m.group(2)}", line_number_at(masked, m.start()))
            for m in _CS_TYPE_RE.finditer(masked)
        ]
        routes: list[RouteInfo] = []
        for m in _CS_ROUTE_RE.finditer(no_comments):
            method = (m.group(1) or m.group(3) or "ANY").upper()
            path = m.group(2) or m.group(4) or ""
            if path:
                routes.append(RouteInfo(method, path, rel_path, line_number_at(no_comments, m.start())))
        symbols.sort(key=lambda s: (s.line, s.name))
        return ExtractionResult(symbols=symbols, imports=imports, routes=routes)

    def _extract_php(self, content: str, rel_path: str) -> ExtractionResult:
        masked = mask_comments_and_strings(content, c_style=True, hash_style=True, backtick_strings=False)
        no_comments = mask_comments_and_strings(
            content, c_style=True, hash_style=True, backtick_strings=False, mask_strings=False
        )
        imports = sorted({m.group(1).replace("\\", "/") for m in _PHP_USE_RE.finditer(masked)})
        symbols: list[SymbolInfo] = []
        for m in _PHP_TYPE_RE.finditer(masked):
            symbols.append(SymbolInfo(m.group(2), m.group(1), f"{m.group(1)} {m.group(2)}", line_number_at(masked, m.start())))
        for m in _PHP_FN_RE.finditer(masked):
            name = m.group(1)
            if not name.startswith("__"):
                params = " ".join(m.group(2).split())[:70]
                symbols.append(SymbolInfo(name, "function", f"function {name}{params}", line_number_at(masked, m.start())))
        routes = [
            RouteInfo(m.group(1).upper(), m.group(2), rel_path, line_number_at(no_comments, m.start()))
            for m in _PHP_ROUTE_RE.finditer(no_comments)
        ]
        symbols.sort(key=lambda s: (s.line, s.name))
        return ExtractionResult(symbols=symbols, imports=imports, routes=routes)

    def _extract_c_cpp(self, content: str) -> ExtractionResult:
        masked = mask_comments_and_strings(content, c_style=True, backtick_strings=False)
        no_comments = mask_comments_and_strings(
            content, c_style=True, backtick_strings=False, mask_strings=False
        )
        imports = sorted({m.group(1) for m in _C_INCLUDE_RE.finditer(no_comments)})
        symbols: list[SymbolInfo] = []
        keywords = {"if", "for", "while", "switch", "catch", "return", "sizeof"}
        for m in _CPP_TYPE_RE.finditer(masked):
            symbols.append(SymbolInfo(m.group(1), "class", f"type {m.group(1)}", line_number_at(masked, m.start())))
        for m in _C_FN_RE.finditer(masked):
            name = m.group(1)
            if name not in keywords:
                params = " ".join(m.group(2).split())[:60]
                symbols.append(SymbolInfo(name, "function", f"{name}{params}", line_number_at(masked, m.start())))
        symbols.sort(key=lambda s: (s.line, s.name))
        return ExtractionResult(symbols=symbols, imports=imports)

    def _extract_dart(self, content: str) -> ExtractionResult:
        masked = mask_comments_and_strings(content, c_style=True, backtick_strings=False)
        no_comments = mask_comments_and_strings(
            content, c_style=True, backtick_strings=False, mask_strings=False
        )
        imports = sorted({m.group(1) for m in _DART_IMPORT_RE.finditer(no_comments)})
        symbols: list[SymbolInfo] = []
        seen: set[tuple[str, int]] = set()
        keywords = {
            "if", "for", "while", "switch", "catch", "return", "class", "enum",
            "mixin", "extension", "typedef", "import", "export", "part", "get", "set",
        }
        for m in _DART_TYPE_RE.finditer(masked):
            name, ln = m.group(2), line_number_at(masked, m.start())
            seen.add((name, ln))
            symbols.append(
                SymbolInfo(name, m.group(1), f"{m.group(1)} {name}", ln, exported=not name.startswith("_"))
            )
        for m in _DART_TYPEDEF_RE.finditer(masked):
            name, ln = m.group(1), line_number_at(masked, m.start())
            if (name, ln) not in seen:
                seen.add((name, ln))
                symbols.append(SymbolInfo(name, "type", f"typedef {name}", ln, exported=not name.startswith("_")))
        for m in _DART_TOP_FN_RE.finditer(masked):
            name, ln = m.group(1), line_number_at(masked, m.start())
            if name not in keywords and (name, ln) not in seen:
                seen.add((name, ln))
                params = " ".join(m.group(2).split())[:60]
                symbols.append(
                    SymbolInfo(name, "function", f"{name}{params}", ln, exported=not name.startswith("_"))
                )
        for m in _DART_TOP_FINAL_RE.finditer(masked):
            kw, name, ln = m.group(1), m.group(2), line_number_at(masked, m.start())
            if name not in keywords and (name, ln) not in seen:
                seen.add((name, ln))
                symbols.append(
                    SymbolInfo(name, "const", f"{kw} {name}", ln, exported=not name.startswith("_"))
                )
        symbols.sort(key=lambda s: (s.line, s.name))
        return ExtractionResult(symbols=symbols, imports=imports)

    def _extract_ruby(self, content: str) -> ExtractionResult:
        masked = mask_comments_and_strings(content, c_style=False, hash_style=True, backtick_strings=False)
        no_comments = mask_comments_and_strings(
            content, c_style=False, hash_style=True, backtick_strings=False, mask_strings=False
        )
        imports = sorted({m.group(1) for m in _RB_REQ_RE.finditer(no_comments)})
        symbols: list[SymbolInfo] = []
        for m in _RB_TYPE_RE.finditer(masked):
            symbols.append(SymbolInfo(m.group(2), m.group(1), f"{m.group(1)} {m.group(2)}", line_number_at(masked, m.start())))
        for m in _RB_DEF_RE.finditer(masked):
            symbols.append(SymbolInfo(m.group(1), "function", f"def {m.group(1)}", line_number_at(masked, m.start())))
        symbols.sort(key=lambda s: (s.line, s.name))
        return ExtractionResult(symbols=symbols, imports=imports)