"""API keys: who may call the API, and under which name.

``T2SQL_API_KEYS`` holds ``name:key`` pairs separated by commas. The name is not secret: it goes
into the audit log and ties a pending confirmation to whoever asked. Keys are compared by
SHA-256 digest, and no error message here ever contains one.
"""

from __future__ import annotations

import hashlib
import re
import secrets

MIN_KEY_CHARS = 20
_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _digest(key: str) -> bytes:
    return hashlib.sha256(key.encode()).digest()


def parse_api_keys(raw: str) -> dict[str, bytes]:
    """Return ``{name: key digest}``. Raises ValueError on anything malformed.

    Blank means no keys. Anything else must be valid in full: skipping a bad entry could leave
    the API open, or lock someone out, without a word. Errors name the entry by position,
    because a malformed entry may itself be a key.
    """
    if not raw.strip():
        return {}
    keys: dict[str, bytes] = {}
    for i, entry in enumerate(raw.split(","), start=1):
        name, _, key = entry.strip().partition(":")
        if not key or not _NAME.fullmatch(name):
            raise ValueError(
                f"entry {i} must look like name:key, with a name of letters, digits, - or _"
            )
        if len(key) < MIN_KEY_CHARS:
            raise ValueError(f"the key in entry {i} is shorter than {MIN_KEY_CHARS} characters")
        if not re.fullmatch(r"[!-~]+", key):
            raise ValueError(f"the key in entry {i} has spaces or non-ASCII characters")
        if name in keys:
            raise ValueError(f"entry {i} repeats a name used earlier")
        if _digest(key) in keys.values():
            raise ValueError(f"entry {i} repeats a key used earlier")
        keys[name] = _digest(key)
    return keys


def find_caller(keys: dict[str, bytes], presented: str) -> str | None:
    """Return the name that owns the presented key, or None. Always checks every key."""
    digest = _digest(presented)
    caller = None
    for name, expected in keys.items():
        if secrets.compare_digest(digest, expected):
            caller = name
    return caller
