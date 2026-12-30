"""the GPU side of converting video: which hardware this box has, the right
ffmpeg arguments for each kind, and what to do when one breaks.

every backend is free: NVIDIA (nvenc + cuda decode), Intel Quick Sync,
VA-API (Intel and AMD on linux), Apple VideoToolbox, AMD AMF and the Pi's
v4l2m2m encoder. nothing here is behind a paywall.

how a backend is picked:
  * the admin's setting: auto (the first that works), off (the CPU), or one
    named backend
  * a real one-frame encode decides "works": an encoder ffmpeg lists but the
    hardware can't run fails here, not in front of a viewer
  * a backend that fails during a real job is checked again on the spot; if
    the one-frame encode fails too it's marked broken, with ffmpeg's words,
    until the admin tests again or changes the setting. that job retries on
    the CPU, so the viewer only sees a slower start
  * a decode the GPU refused (10-bit h264 on NVIDIA, say) is remembered per
    codec: those files decode on the CPU and still encode on the GPU. kept
    across restarts for that card (a new card gets its own go), until the
    admin tests again or changes the setting

the argument builders are plain functions, tested without ffmpeg.
"""

from __future__ import annotations

import glob
import os
import platform
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.hwaccel")

GPU_MODES = ("auto", "off", "nvenc", "qsv", "vaapi", "videotoolbox", "amf", "v4l2m2m")
SLOTS_DEFAULT = 3
SLOTS_RANGE = (1, 16)
DEFAULT_RENDER = "/dev/dri/renderD128"


class Enc(NamedTuple):
    """an encoder as the command builder needs it. the first four fields are
    the old tuple (encoder, label, input options, filter tail) so callers
    and tests that index it keep working"""
    name: str
    label: str
    pre: List[str]
    tail: str
    key: str = "cpu"
    device: str = ""
    extra: Tuple[str, ...] = ()


CPU = Enc("libx264", "CPU", [], "", "cpu")

# backend key -> (ffmpeg encoder, what to call it)
BACKENDS: Dict[str, Tuple[str, str]] = {
    "nvenc": ("h264_nvenc", "NVIDIA GPU"),
    "qsv": ("h264_qsv", "Intel Quick Sync"),
    "vaapi": ("h264_vaapi", "VA-API GPU"),
    "videotoolbox": ("h264_videotoolbox", "Apple VideoToolbox"),
    "amf": ("h264_amf", "AMD AMF"),
    "v4l2m2m": ("h264_v4l2m2m", "Raspberry Pi encoder"),
}
_BY_ENCODER = {v[0]: k for k, v in BACKENDS.items()}

# each backend's HEVC encoder. a device that plays HEVC gets HEVC: the same
# picture in about half the bits of H.264, and 4K and HDR (10-bit) fit in
# it, where H.264 stops at 1080p 8-bit here. the Pi's encoder and the CPU
# (libx265 can't keep up with a 4K picture as it plays) stay on H.264
HEVC: Dict[str, str] = {
    "nvenc": "hevc_nvenc",
    "qsv": "hevc_qsv",
    "vaapi": "hevc_vaapi",
    "videotoolbox": "hevc_videotoolbox",
    "amf": "hevc_amf",
}
_BY_ENCODER.update({v: k for k, v in HEVC.items()})
# the backends that support 10-bit HEVC (p010) when their per-box 10-bit
# test encode passes: NVENC/AMF/VideoToolbox accept p010le from CPU memory,
# while VA-API and Quick Sync upload p010le via ten_bit_tail() (§4 step 4)
TEN_BIT = ("nvenc", "amf", "videotoolbox", "vaapi", "qsv")

# what each backend's decoder takes: codec -> the deepest bit depth. 4:2:0
# only (4:2:2 and 4:4:4 decode on the CPU everywhere). NVDEC has no 10-bit
# h264: tested, ffmpeg fails with "Invalid argument" and writes nothing
_DECODE = {
    "nvenc": {"h264": 8, "hevc": 10, "vp9": 10, "av1": 10, "mpeg2video": 8, "vc1": 8},
    "qsv": {"h264": 8, "hevc": 10, "vp9": 10, "av1": 10, "mpeg2video": 8, "vc1": 8},
    "vaapi": {"h264": 8, "hevc": 10, "vp9": 10, "av1": 10, "mpeg2video": 8, "vc1": 8},
    "videotoolbox": {"h264": 8, "hevc": 10},
    "amf": {"h264": 8, "hevc": 10, "vp9": 10, "av1": 10},
    "v4l2m2m": {},
}


def enc_for(t: Any) -> Enc:
    """an Enc from an Enc or the old 4-tuple (a GPU named by its encoder
    gets that backend's own options)"""
    if isinstance(t, Enc):
        return t
    if not t:
        return CPU
    key = _BY_ENCODER.get(t[0])
    if key is None:
        return CPU
    pre = list(t[2])
    device = pre[pre.index("-vaapi_device") + 1] if "-vaapi_device" in pre else ""
    enc = make(key, device)
    return as_hevc(enc) if t[0] == HEVC.get(key) else enc


def is_hevc(enc: Any) -> bool:
    """this encoder writes HEVC"""
    return enc_for(enc).name in HEVC.values()


def as_hevc(enc: Enc) -> Enc:
    """the same backend, card and options, writing HEVC. the CPU and a
    backend with no HEVC encoder come back as they are"""
    name = HEVC.get(enc.key)
    return enc._replace(name=name) if name else enc


def make(key: str, device: str = "", extra: Tuple[str, ...] = ()) -> Enc:
    """the encoder for a backend, with its input options and the filter tail
    that gets CPU frames onto the GPU"""
    if key == "cpu" or key not in BACKENDS:
        return CPU
    name, label = BACKENDS[key]
    if key == "vaapi":
        device = device or DEFAULT_RENDER
        return Enc(name, label, ["-init_hw_device", f"vaapi=va:{device}", "-filter_hw_device", "va"],
                   ",format=nv12,hwupload", key, device, extra)
    if key == "qsv":
        if sys.platform.startswith("linux"):
            device = device or DEFAULT_RENDER
            pre = ["-init_hw_device", f"vaapi=va:{device}", "-init_hw_device", "qsv=qs@va",
                   "-filter_hw_device", "qs"]
        else:
            pre = ["-init_hw_device", "qsv=qs", "-filter_hw_device", "qs"]
        return Enc(name, label, pre, ",format=nv12,hwupload=extra_hw_frames=64", key, device, extra)
    if key == "v4l2m2m":
        return Enc(name, label, [], ",format=yuv420p", key, "", extra)
    return Enc(name, label, [], "", key, "", extra)


