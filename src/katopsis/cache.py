from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any

from katopsis import __version__
from katopsis.models import DataModelInfo, DiscoveredFile, FileRecord, RouteInfo, SymbolInfo
from katopsis.storage import get_data_dir

CACHE_SCHEMA = 2
_CACHE_LOCK = threading.RLock()


def get_cache_path(root: Path) -> Path:
    """Return the deterministic cache file path for a repository root."""
    digest = hashlib.sha256(str(root.resolve()).encode("utf-8", errors="replace")).hexdigest()[:16]
    return get_data_dir() / "cache" / f"{digest}.json"


def load_repo_cache(root: Path) -> dict[str, dict[str, Any]]:
    """Load per-file extraction cache; return empty dict if missing, corrupt, or stale."""
    path = get_cache_path(root)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    if raw.get("schema") != CACHE_SCHEMA or raw.get("version") != __version__:
        return {}
    entries = raw.get("entries")
    if not isinstance(entries, dict):
        return {}
    return {k: v for k, v in entries.items() if isinstance(k, str) and isinstance(v, dict)}


def save_repo_cache(root: Path, entries: dict[str, dict[str, Any]]) -> None:
    """Atomically write the per-file extraction cache for a repository root."""
    path = get_cache_path(root)
    payload = {
        "schema": CACHE_SCHEMA,
        "version": __version__,
        "entries": dict(sorted(entries.items())),
    }
    with _CACHE_LOCK:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix="cache_", suffix=".tmp", dir=str(path.parent))
            fh = None
            try:
                fh = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
                with fh:
                    json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
                    fh.write("\n")
                os.replace(tmp_name, path)
            except OSError:
                if fh is None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
        except OSError:
            pass


def is_cache_hit(entry: dict[str, Any] | None, size_bytes: int, mtime_ns: int) -> bool:
    if not isinstance(entry, dict):
        return False
    return (
        entry.get("size") == size_bytes
        and entry.get("mtime_ns") == mtime_ns
        and isinstance(entry.get("loc"), int)
        and isinstance(entry.get("symbols"), list)
        and isinstance(entry.get("imports"), list)
        and isinstance(entry.get("routes"), list)
        and isinstance(entry.get("data_models"), list)
    )


def cache_entry_to_models(entry: dict[str, Any]) -> list[DataModelInfo]:
    """Reconstruct DataModelInfo entries from a validated cache entry."""
    raw = entry.get("data_models") or []
    return [
        DataModelInfo(
            name=str(m["name"]),
            kind=str(m["kind"]),
            file=str(m["file"]),
            line=int(m["line"]),
            fields=tuple(str(f) for f in m.get("fields", [])),
        )
        for m in raw
        if isinstance(m, dict)
    ]


def cache_entry_to_record(item: DiscoveredFile, entry: dict[str, Any]) -> FileRecord:
    """Reconstruct a FileRecord from a validated cache entry."""
    symbols = [
        SymbolInfo(
            name=str(s["name"]),
            kind=str(s["kind"]),
            signature=str(s["signature"]),
            line=int(s["line"]),
            exported=bool(s.get("exported", True)),
        )
        for s in entry["symbols"]
        if isinstance(s, dict)
    ]
    imports = [str(imp) for imp in entry["imports"] if isinstance(imp, str)]
    routes = [
        RouteInfo(
            method=str(r["method"]),
            path=str(r["path"]),
            file=str(r["file"]),
            line=int(r["line"]),
            handler=str(r.get("handler", "")),
        )
        for r in entry["routes"]
        if isinstance(r, dict)
    ]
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
        symbols=symbols,
        imports=imports,
        routes=routes,
    )


def record_to_cache_entry(
    item: DiscoveredFile,
    record: FileRecord,
    data_models: list[DataModelInfo] | None = None,
) -> dict[str, Any]:
    """Serialize a FileRecord and its extracted schemas into a compact cache entry."""
    return {
        "size": item.size_bytes,
        "mtime_ns": item.mtime_ns,
        "loc": record.loc,
        "is_generated": record.is_generated,
        "symbols": [asdict(s) for s in record.symbols],
        "imports": list(record.imports),
        "routes": [asdict(r) for r in record.routes],
        "data_models": [
            {
                "name": m.name,
                "kind": m.kind,
                "file": m.file,
                "line": m.line,
                "fields": list(m.fields),
            }
            for m in (data_models or [])
        ],
    }
