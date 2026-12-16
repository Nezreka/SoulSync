"""games-side secrets kept encrypted at rest (#2777): the RomM password and
API token. same fernet key as every other saved credential (core.settings
ConfigManager, the one core/notify/vault.py uses). a value saved before
encryption reads back as it is."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

_FERNET_PREFIX = "gAAAAA"

# swapped in by tests; None means the app's key (core.settings)
_cipher: tuple[Callable[[str], str], Callable[[str], Any]] | None = None


def _ops():
    if _cipher is not None:
        return _cipher
    from core.settings import config_manager

    return config_manager._encrypt_value, config_manager._decrypt_value


# what this module writes: a marker, then a fernet token of the value as
# JSON. the marker tells a stored secret from a typed one, and the JSON
# keeps a password that itself looks like a token or like JSON exactly as
# typed (the app's decrypt would otherwise parse '{...}' into a dict)
_MARKER = "gsv1:"


def is_encrypted(value: Any) -> bool:
    return isinstance(value, str) and (value.startswith(_MARKER) or value.startswith(_FERNET_PREFIX))


def encrypt(value: str) -> str:
    if not isinstance(value, str) or not value:
        return value
    enc, _dec = _ops()
    return _MARKER + enc(json.dumps(value))


def decrypt(value: str) -> str:
    """the plain value, or "" when it can't be read (the key changed): a
    token is never sent as the password"""
    if not isinstance(value, str) or not value:
        return value
    _enc, dec = _ops()
    if value.startswith(_MARKER):
        out = dec(value[len(_MARKER):])
        if not isinstance(out, str) or out.startswith(_FERNET_PREFIX):
            return ""
        try:
            plain = json.loads(out)
        except ValueError:
            return ""
        return plain if isinstance(plain, str) else ""
    if value.startswith(_FERNET_PREFIX):
        # written before the marker: the app's own format
        out = dec(value)
        if not isinstance(out, str) or out.startswith(_FERNET_PREFIX):
            return ""
        return out
    return value
