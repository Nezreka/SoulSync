"""identify sessions: a phone is listening, this server is answering.

a session is memory only (design section 7: identification is
transient, audio is never stored). the app streams short audio
segments; each one is decoded with ffmpeg, the decoded PCM is
accumulated, and the one fp v1 extractor runs on the accumulated PCM
after every segment. from about 3 seconds in, each new extraction asks
the node for a local match; at about 5 seconds, with no strong local
hit, the network ask fires once (and only when the network-ask setting
is on). a strong answer ends the session early — that is what makes
the capture adaptive under its 12 second cap.

nothing here is persisted: no table, no file, no log of the audio or
the landmarks. sessions expire minutes after they start, finished or
not, and expiring throws the audio away with the rest.
"""

from __future__ import annotations

import subprocess
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from core.hear import client as hear_client
from core.hear import fpv1
from utils.logging_config import get_logger

logger = get_logger("hear.sessions")

SESSION_TTL_S = 300.0          # a session nobody finishes is gone in minutes
MAX_SESSIONS = 64              # bounded, like everything that holds audio
MAX_CHUNK_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 24 * 1024 * 1024
LOCAL_FROM_S = 3.0             # local identify runs from about here
NETWORK_AT_S = 5.0             # the network ask fires once, about here
CAPTURE_CAP_S = 12.0           # design section 5: adaptive, 12 s cap
# expected landmark yield is fp v1's measured rate (about 58/s of
# audio); a capture yielding under a tenth of that after a fair listen
# is too quiet or mostly noise, and the honest answer is couldnt_hear
MIN_LANDMARK_RATE = 6.0
COULDNT_HEAR_FROM_S = 5.0
FFMPEG_TIMEOUT_S = 30

STATE_LISTENING = "listening"
STATE_MATCHED = "matched"
STATE_SEARCHING = "searching_wider"
STATE_NO_MATCH = "no_match"
STATE_COULDNT_HEAR = "couldnt_hear"
DONE_STATES = (STATE_MATCHED, STATE_NO_MATCH, STATE_COULDNT_HEAR)


class HearError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def decode_segment(data: bytes) -> np.ndarray:
    """one independently-decodable segment to mono float32 PCM at the
    fp sample rate, via ffmpeg reading the bytes on stdin (it sniffs
    the format itself, so wav/pcm/opus all work the same)"""
    cmd = ["ffmpeg", "-v", "error", "-i", "-",
           "-ac", "1", "-ar", str(fpv1.SAMPLE_RATE), "-f", "s16le", "-"]
    try:
        out = subprocess.run(cmd, input=data, capture_output=True,
                             check=True, timeout=FFMPEG_TIMEOUT_S).stdout
    except subprocess.CalledProcessError as e:
        detail = (e.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise HearError("undecodable", detail[-1] if detail else
                        "that audio segment could not be decoded") from e
    except subprocess.TimeoutExpired as e:
        raise HearError("decode_timeout", "that audio segment took too long to decode", 504) from e
    except FileNotFoundError as e:
        raise HearError("engine_unavailable", "ffmpeg is not available on this server", 503) from e
    pcm = np.frombuffer(out, dtype=np.int16).astype(np.float32)
    return pcm / 32768.0


class Session:
    def __init__(self, session_id: str, *, config: Any,
                 identify: Optional[Callable[..., tuple]] = None,
                 decode: Optional[Callable[[bytes], np.ndarray]] = None,
                 extract: Optional[Callable[[np.ndarray], tuple]] = None,
                 in_library: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]] = None,
                 now: float = 0.0):
        self.id = session_id
        self.config = config
        self._identify = identify
        self._decode = decode or decode_segment
        self._extract = extract or (lambda pcm: fpv1.extract_landmarks(pcm))
        self._in_library = in_library
        self.created_at = now or time.time()
        self.expires_at = self.created_at + SESSION_TTL_S
        self.state = STATE_LISTENING
        self.result: Optional[Dict[str, Any]] = None
        self.pcm: Optional[np.ndarray] = None
        self.total_bytes = 0
        self.last_seq = -1
        self.network_fired = False
        self.network_asked = False
        self.landmark_count = 0
        self.lock = threading.Lock()

    @property
    def duration_s(self) -> float:
        return (len(self.pcm) / fpv1.SAMPLE_RATE) if self.pcm is not None else 0.0

    def _cfg(self, key: str, default: Any) -> Any:
        cfg = self.config
        if cfg is None:
            return default
        if callable(cfg):
            return cfg(key, default)
        getter = getattr(cfg, "get", None)
        return getter(key, default) if callable(getter) else default

    def network_allowed(self) -> bool:
        v = self._cfg("hear.network_ask_enabled", False)
        if isinstance(v, str):
            return v.strip().lower() not in ("0", "false", "off", "no", "")
        return bool(v)

    def add_chunk(self, data: bytes, seq: Optional[int], is_final: bool) -> Dict[str, Any]:
        with self.lock:
            if self.state in DONE_STATES:
                return self.view()
            if seq is not None:
                if seq <= self.last_seq:
                    return self.view()   # a retry of a segment already counted
                self.last_seq = int(seq)
            if len(data) > MAX_CHUNK_BYTES or self.total_bytes + len(data) > MAX_TOTAL_BYTES:
                raise HearError("too_large", "that capture is too big", 413)
            pcm = self._decode(data)
            self.total_bytes += len(data)
            self.pcm = pcm if self.pcm is None else np.concatenate([self.pcm, pcm])
            duration = self.duration_s
            hashes, offsets = self._extract(self.pcm)
            self.landmark_count = len(hashes)
            if duration >= LOCAL_FROM_S and self.landmark_count:
                blob = fpv1.encode_blob(hashes, offsets)
                self._ask(blob, duration, network=False)
            if (self.state not in DONE_STATES and duration >= NETWORK_AT_S
                    and not self.network_fired):
                self.network_fired = True
                if self.network_allowed() and self.landmark_count:
                    self.network_asked = True
                    self.state = STATE_SEARCHING
                    blob = fpv1.encode_blob(hashes, offsets)
                    self._ask(blob, duration, network=True)
            if self.state not in DONE_STATES:
                if duration >= COULDNT_HEAR_FROM_S and \
                        self.landmark_count < MIN_LANDMARK_RATE * duration:
                    self.state = STATE_COULDNT_HEAR
                elif is_final or duration >= CAPTURE_CAP_S:
                    self.state = STATE_NO_MATCH
            return self.view()

    def _ask(self, blob: bytes, duration: float, *, network: bool) -> None:
        identify = self._identify or (lambda **kw: hear_client.identify(self.config, **kw))
        try:
            ok, answer = identify(blob=blob, duration_s=duration, network=network)
        except Exception:  # noqa: BLE001 - a failed ask is no answer, not a dead session
            logger.debug("hear identify ask failed", exc_info=True)
            return
        if not ok or not isinstance(answer, dict):
            return
        tier = answer.get("tier")
        if tier not in ("match", "likely"):
            return
        if not network and tier != "match":
            return   # local-first: only a strong local hit answers early
        result: Dict[str, Any] = {
            "tier": tier,
            "source": answer.get("source") or ("network" if network else "local"),
            "recording": answer.get("recording") or {},
            "score": answer.get("score"),
            "margin": answer.get("margin"),
            "witnesses": answer.get("witnesses"),
        }
        if answer.get("blob_digest"):
            result["blob_digest"] = answer["blob_digest"]
        if answer.get("track_id") is not None:
            result["track_id"] = answer["track_id"]
        found = self._in_library(result) if self._in_library is not None else None
        if found:
            result["in_library"] = True
            result["track_id"] = found.get("track_id", result.get("track_id"))
        else:
            result["in_library"] = bool(result.get("track_id") is not None
                                        and result.get("source") == "local")
        self.result = result
        self.state = STATE_MATCHED

    def view(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"session_id": self.id, "state": self.state,
                               "duration_s": round(self.duration_s, 2),
                               "network_asked": self.network_asked}
        if self.result is not None:
            out["result"] = self.result
        return out

    def discard(self) -> None:
        self.pcm = None


