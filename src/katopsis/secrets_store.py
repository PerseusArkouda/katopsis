"""Zero-dependency local encrypted storage for optional Benchmark API keys.

Uses Windows DPAPI (crypt32) on Windows, and an authenticated SHA-256-CTR +
HMAC-SHA256 cipher backed by a per-user 0600 keystore file on macOS/Linux.
Never stores keys inside scanned project repositories.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import json
import os
import secrets
import sys
import tempfile
import threading
from ctypes import wintypes
from pathlib import Path

from katopsis.storage import get_data_dir

_SECRETS_LOCK = threading.RLock()
_SECRETS_FILENAME = "bench_secrets.json"
_KEYSTORE_FILENAME = ".keystore"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


def get_secrets_path(data_dir: Path | None = None) -> Path:
    root = data_dir if data_dir is not None else get_data_dir()
    return root / _SECRETS_FILENAME


def _get_keystore_path(data_dir: Path | None = None) -> Path:
    root = data_dir if data_dir is not None else get_data_dir()
    return root / _KEYSTORE_FILENAME


def _chmod_private(path: Path) -> None:
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _atomic_write_text(path: Path, text: str) -> None:
    if path.is_symlink():
        raise PermissionError(f"Refusing to overwrite symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="sec_", suffix=".tmp", dir=str(path.parent))
    fh = None
    try:
        fh = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        with fh:
            fh.write(text)
        _chmod_private(Path(tmp_name))
        os.replace(tmp_name, path)
        _chmod_private(path)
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
        raise


def _dpapi_protect(plaintext: bytes) -> bytes:
    class _DataBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]

    in_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    in_blob = _DataBlob(len(plaintext), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DataBlob()

    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "KatopsisBenchmarkKey",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("Windows DPAPI CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    class _DataBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]

    in_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    in_blob = _DataBlob(len(ciphertext), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DataBlob()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("Windows DPAPI CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _load_or_create_master_key(data_dir: Path | None = None, *, create: bool = True) -> bytes | None:
    ks_path = _get_keystore_path(data_dir)
    if ks_path.is_symlink():
        return None
    if ks_path.is_file():
        try:
            raw = base64.b64decode(ks_path.read_text(encoding="utf-8").strip().encode("ascii"))
            if len(raw) == 32:
                return raw
        except (OSError, ValueError):
            return None
        return None
    if not create:
        return None
    master_key = secrets.token_bytes(32)
    encoded = base64.b64encode(master_key).decode("ascii") + "\n"
    _atomic_write_text(ks_path, encoded)
    return master_key


def _derive_subkeys(master_key: bytes) -> tuple[bytes, bytes]:
    enc_key = hashlib.sha256(b"katopsis-enc:" + master_key).digest()
    mac_key = hashlib.sha256(b"katopsis-mac:" + master_key).digest()
    return enc_key, mac_key


def _xor_keystream(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    offset = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        chunk_len = min(len(block), len(data) - offset)
        for i in range(chunk_len):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += chunk_len
        counter += 1
    return bytes(out)


def _encrypt_v1(plaintext: bytes, data_dir: Path | None = None) -> str:
    master_key = _load_or_create_master_key(data_dir, create=True)
    if master_key is None:
        raise OSError("Could not initialize local keystore")
    enc_key, mac_key = _derive_subkeys(master_key)
    nonce = secrets.token_bytes(16)
    ct = _xor_keystream(plaintext, enc_key, nonce)
    mac = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
    return (
        "v1:"
        + base64.b64encode(nonce).decode("ascii")
        + ":"
        + base64.b64encode(ct).decode("ascii")
        + ":"
        + base64.b64encode(mac).decode("ascii")
    )


def _decrypt_v1(token: str, data_dir: Path | None = None) -> bytes:
    parts = token.split(":")
    if len(parts) != 4 or parts[0] != "v1":
        raise ValueError("Invalid encrypted payload format")
    master_key = _load_or_create_master_key(data_dir, create=False)
    if master_key is None:
        raise ValueError("Local keystore missing")
    nonce = base64.b64decode(parts[1].encode("ascii"))
    ct = base64.b64decode(parts[2].encode("ascii"))
    mac = base64.b64decode(parts[3].encode("ascii"))
    enc_key, mac_key = _derive_subkeys(master_key)
    expected_mac = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected_mac):
        raise ValueError("Encrypted payload integrity check failed")
    return _xor_keystream(ct, enc_key, nonce)


def _encrypt_value(plaintext: str, data_dir: Path | None = None) -> str:
    raw = plaintext.encode("utf-8")
    if sys.platform == "win32":
        try:
            protected = _dpapi_protect(raw)
            return "dpapi:" + base64.b64encode(protected).decode("ascii")
        except (OSError, AttributeError):
            pass
    return _encrypt_v1(raw, data_dir=data_dir)


def _decrypt_value(encoded: str, data_dir: Path | None = None) -> str:
    if not isinstance(encoded, str) or not encoded:
        return ""
    try:
        if encoded.startswith("dpapi:"):
            if sys.platform != "win32":
                return ""
            raw = base64.b64decode(encoded[6:].encode("ascii"))
            return _dpapi_unprotect(raw).decode("utf-8")
        if encoded.startswith("v1:"):
            return _decrypt_v1(encoded, data_dir=data_dir).decode("utf-8")
    except (OSError, ValueError, UnicodeDecodeError, AttributeError):
        return ""
    return ""


def _read_store(data_dir: Path | None = None) -> dict[str, str]:
    path = get_secrets_path(data_dir)
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        str(k).strip().lower(): str(v)
        for k, v in raw.items()
        if isinstance(k, str) and isinstance(v, str) and k.strip() and v
    }


def _write_store(entries: dict[str, str], data_dir: Path | None = None) -> None:
    path = get_secrets_path(data_dir)
    payload = json.dumps(entries, indent=2, sort_keys=True) + "\n"
    _atomic_write_text(path, payload)


def save_api_key(provider: str, api_key: str, *, data_dir: Path | None = None) -> None:
    """Encrypt and save an API key for a provider under katopsis_data."""
    key_name = provider.strip().lower()
    secret = api_key.strip()
    if not key_name or not secret:
        return
    with _SECRETS_LOCK:
        entries = _read_store(data_dir)
        entries[key_name] = _encrypt_value(secret, data_dir=data_dir)
        _write_store(entries, data_dir)


def load_api_key(provider: str, *, data_dir: Path | None = None) -> str:
    """Load and decrypt a saved API key, returning '' if missing or unreadable."""
    key_name = provider.strip().lower()
    if not key_name:
        return ""
    with _SECRETS_LOCK:
        entries = _read_store(data_dir)
        encoded = entries.get(key_name, "")
        return _decrypt_value(encoded, data_dir=data_dir) if encoded else ""


def delete_api_key(provider: str, *, data_dir: Path | None = None) -> bool:
    """Delete a saved API key for a provider. Returns True if an entry was removed."""
    key_name = provider.strip().lower()
    if not key_name:
        return False
    with _SECRETS_LOCK:
        entries = _read_store(data_dir)
        if key_name not in entries:
            return False
        del entries[key_name]
        _write_store(entries, data_dir)
        return True


def list_saved_providers(
    providers: tuple[str, ...] = ("gemini", "openai", "anthropic"),
    *,
    data_dir: Path | None = None,
) -> dict[str, bool]:
    """Return presence booleans only (never raw keys) for saved encrypted API keys."""
    with _SECRETS_LOCK:
        entries = _read_store(data_dir)
        return {name: bool(entries.get(name.lower())) for name in providers}
