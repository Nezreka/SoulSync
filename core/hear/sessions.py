"""a phone is listening, this server says what it hears.

the app sends the sound in short pieces. after each one the fingerprint of all
of it so far is asked for: from three seconds in against your own library, and
once, at about five, the others on the network if the settings allow it. a good
answer ends it early, and twelve seconds is the most anybody holds a phone up.

nothing is kept: no table, no file, no log of what was heard. the sound goes
the moment there's an answer, and a session nobody finishes goes with it a few
minutes later.
"""

from __future__ import annotations

import subprocess
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from core.hear import client as hear_client
from core.hear import extract as hear_extract
from core.hear import fpv1
from utils.logging_config import get_logger

logger = get_logger("hear.sessions")

SESSION_TTL_S = 300.0          # a session nobody finishes is gone in minutes
SWEEP_EVERY_S = 30.0           # and nobody has to ask for that
MAX_SESSIONS = 64
MAX_A_PROFILE = 6              # a family on one profile; the oldest makes room
MAX_CHUNK_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 24 * 1024 * 1024
LOCAL_FROM_S = 3.0             # local identify runs from about here
NETWORK_AT_S = 5.0             # the network ask fires once, about here
CAPTURE_CAP_S = 12.0           # design section 5: adaptive, 12 s cap
# how many landmarks there are says nothing: white noise has as many as music.
# how loud a second is and how much of it is a tone does. flatness is 0.03 to
# 0.10 for music, 0.33 for pink noise, 0.85 for white and 1 for silence
MIN_RMS = 0.002
MIN_PEAK = 0.01
MAX_FLATNESS = 0.25
FFMPEG_TIMEOUT_S = 30
READY_FOR_S = 300              # how long "MetaSync can answer" is believed
READY_TIMEOUT = 4.0

STATE_LISTENING = "listening"
STATE_MATCHED = "matched"
STATE_SEARCHING = "searching_wider"
STATE_NO_MATCH = "no_match"
STATE_COULDNT_HEAR = "couldnt_hear"
STATE_NODE_UNAVAILABLE = "node_unavailable"     # nobody could be asked: not the same as nobody knows it
DONE_STATES = (STATE_MATCHED, STATE_NO_MATCH, STATE_COULDNT_HEAR, STATE_NODE_UNAVAILABLE)


