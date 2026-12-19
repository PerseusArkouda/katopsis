# Human & Agent Guidelines

- Core package (`src/katopsis/`) MUST remain zero-dependency (Python 3.10+ stdlib only).
- All outputs MUST be 100% deterministic (sorted keys, stable ordering, POSIX relative paths).
- UI (`src/katopsis/ui/`) consumes the core engine API; never duplicate extraction logic in UI code.
- Run `pytest` and `ruff check .` before committing.