def _cap_bits(cap: Optional[str]) -> Optional[int]:
    """'8M' -> 8000000, '1500k' -> 1500000"""
    if not cap:
        return None
    s = str(cap).strip().lower()
    mult = 1_000_000 if s.endswith("m") else 1000 if s.endswith("k") else 1
    try:
        return int(float(s.rstrip("mk")) * mult)
    except ValueError:
        return None


def _rate(bits: int) -> str:
    return f"{bits // 1000}k"


def _bufsize(cap: str) -> str:
    """the VBV buffer for a capped rate: twice the cap, so a busy scene can
    spend what the quiet ones saved (a buffer the size of the cap itself
    starves it, and the picture pulses)"""
    bits = _cap_bits(cap)
    return _rate(bits * 2) if bits and bits >= 500 else cap


# what a bitrate-only encoder aims for when the quality has no cap
_DEFAULT_TARGET = {2160: 20_000_000, 1080: 8_000_000, 720: 4_000_000, 480: 1_500_000}


SPEED_PRESETS = ("faster", "balanced", "quality")
_CPU_PRESETS = {"faster": "ultrafast", "balanced": "veryfast", "quality": "fast"}
_NVENC_PRESETS = {"faster": "p2", "balanced": "p4", "quality": "p6"}
_QSV_PRESETS = {"faster": "veryfast", "balanced": "veryfast", "quality": "medium"}
_AMF_QUALITY = {"faster": "speed", "balanced": "speed", "quality": "quality"}