class HearError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def decode_segment(data: bytes) -> np.ndarray:
    """one piece of sound, whatever the phone records in"""
    from core.analysis.features import _ffmpeg
    # only from the pipe: what's sent must not make ffmpeg open anything else
    cmd = [_ffmpeg(), "-hide_banner", "-v", "error", "-nostdin", "-protocol_whitelist", "pipe,file",
           "-t", str(int(CAPTURE_CAP_S * 2)), "-i", "pipe:0", "-map", "0:a:0",
           "-ac", "1", "-ar", str(fpv1.SAMPLE_RATE), "-f", "s16le", "pipe:1"]
    try:
        out = subprocess.run(cmd, input=data, capture_output=True,
                             check=True, timeout=FFMPEG_TIMEOUT_S).stdout
    except subprocess.CalledProcessError as e:
        detail = (e.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        logger.debug("undecodable segment: %s", detail[-1] if detail else "no reason given")
        raise HearError("undecodable", "that sound couldn't be read") from e
    except subprocess.TimeoutExpired as e:
        raise HearError("decode_timeout", "that sound took too long to read", 504) from e
    except FileNotFoundError as e:
        raise HearError("engine_unavailable", "this server has no ffmpeg", 503) from e
    pcm = np.frombuffer(out, dtype=np.int16).astype(np.float32)
    return pcm / 32768.0


def can_be_heard(pcm: np.ndarray) -> bool:
    """one second that's loud enough and has a tone in it is enough: a quiet
    beginning is no reason to give up. talking and a noisy room have none"""
    for at in range(0, len(pcm), fpv1.SAMPLE_RATE):
        second = pcm[at:at + fpv1.SAMPLE_RATE]
        if len(second) < 2 * fpv1.WINDOW:
            continue
        if float(np.sqrt(np.mean(second.astype(np.float64) ** 2))) < MIN_RMS and float(np.abs(second).max()) < MIN_PEAK:
            continue
        mag = fpv1.stft_magnitude(second) + 1e-12
        if float(np.mean(np.exp(np.log(mag).mean(axis=0)) / mag.mean(axis=0))) <= MAX_FLATNESS:
            return True
    return False


class Session:
    def __init__(self, session_id: str, *, config: Any,
                 identify: Optional[Callable[..., tuple]] = None,
                 decode: Optional[Callable[[bytes], np.ndarray]] = None,
                 extract: Optional[Callable[[np.ndarray], tuple]] = None,
                 heard: Optional[Callable[[np.ndarray], bool]] = None,
                 in_library: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]] = None,
                 standing: Optional[Callable[[Dict[str, Any]], Dict[str, bool]]] = None,
                 now: float = 0.0, profile_id: int = 0):
        self.id = session_id
        self.profile_id = int(profile_id)
        self._heard_s = 0.0
        self.config = config
        self._identify = identify
        self._decode = decode or decode_segment
        self._extract = extract or hear_extract.landmarks
        self._heard = heard or can_be_heard
        self._hearable = False
        self._nobody_there = False
        self._in_library = in_library
        self._standing = standing
        self.created_at = now or time.time()
        self.expires_at = self.created_at + SESSION_TTL_S
        self.state = STATE_LISTENING
        self.result: Optional[Dict[str, Any]] = None
        self.pcm: Optional[np.ndarray] = None
        self.total_bytes = 0
        self.last_seq = -1
        self.network_fired = False
        self.network_asked = False
        self.lock = threading.Lock()

    @property
    def duration_s(self) -> float:
        return self._heard_s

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
            self._heard_s = len(self.pcm) / fpv1.SAMPLE_RATE
            duration = self.duration_s
            hashes, offsets = self._extract(self.pcm)
            if duration >= LOCAL_FROM_S and len(hashes):
                blob = fpv1.encode_blob(hashes, offsets)
                self._ask(blob, duration, network=False)
            over = is_final or duration >= CAPTURE_CAP_S
            if self.state not in DONE_STATES and not self._hearable and (over or duration >= NETWORK_AT_S):
                self._hearable = self._heard(self.pcm)
            # the others are asked once: not about a quiet room
            if (self.state not in DONE_STATES and duration >= NETWORK_AT_S and self._hearable
                    and not self.network_fired):
                self.network_fired = True
                if self.network_allowed() and len(hashes):
                    self.network_asked = True
                    self.state = STATE_SEARCHING
                    blob = fpv1.encode_blob(hashes, offsets)
                    self._ask(blob, duration, network=True)
            if self.state not in DONE_STATES and over:
                self.state = (STATE_COULDNT_HEAR if not self._hearable
                              else STATE_NODE_UNAVAILABLE if self._nobody_there else STATE_NO_MATCH)
            if self.state in DONE_STATES:
                self.discard()
            return self.view()

    def _ask(self, blob: bytes, duration: float, *, network: bool) -> None:
        identify = self._identify or (lambda **kw: hear_client.identify(self.config, **kw))
        try:
            ok, answer = identify(blob=blob, duration_s=duration, network=network)
        except Exception:  # noqa: BLE001 - a failed ask is no answer, not a dead session
            logger.debug("hear identify ask failed", exc_info=True)
            ok, answer = False, {}
        if not network:
            self._nobody_there = not ok
        if not ok or not isinstance(answer, dict):
            logger.debug("MetaSync didn't say: %s", hear_client.said_no(answer))
            return
        tier = answer.get("tier")
        if tier not in ("match", "likely"):
            return
        if not network and tier != "match":
            return   # your own library only answers when it's sure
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
        # the library's word, not MetaSync's: a song that was deleted since, or
        # one this profile may not play, has a name and nothing to press play on
        found = self._in_library(result) if self._in_library is not None else None
        asked_id = result.pop("track_id", None)
        result["in_library"] = bool(found)
        result.update(found or {})
        # where the song was when the phone began to listen: "play from here"
        # and the line that's sung now. another copy of it can start elsewhere
        began = answer.get("at_s")
        if found and isinstance(began, (int, float)) and str(asked_id) == str(found.get("track_id")):
            result["song_at_s"] = float(began)
        # liked or wished for already: what the buttons under it start as
        result.update(self._standing(result) if self._standing is not None else {})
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


_ready_at: Dict[str, float] = {}


def why_not(config: Any) -> Optional[str]:
    """why listening would be for nothing, in a sentence for the phone. None:
    go ahead. asked before anybody holds their phone up for twelve seconds"""
    if not hear_client.configured(config):
        return "Hear needs MetaSync on your server. An admin can connect it in Settings, Connections."
    now = time.time()
    if now - _ready_at.get("ok", 0.0) < READY_FOR_S:
        return None
    ok, answer = hear_client.node_status(config, timeout=READY_TIMEOUT)
    if not ok:
        return ("Your server's MetaSync is too old for Hear. It needs an update."
                if hear_client.said_no(answer) == hear_client.NO_HEAR
                else "Your server can't reach its MetaSync right now. Try again in a while.")
    if not answer.get("tracks") and not _switched_on(config, "hear.network_ask_enabled"):
        return ("No song has a fingerprint yet. An admin can switch that on in Settings, Connections, "
                "MetaSync, and it takes a while.")
    _ready_at["ok"] = now
    return None


