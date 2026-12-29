"""identify sessions: a phone is listening, this server is answering.

a session is memory only (design section 7: identification is
transient, audio is never stored). the app streams short audio
segments, each with a sequence number; segments are decoded with
ffmpeg, reordered inside a small window, accumulated as PCM, and the
one fp v1 extractor runs on the accumulated PCM. from about 3 seconds
in, each new extraction asks the node for a local match; at about 5
seconds, with no strong local hit and a capture that can actually be
heard (below), the network ask fires once, and only when the
network-ask setting is on. a strong answer ends the session early —
that is what makes the capture adaptive under its 12 second cap.

sizes are bounded on the decoded audio, not just the encoded bytes: a
small low-bitrate segment can decode to an hour of PCM, so ffmpeg is
told to stop at DECODE_LIMIT_S and the session caps samples per
segment and in total (the capture cap plus one segment of slack);
past that, audio is truncated, never accumulated.

couldnt_hear is a measurement, not a landmark count (landmark yield
does not separate content: white noise fills the density cap just
like music). two measures, both computed on the accumulated PCM:

* level: RMS under 0.002 with a peak under 0.01 is near-silence —
  a capture that quiet has nothing to identify, however tonal.
* structure: spectral flatness (geometric/arithmetic mean of the
  spectrogram) above 0.25 is noise-like. measured per second of
  capture: one loud tonal second makes the capture hearable, which is
  what a quiet opening that gets loud needs. measured on the P0
  corpus and synthetic signals: real music sits at 0.03-0.10, white
  noise at 0.85, pink noise at 0.33, silence at 1.0.

what this cannot do, stated plainly: a loud pure tone passes both
measures (it is tonal and audible — it goes on to no_match, which is
the honest answer for "a clear sound that is not a known song");
music buried in heavy babble can measure noise-like and read
couldnt_hear (design section 5 names exactly that case); speech
measures noise-like here and reads couldnt_hear too. the verdict is
only ever final at the end of a capture: a quiet opening that gets
loud is re-measured on the whole capture, and the network ask waits
until the capture measures hearable, so an unhearable first five
seconds spends no network ask and kills nothing early.

a node that cannot be asked at all (unconfigured, unreachable, too
old for hear) is its own end state, node_unavailable — never dressed
up as no_match, which means the node was asked and nothing cleared
the floor.

nothing here is persisted: no table, no file, no log of the audio or
the landmarks. the moment a session reaches an end state its PCM is
discarded (the answer is already extracted); sessions also expire
minutes after they start, and a sweeper thread reaps them whether or
not any more traffic ever arrives.
"""

from __future__ import annotations

import subprocess
import threading
import time
import uuid
from typing import Any, Callable, Dict, Optional

import numpy as np

from core.hear import client as hear_client
from core.hear import fpv1
from utils.logging_config import get_logger

logger = get_logger("hear.sessions")

SESSION_TTL_S = 300.0          # a session nobody finishes is gone in minutes
SWEEP_EVERY_S = 30.0
MAX_SESSIONS = 64              # bounded, like everything that holds audio
MAX_CHUNK_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 24 * 1024 * 1024
DECODE_LIMIT_S = 20.0          # ffmpeg stops decoding one segment here
SEGMENT_SLACK_S = 5.0          # one segment of slack past the capture cap
MAX_TOTAL_SAMPLES = int((12.0 + SEGMENT_SLACK_S) * fpv1.SAMPLE_RATE)
MAX_CHUNK_SAMPLES = int((SEGMENT_SLACK_S + 3.0) * fpv1.SAMPLE_RATE)
REORDER_WINDOW = 3             # segments buffered out of order, at most
LOCAL_FROM_S = 3.0             # local identify runs from about here
NETWORK_AT_S = 5.0             # the network ask fires once, about here
CAPTURE_CAP_S = 12.0           # design section 5: adaptive, 12 s cap
MIN_RMS = 0.002                # below this (with a tiny peak) it is near-silence
MIN_PEAK = 0.01
MAX_FLATNESS = 0.25            # above this the capture measures noise-like
CLASSIFY_FROM_S = 5.0
FFMPEG_TIMEOUT_S = 30

STATE_LISTENING = "listening"
STATE_MATCHED = "matched"
STATE_SEARCHING = "searching_wider"
STATE_NO_MATCH = "no_match"
STATE_COULDNT_HEAR = "couldnt_hear"
STATE_NODE_UNAVAILABLE = "node_unavailable"
DONE_STATES = (STATE_MATCHED, STATE_NO_MATCH, STATE_COULDNT_HEAR, STATE_NODE_UNAVAILABLE)

# node answers that mean "the node could not be asked", as opposed to
# "asked, and nothing matched" (client.identify never raises; these
# are its error codes, plus the catalog transport's)
SYSTEMIC_NODE_ERRORS = ("node_unreachable", "no_hear", "metasync_not_configured", "no_catalog")