def cpu_threads(active: Optional[int] = None) -> int:
    """thread budget for one CPU video encode: cpu_count // live occupancy
    (or configured slots when live occupancy isn't tracked, e.g. offline jobs).
    always at least 1."""
    cpus = os.cpu_count() or 2
    slots = max(1, int(settings().get("slots") or SLOTS_DEFAULT))
    divisor = max(1, min(slots, int(active))) if active is not None else slots
    return max(1, cpus // divisor)


def lower_priority(pid: int, nice: int = 10) -> bool:
    """lower a background ffmpeg's scheduling priority after spawn (POSIX).
    no-op on Windows; swallows ProcessLookupError so fast-exiting jobs
    (thumbnails, short clips) never fail bookkeeping."""
    if not pid or not hasattr(os, "setpriority"):
        return False
    try:
        os.setpriority(os.PRIO_PROCESS, int(pid), int(nice))
        return True
    except (ProcessLookupError, PermissionError, OSError):
        return False


def rate_args(enc: Enc, cap: Optional[str], max_h: int, crf: str = "21", ten_bit: bool = False,
              speed: Optional[str] = None) -> List[str]:
    """quality and bitrate for each encoder. a capped quality caps the
    bitrate on every backend (vbr held under maxrate); uncapped is constant
    quality where the encoder has it, else a sane target for the height.
    an HEVC encoder (as_hevc) gets HEVC's profile: main, or main10 for a
    10-bit picture (HDR kept as HDR).

    checked on real hardware (GTX 1080, ffmpeg 8): nvenc -cq with -maxrate
    held a busy 1080p clip at 4.15 Mbps for a 4M cap, and hevc_nvenc made 4K
    from a 4K AV1 file at 91-100 fps (20-24 Mbps at cq 23)."""
    bits = _cap_bits(cap)
    key = enc.key
    hevc = enc.name in HEVC.values()
    if speed not in SPEED_PRESETS:
        speed = settings().get("speed", "balanced")
        if speed not in SPEED_PRESETS:
            speed = "balanced"
    profile = ["-profile:v", ("main10" if ten_bit else "main") if hevc else "high"]
    if key == "cpu":
        out = ["-preset", _CPU_PRESETS[speed], "-crf", crf, "-profile:v", "high"]
        return out + (["-maxrate", cap, "-bufsize", _bufsize(cap)] if cap else [])
    if key == "nvenc":
        # vbr + cq with -b:v 0: quality led, maxrate the ceiling
        out = ["-preset", _NVENC_PRESETS[speed], "-tune", "hq", "-rc", "vbr", "-cq", "23", "-b:v", "0", *profile]
        return out + (["-maxrate", cap, "-bufsize", _bufsize(cap)] if cap else [])
    target = bits or _DEFAULT_TARGET.get(max_h) or _DEFAULT_TARGET[1080]
    vbr = ["-b:v", _rate(target * 3 // 4), "-maxrate", _rate(target), "-bufsize", _rate(target * 2)]
    if key == "qsv":
        if bits:
            return ["-preset", _QSV_PRESETS[speed], *vbr, *profile]
        return ["-preset", _QSV_PRESETS[speed], "-global_quality", "23", "-look_ahead", "0", *profile]
    if key == "vaapi":
        # vaapi's default is CQP, which ignores -maxrate: a cap needs VBR said out loud
        lp = list(enc.extra)
        if bits:
            return ["-rc_mode", "VBR", *vbr, *lp, *profile]
        return ["-rc_mode", "CQP", "-qp", "23", *lp, *profile]
    if key == "amf":
        aq = _AMF_QUALITY[speed]
        if bits:
            return ["-quality", aq, "-rc", "vbr_peak", *vbr, *profile]
        # hevc_amf has no b-frame qp
        qp = ["-qp_i", "21", "-qp_p", "23"] + ([] if hevc else ["-qp_b", "25"])
        return ["-quality", aq, "-rc", "cqp", *qp, *profile]
    if key == "videotoolbox":
        # no bitrate at all and ffmpeg's generic 200 kbps default applies
        return ["-b:v", _rate(target), "-maxrate", _rate(target), "-bufsize", _rate(target * 2),
                *profile, "-realtime", "1"]
    if key == "v4l2m2m":
        return ["-b:v", _rate(target)]
    return []


def can_decode(key: str, codec: Optional[str], bit_depth: Optional[int], pix_fmt: Optional[str] = None) -> bool:
    """this backend decodes this stream on the GPU (and it hasn't failed before)"""
    if key == "cpu" or not codec:
        return False
    pix = str(pix_fmt or "").lower()
    if pix and any(tag in pix for tag in ("422", "444", "gbr", "rgb", "bgr", "p210", "p410")):
        return False
    if bit_depth is None and pix:
        from core.player.tracks import _bit_depth
        bit_depth = _bit_depth({"pix_fmt": pix})
    depth = _DECODE.get(key, {}).get(str(codec).lower())
    if depth is None or (bit_depth or 8) > depth:
        return False
    _load_decode_broken()
    with _lock:
        return (key, str(codec).lower(), bit_depth or 8) not in _decode_broken


def decode_args(enc: Enc, frames_on_gpu: bool) -> List[str]:
    """-hwaccel for this backend. frames_on_gpu: the decoded frames stay on
    the GPU for its own scaler; else ffmpeg copies them back for CPU filters"""
    key = enc.key
    if key == "nvenc":
        return ["-hwaccel", "cuda"] + (["-hwaccel_output_format", "cuda"] if frames_on_gpu else [])
    if key == "vaapi":
        return ["-hwaccel", "vaapi", "-hwaccel_device", "va"] + (
            ["-hwaccel_output_format", "vaapi"] if frames_on_gpu else [])
    if key == "qsv":
        return ["-hwaccel", "qsv", "-hwaccel_device", "qs"] + (
            ["-hwaccel_output_format", "qsv"] if frames_on_gpu else [])
    if key == "videotoolbox":
        return ["-hwaccel", "videotoolbox"]
    if key == "amf" and sys.platform == "win32":
        return ["-hwaccel", "d3d11va"]
    return []


def ten_bit_tail(enc: Enc) -> str:
    """filter tail after format=p010le for 10-bit encodes: surface-only
    backends (VA-API / Quick Sync) upload p010le onto GPU surfaces; backends
    that accept system-memory p010le directly need no upload tail (§4 step 4)"""
    if enc.key == "vaapi":
        return ",hwupload"
    if enc.key == "qsv":
        return ",hwupload=extra_hw_frames=64"
    return ""


def has_vaapi_device(enc: Enc) -> bool:
    """True when this encoder has an initialized VA-API device ('va'): native
    VA-API or Linux QSV derived from VA-API (qsv=qs@va). Windows native QSV
    has no VA-API device and stays on CPU zscale tone mapping (§4 step 3)."""
    if enc.key == "vaapi":
        return True
    if enc.key == "qsv":
        return any("qsv=qs@va" in str(arg) for arg in (enc.pre or ()))
    return False


def gpu_tonemap_filter(enc: Enc, max_h: int) -> Optional[str]:
    """GPU HDR -> SDR tone-mapping + scaling filter chain for backends with a
    VA-API device, or None for backends that use the CPU zscale chain"""
    h = f"'min({max_h},ih)'"
    if enc.key == "vaapi":
        return (f"tonemap_vaapi=format=nv12:matrix=bt709:primaries=bt709:transfer=bt709,"
                f"scale_vaapi=w=-2:h={h}:format=nv12")
    if enc.key == "qsv" and has_vaapi_device(enc):
        return (f"hwmap=derive_device=vaapi:reverse=1,"
                f"tonemap_vaapi=format=nv12:matrix=bt709:primaries=bt709:transfer=bt709,"
                f"scale_vaapi=w=-2:h={h}:format=nv12,hwmap=derive_device=qsv,format=qsv")
    return None


def gpu_scale(enc: Enc, max_h: int, ten_bit: bool = False) -> Optional[str]:
    """the GPU's own scaler (frames never leave the card), or None."""
    h = f"'min({max_h},ih)'"
    fmt = "p010le" if ten_bit else "nv12"
    if enc.key == "nvenc":
        return f"scale_cuda=w=-2:h={h}:format={fmt}"
    if enc.key == "vaapi":
        return f"scale_vaapi=w=-2:h={h}:format={fmt}"
    if enc.key == "qsv":
        return f"scale_qsv=w=-2:h={h}:format={fmt}"
    return None


# ── settings ────────────────────────────────────────────────────────────

FOUR_K_RULES = ("ask", "allow", "never")
SEGMENT_CACHE_DEFAULT_GB = 2.0
SEGMENT_CACHE_RANGE_GB = (0.0, 200.0)
REMOTE_BITRATE_RANGE_MBPS = (0.0, 200.0)
_BOOL_FLAGS = ("browser_remux", "hls_throttle", "cast_declarations", "wake_drives")


def settings() -> Dict[str, Any]:
    """the admin's transcoding settings: slots, gpu mode, VA-API device,
    4k conversion rule, encoder speed preset, segment cache cap, remote
    stream bitrate cap (0 = unlimited), and rollout kill switches"""
    out: Dict[str, Any] = {
        "slots": SLOTS_DEFAULT,
        "gpu": "auto",
        "device": "auto",
        "four_k": "ask",
        "speed": "balanced",
        "segment_cache_gb": SEGMENT_CACHE_DEFAULT_GB,
        "remote_bitrate_mbps": 0.0,
        "browser_remux": True,
        "hls_throttle": True,
        "cast_declarations": True,
        "wake_drives": True,    # core/player/wake.py
    }
    try:
        from core.settings import config_manager
        raw = config_manager.get("player.transcode", {}) or {}
    except Exception:  # noqa: BLE001 - no config: the defaults
        return out
    if isinstance(raw, dict):
        try:
            out["slots"] = max(SLOTS_RANGE[0], min(SLOTS_RANGE[1], int(raw.get("slots", SLOTS_DEFAULT))))
        except (TypeError, ValueError):
            pass
        if raw.get("gpu") in GPU_MODES:
            out["gpu"] = raw["gpu"]
        dev = str(raw.get("device") or "auto")
        out["device"] = dev if dev == "auto" or dev.startswith("/dev/dri/") else "auto"
        if raw.get("four_k") in FOUR_K_RULES:
            out["four_k"] = raw["four_k"]
        if raw.get("speed") in SPEED_PRESETS:
            out["speed"] = raw["speed"]
        if "segment_cache_gb" in raw and not isinstance(raw.get("segment_cache_gb"), bool):
            try:
                gb = float(raw["segment_cache_gb"])
                if SEGMENT_CACHE_RANGE_GB[0] <= gb <= SEGMENT_CACHE_RANGE_GB[1]:
                    out["segment_cache_gb"] = round(gb, 2)
            except (TypeError, ValueError):
                pass
        if "remote_bitrate_mbps" in raw and not isinstance(raw.get("remote_bitrate_mbps"), bool):
            try:
                mbps = float(raw["remote_bitrate_mbps"])
                if REMOTE_BITRATE_RANGE_MBPS[0] <= mbps <= REMOTE_BITRATE_RANGE_MBPS[1]:
                    out["remote_bitrate_mbps"] = round(mbps, 2)
            except (TypeError, ValueError):
                pass
        for flag in _BOOL_FLAGS:
            if isinstance(raw.get(flag), bool):
                out[flag] = raw[flag]
    return out


def remote_cap_kbps() -> Optional[int]:
    """server-side remote video bitrate cap in kbps, or None when unlimited"""
    mbps = float(settings().get("remote_bitrate_mbps") or 0.0)
    return int(round(mbps * 1000)) if mbps > 0 else None


def save_settings(changes: Dict[str, Any]) -> Dict[str, Any]:
    """check and keep. raises ValueError with words a person can read"""
    now = settings()
    if "slots" in changes:
        try:
            slots = int(changes["slots"])
        except (TypeError, ValueError):
            raise ValueError("slots is a number") from None
        if not SLOTS_RANGE[0] <= slots <= SLOTS_RANGE[1]:
            raise ValueError(f"slots goes from {SLOTS_RANGE[0]} to {SLOTS_RANGE[1]}")
        now["slots"] = slots
    if "gpu" in changes:
        if changes["gpu"] not in GPU_MODES:
            raise ValueError("gpu is auto, off or a backend")
        now["gpu"] = changes["gpu"]
    if "device" in changes:
        dev = str(changes["device"] or "auto")
        if dev != "auto" and not (dev.startswith("/dev/dri/render") and ".." not in dev):
            raise ValueError("device is auto or a /dev/dri/renderD path")
        now["device"] = dev
    if "four_k" in changes:
        if changes["four_k"] not in FOUR_K_RULES:
            raise ValueError("four_k is ask, allow or never")
        now["four_k"] = changes["four_k"]
    if "speed" in changes:
        if changes["speed"] not in SPEED_PRESETS:
            raise ValueError("speed is faster, balanced or quality")
        now["speed"] = changes["speed"]
    if "segment_cache_gb" in changes:
        raw_gb = changes["segment_cache_gb"]
        if isinstance(raw_gb, bool):
            raise ValueError("segment_cache_gb is a number")
        try:
            gb = float(raw_gb)
        except (TypeError, ValueError):
            raise ValueError("segment_cache_gb is a number") from None
        if not SEGMENT_CACHE_RANGE_GB[0] <= gb <= SEGMENT_CACHE_RANGE_GB[1]:
            raise ValueError(
                f"segment_cache_gb goes from {SEGMENT_CACHE_RANGE_GB[0]:g} to {SEGMENT_CACHE_RANGE_GB[1]:g}"
            )
        now["segment_cache_gb"] = round(gb, 2)
    if "remote_bitrate_mbps" in changes:
        raw_mbps = changes["remote_bitrate_mbps"]
        if isinstance(raw_mbps, bool):
            raise ValueError("remote_bitrate_mbps is a number")
        try:
            mbps = float(raw_mbps)
        except (TypeError, ValueError):
            raise ValueError("remote_bitrate_mbps is a number") from None
        if not REMOTE_BITRATE_RANGE_MBPS[0] <= mbps <= REMOTE_BITRATE_RANGE_MBPS[1]:
            raise ValueError(
                f"remote_bitrate_mbps goes from {REMOTE_BITRATE_RANGE_MBPS[0]:g} to {REMOTE_BITRATE_RANGE_MBPS[1]:g}"
            )
        now["remote_bitrate_mbps"] = round(mbps, 2)
    for flag in _BOOL_FLAGS:
        if flag in changes:
            if not isinstance(changes[flag], bool):
                raise ValueError(f"{flag} is true or false")
            now[flag] = changes[flag]
    from core.settings import config_manager
    config_manager.set("player.transcode", now)
    if any(k in changes for k in ("gpu", "device")):
        forget()
    return now


# ── detection and what broke ────────────────────────────────────────────

_lock = threading.Lock()
_chosen: Optional[Enc] = None
_checked = False
_results: Dict[str, Dict[str, Any]] = {}
_broken: Dict[str, str] = {}
_decode_broken: Dict[Tuple[str, str, int], str] = {}
_last_fallback: Optional[Dict[str, Any]] = None
# HEVC per encoder (backend, card, options): {works, ten_bit, reason}
_hevc: Dict[Tuple[str, str, Tuple[str, ...]], Dict[str, Any]] = {}
# GPU tone mapping per encoder (backend, card, options): bool (§4 step 3)
_tonemap: Dict[Tuple[str, str, Tuple[str, ...]], bool] = {}
_tonemap_inflight: Dict[Tuple[str, str, Tuple[str, ...]], threading.Event] = {}

# a decode the GPU refused, kept across restarts: before, every restart
# forgot it and the next 4K AV1 play on a GTX 1080 failed on the card first
# (Dec 16 2026). each entry names the card, so a new card gets its own go
DECODE_CONFIG_KEY = "player.gpu_decode_cpu"
# last working GPU backend, kept across restarts so cold start verifies it
# with a single one-frame encode instead of running the full battery (§9)
DETECT_CONFIG_KEY = "player.gpu_detected"
DETECT_WAIT_TIMEOUT = 30.0
_decode_loaded = False
# a decode that failed gets a second look (the test suite turns this off)
SECOND_LOOKS = True
# this often in an hour and it stays marked: the test passes, the films don't
MOST_LOOKS = 3
_looked: Dict[Tuple[str, str, int], List[float]] = {}
# backend + device -> the card's name (or PCI ids), asked once
_gpu_ids: Dict[Tuple[str, str], str] = {}
_detect_inflight: Optional[threading.Event] = None
_hevc_inflight: Dict[Tuple[str, str, Tuple[str, ...]], threading.Event] = {}


def _detect_store_load() -> Optional[Dict[str, Any]]:
    try:
        from core.settings import config_manager
        raw = config_manager.get(DETECT_CONFIG_KEY, None)
        return raw if isinstance(raw, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _detect_store_save(entry: Optional[Dict[str, Any]]) -> None:
    try:
        from core.settings import config_manager
        config_manager.set(DETECT_CONFIG_KEY, entry or {})
    except Exception:  # noqa: BLE001
        logger.debug("couldn't persist detected GPU backend", exc_info=True)


def _store_load() -> List[Dict[str, Any]]:
    try:
        from core.settings import config_manager
        raw = config_manager.get(DECODE_CONFIG_KEY, []) or []
        return [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []
    except Exception:  # noqa: BLE001 - nothing kept: the GPU gets another go
        return []


def _store_save(entries: List[Dict[str, Any]]) -> None:
    try:
        from core.settings import config_manager
        config_manager.set(DECODE_CONFIG_KEY, entries)
    except Exception:  # noqa: BLE001 - kept in memory until the restart
        logger.debug("couldn't keep the GPU decode failures", exc_info=True)


def gpu_id(key: str, device: str = "") -> str:
    """which card a backend runs on: NVIDIA's name from nvidia-smi, the PCI
    vendor:device of a VA-API or Quick Sync render node. "" when it can't
    tell (then the backend alone is the card)"""
    k = (key, device or "")
    with _lock:
        if k in _gpu_ids:
            return _gpu_ids[k]
    ident = ""
    try:
        if key == "nvenc":
            out = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],  # noqa: S603, S607
                                 capture_output=True, text=True, errors="replace", timeout=10).stdout
            ident = next((ln.strip() for ln in out.splitlines() if ln.strip()), "")
        elif key in ("vaapi", "qsv") and sys.platform.startswith("linux"):
            node = os.path.basename(device or DEFAULT_RENDER)
            base = f"/sys/class/drm/{node}/device"
            with open(f"{base}/vendor", encoding="ascii") as v, open(f"{base}/device", encoding="ascii") as d:
                ident = f"{v.read().strip()}:{d.read().strip()}"
    except Exception:  # noqa: BLE001 - can't tell which card: the backend stands for it
        ident = ""
    with _lock:
        _gpu_ids[k] = ident
    return ident


def _load_decode_broken() -> None:
    """the decode failures kept for the cards in this box, read once"""
    global _decode_loaded
    with _lock:
        if _decode_loaded:
            return
        _decode_loaded = True
    entries = _store_load()
    keep, again = {}, []
    for e in entries:
        try:
            key, codec, depth = str(e["key"]), str(e["codec"]).lower(), int(e.get("bit_depth") or 8)
        except (KeyError, TypeError, ValueError):
            continue
        if str(e.get("gpu") or "") != gpu_id(key, str(e.get("device") or "")):
            continue  # another card: it gets its own go
        keep[(key, codec, depth)] = str(e.get("reason") or "")
        if not e.get("tested") and key in BACKENDS:
            again.append((make(key, str(e.get("device") or "")), codec, depth))
    if keep:
        with _lock:
            for k, r in keep.items():
                _decode_broken.setdefault(k, r)
        logger.info("decoding on the CPU, from before the restart: %s",
                    ", ".join(f"{d}-bit {c.upper()} on {k}" for k, c, d in keep))
    _look_again(None, again)


def _keep_decode_broken(enc: Enc, codec: str, depth: int, reason: str, tested: bool = False) -> None:
    entry = {"key": enc.key, "device": enc.device or "", "gpu": gpu_id(enc.key, enc.device),
             "codec": codec, "bit_depth": depth, "reason": reason, "at": int(time.time())}
    if tested:
        entry["tested"] = True
    same = ("key", "device", "gpu", "codec", "bit_depth")
    entries = [e for e in _store_load() if any(e.get(f) != entry[f] for f in same)]
    _store_save(entries + [entry])


# what makes the clip a decode is tried with
_CLIP_MAKERS = {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1", "vp9": "libvpx-vp9",
                "mpeg2video": "mpeg2video"}


def try_decode(ffmpeg: str, enc: Enc, codec: str, depth: int) -> Optional[bool]:
    """a made-up clip of this kind, decoded on the GPU. None: nothing here can make one"""
    maker = _CLIP_MAKERS.get(codec)
    if maker is None:
        return None
    with tempfile.TemporaryDirectory(prefix="ss_gpulook_") as tmp:
        clip = os.path.join(tmp, "clip.mkv")
        quiet = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
        try:
            made = subprocess.run([*quiet, "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=0.5",  # noqa: S603
                                   "-c:v", maker, "-pix_fmt", "yuv420p10le" if depth > 8 else "yuv420p", clip],
                                  capture_output=True, timeout=60)
            if made.returncode != 0:
                return None
            run = subprocess.run([*quiet, *enc.pre, *decode_args(enc, False), "-i", clip,  # noqa: S603
                                  "-vf", "scale=16:16,format=gray", "-frames:v", "1", "-f", "rawvideo", "-"],
                                 capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
    # a GPU that can't leaves it to the CPU, and says so
    return run.returncode == 0 and len(run.stdout) == 256 and not decode_refused(run.stderr.decode(errors="replace"))


def _second_look(ffmpeg: Optional[str], enc: Enc, codec: str, depth: int) -> bool:
    """a broken file, or an ffmpeg somebody stopped, looks like a GPU that can't
    decode. one job like that and every H.264 film went to the CPU for good (a
    GTX 1080, Dec 17 to 29 2026). True: it can, so the mark is gone"""
    global _last_fallback
    if ffmpeg is None:
        from core.player import transcode as T
        ffmpeg = T.ffmpeg_path()
    if not ffmpeg or not try_decode(ffmpeg, enc, codec, depth):
        return False
    with _lock:
        _decode_broken.pop((enc.key, codec, depth), None)
        last = _last_fallback
        if last and last.get("decode") == (enc.key, codec, depth):
            _last_fallback = {**last, "what": f"{enc.label} failed to decode one {depth}-bit {codec.upper()} job "
                                              "(it still passes a test), so the CPU decoded that one"}
    _store_save([e for e in _store_load()
                 if (e.get("key"), e.get("codec"), e.get("bit_depth")) != (enc.key, codec, depth)])
    logger.info("%s decodes %d-bit %s after all", enc.label, depth, codec.upper())
    return True


def _look_again(ffmpeg: Optional[str], what: List[Tuple[Enc, str, int]]) -> None:
    """the second look, beside whatever is playing. until then the CPU decodes them"""
    if not what or not SECOND_LOOKS:
        return

    def look() -> None:
        for enc, codec, depth in what:
            try:
                _second_look(ffmpeg, enc, codec, depth)
            except Exception:  # noqa: BLE001 - it stays marked
                logger.debug("couldn't look at the GPU again", exc_info=True)

    threading.Thread(target=look, name="gpu-second-look", daemon=True).start()


def forget() -> None:
    """a setting changed or the admin pressed test: find the GPU again, and
    give anything marked broken another go (the kept decode failures too)"""
    global _checked, _chosen, _last_fallback, _decode_loaded
    with _lock:
        _checked = False
        _chosen = None
        _results.clear()
        _broken.clear()
        _decode_broken.clear()
        _looked.clear()
        _hevc.clear()
        _tonemap.clear()
        _gpu_ids.clear()
        _last_fallback = None
        _decode_loaded = True
    if _store_load():
        _store_save([])
    if _detect_store_load():
        _detect_store_save(None)


def render_devices() -> List[str]:
    return sorted(glob.glob("/dev/dri/renderD*"))


def candidates(mode: str, device: str = "auto") -> List[Enc]:
    """what to try, in order, on this platform"""
    if mode == "off":
        return []
    linux = sys.platform.startswith("linux")
    arm = platform.machine().lower() in ("aarch64", "arm64", "armv7l", "armv8l")
    devices = [device] if device != "auto" else (render_devices() or [DEFAULT_RENDER])
    order: List[Enc] = []
    for key in ("nvenc", "qsv", "vaapi", "videotoolbox", "amf", "v4l2m2m"):
        if mode not in ("auto", key):
            continue
        if key == "videotoolbox" and sys.platform != "darwin" and mode == "auto":
            continue
        if key == "v4l2m2m" and not (linux and arm) and mode == "auto":
            continue
        if key in ("vaapi", "qsv") and linux:
            order += [make(key, d) for d in devices]
            if key == "vaapi":
                # newer low power Intel (N100 and the like) only has the low power encoder
                order += [make(key, d, ("-low_power", "1")) for d in devices]
        elif key == "vaapi":
            continue
        else:
            order.append(make(key))
    return order


def try_encode(ffmpeg: str, enc: Enc, ten_bit: bool = False) -> Tuple[bool, str]:
    """a real one-frame encode through the same filter tail a job uses.
    ten_bit: a 10-bit frame in main10 (HEVC keeping HDR), uploading p010le
    for surface-only backends (VA-API / QSV) via ten_bit_tail(). (works, ffmpeg's last words)"""
    vf = ("format=p010le" + ten_bit_tail(enc)) if ten_bit else ("format=yuv420p" + enc.tail)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *enc.pre,
           "-f", "lavfi", "-i", "color=c=black:s=256x144:d=0.1",
           "-vf", vf, "-frames:v", "1", "-c:v", enc.name, *enc.extra,
           *(["-profile:v", "main10"] if ten_bit else []), "-f", "null", "-"]
    try:
        p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,  # noqa: S603 - our own argv
                           timeout=20)
    except subprocess.TimeoutExpired:
        return False, "the test encode took longer than 20 seconds"
    except Exception as e:  # noqa: BLE001 - not there, not working
        return False, str(e)[:200]
    if p.returncode == 0:
        return True, ""
    return False, _words(p.stderr)


def try_tonemap_encode(ffmpeg: str, enc: Enc) -> Tuple[bool, str]:
    """one-frame 10-bit HDR -> SDR test encode through tonemap_vaapi (§4 step 3)"""
    if not has_vaapi_device(enc):
        return False, "no VA-API device"
    tm = "tonemap_vaapi=format=nv12:matrix=bt709:primaries=bt709:transfer=bt709"
    if enc.key == "vaapi":
        vf = f"setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc,format=p010le,hwupload,{tm}"
    else:
        vf = (f"setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc,"
              f"format=p010le,hwupload=derive_device=vaapi,{tm},hwmap=derive_device=qsv,format=qsv")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *enc.pre,
           "-f", "lavfi", "-i", "color=c=black:s=256x144:d=0.1",
           "-vf", vf, "-frames:v", "1", "-c:v", enc.name, *enc.extra, "-f", "null", "-"]
    try:
        p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,  # noqa: S603 - our own argv
                           timeout=20)
    except subprocess.TimeoutExpired:
        return False, "the tone-map test encode took longer than 20 seconds"
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:200]
    if p.returncode == 0:
        return True, ""
    return False, _words(p.stderr)


