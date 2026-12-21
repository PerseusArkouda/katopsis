# Human & Agent Guidelines

- Core package (`src/katopsis/`) MUST remain zero-dependency (Python 3.10+ stdlib only).
- All outputs MUST be 100% deterministic (sorted keys, stable ordering, POSIX relative paths).
- UI (`src/katopsis/ui/`) consumes the core engine API; never duplicate extraction logic in UI code.
- Run `pytest` and `ruff check .` before committing.

## Codebase Map

- Read `AI_CODEBASE_MAP.md` before exploring the repository to understand architecture, entry points, routes, and verified commands. After structural changes (or before committing), run `katopsis scan .` to keep it up to date.

## Communication & Terminal Preferences

- Terminal commands provided for the user to run MUST always be single-line one-liners (never multi-line PowerShell backtick commands).
- Never use em dashes (`—`) in any written text or responses.
- Community/social replies drafted for the user MUST be plain text (no markdown formatting, no bold, no bullet points) unless the user explicitly asks otherwise.
- Whenever preparing or doing a release, always update `CHANGELOG.md` with the new version entry and also provide ready-to-use release notes in the response.
