"""the secrets in a note's config: webhook urls, tokens, passwords and custom
header values.

kept encrypted at rest with the same fernet key as every other saved
credential (core.settings ConfigManager, the one OIDC refresh tokens and
scrobble tokens use). shown masked everywhere they leave the server, and a
masked value that comes back on save means "keep what you had".
"""

from __future__ import annotations

import copy
import json
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

from utils.logging_config import get_logger

from core.notify.channels import MASK

logger = get_logger("notify.vault")

# per channel, the fields that are secrets. a webhook url is one (discord and
# slack urls are the credential), so is a custom header (Authorization).
SECRET_FIELDS: Dict[str, Tuple[str, ...]] = {
    'discord_webhook': ('webhook_url',),
    'pushbullet': ('access_token',),
    'telegram': ('bot_token',),
    'ntfy': ('token', 'password'),
    'gotify': ('token',),
    'webhook': ('url', 'headers'),
}

_FERNET_PREFIX = 'gAAAAA'

# swapped in by tests; None means the app's key (core.settings)
_cipher: Optional[Tuple[Callable[[str], str], Callable[[str], Any]]] = None


def _ops():
    if _cipher is not None:
        return _cipher
    from core.settings import config_manager
    return config_manager._encrypt_value, config_manager._decrypt_value


