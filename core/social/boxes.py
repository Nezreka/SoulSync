"""sealed boxes: what a message is on its way to a friend.

NaCl's crypto_box (x25519, xsalsa20-poly1305), straight from libsodium by
PyNaCl. only the two servers can open one: metasync carries it and sees who,
when and how big, never what.

the bytes that go out are

    version (1) | the sender's public key (32) | the box

the sender's key comes along because it may have changed by the time the box
is picked up. it proves nothing by itself: whoever opens a box checks that
this friend really had that key (messages.py).

inside is a little json. it repeats the message's id and both profiles,
because crypto_box alone doesn't say which way a box went or how often:
metasync could hand somebody's own message back to them as if the friend had
written it, or an old one twice under a new id. and it's filled up with spaces to
a round size, so a "read" can't be told from a short message.
"""

from __future__ import annotations

import base64
import json
from typing import Any, Dict, Optional, Tuple

FORMAT = 1
KEY_BYTES = 32
NONCE_BYTES = 24
_HEAD = 1 + KEY_BYTES
_MAC = 16
# what metasync takes at most, and the text that always fits into it
BOX_MAX = 16 * 1024
TEXT_MAX = 4000
_ROUND = 256


class Unreadable(Exception):
    """not a box for us, or not one anybody honest made"""


def available() -> bool:
    """is the library there? an install that was only pulled may not have it yet"""
    try:
        import nacl.public  # noqa: F401
        return True
    except ImportError:
        return False


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def public_bytes(key: Any) -> Optional[bytes]:
    """a published key as bytes, None for anything that isn't one"""
    if not isinstance(key, str) or len(key) != 43:
        return None
    try:
        raw = base64.b64decode(key + "=", altchars=b"-_", validate=True)
    except ValueError:
        return None
    return raw if len(raw) == KEY_BYTES and b64url(raw) == key else None


def new_keypair() -> Tuple[str, str]:
    """(private, public), both base64url. the private one is encrypted before it's kept"""
    from nacl.public import PrivateKey

    key = PrivateKey.generate()
    return b64url(bytes(key)), b64url(bytes(key.public_key))


def seal(private: str, their_public: str, *, message_id: str, sender: str, recipient: str,
         inside: Dict[str, Any]) -> Dict[str, str]:
    """{"ciphertext", "nonce"}, ready to hand over. a new nonce every time, also
    when the same message goes out again"""
    from nacl.public import Box, PrivateKey, PublicKey
    from nacl.utils import random

    theirs = public_bytes(their_public)
    if theirs is None:
        raise ValueError("not a key")
    mine = PrivateKey(_private_bytes(private))
    text = json.dumps({**inside, "id": message_id, "from": sender, "to": recipient},
                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    room = BOX_MAX - _HEAD - _MAC
    if len(text) > room:
        raise ValueError("too long")
    text = text.ljust(min(room, -(-len(text) // _ROUND) * _ROUND))
    nonce = random(NONCE_BYTES)
    box = Box(mine, PublicKey(theirs)).encrypt(text, nonce).ciphertext
    return {"ciphertext": base64.b64encode(bytes([FORMAT]) + bytes(mine.public_key) + box).decode("ascii"),
            "nonce": base64.b64encode(nonce).decode("ascii")}


def sender_key(ciphertext: Any) -> str:
    """the key a box says it was sealed with"""
    raw = _raw(ciphertext, BOX_MAX)
    if len(raw) <= _HEAD + _MAC or raw[0] != FORMAT:
        raise Unreadable("not a box this version knows")
    return b64url(raw[1:_HEAD])


def open_box(private: str, ciphertext: Any, nonce: Any, *, message_id: str, sender: str,
             recipient: str) -> Dict[str, Any]:
    """what's inside. everything that isn't exactly right is Unreadable"""
    from nacl.exceptions import CryptoError
    from nacl.public import Box, PrivateKey, PublicKey

    theirs = public_bytes(sender_key(ciphertext))
    number = _raw(nonce, NONCE_BYTES)
    if theirs is None or len(number) != NONCE_BYTES:
        raise Unreadable("not a box this version knows")
    try:
        text = Box(PrivateKey(_private_bytes(private)), PublicKey(theirs)).decrypt(
            _raw(ciphertext, BOX_MAX)[_HEAD:], number)
        inside = json.loads(text)
    except (CryptoError, ValueError, RecursionError) as e:
        raise Unreadable("it doesn't open") from e
    if not isinstance(inside, dict) or (inside.get("id"), inside.get("from"), inside.get("to")) != (
            message_id, sender, recipient):
        raise Unreadable("it was made for somewhere else")
    return inside


def safety_code(one: str, other: str) -> str:
    """the same sixty digits on both sides, as long as both see the same two keys"""
    import hashlib

    keys = sorted(k for k in (public_bytes(one), public_bytes(other)) if k)
    if len(keys) != 2:
        return ""
    said = hashlib.sha512(b"soulsync messages 1" + keys[0] + keys[1]).digest()
    return " ".join(f"{int.from_bytes(said[i * 5:i * 5 + 5], 'big') % 100000:05d}" for i in range(12))


def _private_bytes(private: str) -> bytes:
    raw = base64.urlsafe_b64decode(private + "=" * (-len(private) % 4))
    if len(raw) != KEY_BYTES:
        raise ValueError("not a key")
    return raw


def _raw(text: Any, most: int) -> bytes:
    if not isinstance(text, str) or len(text) > (most + 2) // 3 * 4:
        raise Unreadable("not a box this version knows")
    try:
        return base64.b64decode(text, validate=True)
    except ValueError as e:
        raise Unreadable("not a box this version knows") from e


__all__ = ["BOX_MAX", "FORMAT", "NONCE_BYTES", "TEXT_MAX", "Unreadable", "available", "b64url",
           "new_keypair", "open_box", "public_bytes", "safety_code", "seal", "sender_key"]