def tonemap_support(ffmpeg: str, enc: Any, tester=None) -> bool:
    """does this encoder's GPU tone-map HDR -> SDR on the card? proven once
    per (backend, device, extra) via a real one-frame 10-bit test encode;
    falls back to CPU zscale on any failure (§4 step 3)."""
    enc = enc_for(enc)
    if not has_vaapi_device(enc):
        return False
    tester = tester or try_tonemap_encode
    k = (enc.key, enc.device, tuple(enc.extra))
    while True:
        with _lock:
            if k in _tonemap:
                return bool(_tonemap[k])
            wait_ev = _tonemap_inflight.get(k)
            if wait_ev is None:
                _tonemap_inflight[k] = threading.Event()
        if wait_ev is not None:
            wait_ev.wait(timeout=DETECT_WAIT_TIMEOUT)
            with _lock:
                if k in _tonemap:
                    return bool(_tonemap[k])
            return False
        break
    try:
        ok, why = tester(ffmpeg, enc)
        with _lock:
            _tonemap[k] = bool(ok)
        logger.info("%s GPU tone mapping %s%s", enc.label, "available" if ok else "unavailable",
                    f" ({why})" if not ok and why else "")
        return bool(ok)
    finally:
        with _lock:
            ev = _tonemap_inflight.pop(k, None)
            if ev is not None:
                ev.set()


