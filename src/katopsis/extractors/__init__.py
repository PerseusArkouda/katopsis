from __future__ import annotations

from pathlib import Path

from katopsis.extractors.base import BaseExtractor, ExtractionResult
from katopsis.extractors.generic import GenericExtractor
from katopsis.extractors.lexical import LexicalExtractor
from katopsis.extractors.python_ast import PythonAstExtractor
from katopsis.models import DiscoveredFile, FileRecord

_REGISTRY: dict[str, BaseExtractor] = {}
_FALLBACK = GenericExtractor()


def register_extractor(extractor: BaseExtractor) -> None:
    """Register an extractor for all languages it declares."""
    for lang in extractor.languages:
        _REGISTRY[lang] = extractor


def _init_default_extractors() -> None:
    register_extractor(LexicalExtractor())
    register_extractor(PythonAstExtractor())


_init_default_extractors()


def get_extractor(language: str) -> BaseExtractor:
    return _REGISTRY.get(language, _FALLBACK)


def extract_file(item: DiscoveredFile, *, content: str | None = None) -> FileRecord:
    """Extract symbols, imports, and routes using preloaded content when available."""
    if content is None:
        if item.content is not None:
            content = item.content
        else:
            try:
                content = Path(item.abs_path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                content = ""

    extractor = get_extractor(item.language)
    result: ExtractionResult = extractor.extract(content, item.rel_path, item.language)

    return FileRecord(
        rel_path=item.rel_path,
        language=item.language,
        size_bytes=item.size_bytes,
        loc=item.loc,
        is_test=item.is_test,
        is_config=item.is_config,
        is_entrypoint=item.is_entrypoint,
        is_generated=item.is_generated,
        role=item.role,
        symbols=result.symbols,
        imports=result.imports,
        routes=result.routes,
    )


__all__ = [
    "BaseExtractor",
    "ExtractionResult",
    "extract_file",
    "get_extractor",
    "register_extractor",
]