class HearError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def decode_segment(data: bytes) -> np.ndarray:
    """one independently-decodable segment to mono float32 PCM at the
    fp sample rate, via ffmpeg reading the bytes on stdin (it sniffs
    the format itself, so wav/pcm/opus all work the same). decoding
    stops at DECODE_LIMIT_S of audio: the byte size of a segment says
    nothing about its decoded length, and the decoded length is what
    costs memory."""
    cmd = ["ffmpeg", "-v", "error", "-i", "-",
           "-t", str(DECODE_LIMIT_S),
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


def spectral_flatness(pcm: np.ndarray) -> float:
    """mean per-frame geometric/arithmetic magnitude ratio: near 0 for
    tonal audio, near 1 for noise and silence"""
    mag = fpv1.stft_magnitude(pcm) + 1e-12
    return float(np.mean(np.exp(np.mean(np.log(mag), axis=0)) / np.mean(mag, axis=0)))


def classify(pcm: np.ndarray) -> str:
    """'quiet', 'noise', or 'hearable' — the module docstring has the
    measured basis and the honest limits of each. measured per second,
    not on the whole capture at once: one loud tonal second anywhere
    in the capture makes it hearable (a quiet opening that gets loud
    is judged on the part that can be heard), a capture is quiet only
    when every second of it is, and noise only when seconds are loud
    but none of them is tonal"""
    if len(pcm) == 0:
        return "quiet"
    win = fpv1.SAMPLE_RATE
    any_loud = False
    for start in range(0, len(pcm), win):
        w = pcm[start:start + win]
        if len(w) < 2048:
            continue
        rms = float(np.sqrt(np.mean(w.astype(np.float64) ** 2)))
        peak = float(np.max(np.abs(w)))
        if rms < MIN_RMS and peak < MIN_PEAK:
            continue
        any_loud = True
        if spectral_flatness(w) <= MAX_FLATNESS:
            return "hearable"
    return "noise" if any_loud else "quiet"


class Session:
    def __init__(self, session_id: str, *, config: Any, owner: str = "",
                 identify: Optional[Callable[..., tuple]] = None,
                 decode: Optional[Callable[[bytes], np.ndarray]] = None,
                 extract: Optional[Callable[[np.ndarray], tuple]] = None,
                 classify_fn: Optional[Callable[[np.ndarray], str]] = None,
                 in_library: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]] = None,
                 now: float = 0.0):
        self.id = session_id
        self.config = config
        self.owner = owner
        self._identify = identify
        self._decode = decode or decode_segment
        self._extract = extract or (lambda pcm: fpv1.extract_landmarks(pcm))
        self._classify = classify_fn or classify
        self._in_library = in_library
        self.created_at = now or time.time()
        self.expires_at = self.created_at + SESSION_TTL_S
        self.state = STATE_LISTENING
        self.result: Optional[Dict[str, Any]] = None
        self.pcm: Optional[np.ndarray] = None
        self._duration_s = 0.0
        self.total_bytes = 0
        self._next_seq = 0
        self._buffered: Dict[int, tuple] = {}   # seq -> (data, is_final)
        self._final_seen = False
        self.network_fired = False
        self.network_asked = False
        self.landmark_count = 0
        self.hearable: Optional[bool] = None    # the latest classification, once measured
        self._node_failed = False               # the last decisive ask could not be made
        self.lock = threading.Lock()

    @property
    def duration_s(self) -> float:
        return self._duration_s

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
        """take one segment. seq is required (the app always sends it):
        a duplicate seq is an idempotent ack, a seq inside the reorder
        window is buffered until its predecessors land, anything
        further out is refused — arrival order never scrambles the
        accumulated PCM again."""
        with self.lock:
            if seq is None:
                raise HearError("seq_required", "every segment carries its sequence number")
            seq = int(seq)
            if self.state in DONE_STATES:
                return self.view()
            if seq < self._next_seq or seq in self._buffered:
                return self.view()   # a retry of a segment already counted or held
            if seq > self._next_seq:
                if seq - self._next_seq > REORDER_WINDOW or len(self._buffered) >= REORDER_WINDOW:
                    raise HearError("seq_gap",
                                    "that segment is too far ahead; an earlier one never arrived")
                if len(data) > MAX_CHUNK_BYTES or self.total_bytes + len(data) > MAX_TOTAL_BYTES:
                    raise HearError("too_large", "that capture is too big", 413)
                self._buffered[seq] = (data, bool(is_final))
                return self.view()
            self._take(data, bool(is_final))
            while self._next_seq in self._buffered:
                held, held_final = self._buffered.pop(self._next_seq)
                self._take(held, held_final)
            return self.view()

    def _take(self, data: bytes, is_final: bool) -> None:
        """decode, append (truncating at the sample cap), and evaluate
        one in-order segment"""
        self._next_seq += 1
        if is_final:
            self._final_seen = True
        if self.state in DONE_STATES:
            return
        if len(data) > MAX_CHUNK_BYTES or self.total_bytes + len(data) > MAX_TOTAL_BYTES:
            raise HearError("too_large", "that capture is too big", 413)
        pcm = self._decode(data)
        if len(pcm) > MAX_CHUNK_SAMPLES:
            raise HearError("too_large", "that segment decodes to far more audio than a segment holds", 413)
        self.total_bytes += len(data)
        merged = pcm if self.pcm is None else np.concatenate([self.pcm, pcm])
        if len(merged) > MAX_TOTAL_SAMPLES:
            merged = merged[:MAX_TOTAL_SAMPLES]
        self.pcm = merged
        self._duration_s = len(merged) / fpv1.SAMPLE_RATE
        self._evaluate()
        if self.state in DONE_STATES:
            self.discard()

    def _evaluate(self) -> None:
        duration = self._duration_s
        hashes, offsets = self._extract(self.pcm)
        self.landmark_count = len(hashes)
        if duration >= LOCAL_FROM_S and self.landmark_count:
            blob = fpv1.encode_blob(hashes, offsets)
            self._ask(blob, duration, network=False)
            if self.state in DONE_STATES:
                return
        # classification is measured before any network ask can fire,
        # and re-measured on the whole capture at the end (a quiet
        # opening that gets loud is judged on all of it)
        if duration >= CLASSIFY_FROM_S:
            self.hearable = self._classify(self.pcm) == "hearable"
        if (self.state not in DONE_STATES and duration >= NETWORK_AT_S
                and not self.network_fired and self.hearable):
            self.network_fired = True
            if self.network_allowed() and self.landmark_count:
                self.network_asked = True
                self.state = STATE_SEARCHING
                blob = fpv1.encode_blob(hashes, offsets)
                self._ask(blob, duration, network=True)
        if self.state in DONE_STATES:
            return
        at_end = self._final_seen or duration >= CAPTURE_CAP_S
        if at_end:
            if duration >= CLASSIFY_FROM_S and self.hearable is False:
                self.state = STATE_COULDNT_HEAR
            elif self._node_failed:
                self.state = STATE_NODE_UNAVAILABLE
            else:
                self.state = STATE_NO_MATCH

    def _ask(self, blob: bytes, duration: float, *, network: bool) -> None:
        identify = self._identify or (lambda **kw: hear_client.identify(self.config, **kw))
        try:
            ok, answer = identify(blob=blob, duration_s=duration, network=network)
        except Exception:  # noqa: BLE001 - a failed ask is no answer, not a dead session
            logger.debug("hear identify ask failed", exc_info=True)
            self._node_failed = True
            return
        if not ok or not isinstance(answer, dict):
            if isinstance(answer, dict) and answer.get("error") in SYSTEMIC_NODE_ERRORS:
                self._node_failed = True
            return
        self._node_failed = False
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
                               "duration_s": round(self._duration_s, 2),
                               "network_asked": self.network_asked}
        if self.result is not None:
            out["result"] = self.result
        return out

    def discard(self) -> None:
        self.pcm = None
        self._buffered.clear()