class SessionStore:
    """the live sessions, in memory only, expiring in minutes"""

    def __init__(self, *, config: Any = None, **session_kw: Any):
        self._config = config
        self._session_kw = session_kw
        self._sessions: Dict[str, Session] = {}
        self._lock = threading.Lock()

    def create(self) -> Session:
        with self._lock:
            self._prune()
            if len(self._sessions) >= MAX_SESSIONS:
                raise HearError("busy", "too many listen sessions at once, try again in a moment", 429)
            session = Session(uuid.uuid4().hex, config=self._config, **self._session_kw)
            self._sessions[session.id] = session
            return session

    def get(self, session_id: str) -> Optional[Session]:
        with self._lock:
            self._prune()
            return self._sessions.get(session_id)

    def end(self, session_id: str) -> None:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is not None:
            session.discard()

    def _prune(self) -> None:
        now = time.time()
        for sid, session in list(self._sessions.items()):
            if now >= session.expires_at:
                session.discard()
                del self._sessions[sid]


def library_lookup(db: Any, result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """the session result's recording in this library, or None.

    by the node's track id when the answer carries one (a local hit),
    else by recording mbid, else by exact title + artist — the same
    identity the fingerprint scan handed the node."""
    try:
        with db._get_connection() as conn:
            tid = result.get("track_id")
            if tid is not None:
                row = conn.execute(
                    "SELECT id FROM lib2_tracks WHERE id = ?", (int(tid),)).fetchone()
                if row:
                    return {"track_id": int(row[0])}
            rec = result.get("recording") or {}
            mbid = rec.get("recording_mbid")
            if mbid:
                row = conn.execute(
                    "SELECT id FROM lib2_tracks WHERE LOWER(musicbrainz_id) = LOWER(?)",
                    (str(mbid),)).fetchone()
                if row:
                    return {"track_id": int(row[0])}
            title, artist = rec.get("title"), rec.get("artist")
            if title and artist:
                row = conn.execute(
                    """SELECT t.id FROM lib2_tracks t
                         LEFT JOIN lib2_albums al ON al.id = t.album_id
                         LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                        WHERE LOWER(t.title) = LOWER(?)
                          AND LOWER(COALESCE(t.track_artist, ar.name)) = LOWER(?)""",
                    (str(title), str(artist))).fetchone()
                if row:
                    return {"track_id": int(row[0])}
    except Exception:  # noqa: BLE001 - unknown is an answer, not an error
        logger.debug("hear library lookup failed", exc_info=True)
    return None


__all__ = ["CAPTURE_CAP_S", "DONE_STATES", "HearError", "MAX_CHUNK_BYTES", "Session",
           "SessionStore", "decode_segment", "library_lookup"]