def _words(err: bytes) -> str:
    """the useful end of ffmpeg's complaint, short enough to show"""
    text = (err or b"").decode("utf-8", "replace").strip().splitlines()
    lines = [ln.strip() for ln in text if ln.strip()]
    words = ("error", "fail", "not ", "invalid", "cannot", "unable", "no ", "unsupported", "impossible")
    keep = [ln for ln in lines if any(w in ln.lower() for w in words)]
    return " / ".join((keep or lines)[-3:])[:300]


def detect(ffmpeg: str, tester=None) -> Enc:
    """the encoder to use (found once per settings change, single-flight
    across concurrent callers, and persisted across restarts so a cold start
    verifies the saved backend with one test encode before falling back to
    the full battery). the CPU's when nothing works or the GPU is off."""
    global _chosen, _checked, _detect_inflight
    tester = tester or try_encode
    while True:
        with _lock:
            if _checked:
                return _chosen or CPU
            if _detect_inflight is not None:
                wait_ev = _detect_inflight
            else:
                wait_ev = None
                _detect_inflight = threading.Event()
        if wait_ev is not None:
            wait_ev.wait(timeout=DETECT_WAIT_TIMEOUT)
            with _lock:
                if _checked:
                    return _chosen or CPU
            # bounded wait expired while detection is still running: fall back
            # to CPU for this caller rather than hanging the play request
            return CPU
        break

    try:
        conf = settings()
        found: Optional[Enc] = None
        results: Dict[str, Dict[str, Any]] = {}
        cands = candidates(conf["gpu"], conf["device"])
        # fast path: verify the persisted backend with one test encode ONLY when
        # it is the highest-priority candidate in candidates() order; if a lower-
        # priority backend won during a transient boot failure, re-run the full
        # battery so a higher-priority GPU (e.g. NVENC) can recover on restart.
        saved = _detect_store_load() if conf["gpu"] != "off" else None
        top_key = cands[0].key if cands else None
        if (saved and top_key is not None
                and saved.get("key") == top_key
                and saved.get("key") in BACKENDS
                and saved.get("ffmpeg") == ffmpeg
                and saved.get("gpu") == conf["gpu"]
                and saved.get("dev_setting") == conf["device"]):
            s_key = str(saved["key"])
            with _lock:
                is_broken = s_key in _broken
            if not is_broken:
                s_enc = make(s_key, str(saved.get("device") or ""),
                             tuple(str(x) for x in (saved.get("extra") or ())))
                ok, why = tester(ffmpeg, s_enc)
                results[s_enc.key] = {"label": s_enc.label, "works": ok, "reason": why,
                                      "device": s_enc.device or None, "low_power": bool(s_enc.extra)}
                if ok:
                    found = s_enc
        if found is None:
            for enc in cands:
                with _lock:
                    if enc.key in _broken:
                        results.setdefault(enc.key, {"label": enc.label, "works": False, "reason": _broken[enc.key]})
                        continue
                ok, why = tester(ffmpeg, enc)
                prev = results.get(enc.key)
                if ok or not prev or not prev["works"]:
                    results[enc.key] = {"label": enc.label, "works": ok, "reason": why,
                                        "device": enc.device or None, "low_power": bool(enc.extra)}
                if ok:
                    found = enc
                    break
        with _lock:
            _results.clear()
            _results.update(results)
            _chosen = found
            _checked = True
        if found is not None:
            _detect_store_save({
                "key": found.key, "device": found.device, "extra": list(found.extra),
                "ffmpeg": ffmpeg, "gpu": conf["gpu"], "dev_setting": conf["device"],
            })
            logger.info("player transcoding on %s%s", found.label, f" ({found.device})" if found.device else "")
        else:
            logger.info("player transcoding on the CPU (libx264)%s", "" if conf["gpu"] != "off" else ": GPU off")
        return found or CPU
    finally:
        with _lock:
            ev = _detect_inflight
            _detect_inflight = None
            if ev is not None:
                ev.set()


