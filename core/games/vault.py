"""games-side secrets kept encrypted at rest (#2777): the RomM password and
API token. same fernet key as every other saved credential (core.settings
ConfigManager, the one core/notify/vault.py uses). a value saved before
encryption reads back as it is."""

from __future__ import annotations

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


def is_encrypted(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(_FERNET_PREFIX)


def encrypt(value: str) -> str:
    if not isinstance(value, str) or not value or is_encrypted(value):
        return value
    enc, _dec = _ops()
    return enc(value)


def decrypt(value: str) -> str:
    if not is_encrypted(value):
        return value
    _enc, dec = _ops()
    out = dec(value)
    # a value that still reads as a token didn't decrypt (the key changed):
    # never send the token itself as the password
    if not isinstance(out, str) or is_encrypted(out):
        return ""
    return out
