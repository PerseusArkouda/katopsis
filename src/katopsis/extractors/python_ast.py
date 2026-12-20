from __future__ import annotations

import ast
from collections.abc import Iterator

from katopsis.extractors.base import BaseExtractor, ExtractionResult
from katopsis.models import RouteInfo, SymbolInfo

HTTP_METHODS: frozenset[str] = frozenset(
    {"get", "post", "put", "patch", "delete", "options", "head", "route", "api_route", "websocket"}
)


def _walk_statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """Walk statements (including nested functions/try/if/match) without descending into expressions."""
    for stmt in body:
        yield stmt
        for attr in ("body", "orelse", "finalbody"):
            child = getattr(stmt, attr, None)
            if isinstance(child, list):
                yield from _walk_statements(child)
        for handler in getattr(stmt, "handlers", None) or []:
            yield from _walk_statements(handler.body)
        for case in getattr(stmt, "cases", None) or []:
            yield from _walk_statements(case.body)


def _unparse_safe(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except (ValueError, TypeError, AttributeError, RecursionError):
        return ""


def _format_args(args: ast.arguments) -> str:
    parts: list[str] = []

    def _fmt_arg(a: ast.arg) -> str:
        ann = _unparse_safe(a.annotation)
        return f"{a.arg}: {ann}" if ann else a.arg

    for a in args.posonlyargs:
        parts.append(_fmt_arg(a))
    if args.posonlyargs:
        parts.append("/")
    for a in args.args:
        parts.append(_fmt_arg(a))
    if args.vararg:
        parts.append(f"*{_fmt_arg(args.vararg)}")
    elif args.kwonlyargs:
        parts.append("*")
    for a in args.kwonlyargs:
        parts.append(_fmt_arg(a))
    if args.kwarg:
        parts.append(f"**{_fmt_arg(args.kwarg)}")

    joined = ", ".join(parts)
    return joined if len(joined) <= 90 else joined[:87] + "..."


def _format_function_sig(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    params = _format_args(node.args)
    ret = _unparse_safe(node.returns)
    sig = f"{prefix}{node.name}({params})"
    if ret:
        sig += f" -> {ret}"
    return sig


def _extract_dunder_all(tree: ast.Module) -> set[str] | None:
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == "__all__"
                    and isinstance(node.value, (ast.List, ast.Tuple, ast.Set))
                ):
                    return {
                        elt.value
                        for elt in node.value.elts
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                    }
    return None


def _extract_routes_from_decorators(
    node: ast.FunctionDef | ast.AsyncFunctionDef, rel_path: str
) -> list[RouteInfo]:
    routes: list[RouteInfo] = []
    for dec in node.decorator_list:
        if not isinstance(dec, ast.Call):
            continue
        func = dec.func
        attr_name = ""
        if isinstance(func, ast.Attribute):
            attr_name = func.attr.lower()
        elif isinstance(func, ast.Name):
            attr_name = func.id.lower()

        if attr_name not in HTTP_METHODS:
            continue

        path_val = ""
        if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
            path_val = dec.args[0].value
        else:
            for kw in dec.keywords:
                if (
                    kw.arg in {"path", "rule"}
                    and isinstance(kw.value, ast.Constant)
                    and isinstance(kw.value.value, str)
                ):
                    path_val = kw.value.value
                    break

        # HTTP route paths start with "/"; this rejects look-alikes such as
        # unittest.mock's @patch("pkg.module.attr") or @cache.get("key").
        if not path_val.startswith("/"):
            continue

        method = "ANY" if attr_name in {"route", "api_route"} else attr_name.upper()
        for kw in dec.keywords:
            if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                methods = [
                    e.value.upper()
                    for e in kw.value.elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)
                ]
                if methods:
                    method = "/".join(methods)

        routes.append(
            RouteInfo(
                method=method,
                path=path_val,
                file=rel_path,
                line=node.lineno,
                handler=node.name,
            )
        )
    return routes


