"""Live TV playback settings (#2674): how the relay turns a channel into the
stream browsers play, kept with the other live tv settings.

  video          auto: copy IPTV video, convert antenna MPEG-2 (as before);
                 copy: always remux (cheapest, needs H.264 from the source);
                 transcode: always convert to H.264.
  encoder        inherit: the GPU picked under Converting (CPU when none);
                 cpu: always libx264.
  segment_seconds    HLS segment length.
  timeshift_minutes  how far back a viewer can rewind; also what one
                     channel keeps on disk.
  client_buffer_seconds  how much the browser reads ahead (not timeshift).
  max_streams    channels relayed at once, 0 = no limit (tuners still limit
                 their own sources).
  startup_timeout_seconds  how long a tune waits for the first playlist.
  reconnect      ffmpeg picks a dropped source back up on its own.
  cache_dir      where segments are written; empty = beside the player db.
  cpu_preset     the x264 preset when the cpu converts (#2701): faster
                 presets keep up on smaller machines at a little more bitrate.
  cpu_max_height / cpu_max_fps  0 = the source's; else the cpu converts at
                 most this tall / this many frames a second, when full size
                 can't keep up live (the stats say when it falls behind).

Defaults keep the behaviour from before these settings existed.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, Optional

KEY = "playback"
VIDEO_MODES = ("auto", "copy", "transcode")
ENCODERS = ("inherit", "cpu")
CPU_PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast")
CPU_MAX_HEIGHTS = (0, 480, 540, 720, 1080)
CPU_MAX_FPS = (0, 24, 25, 30, 50, 60)
DEFAULTS: Dict[str, Any] = {
    "video": "auto",
    "encoder": "inherit",
    "segment_seconds": 3,
    "timeshift_minutes": 30,
    "client_buffer_seconds": 30,
    "max_streams": 0,
    "startup_timeout_seconds": 15,
    "reconnect": True,
    "cache_dir": "",
    "cpu_preset": "veryfast",
    "cpu_max_height": 0,
    "cpu_max_fps": 0,
}
BOUNDS = {
    "segment_seconds": (1, 10),
    "timeshift_minutes": (0, 240),
    "client_buffer_seconds": (5, 180),
    "max_streams": (0, 64),
    "startup_timeout_seconds": (3, 120),
}

_cache: Dict[str, Any] = {"at": 0.0, "conf": None}
_lock = threading.Lock()
_TTL = 15.0


def normalize(raw: Any) -> Dict[str, Any]:
    """settings cleaned: unknown keys dropped, numbers in bounds. never raises"""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)
    if raw.get("video") in VIDEO_MODES:
        out["video"] = raw["video"]
    if raw.get("encoder") in ENCODERS:
        out["encoder"] = raw["encoder"]
    for k, (lo, hi) in BOUNDS.items():
        if k in raw:
            try:
                out[k] = max(lo, min(hi, int(raw[k])))
            except (TypeError, ValueError):
                pass
    if "reconnect" in raw:
        out["reconnect"] = bool(raw["reconnect"])
    if isinstance(raw.get("cache_dir"), str):
        out["cache_dir"] = raw["cache_dir"].strip()
    if raw.get("cpu_preset") in CPU_PRESETS:
        out["cpu_preset"] = raw["cpu_preset"]
    for key, allowed in (("cpu_max_height", CPU_MAX_HEIGHTS), ("cpu_max_fps", CPU_MAX_FPS)):
        try:
            value = int(raw.get(key, out[key]))
        except (TypeError, ValueError):
            continue
        if value in allowed:
            out[key] = value
    return out


def load(db) -> Dict[str, Any]:
    from . import store
    return normalize(store.get_setting(db, KEY, {}) or {})


def check_writable(folder: str) -> Optional[str]:
    """None when segments can be written there, else why not in words"""
    try:
        os.makedirs(folder, exist_ok=True)
        probe = os.path.join(folder, ".soulsync-write-test")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return None
    except OSError as exc:
        return "SoulSync can't write to %s (%s)." % (folder, exc.strerror or exc)


def save(db, changes: Dict[str, Any]) -> Dict[str, Any]:
    """merge changes, refuse a cache folder that can't be written. raises
    ValueError with a message for the person"""
    from . import store
    merged = normalize({**load(db), **(changes or {})})
    if merged["cache_dir"]:
        why = check_writable(merged["cache_dir"])
        if why:
            raise ValueError(why)
    store.set_setting(db, KEY, merged)
    forget()
    return merged


def forget() -> None:
    with _lock:
        _cache.update(at=0.0, conf=None)


def current() -> Dict[str, Any]:
    """the saved settings, read at most every few seconds (the relay asks on
    every tune). the defaults when no database can be read (a test)"""
    with _lock:
        if _cache["conf"] is not None and time.monotonic() - _cache["at"] < _TTL:
            return dict(_cache["conf"])
    try:
        from api.player import player_db
        conf = load(player_db())
    except Exception:  # noqa: BLE001 - no database here: the defaults
        conf = dict(DEFAULTS)
    with _lock:
        _cache.update(at=time.monotonic(), conf=conf)
    return dict(conf)
