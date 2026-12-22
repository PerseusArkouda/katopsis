# Human & Agent Guidelines

- Core package (`src/katopsis/`) MUST remain zero-dependency (Python 3.10+ stdlib only).
- All outputs MUST be 100% deterministic (sorted keys, stable ordering, POSIX relative paths).
- UI (`src/katopsis/ui/`) consumes the core engine API; never duplicate extraction logic in UI code.
- Run `pytest` and `ruff check .` before committing.

## Codebase Map (Katopsis)

- `AI_CODEBASE_MAP.md` is an optional deterministic routing index. Read it once for broad architecture, entry-point, route, or dependency orientation before wide searches; skip it when target files are known or for small edits, and do not reload it each turn or in subagents.
- Targeted module slice (large repos): `katopsis scan . --focus <term> --hops 2 --stdout` (or `katopsis scan . --workspaces` for monorepos).
- Changes / drift: `katopsis diff . --stdout` | `katopsis check .`.
- Refresh after structural changes or before committing (if no git hook): `katopsis scan .`.

## Communication & Terminal Preferences

- Terminal commands provided for the user to run MUST always be single-line one-liners (never multi-line PowerShell backtick commands).
- Never use em dashes (`—`) in any written text or responses.
- Community/social replies drafted for the user MUST be plain text (no markdown formatting, no bold, no bullet points) unless the user explicitly asks otherwise.
- Whenever preparing or doing a release, always update `CHANGELOG.md` with the new version entry and also provide ready-to-use release notes in the response.
