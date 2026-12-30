"""a worker proves itself the way a friend server does: every request
signed with its own Ed25519 key, over the same canonical string the
connect identity uses (core/connect/identity.py), inside the same
five-minute window (the pattern of verify_server in
core/player/share_links.py). the server keeps only the public key.

the decision itself is one question: is the signature the paired key's,
and is that key still welcome here. a worker key opens the worker
channel and nothing else; the web_server gate refuses it anywhere else
in the app.
"""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Optional

from core.connect.identity import b64url_decode, canonical_request_string

# how far a worker's clock may drift from this server's, in seconds.
# generous on purpose: these are home machines, and the refusal says
# plainly when the clock is the problem so the owner can fix it.
WINDOW_S = 300

# the biggest body a worker sends is one song's numbers, some 20 kb. read
# before anybody knows who's asking, so it has to have an end
MAX_BODY = 1024 * 1024

# the one exception: a thumbnails job's sheet upload, one sheet a request
# (core/workers/service.py has the same limit for a sheet). the gate reads
# the body before it can check the signature over it, so only a key that is
# paired gets this much read into memory (web_server's gate)
MAX_RESULT_FILE_BODY = 32 * 1024 * 1024
# and a finished job: the fingerprint of an hour-long mix is 2.7 mb
MAX_RESULT_BODY = 4 * 1024 * 1024


import re

# the one path shape that earns the raised cap: a sheet upload to a
# job's result-file door, nothing else. this is matched in the gate
# before the signer is known, so a substring anywhere else in a path
# (a heartbeat lookalike, a claim path with the words in it) must not
# widen the cap a stranger's body is read under
_RESULT_FILE_PATH = re.compile(r"^/api/workers/jobs/[^/]+/result-file/\d+\.jpg$")
_RESULT_PATH = re.compile(r"^/api/workers/jobs/[^/]+/result$")


def body_cap(path: str) -> int:
    """the body cap for one worker-channel path."""
    if _RESULT_FILE_PATH.match(path or ""):
        return MAX_RESULT_FILE_BODY
    if _RESULT_PATH.match(path or ""):
        return MAX_RESULT_BODY
    return MAX_BODY

# what a paired worker may ask for. everything else under /api/workers is
# the owner's: a worker switching itself on, or approving the next one, is
# exactly what pairing doesn't give it
_CHANNEL = ("/api/workers/heartbeat", "/api/workers/jobs/")

HEADER_ID = "X-Worker-Id"
HEADER_PUBKEY = "X-Worker-Pubkey"
HEADER_TIMESTAMP = "X-Worker-Timestamp"
HEADER_NONCE = "X-Worker-Nonce"
HEADER_SIGNATURE = "X-Worker-Signature"


class Refusal(Exception):
    """a worker request the channel will not serve, with the answer."""

    def __init__(self, status: int, code: str, words: str):
        super().__init__(words)
        self.status = status
        self.code = code
        self.words = words


def asks(headers) -> bool:
    """does this request present itself as a worker at all."""
    return bool(headers.get(HEADER_ID))


def on_channel(path: str) -> bool:
    return path == _CHANNEL[0] or path.startswith(_CHANNEL[1])


def verify(headers, method: str, path: str, body: bytes, *,
           now: float) -> tuple[bytes, str]:
    """check the signature on one request. returns (public key bytes,
    lookup id). every failure is a Refusal; a clock that is merely
    wrong gets its own refusal so the owner hears the real reason."""
    raw_id = (headers.get(HEADER_ID) or "").strip().lower()
    raw_key = headers.get(HEADER_PUBKEY) or ""
    raw_sig = headers.get(HEADER_SIGNATURE) or ""
    raw_ts = headers.get(HEADER_TIMESTAMP) or ""
    nonce = headers.get(HEADER_NONCE) or ""
    try:
        public_key = b64url_decode(raw_key)
        signature = b64url_decode(raw_sig)
        timestamp = int(raw_ts)
    except Exception:  # noqa: BLE001 - any malformed header is one refusal
        raise Refusal(401, "bad_worker_key", "that worker key does not check out") from None
    if len(public_key) != 32 or hashlib.sha256(public_key).hexdigest() != raw_id:
        raise Refusal(401, "bad_worker_key", "that worker key does not check out")
    if not nonce:
        raise Refusal(401, "bad_worker_key", "that worker key does not check out")
    if abs(now - timestamp) > WINDOW_S:
        raise Refusal(403, "clock",
                      "your computer's clock is more than five minutes away "
                      "from this server's; fix the clock and the worker will "
                      "be let in")
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(public_key).verify(
            signature, canonical_request_string(method, path, timestamp, nonce, body).encode("utf-8"))
    except Exception:  # noqa: BLE001 - InvalidSignature or a bad shape
        raise Refusal(401, "bad_signature", "that worker key does not check out") from None
    return public_key, raw_id


def decide(row: Optional[sqlite3.Row]) -> Optional[Refusal]:
    """is this paired key still welcome. None means let it through.
    'enabled' is deliberately not asked here: a switched-off worker
    still heartbeats and hears that it is off; only the job door looks
    at the switch."""
    if row is None:
        return Refusal(401, "worker_unknown",
                       "this worker is not paired with this server")
    if row["revoked_at"] is not None:
        return Refusal(401, "worker_revoked",
                       "this worker was revoked on the server; pair it again "
                       "from Settings if that was a mistake")
    return None