def hevc_support(ffmpeg: str, enc: Any, tester=None) -> Tuple[bool, bool]:
    """(converts to HEVC, keeps 10-bit HDR) on this encoder: a real one-frame
    HEVC encode, and a 10-bit one where the backend takes 10-bit frames.
    single-flight per encoder until forget(); the CPU never (libx265 can't
    keep up with 4K as it plays)"""
    enc = enc_for(enc)
    if enc.key not in HEVC:
        return False, False
    tester = tester or try_encode
    k = (enc.key, enc.device, tuple(enc.extra))
    while True:
        with _lock:
            hit = _hevc.get(k)
            if hit is not None:
                return bool(hit["works"]), bool(hit["ten_bit"])
            wait_ev = _hevc_inflight.get(k)
            if wait_ev is None:
                _hevc_inflight[k] = threading.Event()
        if wait_ev is not None:
            wait_ev.wait(timeout=DETECT_WAIT_TIMEOUT)
            with _lock:
                hit = _hevc.get(k)
                if hit is not None:
                    return bool(hit["works"]), bool(hit["ten_bit"])
            return False, False
        break
    try:
        h = as_hevc(enc)
        ok, why = tester(ffmpeg, h)
        ten = False
        if ok and enc.key in TEN_BIT:
            ten, _why10 = tester(ffmpeg, h, True)
        hit = {"label": enc.label, "works": ok, "ten_bit": bool(ten), "reason": why}
        with _lock:
            _hevc[k] = hit
        logger.info("%s %s HEVC%s", enc.label, "converts to" if ok else "can't convert to",
                    " (10-bit too)" if ten else "")
        return bool(hit["works"]), bool(hit["ten_bit"])
    finally:
        with _lock:
            ev = _hevc_inflight.pop(k, None)
            if ev is not None:
                ev.set()


