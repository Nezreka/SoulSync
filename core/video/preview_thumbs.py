"""video preview thumbnails: the little pictures above the seek bar.

one 320-wide picture every 10 seconds, ten by ten to a sheet, in Jellyfin's
own layout (``<video name>.trickplay/320 - 10x10/0.jpg``), so Jellyfin
reads ours and we read Jellyfin's.

where they go (video_thumbs.location):
  beside  (default) next to the video, so they survive a reinstall and move
          with the file (core/video/file_ops.move_sidecars)
  data    SoulSync's own folder (video_thumbs.folder, or the image cache),
          leaving the media folders untouched
a drive with too little room left (video_thumbs.reserve_pct of it, at
least video_thumbs.reserve_gb) gets nothing beside its files: the fallback
folder takes them, up to video_thumbs.cap_gb. with no room anywhere the
video is skipped and the reason is said.

b-frames aren't decoded: on a 1h46 1080p film over the network that's 26 s
against 17 minutes for every frame, with 1% of pictures repeating (keyframes
alone took 30 s but repeated 34%: a 20 s keyframe gap shows a stale picture).
a file that won't decode that way is tried keyframes only. the sheets are made
in a temporary folder and only our own ``320 - 10x10`` is swapped in when
complete: anything else in the .trickplay folder (jellyfin's other widths)
is never touched. a video that already has a usable set isn't made again
(the job checks ``existing`` first). hdr is tone mapped so the pictures
don't come out washed out.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("video.preview_thumbs")

JOB = "video-thumbnails"
WIDTH, COLS, ROWS, INTERVAL_S = 320, 10, 10, 10
BYTES_PER_PICTURE = 6000          # a 320x180 jpeg at q 6, about
LOCATION_KEY = "video_thumbs.location"
FOLDER_KEY = "video_thumbs.folder"
RESERVE_PCT_KEY = "video_thumbs.reserve_pct"
RESERVE_GB_KEY = "video_thumbs.reserve_gb"
CAP_GB_KEY = "video_thumbs.cap_gb"
GB = 1024 ** 3


def _cfg(key: str, default: Any) -> Any:
    try:
        from core.settings import config_manager
        v = config_manager.get(key, default)
        return default if v in (None, "") else v
    except Exception:  # noqa: BLE001
        return default


def location() -> str:
    v = str(_cfg(LOCATION_KEY, "beside"))
    return v if v in ("beside", "data") else "beside"


def fallback_root() -> Path:
    custom = str(_cfg(FOLDER_KEY, "") or "").strip()
    if custom:
        return Path(custom)
    from core.image_cache import cache_root
    return cache_root() / "preview_thumbnails"


def file_key(path: str, size: Optional[int] = None) -> Optional[str]:
    """the same key the chapter pictures use: the file's name and size"""
    from core.player.chapter_thumbs import file_key as key
    if size is None:
        try:
            size = os.path.getsize(path)
        except OSError:
            return None
    return key(path, size)


def beside_root(video_path: str) -> Path:
    p = Path(video_path)
    return p.parent / f"{p.stem}.trickplay"


def fallback_folder(video_path: str, size: Optional[int] = None) -> Optional[Path]:
    key = file_key(video_path, size)
    return fallback_root() / key[:2] / f"{key}.trickplay" if key else None


def find_root(video_path: str) -> Optional[Path]:
    """where this video's thumbnails are: beside it, else the fallback"""
    beside = beside_root(video_path)
    if beside.is_dir():
        return beside
    fb = fallback_folder(video_path)
    return fb if fb is not None and fb.is_dir() else None


def existing(video_path: str) -> Optional[Tuple[Path, str, int]]:
    """a usable set this video already has (ours or jellyfin's, any width):
    (its folder, 'beside' | 'data', bytes in the fallback folder), or None"""
    try:
        from core.video.trickplay import get_trickplay_manifest
        found = get_trickplay_manifest(video_path)
    except Exception:  # noqa: BLE001 - unreadable counts as none
        return None
    if not found:
        return None
    folder = Path(found["folder"])
    if folder.parent == beside_root(video_path):
        return folder, "beside", 0
    try:
        size = sum(f.stat().st_size for f in folder.iterdir() if f.is_file())
    except OSError:
        size = 0
    return folder, "data", size


