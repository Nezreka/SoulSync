"""The instruments of a song for its beat map, from the really split song.

core/player/beatmap.py tells the drums from the voice by how they sound in the
mix. good enough to play right away, but a loud guitar is a voice to it. the
model behind sample studio's "separate stems" splits the song properly and
takes about as long as the song, so that comes after the first play:

- one song at a time, in a process of its own. it's half the cores and over a
  gigabyte, so the governor (core/background_work) decides when, freezes it
  while somebody needs the machine and ends it when that goes on for long
- only on a server that has the model. it's 166 MB and nobody asked for it by
  playing a game: separating one song in sample studio gets it.
  SOULSYNC_BEATMAP_DEMUCS=1 gets it for the beat maps too, =0 turns this off
- the song's wavs are never written anywhere, only its notes come back
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional

import numpy as np

from utils.logging_config import get_logger

logger = get_logger("player.song_parts")

JOB = "beat_maps"
MODE = os.environ.get("SOULSYNC_BEATMAP_DEMUCS", "").strip()
MAX_S = 7 * 60.0            # a longer one is a mix or a live set: hours on a small server
WAITING = 8                 # scrolling through a song list asks for all of them
FAILED_FOR_S = 24 * 3600.0  # it would only take as long again
TIMEOUT_S = 3600.0          # of work, the time it's paused doesn't count
NEEDS_MB, NEEDS_MB_A_MINUTE = 1100, 160
MARK = "parts:"
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class NoRoom(InterruptedError):
    """not enough memory for it right now: not the song's fault"""


class _Song(NamedTuple):
    cache_file: Path
    track_id: int
    path: str
    duration: float


_guard = threading.Lock()
_waiting: Dict[str, _Song] = {}         # the first one is being worked on
_failed: Dict[str, float] = {}
_worker: Optional[threading.Thread] = None


def read(path: str, sr: int, channels: int, length: float = 0.0) -> np.ndarray:
    """(samples, channels). always by ffmpeg, like the rest of the beat map:
    two readers that disagree about a file's start would shift the notes"""
    from core.analysis.features import _ffmpeg
    cmd = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin"]
    if length:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-i", path, "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", str(channels), "-ar", str(sr), "-f", "f32le", "pipe:1"]
    done = subprocess.run(cmd, capture_output=True, timeout=300, check=False)  # noqa: S603 - our own argv
    if not done.stdout:
        raise RuntimeError(done.stderr.decode("utf-8", "replace")[-300:] or "ffmpeg failed")
    return np.frombuffer(done.stdout, dtype="<f4", count=len(done.stdout) // (4 * channels) * channels).reshape(-1, channels)


def _can(duration: float) -> bool:
    if MODE == "0" or not 0.0 < duration <= MAX_S:
        return False
    # looked up, not imported: it would stay in the server's memory for this
    if any(importlib.util.find_spec(name) is None for name in ("onnxruntime", "soxr")):
        return False
    from core.sample.stems import model_path
    return MODE == "1" or os.path.isfile(model_path())


def ask(cache_file: Path, track_id: int, path: str, duration: float) -> bool:
    """split this song when there's time. False: it won't be"""
    global _worker
    key = cache_file.stem
    try:
        if not _can(duration):
            return False
    except Exception:  # noqa: BLE001 - the map somebody waits for is done already
        logger.debug("no splitting for the beat maps", exc_info=True)
        return False
    with _guard:
        if key in _waiting:
            return True
        if len(_waiting) >= WAITING or time.monotonic() - _failed.get(key, -FAILED_FOR_S) < FAILED_FOR_S:
            return False
        _waiting[key] = _Song(cache_file, int(track_id), path, duration)
        if _worker is None:
            _worker = threading.Thread(target=_work, name="beat-map-parts", daemon=True)
            _worker.start()
    return True


def _work() -> None:
    global _worker
    while True:
        with _guard:
            key = next(iter(_waiting), None)
            if key is None:
                _worker = None
                return
            song = _waiting[key]
        try:
            _one(song)
        except InterruptedError as exc:     # paused for long, no memory, a server that stops
            logger.info("the parts of %s wait for another time: %s", song.path, exc)
        except Exception:  # noqa: BLE001 - the quick map stays
            logger.warning("couldn't split %s for its beat map", song.path, exc_info=True)
            with _guard:
                if len(_failed) > 500:
                    _failed.clear()
                _failed[key] = time.monotonic()
        finally:
            with _guard:
                _waiting.pop(key, None)


def _one(song: _Song) -> None:
    from core.background_work import HEAVY, get_governor
    from core.background_work.governor import MIN_FREE_MEMORY
    from core.diagnostics import memory_guard
    from core.player import beatmap

    get_governor().wait_for_room(JOB, HEAVY)
    needs = NEEDS_MB + NEEDS_MB_A_MINUTE * song.duration / 60.0
    short = memory_guard.short_of(int(needs) * 1024 * 1024, MIN_FREE_MEMORY)
    if short is not None:
        raise NoRoom("it needs %d MB and %d MB are free" % tuple(n // (1024 * 1024) for n in short))
    began = time.monotonic()
    parts = split(song.path)
    if beatmap.with_parts(song.cache_file, song.track_id, parts) is not None:
        logger.info("track %s has its own notes for every instrument now (%.0fs)", song.track_id, time.monotonic() - began)


def split(path: str) -> Dict[str, Any]:
    """the ``parts`` of a beat map, worked out in a process of its own"""
    from core.background_work import HEAVY, proc
    from core.sample.stems import ensure_model

    done = proc.run([sys.executable, "-m", "core.player.song_parts", path, ensure_model()],
                    job=JOB, cost=HEAVY, timeout=TIMEOUT_S, cwd=_ROOT)
    said = [line for line in done.stdout.decode("utf-8", "replace").splitlines() if line.startswith(MARK)]
    if done.returncode != 0 or not said:
        raise RuntimeError(f"it ended with {done.returncode}: {done.stderr.decode('utf-8', 'replace')[-400:]}")
    return json.loads(said[-1][len(MARK):])


def main(argv: List[str]) -> None:
    """the process: a song and the model in, its notes out"""
    song, model = argv
    import soxr

    from core.player import beatmap
    from core.sample import stems

    session = stems._open_session(model)
    found, sr = stems.separate_array(read(song, stems.MODEL_SR, 2, MAX_S), stems.MODEL_SR,
                                     lambda piece: session.run(["stems"], {"mix": piece})[0])
    session = None      # a gigabyte, and the notes need some
    parts = beatmap.parts_from_stems({name: soxr.resample(found.pop(name).mean(axis=1), sr, beatmap.SR)
                                      for name in beatmap.STEMS})
    sys.stdout.write(MARK + json.dumps(parts, separators=(",", ":")) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