def chosen() -> Optional[Enc]:
    with _lock:
        return _chosen if _checked else None


# what ffmpeg says when the GPU can't decode a stream. it doesn't stop: it
# says so for every frame and writes nothing (a GTX 1080 asked for AV1), so
# a job waiting for it to exit waited forever (Dec 13 2026)
_DECODE_REFUSED = (
    "doesn't support hardware accelerated",
    "hardware is lacking required capabilities",
    "hwaccel initialisation returned error",
    "failed setup for format cuda",
    "failed setup for format vaapi",
    "failed setup for format qsv",
    "no decoder surfaces left",
    "cuvid decode error",
)
# a GPU decode with nothing written after this long is a hang, not a slow start
DECODE_STALL_SECONDS = 15.0


def decode_refused(stderr_text: str) -> bool:
    """ffmpeg said the GPU can't decode this stream"""
    text = (stderr_text or "").lower()
    return any(phrase in text for phrase in _DECODE_REFUSED)


# what ffmpeg says when the encoder, not the decoder, let a job down
_ENCODER_FAILED = (
    "error while opening encoder",
    "could not open encoder",
    "openencodesessionex failed",
    "no capable devices found",
    "cannot load libnvidia-encode",
    "cannot load nvencodeapi",
    "error initializing output stream",
    "error submitting video frame to the encoder",
    "error encoding",
)


