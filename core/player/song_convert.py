"""songs a browser can't play, converted once and kept.

chrome and firefox can't play alac (the lossless kind of .m4a), aiff, wma,
ape, wavpack and a few more. safari does some of them, nothing does all.
so a song like that is converted once, into a file a browser plays, and
kept in a cache beside the databases. the browser gets a real file with
byte ranges, so seeking works, and the next play is instant.

what is converted is decided by the real codec, not the name: an .m4a is
alac or aac, so it's read once with ffprobe and remembered. mp3, aac,
opus, vorbis, flac and wav are never touched.

one exception: apple's browsers guess where a seek lands in a plain flac and
get it wrong. one that says so (``wants_mp4``) gets the same flac copied into
an mp4, which has an index. nothing is encoded, so it takes a moment.

  lossless (alac, aiff, ape, wavpack, tta, dsd...)  -> flac, same sample
                                                       rate and bit depth
  lossy a browser plays, in the wrong box (aac in
  .caf, opus in .mka)                               -> the same audio,
                                                       copied into one
  lossy a browser can't play (wma, musepack...)     -> aac at 256k

and one more: a player on a slow or metered connection asks for a smaller
copy of any song (``?kbps=``, SMALLER). that's aac in an m4a, kept like the
rest. a song that's small enough already comes as it is.

the cache:
  * <data folder>/player-cache/songs, never beside the music (a read only
    library is fine) and never in the system temp folder
  * keyed by the file's path, size and modified time: an edited file is
    converted again, and its old copy goes
  * kept under a size (player.song_cache.gb, 5 GB by default); the songs
    played longest ago go first
  * the same song asked for twice at once is converted once; the second
    waits for the first

conversions run in the background, a couple at a time, and never hold a
database write lock: the only database here is the cache's own small
index, opened for a moment at a time.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import threading
import time
import weakref
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, Optional

from core import child_processes
from core.player import timings
from utils.logging_config import get_logger

logger = get_logger("player.song_convert")

# bump when what a conversion makes changes: every cached song is made again
VERSION = 1
DEFAULT_GB = 5
GB_RANGE = (1, 500)
# conversions at once. a song converts in a second or two
JOBS = 2
# a conversion that runs longer than this is stuck
MAX_SECONDS = 30 * 60
# how long a request waits for a song to be ready
WAIT_SECONDS = 600.0
# a song that failed isn't tried again for this long
RETRY_AFTER = 600.0
LOSSY_KBPS = 256
# the smaller copies a player can ask for (kbps)
SMALLER = (320, 256, 128)
MP3_DEFAULT_KBPS = 192
MP3_BITRATES = (320, 256, 192, 128)
FORMATS = ("mp3",)
# a lossy song is only made smaller when that saves something: made twice, it never sounds better
WORTH_IT = 1.25
# dsd is converted to pcm at this rate (dsd64 decodes to 352.8 kHz)
DSD_RATE = 88200

# what every browser plays as it is
PLAIN_EXT = {".mp3", ".flac", ".ogg", ".oga", ".opus", ".aac", ".webm", ".weba"}
# a .wav plays as it is when it is plain 16 bit (or 8 bit) stereo or mono;
# 24/32 bit, float, multichannel, adpcm and the rest fail in some browsers
# (#2417), so they get the lossless copy like an aiff
WAV_PLAYS = {"pcm_s16le", "pcm_u8"}
# what no browser but safari plays, whatever is inside: no need to look
LOSSLESS_EXT = {".aiff", ".aif", ".aifc", ".ape", ".wv", ".tta", ".tak", ".dsf", ".dff", ".shn"}
LOSSY_EXT = {".wma", ".asf", ".mpc", ".mp+", ".mpp", ".ra", ".rm", ".ac3", ".amr"}
# containers a browser opens: the codec inside decides
MP4_EXT = {".m4a", ".m4b", ".mp4", ".3gp", ".alac"}
# codecs a browser plays inside an mp4
MP4_PLAYS = {"aac", "mp3", "flac", "opus"}
LOSSLESS_CODECS = {"alac", "ape", "wavpack", "tta", "tak", "mlp", "truehd", "shorten", "flac", "wmalossless"}
# lossy codecs a browser plays, and the file each goes in when copied out of another box
COPY_TO = {"aac": "m4a", "mp3": "mp3", "opus": "ogg", "vorbis": "ogg"}

TARGETS = {
    # ext: (ffmpeg muxer, mime, name people see)
    "flac": ("flac", "audio/flac", "FLAC"),
    "fmp4": ("mp4", "audio/mp4", "FLAC"),
    "m4a": ("ipod", "audio/mp4", "AAC"),
    "mp3": ("mp3", "audio/mpeg", "MP3"),
    "ogg": ("ogg", "audio/ogg", "Opus"),
}

CODEC_NAMES = {"alac": "ALAC", "ape": "APE", "wavpack": "WavPack", "tta": "TTA", "tak": "TAK",
               "wmav1": "WMA", "wmav2": "WMA", "wmapro": "WMA Pro", "wmalossless": "WMA Lossless",
               "musepack7": "Musepack", "musepack8": "Musepack", "ac3": "AC-3", "eac3": "E-AC-3",
               "dts": "DTS", "truehd": "TrueHD", "mlp": "MLP", "shorten": "Shorten",
               "aac": "AAC", "mp3": "MP3", "opus": "Opus", "vorbis": "Vorbis", "flac": "FLAC",
               "amr_nb": "AMR", "amr_wb": "AMR", "cook": "RealAudio"}


@dataclass(frozen=True)
class Facts:
    """what a song file really is (one ffprobe, remembered)"""

    codec: str
    bits: int = 0
    rate: int = 0
    channels: int = 0
    duration: float = 0.0


@dataclass(frozen=True)
class Plan:
    """what a browser gets for one file. ``target`` None: the file itself"""

    target: Optional[str] = None
    source: str = ""        # 'ALAC', 'AIFF', 'WMA'
    copy: bool = False      # the audio copied out, not encoded
    bits: int = 0
    rate: int = 0
    optional: bool = False  # the file plays as it is too, it only seeks badly (or is bigger)
    kbps: int = 0           # an aac's bitrate. 0: LOSSY_KBPS
    channels: int = 0       # mixed down to this many. 0: as many as it has

    @property
    def needed(self) -> bool:
        return self.target is not None

    @property
    def mime(self) -> str:
        return TARGETS[self.target][1] if self.target else ""

    @property
    def label(self) -> str:
        return TARGETS[self.target][2] if self.target else ""

    def public(self, ready: bool) -> Dict[str, Any]:
        return {"from": self.source, "to": self.label, "ready": bool(ready)}


NATIVE = Plan()


def _is_pcm(codec: str) -> bool:
    return codec.startswith("pcm_")


def _is_dsd(codec: str) -> bool:
    return codec.startswith("dsd_")


def _bits_for_flac(facts: Facts) -> int:
    """flac keeps 16 bit as 16, everything deeper as 24 (32 bit and float
    sources too: a browser plays 24 and nothing hears past it)"""
    if _is_dsd(facts.codec):
        return 24
    return 16 if 0 < facts.bits <= 16 else 24


def plan_from(ext: str, facts: Optional[Facts]) -> Plan:
    """the plan for a file with this extension and these facts (None: not
    probed, which only the plain and named-by-extension kinds need)"""
    ext = (ext or "").lower()
    if ext in PLAIN_EXT:
        return NATIVE
    codec = (facts.codec if facts else "").lower()
    if ext == ".wav" and (not codec or (codec in WAV_PLAYS and 0 < facts.channels <= 2)):
        return NATIVE
    if not codec:
        if ext in LOSSLESS_EXT:
            name = {".aif": "AIFF", ".aifc": "AIFF", ".wv": "WavPack", ".dsf": "DSD", ".dff": "DSD"}
            return Plan("flac", name.get(ext, ext.lstrip(".").upper()), bits=24)
        if ext in LOSSY_EXT:
            return Plan("m4a", ext.lstrip(".").upper())
        # couldn't read it: a browser gets the file and says if it can't
        return NATIVE
    if ext in MP4_EXT and codec in MP4_PLAYS:
        return NATIVE
    name = CODEC_NAMES.get(codec) or ("AIFF" if ext in (".aiff", ".aif", ".aifc") else
                                      "DSD" if _is_dsd(codec) else
                                      "PCM" if _is_pcm(codec) else codec.upper())
    if codec in LOSSLESS_CODECS or _is_pcm(codec) or _is_dsd(codec):
        if codec == "flac":
            # flac in a box a browser doesn't open (.mka, .caf): copied out as it is
            return Plan("flac", name, copy=True)
        return Plan("flac", name, bits=_bits_for_flac(facts),
                    rate=DSD_RATE if _is_dsd(codec) else 0)
    if codec in COPY_TO:
        return Plan(COPY_TO[codec], name, copy=True)
    return Plan("m4a", name)


def smaller(facts: Optional[Facts], size: int, kbps: int) -> Plan:
    """the plan for a copy at ``kbps`` of a file of ``size`` bytes. NATIVE when
    the file is about that small already, or nobody can say how big it is"""
    if kbps not in SMALLER or not facts or not facts.codec or facts.duration <= 0:
        return NATIVE
    now = size * 8 / 1000 / facts.duration
    lossless = facts.codec in LOSSLESS_CODECS or _is_pcm(facts.codec) or _is_dsd(facts.codec)
    if now <= kbps * (1 if lossless else WORTH_IT):
        return NATIVE
    # 96 or 192 kHz would only spend the bits on what nobody hears
    rate = 0 if facts.rate <= 48000 else 44100 if facts.rate % 44100 == 0 else 48000
    return Plan("m4a", CODEC_NAMES.get(facts.codec, facts.codec.upper()), rate=rate, optional=True,
                kbps=kbps, channels=2 if facts.channels > 2 else 0)


def wanted_kbps(request: Any) -> int:
    """the smaller copy whoever asks wants (``?kbps=``). 0: the song as it is"""
    try:
        kbps = int(request.args.get("kbps") or 0)
    except ValueError:
        return 0
    return kbps if kbps in SMALLER else 0


def wanted_format(request: Any) -> str:
    """explicit audio target format requested by a client that only decodes
    specific codecs (e.g. Godot/TimeSync asking for ``?format=mp3``). ``""``
    when the client uses standard browser/native planning."""
    fmt = str(request.args.get("format") or "").strip().lower()
    return fmt if fmt in FORMATS else ""


def mp3_plan(ext: str, facts: Optional[Facts], kbps: int = MP3_DEFAULT_KBPS, *, size: int = 0) -> Plan:
    """plan for a client that needs MP3 (e.g. Godot AudioStreamMP3). a stereo
    or mono MP3 is NATIVE; with its ``size`` only when it isn't much bigger
    than ``kbps`` asks for. everything else is converted once and kept."""
    ext = (ext or "").lower()
    target_kbps = kbps if kbps in MP3_BITRATES else MP3_DEFAULT_KBPS
    codec = (facts.codec if facts else "").lower()
    if ext == ".mp3" and (not codec or codec == "mp3") and (not facts or facts.channels <= 2):
        if not (size and smaller(facts, size, target_kbps).needed):
            return NATIVE
    rate = 0
    if facts and facts.rate > 48000:
        rate = 44100 if facts.rate % 44100 == 0 else 48000
    name = CODEC_NAMES.get(codec) or (ext.lstrip(".").upper() or "Audio")
    channels = 2 if (facts and facts.channels > 2) else 0
    return Plan("mp3", name, rate=rate, optional=False, kbps=target_kbps, channels=channels)


def seekable(plan: Plan, ext: str) -> Plan:
    """``plan`` for a browser that can't seek in a plain flac: what would be
    one goes in an mp4 instead"""
    if plan.target == "flac":
        return replace(plan, target="fmp4")
    if not plan.needed and (ext or "").lower() == ".flac":
        return Plan("fmp4", "FLAC", copy=True, optional=True)
    return plan


def wants_mp4(request: Any) -> bool:
    """does whoever asks want flac in an mp4: a browser by its cookie
    (webui/src/shell/flac-seek.ts), an app by ``?flac=mp4``"""
    return "mp4" in (request.args.get("flac"), request.cookies.get("ss_flac"))


def command(ffmpeg: str, source: str, out: str, plan: Plan) -> list:
    """ffmpeg's arguments: the first audio stream, no pictures or tags, into
    ``out`` (a real file, so the header carries the length and seeking works)"""
    muxer = TARGETS[plan.target][0]
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-i", source, "-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "-1"]
    if plan.copy:
        cmd += ["-c:a", "copy"]
    elif plan.target in ("flac", "fmp4"):
        cmd += ["-c:a", "flac", "-compression_level", "5"]
        if plan.bits == 16:
            cmd += ["-sample_fmt", "s16"]
        else:
            cmd += ["-sample_fmt", "s32", "-bits_per_raw_sample", "24"]
        if plan.rate:
            cmd += ["-ar", str(plan.rate)]
    elif plan.target == "mp3":
        cmd += ["-c:a", "libmp3lame", "-b:a", f"{plan.kbps or MP3_DEFAULT_KBPS}k"]
        if plan.rate:
            cmd += ["-ar", str(plan.rate)]
        if plan.channels:
            cmd += ["-ac", str(plan.channels)]
    else:
        cmd += ["-c:a", "aac", "-b:a", f"{plan.kbps or LOSSY_KBPS}k"]
        if plan.rate:
            cmd += ["-ar", str(plan.rate)]
        if plan.channels:
            cmd += ["-ac", str(plan.channels)]
    if plan.target == "fmp4":
        # older ffmpegs only put flac in an mp4 when told they may
        cmd += ["-strict", "experimental"]
    if plan.target in ("m4a", "fmp4"):
        # the index up front: a browser can start and seek before the end arrives
        cmd += ["-movflags", "+faststart"]
    return cmd + ["-f", muxer, out]


# ── where ─────────────────────────────────────────────────────────────────

_root_override: Optional[Path] = None


def root() -> Path:
    """``<data folder>/player-cache/songs``: the folder the music database is
    in. SOULSYNC_SONG_CACHE_DIR moves it"""
    if _root_override is not None:
        return _root_override
    env = os.environ.get("SOULSYNC_SONG_CACHE_DIR", "").strip()
    if env:
        return Path(env)
    from core.backup_bundle_boot import data_dir
    return Path(data_dir()) / "player-cache" / "songs"


def set_root(path: Optional[Path]) -> None:
    """tests: a folder of their own"""
    global _root_override
    _root_override = Path(path) if path is not None else None
    _forget()


def cap_bytes() -> int:
    return cap_gb() * 1024 ** 3


def cap_gb() -> int:
    try:
        from core.settings import config_manager
        raw = config_manager.get("player.song_cache", {}) or {}
        gb = int(raw.get("gb", DEFAULT_GB)) if isinstance(raw, dict) else DEFAULT_GB
    except Exception:  # noqa: BLE001 - no config: the default
        return DEFAULT_GB
    return max(GB_RANGE[0], min(GB_RANGE[1], gb))


def save_cap_gb(value: Any) -> int:
    """keep a new size, and trim to it now. raises ValueError in words"""
    try:
        gb = int(value)
    except (TypeError, ValueError):
        raise ValueError("the song cache size is a number of GB") from None
    if not GB_RANGE[0] <= gb <= GB_RANGE[1]:
        raise ValueError(f"the song cache goes from {GB_RANGE[0]} to {GB_RANGE[1]} GB")
    from core.settings import config_manager
    config_manager.set("player.song_cache", {"gb": gb})
    evict()
    return gb


def _key(path: str, size: int, mtime_ns: int) -> str:
    return hashlib.sha1(f"{VERSION}|{os.path.normcase(os.path.abspath(path))}|{size}|{mtime_ns}"
                        .encode("utf-8", "surrogatepass")).hexdigest()


def _out_path(key: str, target: str) -> Path:
    return root() / key[:2] / f"{key}.{target}"


# ── the index: what each file is, so it's probed once ─────────────────────

_db_lock = threading.Lock()
_db_ready: set = set()


def _db() -> sqlite3.Connection:
    folder = root()
    folder.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(folder / "index.db"), timeout=10)
    if str(folder) not in _db_ready:
        conn.execute("""CREATE TABLE IF NOT EXISTS files (
            path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, facts TEXT, key TEXT)""")
        conn.commit()
        _db_ready.add(str(folder))
    return conn


def _remembered(path: str, size: int, mtime_ns: int) -> tuple:
    """(facts or None, the key last made for this path or None)"""
    with _db_lock:
        try:
            conn = _db()
            try:
                row = conn.execute("SELECT size, mtime_ns, facts, key FROM files WHERE path = ?",
                                   (path,)).fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            logger.debug("song cache index unreadable", exc_info=True)
            return None, None
    if not row:
        return None, None
    old_key = row[3]
    if row[0] != size or row[1] != mtime_ns or not row[2]:
        return None, old_key
    try:
        data = json.loads(row[2])
        return Facts(**data), old_key
    except (TypeError, ValueError):
        return None, old_key


def _remember(path: str, size: int, mtime_ns: int, facts: Facts, key: str) -> None:
    with _db_lock:
        try:
            conn = _db()
            try:
                conn.execute("INSERT OR REPLACE INTO files (path, size, mtime_ns, facts, key) "
                             "VALUES (?, ?, ?, ?, ?)",
                             (path, size, mtime_ns, json.dumps(facts.__dict__), key))
                conn.commit()
            finally:
                conn.close()
        except sqlite3.Error:
            logger.debug("song cache index unwritable", exc_info=True)


def probe(ffprobe: str, path: str) -> Optional[Facts]:
    """the first audio stream's codec, depth, rate and channels. None when
    ffprobe can't read it"""
    cmd = [ffprobe, "-v", "error", "-select_streams", "a:0",
           "-show_entries", "stream=codec_name,bits_per_raw_sample,bits_per_sample,sample_fmt,"
                            "sample_rate,channels:format=duration",
           "-of", "json", path]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, errors="replace",  # noqa: S603 - our own argv
                             timeout=20).stdout
        data = json.loads(out or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        logger.debug("couldn't probe %s", path, exc_info=True)
        return None
    streams = data.get("streams") or []
    if not streams:
        return None
    s = streams[0]

    def num(v) -> int:
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0

    bits = num(s.get("bits_per_raw_sample")) or num(s.get("bits_per_sample"))
    if not bits:
        fmt = str(s.get("sample_fmt") or "")
        bits = 16 if fmt.startswith("s16") else 32 if fmt.startswith(("s32", "flt")) else 0
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    return Facts(codec=str(s.get("codec_name") or "").lower(), bits=bits,
                 rate=num(s.get("sample_rate")), channels=num(s.get("channels")), duration=duration)


def _ffmpeg() -> Optional[str]:
    from core.player.transcode import ffmpeg_path
    return ffmpeg_path()


def available() -> bool:
    """ffmpeg is here, so songs can be converted"""
    return bool(_ffmpeg())


@dataclass(frozen=True)
class Song:
    """one file's plan, and where its converted copy goes"""

    path: str
    plan: Plan
    key: str = ""
    out: Optional[Path] = None

    @property
    def ready(self) -> bool:
        return bool(self.out) and self.out.is_file()


def look_mp3(path: str, kbps: int = 0) -> Song:
    """the MP3 copy of this file for clients that only decode MP3/Ogg/WAV
    (such as TimeSync/Godot). ``plan.needed`` False when it's an MP3 already.
    ``kbps``: asked for outright, so a big MP3 is made smaller too"""
    ext = os.path.splitext(path)[1].lower()
    try:
        st = os.stat(path)
    except OSError:
        return Song(path, NATIVE)
    key = _key(path, st.st_size, st.st_mtime_ns)
    facts = _facts(path, st.st_size, st.st_mtime_ns, key)
    plan = mp3_plan(ext, facts if facts and facts.codec else None, kbps or MP3_DEFAULT_KBPS,
                    size=st.st_size if kbps else 0)
    if not plan.needed:
        return Song(path, plan)
    cache_key = f"{key}-mp3-{plan.kbps}"
    return Song(path, plan, cache_key, _out_path(cache_key, plan.target))


def look_smaller(path: str, kbps: int) -> Song:
    """the copy of this file at ``kbps``. ``plan.needed`` False: it's small enough as it is"""
    try:
        st = os.stat(path)
    except OSError:
        return Song(path, NATIVE)
    key = _key(path, st.st_size, st.st_mtime_ns)
    plan = smaller(_facts(path, st.st_size, st.st_mtime_ns, key), st.st_size, kbps)
    if not plan.needed:
        return Song(path, plan)
    return Song(path, plan, f"{key}-{kbps}", _out_path(f"{key}-{kbps}", plan.target))


def look(path: str, mp4: bool = False) -> Song:
    """what a browser needs for this file. probes it once (only the kinds
    whose name doesn't say); the answer is remembered by path, size and
    modified time. ``mp4``: it can't seek in a plain flac (``wants_mp4``)"""
    ext = os.path.splitext(path)[1].lower()
    if ext in PLAIN_EXT and not (mp4 and ext == ".flac"):
        return Song(path, NATIVE)
    try:
        st = os.stat(path)
    except OSError:
        return Song(path, NATIVE)
    size, mtime_ns = st.st_size, st.st_mtime_ns
    key = _key(path, size, mtime_ns)
    facts = None if ext in PLAIN_EXT else _facts(path, size, mtime_ns, key)
    plan = plan_from(ext, facts if facts and facts.codec else None)
    if mp4:
        plan = seekable(plan, ext)
    if not plan.needed:
        return Song(path, plan)
    return Song(path, plan, key, _out_path(key, plan.target))


# what was just looked at, so a song's range requests don't each read the index
_memo: Dict[str, tuple] = {}
MEMO_SIZE = 2000
_probe_locks = weakref.WeakValueDictionary()
_probe_guard = threading.Lock()


def cache_counts() -> Dict[str, int]:
    with _lock:
        return {"song_probes": len(_memo), "song_conversions": len(_running)}


def _facts(path: str, size: int, mtime_ns: int, key: str) -> Optional[Facts]:
    """the file's facts: from memory, the index, or one ffprobe. a file
    ffprobe can't read is remembered as such (codec ''), so it isn't probed
    on every request"""
    hit = _memo.get(path)
    if hit and hit[0] == size and hit[1] == mtime_ns:
        return hit[2]
    # A prefetch and a play can arrive before either has probed the file.
    # Wait only for this path. The last caller releases the lock object.
    with _probe_guard:
        gate = _probe_locks.setdefault(path, threading.Lock())
    with gate:
        hit = _memo.get(path)
        if hit and hit[0] == size and hit[1] == mtime_ns:
            return hit[2]
        return _load_facts(path, size, mtime_ns, key)


def _load_facts(path: str, size: int, mtime_ns: int, key: str) -> Optional[Facts]:
    facts, old_key = _remembered(path, size, mtime_ns)
    if facts is None:
        ffmpeg = _ffmpeg()
        if not ffmpeg:
            # ffmpeg may turn up later: nothing remembered
            return None
        from core.player.transcode import ffprobe_for
        started = timings.perf_counter()
        facts = probe(ffprobe_for(ffmpeg), path) or Facts(codec="")
        timings.record("song_probe", started)
        _remember(path, size, mtime_ns, facts, key)
        if old_key and old_key != key:
            # the file changed: its old copy is no use to anyone
            _drop_key(old_key)
    # Evict only the oldest probe. Clearing the entire memo here forced
    # unrelated playing songs back through the on-disk index on a seek.
    with _probe_guard:
        _memo.pop(path, None)
        if len(_memo) >= MEMO_SIZE:
            _memo.pop(next(iter(_memo)))
        _memo[path] = (size, mtime_ns, facts)
    return facts


def _drop_key(key: str) -> None:
    for name in (key, *(f"{key}-{kbps}" for kbps in SMALLER)):
        for target in TARGETS:
            try:
                _out_path(name, target).unlink()
            except OSError:
                pass


# ── converting ────────────────────────────────────────────────────────────

class Failed(Exception):
    """the conversion didn't work. the message is safe to show"""


class _Job:
    def __init__(self):
        self.done = threading.Event()
        self.error: Optional[str] = None


_lock = threading.Lock()
_running: Dict[str, _Job] = {}
_failed: Dict[str, tuple] = {}
_gate = None


def _slots():
    global _gate
    with _lock:
        if _gate is None:
            from core.subsonic.transcode import _Slots
            _gate = _Slots(JOBS)
        return _gate


def _forget() -> None:
    global _gate
    with _lock:
        _running.clear()
        _failed.clear()
        _gate = None
    _db_ready.clear()
    _memo.clear()


def start(song: Song) -> Optional[_Job]:
    """convert it in the background, unless it's ready or already going.
    the job to wait on, or None when there's nothing to do. raises Failed
    when it failed a moment ago or there's no ffmpeg"""
    if not song.plan.needed or song.ready:
        return None
    with _lock:
        job = _running.get(song.key)
        if job is not None:
            return job
        if song.ready:  # the other converter finished before this lock
            return None
        failed = _failed.get(song.key)
        if failed and time.monotonic() - failed[0] < RETRY_AFTER:
            raise Failed(failed[1])
        ffmpeg = _ffmpeg()
        if not ffmpeg:
            raise Failed("SoulSync can't find ffmpeg, so it can't convert this song.")
        job = _Job()
        _running[song.key] = job
    threading.Thread(target=_run, args=(ffmpeg, song, job), name="song-convert", daemon=True).start()
    return job


# how much of a song is read at once, ahead of ffmpeg
PIECE = 8 * 1024 * 1024
_readers = threading.BoundedSemaphore(JOBS)


def _read_ahead(path: str, stop: threading.Event) -> None:
    """read the song in big pieces while ffmpeg works on it, so ffmpeg finds
    it in memory. ffmpeg asks for a little at a time, and on a drive that's
    busy (a share scan, downloads) every ask waits in line: a song took 30
    seconds and more to start, read like this it takes 8"""
    # A blocked read on a network share may outlive the conversion. Keep
    # these optional reads bounded without queuing playback behind them.
    if not _readers.acquire(blocking=False):
        return
    try:
        piece = bytearray(PIECE)
        with open(path, "rb", buffering=0) as f:
            while not stop.is_set() and f.readinto(piece):
                pass
    except OSError:
        pass  # ffmpeg says what's wrong with it
    finally:
        _readers.release()


_ORIG_RUN = subprocess.run


def _run_nice(cmd: list[str], timeout: float):
    """run background song-convert ffmpeg at lowered POSIX priority after spawn,
    falling back to subprocess.run when tests monkeypatch subprocess.run"""
    if subprocess.run is not _ORIG_RUN:
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace",  # noqa: S603
                              timeout=timeout, stdin=subprocess.DEVNULL)
    from core.player import hwaccel
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,  # noqa: S603
                            stdin=subprocess.DEVNULL, text=True, errors="replace",
                            env=child_processes.env())
    hwaccel.lower_priority(proc.pid)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _run(ffmpeg: str, song: Song, job: _Job) -> None:
    gate = _slots()
    tmp = song.out.with_name(song.out.name + f".{os.getpid()}.{threading.get_ident()}.part")
    took = time.monotonic()
    try:
        # a long wait is fine: songs are quick, and the listener is told it's being got ready
        queued = timings.perf_counter()
        if not gate.acquire(timeout=WAIT_SECONDS):
            raise Failed("The server is busy converting other songs. Try again in a moment.")
        over = threading.Event()
        try:
            timings.record("song_slot", queued)
            song.out.parent.mkdir(parents=True, exist_ok=True)
            threading.Thread(target=_read_ahead, args=(song.path, over), name="song-read-ahead", daemon=True).start()
            started = timings.perf_counter()
            res = _run_nice(command(ffmpeg, song.path, str(tmp), song.plan), MAX_SECONDS)
            timings.record("song_ffmpeg", started)
        finally:
            over.set()
            gate.release()
        if res.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            tail = (res.stderr or "").strip().splitlines()[-1:] or ["no output"]
            logger.warning("couldn't convert %s for the browser: %s", song.path, tail[0][:300])
            raise Failed("SoulSync couldn't convert this song for the browser.")
        os.replace(tmp, song.out)
        logger.info("converted %s %s to %s for the browser in %.1fs", os.path.basename(song.path),
                    song.plan.source, song.plan.label, time.monotonic() - took)
    except subprocess.TimeoutExpired:
        job.error = "Converting this song took too long."
        logger.warning("converting %s took over %ss", song.path, MAX_SECONDS)
    except Failed as e:
        job.error = str(e)
    except Exception:  # noqa: BLE001 - said out loud, and the listener is told
        logger.exception("converting %s failed", song.path)
        job.error = "SoulSync couldn't convert this song for the browser."
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        with _lock:
            _running.pop(song.key, None)
            if job.error:
                if len(_failed) > 1000:
                    _failed.clear()
                _failed[song.key] = (time.monotonic(), job.error)
        job.done.set()
    if not job.error:
        try:
            evict(keep=song.out)
        except Exception:  # noqa: BLE001 - a full cache is trimmed next time
            logger.debug("song cache trim failed", exc_info=True)