def is_encrypted(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(_FERNET_PREFIX)


def encrypt(value: Any) -> Any:
    """a fernet token for a non-empty string; empty and already-encrypted
    values come back as they are."""
    if not isinstance(value, str) or not value or is_encrypted(value):
        return value
    enc, _dec = _ops()
    return enc(value)


def decrypt(value: Any) -> Any:
    """the plain value. plain text passes through, so a config saved before
    encryption still sends."""
    if not is_encrypted(value):
        return value
    _enc, dec = _ops()
    out = dec(value)
    # the app's decrypt turns text that looks like json back into a dict
    return out if isinstance(out, str) else json.dumps(out)


# ── masking ──────────────────────────────────────────────────────────────────

def is_masked(value: Any) -> bool:
    return isinstance(value, str) and MASK in value


def mask(value: Any) -> str:
    """dots plus the last four, so you can still tell two apart. a url keeps
    its scheme and host so you can see where it goes."""
    if not isinstance(value, str) or not value:
        return '' if value in (None, '') else MASK
    tail = value[-4:] if len(value) >= 12 else ''
    if value.startswith(('http://', 'https://')):
        try:
            parts = urlsplit(value)
            host = parts.hostname or ''
            if parts.port:
                host = f'{host}:{parts.port}'
            return f'{parts.scheme}://{host}/{MASK}{tail}'
        except ValueError:
            pass
    return MASK + tail


def _header_lines(raw: Any) -> List[Tuple[str, str]]:
    out = []
    for line in str(raw or '').split('\n'):
        if ':' in line:
            k, v = line.split(':', 1)
            out.append((k.strip(), v.strip()))
    return out


def mask_headers(raw: Any) -> str:
    """"Key: value" lines with every value masked; the names stay readable."""
    if not raw:
        return ''
    return '\n'.join(f'{k}: {mask(v) if v else ""}' for k, v in _header_lines(raw))


def mask_field(field: str, value: Any) -> Any:
    if field == 'headers':
        return mask_headers(value)
    return mask(value)


def _restore_headers(incoming: str, stored_options: Iterable[str]) -> Tuple[str, bool]:
    """each masked header value back to the stored value under the same name.
    (headers, ok): ok False when a masked value has nothing to come back to."""
    stored: Dict[str, List[str]] = {}
    for raw in stored_options:
        for k, v in _header_lines(raw):
            stored.setdefault(k.lower(), []).append(v)
    lines = []
    ok = True
    for k, v in _header_lines(incoming):
        if is_masked(v):
            hit = next((s for s in stored.get(k.lower(), []) if mask(s) == v), None)
            if hit is None:
                ok = False
                hit = ''
            v = hit
        lines.append(f'{k}: {v}')
    return '\n'.join(lines), ok


def restore_field(field: str, incoming: Any, stored_options: Iterable[Any]) -> Tuple[Any, bool]:
    """``incoming`` with a masked value swapped back for the stored one it
    stands for. (value, ok); ok False means it was masked and nothing stored
    matched, so the caller must not save the dots."""
    options = [s for s in stored_options if isinstance(s, str) and s]
    if field == 'headers':
        if not is_masked(incoming):
            return incoming, True
        return _restore_headers(incoming, options)
    if not is_masked(incoming):
        return incoming, True
    hit = next((s for s in options if mask(s) == incoming), None)
    return (hit, True) if hit is not None else (incoming, False)


# ── a channel config ─────────────────────────────────────────────────────────

def _fields(channel: str) -> Tuple[str, ...]:
    return SECRET_FIELDS.get(channel, ())


def encrypt_config(channel: str, config: Any) -> Any:
    if not isinstance(config, dict):
        return config
    out = dict(config)
    for f in _fields(channel):
        if out.get(f):
            out[f] = encrypt(out[f])
    return out


def decrypt_config(channel: str, config: Any) -> Any:
    if not isinstance(config, dict):
        return config
    out = dict(config)
    for f in _fields(channel):
        if out.get(f):
            out[f] = decrypt(out[f])
    return out


def mask_config(channel: str, config: Any) -> Any:
    """for the api: secrets shown masked, encrypted or not underneath."""
    if not isinstance(config, dict):
        return config
    out = dict(config)
    for f in _fields(channel):
        if out.get(f):
            out[f] = mask_field(f, decrypt(out[f]))
    return out


def config_secrets(channel: str, config: Any) -> List[str]:
    """every secret value in a config, for redacting log lines."""
    if not isinstance(config, dict):
        return []
    out = []
    for f in _fields(channel):
        v = decrypt(config.get(f))
        if not v:
            continue
        if f == 'headers':
            out.extend(val for _k, val in _header_lines(v) if val)
        else:
            out.append(str(v))
    return out


# ── automation step lists (then_actions) ─────────────────────────────────────

def _load_steps(raw: Any) -> List[Dict[str, Any]]:
    if isinstance(raw, list):
        return raw
    try:
        steps = json.loads(raw or '[]')
    except (TypeError, ValueError):
        return []
    return steps if isinstance(steps, list) else []


def map_steps(steps: Any, fn: Callable[[str, Dict[str, Any]], Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for step in _load_steps(steps):
        if not isinstance(step, dict):
            out.append(step)
            continue
        step = copy.deepcopy(step)
        if isinstance(step.get('config'), dict):
            step['config'] = fn(step.get('type') or '', step['config'])
        out.append(step)
    return out


def encrypt_steps(steps: Any) -> List[Dict[str, Any]]:
    return map_steps(steps, encrypt_config)


def decrypt_steps(steps: Any) -> List[Dict[str, Any]]:
    return map_steps(steps, decrypt_config)


def mask_steps(steps: Any) -> List[Dict[str, Any]]:
    return map_steps(steps, mask_config)


def steps_need_encrypting(steps: Any) -> bool:
    for step in _load_steps(steps):
        if not isinstance(step, dict) or not isinstance(step.get('config'), dict):
            continue
        for f in _fields(step.get('type') or ''):
            v = step['config'].get(f)
            if isinstance(v, str) and v and not is_encrypted(v):
                return True
    return False


class MaskedSecretLost(ValueError):
    """a masked value came back that matches nothing saved."""


def restore_steps(incoming: Any, stored: Any) -> List[Dict[str, Any]]:
    """incoming steps with masked secrets swapped back for the saved ones.

    matched by channel and field, by what the mask shows, not by position: a
    step that moved up or down still finds its secret. raises
    MaskedSecretLost when a masked value matches nothing, so the dots are
    never saved over a real url."""
    saved = decrypt_steps(stored)
    by_field: Dict[Tuple[str, str], List[Any]] = {}
    for step in saved:
        if isinstance(step, dict) and isinstance(step.get('config'), dict):
            for f in _fields(step.get('type') or ''):
                by_field.setdefault((step.get('type') or '', f), []).append(step['config'].get(f))
    out = []
    for step in _load_steps(incoming):
        if not isinstance(step, dict) or not isinstance(step.get('config'), dict):
            out.append(step)
            continue
        step = copy.deepcopy(step)
        channel = step.get('type') or ''
        for f in _fields(channel):
            value = step['config'].get(f)
            if not is_masked(value):
                continue
            restored, ok = restore_field(f, value, by_field.get((channel, f), []))
            if not ok:
                raise MaskedSecretLost(
                    f"The saved {f.replace('_', ' ')} for a {channel.replace('_', ' ')} step "
                    "couldn't be matched. Type it in again.")
            step['config'][f] = restored
        out.append(step)
    return out


__all__ = ['SECRET_FIELDS', 'MaskedSecretLost', 'config_secrets', 'decrypt', 'decrypt_config',
           'decrypt_steps', 'encrypt', 'encrypt_config', 'encrypt_steps', 'is_encrypted',
           'is_masked', 'mask', 'mask_config', 'mask_field', 'mask_steps', 'restore_field',
           'restore_steps', 'steps_need_encrypting']