class SessionStore:
    """the live sessions, in memory only, expiring in minutes whether
    or not any more traffic arrives (a sweeper thread does the reaping)"""

    def __init__(self, *, config: Any = None, sweep: bool = True, **session_kw: Any):
        self._config = config
        self._session_kw = session_kw
        self._sessions: Dict[str, Session] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        if sweep:
            self._thread = threading.Thread(target=self._sweep, daemon=True, name="hear-sessions")
            self._thread.start()

    def create(self, owner: str = "") -> Session:
        with self._lock:
            self._prune()
            if len(self._sessions) >= MAX_SESSIONS:
                raise HearError("busy", "too many listen sessions at once, try again in a moment", 429)
            session = Session(uuid.uuid4().hex, config=self._config, owner=owner, **self._session_kw)
            self._sessions[session.id] = session
            return session

    def get(self, session_id: str, owner: Optional[str] = None) -> Optional[Session]:
        """the session, or None. a session belongs to whoever created
        it: asking as anyone else reads as no session at all, so its
        existence never leaks across profiles or devices"""
        with self._lock:
            self._prune()
            session = self._sessions.get(session_id)
            if session is not None and owner is not None and session.owner != owner:
                return None
            return session

    def end(self, session_id: str) -> None:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is not None:
            session.discard()

    def _sweep(self) -> None:
        while not self._stop.wait(SWEEP_EVERY_S):
            with self._lock:
                self._prune()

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


__all__ = ["CAPTURE_CAP_S", "DONE_STATES", "HearError", "MAX_CHUNK_BYTES", "MAX_CHUNK_SAMPLES",
           "MAX_TOTAL_SAMPLES", "STATE_NODE_UNAVAILABLE", "Session", "SessionStore",
           "classify", "decode_segment", "library_lookup", "spectral_flatness"]