def ready_path(song: Song, wait: float = WAIT_SECONDS) -> Path:
    """the converted file, converting it first (or waiting for the one
    already converting). raises Failed"""
    started = timings.perf_counter()
    if song.ready:
        touch(song.out)
        timings.record("song_hit", started)
        return song.out
    job = start(song)
    if job is not None:
        if not job.done.wait(wait):
            raise Failed("This song is still being converted. Try again in a moment.")
        if job.error:
            raise Failed(job.error)
    if not song.ready:
        raise Failed("SoulSync couldn't convert this song for the browser.")
    touch(song.out)
    timings.record("song_wait", started)
    return song.out


def kick(song: Song) -> bool:
    """start converting if needed and don't wait. True when it's ready now"""
    if song.ready:
        return True
    try:
        start(song)
    except Failed:
        pass
    return song.ready


def for_browser(path: str, wait: float = WAIT_SECONDS, mp4: bool = False) -> tuple:
    """(the path a browser should get, its mime or None). the file itself
    when a browser plays it, else its converted copy. raises Failed"""
    song = look(path, mp4)
    if not song.plan.needed:
        return path, None
    try:
        return str(ready_path(song, wait)), song.plan.mime
    except Failed:
        if song.plan.optional:
            return path, None
        raise


# ── keeping it under its size ─────────────────────────────────────────────

