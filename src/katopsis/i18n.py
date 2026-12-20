from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from katopsis.storage import get_data_dir

_COMMON_LANG_NAMES: dict[str, str] = {
    "ar": "Arabic",
    "bg": "Bulgarian",
    "cs": "Czech",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "es": "Spanish",
    "fi": "Finnish",
    "fr": "French",
    "he": "Hebrew",
    "hi": "Hindi",
    "hu": "Hungarian",
    "id": "Indonesian",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "nl": "Dutch",
    "no": "Norwegian",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "sv": "Swedish",
    "th": "Thai",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "vi": "Vietnamese",
    "zh": "Chinese",
}


def get_builtin_locales_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "katopsis" / "ui" / "static" / "locales"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parent / "ui" / "static" / "locales"


def get_primary_user_locales_dir() -> Path:
    return get_data_dir() / "locales"


def get_user_locales_dirs() -> list[Path]:
    dirs: list[Path] = []
    # Legacy folders loaded first so katopsis_data/locales has highest priority.
    legacy_home = Path.home() / ".katopsis" / "locales"
    dirs.append(legacy_home)
    if getattr(sys, "frozen", False):
        exe_locales = Path(sys.executable).resolve().parent / "locales"
        if exe_locales not in dirs:
            dirs.append(exe_locales)
    primary = get_primary_user_locales_dir()
    if primary not in dirs:
        dirs.append(primary)
    return dirs


def _read_locale_file(path: Path) -> tuple[str, dict[str, Any]] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    meta = raw.get("_meta")
    if not isinstance(meta, dict):
        meta = {}
    code = str(meta.get("code") or path.stem).strip().lower()
    if not code:
        return None
    name = str(meta.get("name") or code.upper()).strip()
    ai_name = str(meta.get("ai_language_name") or _COMMON_LANG_NAMES.get(code, name)).strip()
    normalized = dict(raw)
    normalized["_meta"] = {
        "code": code,
        "name": name,
        "ai_language_name": ai_name,
    }
    return code, normalized


def load_locales(
    builtin_dir: Path | None = None,
    user_dirs: list[Path] | None = None,
) -> dict[str, dict[str, Any]]:
    """Load built-in and user drop-in locale JSON files with English fallback."""
    b_dir = builtin_dir if builtin_dir is not None else get_builtin_locales_dir()
    u_dirs = user_dirs if user_dirs is not None else get_user_locales_dirs()

    raw_locales: dict[str, dict[str, Any]] = {}
    for directory in [b_dir, *u_dirs]:
        if not directory.is_dir():
            continue
        for json_file in sorted(directory.glob("*.json")):
            parsed = _read_locale_file(json_file)
            if parsed:
                code, data = parsed
                existing = raw_locales.get(code)
                if existing is None:
                    raw_locales[code] = data
                else:
                    merged_entry = dict(existing)
                    for k, v in data.items():
                        if k != "_meta" and isinstance(v, str):
                            merged_entry[k] = v
                    merged_meta = dict(existing.get("_meta", {}))
                    merged_meta.update(data.get("_meta", {}))
                    merged_entry["_meta"] = merged_meta
                    raw_locales[code] = merged_entry

    base_en = raw_locales.get("en", {})
    merged: dict[str, dict[str, Any]] = {}
    for code, data in sorted(raw_locales.items()):
        combined = {k: v for k, v in base_en.items() if k != "_meta"}
        for k, v in data.items():
            if k != "_meta" and isinstance(v, str):
                combined[k] = v
        combined["_meta"] = data["_meta"]
        merged[code] = combined
    return merged


def resolve_ai_language(lang: str, locales: dict[str, dict[str, Any]] | None = None) -> str:
    """Resolve a language code/name into a display string for AI_CODEBASE_MAP.md.

    Returns an empty string for default/English so existing English maps stay unchanged.
    """
    cleaned = (lang or "").strip()
    if not cleaned:
        return ""
    lowered = cleaned.lower()
    if lowered in {"en", "english", "default"}:
        return ""

    loaded = locales if locales is not None else load_locales()
    if lowered in loaded:
        meta = loaded[lowered]["_meta"]
        return f"{meta['ai_language_name']} ({meta['code']})"

    for code, data in loaded.items():
        meta = data["_meta"]
        if lowered in {meta["name"].lower(), meta["ai_language_name"].lower()}:
            return f"{meta['ai_language_name']} ({code})"

    if lowered in _COMMON_LANG_NAMES:
        return f"{_COMMON_LANG_NAMES[lowered]} ({lowered})"

    return cleaned