def encoder_failed(stderr_text: str, enc: Any = None) -> bool:
    """ffmpeg's words blame the encoder (by name, or how it says it can't
    open or feed one). a GPU decode that failed is retried with the CPU
    decoding and the GPU still encoding; this one goes straight to the CPU"""
    text = (stderr_text or "").lower()
    if any(phrase in text for phrase in _ENCODER_FAILED):
        return True
    name = enc_for(enc).name.lower() if enc is not None else ""
    return bool(name) and name != "libx264" and f"[{name} @" in text


def mark_failed(ffmpeg: str, enc: Enc, decoded: Optional[Tuple[str, int]], reason: str,
                tester=None, tested: bool = False) -> str:
    """a GPU job failed before it wrote anything. a GPU decode that failed is
    remembered for that codec, until a second look says it can; otherwise the
    encoder is tested again and marked broken when that fails too. what
    happened, in words. ``tested``: it was a test that failed, no second look"""
    global _last_fallback, _chosen, _checked
    tester = tester or try_encode
    reason = (reason or "ffmpeg stopped without saying why")[:300]
    if decoded is not None:
        codec, depth = decoded
        _load_decode_broken()  # a later load mustn't undo this one
        with _lock:
            _decode_broken[(enc.key, codec, depth)] = reason
            what = (f"{enc.label} couldn't decode {depth}-bit {codec.upper()}: the CPU decodes those "
                    "and the GPU still encodes")
            _last_fallback = {"at": time.time(), "backend": enc.key, "what": what, "reason": reason,
                              "decode": (enc.key, codec, depth)}
            now = time.time()
            looks = [t for t in _looked.get((enc.key, codec, depth), []) if now - t < 3600]
            again = not tested and len(looks) < MOST_LOOKS
            _looked[(enc.key, codec, depth)] = looks + [now] if again else looks
        _keep_decode_broken(enc, codec, depth, reason, tested)
        logger.warning("%s: %s", what, reason)
        if again:
            _look_again(ffmpeg, [(enc, codec, depth)])
        return what
    if enc.name in HEVC.values():
        # the HEVC encoder let a job down: HEVC goes off for this card, its
        # H.264 stays as it was
        ok, why = tester(ffmpeg, enc)
        with _lock:
            k = (enc.key, enc.device, tuple(enc.extra))
            if ok:
                what = f"{enc.label} failed one HEVC job (it still passes a test encode), so it ran on the CPU"
            else:
                _hevc[k] = {"label": enc.label, "works": False, "ten_bit": False, "reason": why or reason}
                what = f"{enc.label} stopped converting to HEVC: H.264 until it's tested again"
            _last_fallback = {"at": time.time(), "backend": enc.key, "what": what, "reason": reason}
        logger.warning("%s: %s", what, reason)
        return what
    ok, why = tester(ffmpeg, enc)
    with _lock:
        if ok:
            what = f"{enc.label} failed one job (it still passes a test encode), so it ran on the CPU"
        else:
            _broken[enc.key] = why or reason
            if _chosen is not None and _chosen.key == enc.key:
                _chosen, _checked = None, False
            what = f"{enc.label} stopped working and is off until it's tested again"
        _last_fallback = {"at": time.time(), "backend": enc.key, "what": what, "reason": reason}
    logger.warning("%s: %s", what, reason)
    return what


def status(ffmpeg: Optional[str]) -> Dict[str, Any]:
    """what settings shows: the setting, what's in use, what was tried"""
    conf = settings()
    enc = detect(ffmpeg) if ffmpeg else CPU
    _load_decode_broken()
    with _lock:
        return {
            **conf,
            "slots_range": list(SLOTS_RANGE),
            "modes": list(GPU_MODES),
            "ffmpeg": bool(ffmpeg),
            "using": {"key": enc.key, "label": enc.label, "device": enc.device or None},
            "tried": [{"key": k, **v} for k, v in _results.items()],
            "broken": [{"key": k, "label": BACKENDS.get(k, (k, k))[1], "reason": r} for k, r in _broken.items()],
            "decode_cpu": [{"key": k, "codec": c, "bit_depth": d, "reason": r}
                           for (k, c, d), r in _decode_broken.items()],
            # converting to HEVC (for a device that plays it): works, 10-bit HDR too
            "hevc": next(({"key": k[0], **v} for k, v in _hevc.items() if k[0] == enc.key), None),
            "last_fallback": {k: v for k, v in _last_fallback.items() if k != "decode"} if _last_fallback else None,
            "devices": render_devices(),
        }


def full_test(ffmpeg: str, enc: Enc, timeout: float = 60) -> Dict[str, Any]:
    """the whole pipeline the player runs, on a real clip: a 1 second
    1080p h264 file decoded, scaled to 720p and encoded with this backend,
    through the same command builder the player uses"""
    from core.player import transcode as T
    with tempfile.TemporaryDirectory(prefix="ss_gputest_") as tmp:
        clip = os.path.join(tmp, "clip.mkv")
        made = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",  # noqa: S603
                               "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=24:duration=1",
                               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", clip],
                              capture_output=True, timeout=timeout)
        if made.returncode != 0:
            return {"ok": False, "reason": "couldn't make a test clip: " + _words(made.stderr)}
        p = T.plan("hevc", "aac", quality="720p", height=1080, codec_facts={"codec": "h264", "bit_depth": 8})
        cmd = T.command(ffmpeg, clip, p, 0, enc)
        cmd = cmd[:cmd.index("-movflags")] + ["-f", "null", "-"]
        started = time.monotonic()
        run = subprocess.run(cmd, capture_output=True, timeout=timeout)  # noqa: S603 - our own argv
        took = round(time.monotonic() - started, 2)
        hw = "-hwaccel" in cmd
        if run.returncode != 0:
            return {"ok": False, "hw_decode": hw, "seconds": took, "reason": _words(run.stderr)}
        return {"ok": True, "hw_decode": hw, "seconds": took, "reason": ""}