# a song played more recently than this isn't touched again (one write per play, not per range)
TOUCH_EVERY = 60.0


def touch(path: Path) -> None:
    """played now: the last to go"""
    try:
        if time.time() - path.stat().st_mtime > TOUCH_EVERY:
            os.utime(path, None)
    except OSError:
        pass


def _entries():
    folder = root()
    if not folder.is_dir():
        return []
    out = []
    for sub in folder.iterdir():
        if not sub.is_dir():
            continue
        for f in sub.iterdir():
            try:
                st = f.stat()
            except OSError:
                continue
            out.append((st.st_mtime, st.st_size, f))
    return out


def usage() -> Dict[str, Any]:
    entries = [e for e in _entries() if not e[2].name.endswith(".part")]
    return {"bytes": sum(e[1] for e in entries), "songs": len(entries),
            "gb": cap_gb(), "gb_range": list(GB_RANGE)}


def evict(cap: Optional[int] = None, keep: Optional[Path] = None) -> int:
    """delete the songs played longest ago until the cache fits. a song
    being written (.part) is left alone unless it's a day old (a crash
    left it). how many went"""
    cap = cap_bytes() if cap is None else cap
    now = time.time()
    entries = []
    for mtime, size, f in _entries():
        if f.name.endswith(".part"):
            if now - mtime > 86400:
                try:
                    f.unlink()
                except OSError:
                    pass
            continue
        entries.append((mtime, size, f))
    total = sum(e[1] for e in entries)
    gone = 0
    if total <= cap:
        return 0
    for _mtime, size, f in sorted(entries, key=lambda e: e[0]):
        if total <= cap:
            break
        if keep is not None and f == keep:
            continue
        try:
            f.unlink()
        except OSError:
            # open for reading on windows: it goes next time
            continue
        total -= size
        gone += 1
    if gone:
        logger.info("song cache: removed %d songs played longest ago to stay under %d GB",
                    gone, cap // 1024 ** 3)
    return gone


def clear() -> int:
    """every converted song goes (they're made again when played)"""
    return evict(cap=0)


__all__ = ["Facts", "Plan", "Song", "Failed", "plan_from", "command", "probe", "look", "start",
           "ready_path", "kick", "seekable", "wants_mp4", "SMALLER",
           "smaller", "look_smaller", "wanted_kbps", "available", "for_browser", "usage", "evict", "clear", "touch", "cap_gb",
           "save_cap_gb", "root", "set_root"]