class PythonAstExtractor(BaseExtractor):
    """Tier 1: Native Python AST extractor (zero dependencies, high precision)."""

    languages = frozenset({"Python"})

    def extract(self, content: str, rel_path: str, language: str) -> ExtractionResult:
        try:
            tree = ast.parse(content, filename=rel_path)
        except (SyntaxError, RecursionError, MemoryError, ValueError):
            return ExtractionResult()

        dunder_all = _extract_dunder_all(tree)
        symbols: list[SymbolInfo] = []
        imports: set[str] = set()
        routes: list[RouteInfo] = []

        def _is_exported(name: str) -> bool:
            if dunder_all is not None:
                return name in dunder_all
            return not name.startswith("_")

        # Extract both module-level and lazy/conditional imports via statement walk
        for stmt in _walk_statements(tree.body):
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    imports.add(alias.name)
            elif isinstance(stmt, ast.ImportFrom):
                prefix = "." * stmt.level
                mod = stmt.module or ""
                if mod:
                    if not stmt.names:
                        imports.add(f"{prefix}{mod}")
                    else:
                        for alias in stmt.names:
                            if alias.name == "*":
                                imports.add(f"{prefix}{mod}")
                            else:
                                imports.add(f"{prefix}{mod}.{alias.name}")
                else:
                    for alias in stmt.names:
                        if alias.name != "*":
                            imports.add(f"{prefix}{alias.name}")

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                bases = [_unparse_safe(b) for b in node.bases]
                bases_str = f"({', '.join(b for b in bases if b)})" if bases else ""
                pub_methods = [
                    item.name
                    for item in node.body
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not item.name.startswith("_")
                ]
                methods_hint = ""
                if pub_methods:
                    shown = ", ".join(pub_methods[:6])
                    extra = f", +{len(pub_methods) - 6}" if len(pub_methods) > 6 else ""
                    methods_hint = f"  # methods: {shown}{extra}"
                symbols.append(
                    SymbolInfo(
                        name=node.name,
                        kind="class",
                        signature=f"class {node.name}{bases_str}{methods_hint}",
                        line=node.lineno,
                        exported=_is_exported(node.name),
                    )
                )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.append(
                    SymbolInfo(
                        name=node.name,
                        kind="function",
                        signature=_format_function_sig(node),
                        line=node.lineno,
                        exported=_is_exported(node.name),
                    )
                )
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id.isupper() and len(target.id) > 1:
                        symbols.append(
                            SymbolInfo(
                                name=target.id,
                                kind="const",
                                signature=target.id,
                                line=node.lineno,
                                exported=_is_exported(target.id),
                            )
                        )
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id.isupper()
                and len(node.target.id) > 1
                and node.value is not None
            ):
                symbols.append(
                    SymbolInfo(
                        name=node.target.id,
                        kind="const",
                        signature=node.target.id,
                        line=node.lineno,
                        exported=_is_exported(node.target.id),
                    )
                )

        # Decorator routes can live anywhere: app factories (create_app), registration
        # helpers, class bodies, or if/try blocks. Symbols stay module-level only.
        for stmt in _walk_statements(tree.body):
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                routes.extend(_extract_routes_from_decorators(stmt, rel_path))

        # Also catch Django urlpatterns path("...", view) without false-positive method calls
        has_django_urls_import = any(
            imp.startswith(("django.urls", "django.conf.urls")) for imp in imports
        )
        urlpatterns_nodes: list[ast.AST] = []
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == "urlpatterns" for t in stmt.targets):
                    urlpatterns_nodes.append(stmt.value)
            elif (
                isinstance(stmt, ast.AugAssign)
                and isinstance(stmt.target, ast.Name)
                and stmt.target.id == "urlpatterns"
            ):
                urlpatterns_nodes.append(stmt.value)

        django_roots: list[ast.AST] = (
            [tree] if has_django_urls_import else urlpatterns_nodes
        )
        for root_node in django_roots:
            for node in ast.walk(root_node):
                if not isinstance(node, ast.Call):
                    continue
                is_django_call = (
                    isinstance(node.func, ast.Name) and node.func.id in {"path", "re_path"}
                ) or (
                    has_django_urls_import
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"path", "re_path"}
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "urls"
                )
                if (
                    is_django_call
                    and len(node.args) >= 2
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    handler = _unparse_safe(node.args[1])
                    routes.append(
                        RouteInfo(
                            method="ANY",
                            path=node.args[0].value,
                            file=rel_path,
                            line=node.lineno,
                            handler=handler[:50],
                        )
                    )

        return ExtractionResult(
            symbols=symbols,
            imports=sorted(imports),
            routes=routes,
        )