def estimate_bytes(duration_s: Optional[float]) -> int:
    pictures = max(1, int((duration_s or 3600) // INTERVAL_S) + 1)
    return pictures * BYTES_PER_PICTURE


def _room(folder: Path, need: int) -> Optional[str]:
    """None when ``folder``'s drive can take ``need`` more bytes and keep its
    reserve, else why not"""
    probe = folder
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(str(probe))
    except OSError as exc:
        return f"can't read the drive ({exc})"
    reserve = max(float(_cfg(RESERVE_PCT_KEY, 5)) / 100.0 * usage.total, float(_cfg(RESERVE_GB_KEY, 20)) * GB)
    if usage.free - need < reserve:
        return f"{_drive(probe)} has {usage.free / GB:.0f} GB free"
    return None


def _drive(p: Path) -> str:
    anchor = p.anchor or "/"
    return anchor.rstrip("\\/") or anchor


def _writable(folder: Path) -> bool:
    probe = folder if folder.exists() else folder.parent
    return os.access(str(probe), os.W_OK)


def destination(video_path: str, duration_s: Optional[float], *, fallback_used: int = 0,
                size: Optional[int] = None) -> Tuple[Optional[Path], str]:
    """(the folder to make them in, 'beside' | 'data'), or (None, why not)"""
    need = estimate_bytes(duration_s)
    reasons = []
    if location() == "beside":
        beside = beside_root(video_path)
        if not _writable(beside):
            reasons.append("the video's folder is read-only")
        else:
            why = _room(beside, need)
            if why is None:
                return beside, "beside"
            reasons.append(why)
    fb = fallback_folder(video_path, size)
    if fb is None:
        return None, "the file can't be read"
    cap = float(_cfg(CAP_GB_KEY, 10)) * GB
    if fallback_used + need > cap:
        reasons.append(f"the thumbnail folder is at its {cap / GB:.0f} GB limit")
        return None, "; ".join(reasons)
    why = _room(fb, need)
    if why is not None:
        reasons.append(why)
        return None, "; ".join(reasons)
    return fb, "data"


def command(ffmpeg: str, video_path: str, out_dir: Path, *, hdr: bool = False,
            tonemap: bool = False, skip: str = "bidir") -> list:
    from core.player.chapter_thumbs import _filters
    chain = _filters(hdr, tonemap).replace(",format=rgb24", "")
    vf = f"fps=1/{INTERVAL_S},{chain},tile={COLS}x{ROWS}"
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1",
            "-skip_frame", skip, "-i", video_path, "-map", "0:v:0", "-an", "-sn", "-dn",
            "-vf", vf, "-q:v", "6", "-start_number", "0", str(out_dir / "%d.jpg")]


def generate(video_path: str, dest: Path, *, duration_s: Optional[float] = None, hdr: bool = False,
             runner: Optional[Callable] = None,
             keep_going: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    """make the sheets into ``dest`` (a .trickplay folder): built aside, swapped
    in when whole. returns {bytes, sheets}.

    ``keep_going`` says whether this video still wants thumbnails (its library
    or the job wasn't switched off). once it says no, the running ffmpeg is
    ended, the keyframes-only retry isn't started and Cancelled is raised;
    the .part folder goes either way (#2533)"""
    from core.background_work.proc import Cancelled

    def cancelled() -> bool:
        if keep_going is None:
            return False
        try:
            return not keep_going()
        except Exception:  # noqa: BLE001 - a broken check never ends the work
            return False
    from core.player.transcode import ffmpeg_path
    ff = ffmpeg_path() or "ffmpeg"
    tonemap = False
    if hdr:
        try:
            from core.player.chapter_thumbs import _can_tonemap
            tonemap = bool(_can_tonemap(ff))
        except Exception:  # noqa: BLE001
            tonemap = False
    tmp = dest.with_name(dest.name + ".part")
    name = f"{WIDTH} - {COLS}x{ROWS}"
    sheet_dir = tmp / name
    shutil.rmtree(tmp, ignore_errors=True)
    try:  # whatever happens, no .part folder is left beside the video
        sheet_dir.mkdir(parents=True, exist_ok=True)
        try:
            from core.video.markers.audio import low_priority
            pre = low_priority()
        except Exception:  # noqa: BLE001 - no nice here: run as is
            pre = []
        if runner is not None:
            run = runner
        else:
            def run(cmd, timeout):
                return _governed(cmd, timeout, cancel=cancelled if keep_going else None)
        # paused time doesn't count; a 3 hour 4k film on a slow box still finishes
        timeout = max(1800.0, (duration_s or 3600) * 1.5)
        for skip in ("bidir", "nokey"):
            if cancelled():
                raise Cancelled("switched off")
            for old in sheet_dir.glob("*.jpg"):
                old.unlink()
            res = run(pre + command(ff, video_path, sheet_dir, hdr=hdr, tonemap=tonemap, skip=skip), timeout)
            if res.returncode == 0 and any(sheet_dir.glob("*.jpg")):
                break
        sheets = sorted(sheet_dir.glob("*.jpg"))
        if res.returncode != 0 or not sheets:
            err = (res.stderr or b"").decode("utf-8", "replace")[-300:] if isinstance(res.stderr, bytes) else ""
            raise RuntimeError(err or "no pictures came out")
        size = sum(f.stat().st_size for f in sheets)
        install_sheets(dest, sheet_dir, tmp)
        return {"bytes": size, "sheets": len(sheets)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def install_sheets(dest: Path, sheet_dir: Path, tmp: Path) -> None:
    """swap a finished ``320 - 10x10`` sheet folder into ``dest`` (a
    .trickplay folder), the way generate() finishes: only our own set
    is swapped in, jellyfin's other widths stay put, and the old set
    goes aside into ``tmp`` (the caller cleans it up). the remote
    (Processync) path finishes its staged sheets through here too, so
    a worker's set is placed exactly like a local one."""
    name = f"{WIDTH} - {COLS}x{ROWS}"
    dest.mkdir(parents=True, exist_ok=True)
    final = dest / name
    if final.exists():
        final.rename(tmp / "old")
    sheet_dir.rename(final)


def _governed(cmd: list, timeout: float, cancel: Optional[Callable[[], bool]] = None):
    from core.background_work import HEAVY
    from core.background_work.proc import run
    return run(cmd, job=JOB, cost=HEAVY, capture_output=True, timeout=timeout, cancel=cancel)


def remove(video_path: str) -> int:
    """delete this video's thumbnails wherever they are (the file went)"""
    gone = 0
    for root in (beside_root(video_path), fallback_folder(video_path)):
        if root is not None and root.is_dir():
            shutil.rmtree(root, ignore_errors=True)
            gone += 1
    return gone