def _switched_on(config: Any, key: str) -> bool:
    from core.hear.worker import _on
    return _on(config.get(key, False)) if config is not None else False


class SessionStore:
    """the live sessions, in memory only, expiring in minutes"""

    def __init__(self, *, config: Any = None, **session_kw: Any):
        self._config = config
        self._session_kw = session_kw
        self._sessions: Dict[str, Session] = {}
        self._lock = threading.Lock()
        self._sweeper: Optional[threading.Timer] = None

    def _sweep(self) -> None:
        """what somebody walked away from goes by itself. only runs while there
        are any"""
        with self._lock:
            self._sweeper = None
            self._prune()
            self._sweep_later()

    def _sweep_later(self) -> None:
        if self._sessions and self._sweeper is None:
            self._sweeper = threading.Timer(SWEEP_EVERY_S, self._sweep)
            self._sweeper.daemon = True
            self._sweeper.start()

    def create(self, profile_id: int = 0) -> Session:
        with self._lock:
            self._prune()
            mine = [s for s in self._sessions.values() if s.profile_id == int(profile_id)]
            for old in sorted(mine, key=lambda s: s.created_at)[:max(0, len(mine) - MAX_A_PROFILE + 1)]:
                del self._sessions[old.id]
                old.discard()
            if len(self._sessions) >= MAX_SESSIONS:
                raise HearError("busy", "too many listen sessions at once, try again in a moment", 429)
            session = Session(uuid.uuid4().hex, config=self._config, profile_id=profile_id,
                              **self._session_kw)
            self._sessions[session.id] = session
            self._sweep_later()
            return session

    def get(self, session_id: str, profile_id: int = 0) -> Optional[Session]:
        with self._lock:
            self._prune()
            session = self._sessions.get(session_id)
        return session if session is not None and session.profile_id == int(profile_id) else None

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


def library_lookup(db: Any, result: Dict[str, Any], *, scope: Any = None,
                   hide_explicit: bool = False) -> Optional[Dict[str, Any]]:
    """the song of an answer in this library, one this profile may play: by the
    id a local answer has, else by its recording, else by title and artist"""
    from core.library2.artist_lookup import artist_ids_named
    from core.player.playlists import playable_ids
    rec = result.get("recording") or {}
    mbid = str(rec.get("recording_mbid") or "").strip().lower()
    title, artist = str(rec.get("title") or "").strip(), rec.get("artist")
    try:
        with db._get_connection() as conn:
            def first(rows) -> Optional[Dict[str, Any]]:
                ids = [int(r[0]) for r in rows]
                ok = playable_ids(conn, ids, scope=scope, hide_explicit=hide_explicit) if ids else set()
                track_id = next((i for i in ids if i in ok), None)
                if track_id is None:
                    return None
                album_id, artist_id, length = tuple(conn.execute(
                    "SELECT al.id, al.primary_artist_id, t.duration FROM lib2_tracks t "
                    "JOIN lib2_albums al ON al.id = t.album_id WHERE t.id = ?", (track_id,)).fetchone())
                return {"track_id": track_id, "album_id": album_id, "artist_id": artist_id,
                        "duration_ms": int(length or 0) or None}

            if result.get("track_id") is not None:
                found = first([(result["track_id"],)])
                if found:
                    return found
            if mbid:
                found = first(conn.execute(
                    "SELECT id FROM lib2_tracks WHERE musicbrainz_id = ? ORDER BY id LIMIT 50", (mbid,)))
                if found:
                    return found
            people = artist_ids_named(conn, artist)[:20] if title and artist else []
            if people:
                marks = ",".join("?" * len(people))
                return first(conn.execute(
                    f"SELECT t.id FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
                    f"WHERE LOWER(t.title) = LOWER(?) AND (al.primary_artist_id IN ({marks}) "
                    f"  OR EXISTS (SELECT 1 FROM lib2_track_artists ta "
                    f"             WHERE ta.track_id = t.id AND ta.artist_id IN ({marks}))) "
                    f"ORDER BY t.id LIMIT 50", (title, *people, *people)))
    except Exception:  # noqa: BLE001 - the song still has its name
        logger.debug("hear library lookup failed", exc_info=True)
    return None


__all__ = ["CAPTURE_CAP_S", "DONE_STATES", "HearError", "MAX_CHUNK_BYTES", "Session",
           "SessionStore", "can_be_heard", "decode_segment", "library_lookup", "why_not"]
