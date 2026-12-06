"""Automatic synced lyrics generator for songs using local Whisper (#2427).

Reuses SoulSync's existing faster-whisper engine and shared model cache
(core.video.subtitles.providers.whisper + core.video.subtitles.ai.engine) so
users never download models twice. Produces standard timestamped .lrc files
([mm:ss.xx] line) and optionally embeds them into the audio file.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("whisper_lyrics")

# Common Whisper hallucinations on instrumental sections or silence.
_HALLUCINATION_RE = re.compile(
    r"^(?:"
    r"\[?(?:music|instrumental|applause|laughter|silence|singing|cheering)\]?|"
    r"\((?:music|instrumental|applause|laughter|silence|singing|cheering)\)|"
    r"thank(?:s|\s+you)(?:\s+so\s+much)?\s+for\s+watching[.!]?|"
    r"please\s+(?:like\s+and\s+)?subscribe[.!]?|"
    r"subtitles?\s+by\s+.*|"
    r"transcribed\s+by\s+.*|"
    r"♪+|♫+|…+|\.+"
    r")$",
    re.IGNORECASE,
)

_MAX_NO_SPEECH_PROB = 0.78
_MIN_AVG_LOGPROB = -1.15
_MAX_COMPRESSION_RATIO = 2.6
# whisper's "no speech" score runs high on singing over a band, so a high
# score alone isn't silence: a line whisper was also sure of the words of
# (average log probability above this) is a sung line, and is kept (#2448)
_CONFIDENT_LOGPROB = -0.6

# songs aren't speech (#2448). the video subtitle settings run a speech
# detector (silero vad) first and only transcribe what it calls speech; it was
# trained on talking, so over drums and guitars it misses most of the singing
# and a song came back with one or two lines and "no vocals detected". songs
# skip it unless the admin turns it on (it saves cpu on long instrumentals);
# when on, it is set far looser than for talking.
SONG_VAD_PARAMETERS = {"threshold": 0.25, "min_silence_duration_ms": 2000, "speech_pad_ms": 600}

# Serialize heavy Whisper runs so concurrent requests cannot OOM the host.
_transcribe_lock = threading.Lock()


def _default_config_manager(config_manager=None):
    if config_manager is not None:
        return config_manager
    try:
        from core.settings import config_manager as default_cm
        return default_cm
    except Exception:  # noqa: BLE001
        return None


def format_lrc_timestamp(seconds: float) -> str:
    """Format seconds as a standard LRC timestamp ``[mm:ss.xx]``."""
    centis = max(0, int(round(float(seconds) * 100)))
    mins, rem_cs = divmod(centis, 6000)
    secs, cs = divmod(rem_cs, 100)
    return f"[{mins:02d}:{secs:02d}.{cs:02d}]"


def _is_hallucination(
    text: str,
    *,
    no_speech_prob: float = 0.0,
    avg_logprob: float = 0.0,
    compression_ratio: float = 1.0,
) -> bool:
    clean = text.strip()
    if not clean:
        return True
    if no_speech_prob > _MAX_NO_SPEECH_PROB and avg_logprob < _CONFIDENT_LOGPROB:
        return True
    if avg_logprob < _MIN_AVG_LOGPROB and no_speech_prob > 0.4:
        return True
    if compression_ratio > _MAX_COMPRESSION_RATIO:
        return True
    if _HALLUCINATION_RE.match(clean):
        return True
    return False


def segments_to_lrc(segments: Iterable[Dict[str, Any]], *, include_header: bool = True) -> str:
    """Convert Whisper segment dicts into clean, timestamped LRC text.

    Filters out silence/instrumental hallucinations and consecutive duplicate
    filler lines while preserving legitimate choruses spaced apart in time.
    """
    lines: List[str] = []
    if include_header:
        lines.append("[re:SoulSync Whisper]")
    last_norm = ""
    last_ts = -10.0
    kept = 0
    for seg in segments:
        text = " ".join(str(seg.get("text") or "").split())
        if _is_hallucination(
            text,
            no_speech_prob=float(seg.get("no_speech_prob") or 0.0),
            avg_logprob=float(seg.get("avg_logprob") or 0.0),
            compression_ratio=float(seg.get("compression_ratio") or 1.0),
        ):
            continue
        start = float(seg.get("start") or 0.0)
        norm = text.casefold()
        # Drop immediate stutter duplicates within 1.5s, keep real repeated choruses.
        if norm == last_norm and (start - last_ts) < 1.5:
            continue
        lines.append(f"{format_lrc_timestamp(start)} {text}")
        last_norm = norm
        last_ts = start
        kept += 1
    if kept == 0:
        return ""
    return "\n".join(lines) + "\n"


def _find_ffmpeg() -> Optional[str]:
    try:
        from core.subsonic.transcode import ffmpeg as find_ffmpeg
        found = find_ffmpeg()
        if found:
            return found
    except Exception as exc:  # noqa: BLE001
        logger.debug("ffmpeg lookup fallback: %s", exc)
    return shutil.which("ffmpeg")


def _resolve_model_name(config_manager=None, requested: Optional[str] = None) -> str:
    from core.video.subtitles.providers import whisper as W

    cm = _default_config_manager(config_manager)
    req_norm = str(requested or "").strip().lower()
    if req_norm and W.valid_model_name(req_norm):
        return req_norm
    if cm is not None:
        cfg_model = str(cm.get("metadata_enhancement.whisper_lyrics_model", "") or "").strip().lower()
        if cfg_model and W.valid_model_name(cfg_model):
            return cfg_model
    installed = W.installed_models()
    if W.DEFAULT_WHISPER_MODEL in installed:
        return W.DEFAULT_WHISPER_MODEL
    if installed:
        return installed[0]
    return W.DEFAULT_WHISPER_MODEL


def separate_enabled(config_manager=None) -> bool:
    """split the vocals out first (Sample Studio's htdemucs). off by default:
    about the song's own length on a cpu and 1-1.5 GB of memory per song"""
    cm = _default_config_manager(config_manager)
    if cm is None:
        return False
    return bool(cm.get("metadata_enhancement.whisper_lyrics_separate", False))


def vocals_only(audio_path: str, work_dir: str, *, separator: Any = None) -> Optional[str]:
    """the song's vocals on their own (#2448): whisper hears the words
    instead of the band. a wav in ``work_dir``, or None when separation isn't
    installed or fails, and the caller transcribes the whole mix as before"""
    try:
        if separator is None:
            from core.sample.stems import DemucsSeparator, stems_available
            if not stems_available():
                return None
            separator = DemucsSeparator()
        paths = separator.separate(audio_path, work_dir)
        vocals = (paths or {}).get("vocals")
        return vocals if vocals and os.path.isfile(vocals) else None
    except Exception as exc:  # noqa: BLE001 - the mix still gets transcribed
        logger.warning("Whisper lyrics: couldn't separate the vocals of %s, using the whole song: %s",
                       audio_path, exc)
        return None


def vad_enabled(config_manager=None) -> bool:
    """skip the quiet parts first (silero vad). off by default for songs"""
    cm = _default_config_manager(config_manager)
    if cm is None:
        return False
    return bool(cm.get("metadata_enhancement.whisper_lyrics_vad", False))


def song_transcribe_options(*, lang: str = "", vad: bool = False) -> Dict[str, Any]:
    """the video subtitle options, tuned for a song (#2448): no speech
    detector unless asked for (and a loose one then), line timestamps only"""
    from core.video.subtitles.ai import engine as ai_engine

    opts = dict(ai_engine.TRANSCRIBE_OPTIONS)
    opts["word_timestamps"] = False
    # only works with word timestamps; dropped so it never half-applies
    opts.pop("hallucination_silence_threshold", None)
    opts["vad_filter"] = bool(vad)
    if vad:
        opts["vad_parameters"] = dict(SONG_VAD_PARAMETERS)
    else:
        opts.pop("vad_parameters", None)
    if lang:
        opts["language"] = lang
    return opts


def is_enabled(config_manager=None) -> bool:
    cm = _default_config_manager(config_manager)
    if cm is None:
        return False
    return bool(cm.get("metadata_enhancement.whisper_lyrics_enabled", False))


def status(config_manager=None, *, model_name: Optional[str] = None) -> Dict[str, Any]:
    """Report whether local Whisper lyrics generation is ready to run."""
    from core.video.subtitles.providers import whisper as W

    cm = _default_config_manager(config_manager)
    engine = W.transcription_engine()
    installed = W.installed_models()
    ffmpeg_ok = bool(_find_ffmpeg())
    active_model = _resolve_model_name(cm, model_name)
    model_ready = active_model in installed
    ready = bool(engine and ffmpeg_ok and model_ready)
    reason = None
    if not engine:
        reason = "faster-whisper is not installed on this server."
    elif not ffmpeg_ok:
        reason = "ffmpeg is not installed or not on PATH."
    elif not model_ready:
        reason = (
            f"Whisper model '{active_model}' is not downloaded yet. "
            "Download a model in Video Subtitle Settings first."
        )
    return {
        "available": ready,
        "enabled": is_enabled(cm),
        "engine": engine,
        "ffmpeg": ffmpeg_ok,
        "installed_models": installed,
        "active_model": active_model,
        "reason": reason,
    }


def _extract_mono_wav(audio_path: str, out_wav: str, *, background: bool = False) -> None:
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg is not available")
    cmd = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        audio_path,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        out_wav,
    ]
    if background:
        try:
            from core.background_work import HEAVY, proc as bg_proc
            res = bg_proc.run(cmd, job="whisper_lyrics", cost=HEAVY, timeout=180)
            if res.returncode != 0:
                raise RuntimeError(f"ffmpeg exited {res.returncode}")
            return
        except ImportError:
            pass
    res = subprocess.run(cmd, capture_output=True, timeout=180, check=False)
    if res.returncode != 0:
        err = (res.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg audio extraction failed: {err or res.returncode}")


def _run_transcribe(
    audio_path: str,
    tmp_wav: str,
    model_dir: str,
    *,
    device: str,
    lang: str,
    background: bool,
    cancel_check: Optional[Callable[[], bool]],
    vad: bool = False,
    separate: bool = False,
) -> Optional[str]:
    from core.video.subtitles.ai import engine as ai_engine

    source = audio_path
    stem_dir = None
    if separate:
        stem_dir = tempfile.mkdtemp(prefix="soulsync-whisper-vocals-")
        source = vocals_only(audio_path, stem_dir) or audio_path
    try:
        _extract_mono_wav(source, tmp_wav, background=background)
    finally:
        if stem_dir:
            shutil.rmtree(stem_dir, ignore_errors=True)
    model, _dev = ai_engine.load_model(model_dir, device_pref=device)
    opts = song_transcribe_options(lang=lang, vad=vad)
    seg_iter, _info = model.transcribe(tmp_wav, **opts)
    segs: List[Dict[str, Any]] = []
    for seg in seg_iter:
        if cancel_check and cancel_check():
            return None
        segs.append({
            "start": float(seg.start),
            "end": float(seg.end),
            "text": str(seg.text or ""),
            "avg_logprob": float(getattr(seg, "avg_logprob", 0.0) or 0.0),
            "no_speech_prob": float(getattr(seg, "no_speech_prob", 0.0) or 0.0),
            "compression_ratio": float(getattr(seg, "compression_ratio", 1.0) or 1.0),
        })
    return segments_to_lrc(segs) or None


def transcribe_to_lrc(
    audio_path: str,
    *,
    config_manager=None,
    model_name: Optional[str] = None,
    device: str = "auto",
    language: Optional[str] = None,
    background: bool = False,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Optional[str]:
    """Transcribe an audio file to synced LRC text using local faster-whisper."""
    if not audio_path or not os.path.isfile(audio_path):
        return None
    from core.video.subtitles.providers import whisper as W

    cm = _default_config_manager(config_manager)
    if not W.transcription_engine():
        return None
    chosen = _resolve_model_name(cm, model_name)
    mdir = W.model_dir(chosen)
    if not W.model_file_exists(chosen):
        return None

    if background:
        try:
            from core.background_work import HEAVY, get_governor
            reason = get_governor().gate("whisper_lyrics", HEAVY)
            if reason is not None:
                logger.debug("Whisper lyrics paused by background governor: %s", reason)
                return None
        except ImportError:
            pass

    lang = (language or "").strip()
    if not lang and cm is not None:
        lang = str(cm.get("metadata_enhancement.whisper_lyrics_language", "") or "").strip()

    tmp_fd, tmp_wav = tempfile.mkstemp(prefix="soulsync-whisper-lrc-", suffix=".wav")
    os.close(tmp_fd)
    try:
        with _transcribe_lock:
            return _run_transcribe(
                audio_path,
                tmp_wav,
                str(mdir),
                device=device,
                lang=lang,
                background=background,
                cancel_check=cancel_check,
                vad=vad_enabled(cm),
                separate=separate_enabled(cm),
            )
    finally:
        try:
            os.remove(tmp_wav)
        except OSError:
            pass


def write_lrc_atomic(lrc_path: Path, lrc_text: str) -> None:
    """Write ``lrc_text`` to ``lrc_path`` atomically via a unique temp file."""
    tmp_fd, tmp_name = tempfile.mkstemp(dir=str(lrc_path.parent), suffix=".lrc.tmp")
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            f.write(lrc_text)
        os.replace(tmp_name, str(lrc_path))
    except Exception:
        try:
            if os.path.exists(tmp_name):
                os.remove(tmp_name)
        except OSError:
            pass
        raise


def generate_lyrics_for_file(
    audio_path: str,
    *,
    config_manager=None,
    overwrite: bool = False,
    embed: bool = True,
    background: bool = False,
    model_name: Optional[str] = None,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate synced .lrc lyrics for ``audio_path`` via Whisper, save sidecar,
    and optionally embed into the audio file."""
    if not audio_path or not os.path.isfile(audio_path):
        return {"success": False, "error": "Audio file not found."}

    cm = _default_config_manager(config_manager)

    try:
        from core.library2 import locks
        if locks.blocks_file(audio_path, "tags", "Lyrics"):
            return {"success": False, "error": "Lyrics are locked for this track."}
    except Exception as exc:  # noqa: BLE001
        logger.debug("lyrics lock check skipped for %s: %s", audio_path, exc)

    lrc_path = Path(audio_path).with_suffix(".lrc")
    if not overwrite and lrc_path.is_file():
        return {"success": True, "already_exists": True, "lrc_path": str(lrc_path), "source": "existing"}

    st = status(cm, model_name=model_name)
    if not st["available"]:
        return {"success": False, "error": st["reason"] or "Whisper is not available."}

    try:
        lrc_text = transcribe_to_lrc(
            audio_path,
            config_manager=cm,
            model_name=st["active_model"],
            language=language,
            background=background,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Whisper lyrics transcription failed for %s: %s", audio_path, exc)
        return {"success": False, "error": "Whisper transcription failed; see server logs for details."}

    if not lrc_text:
        return {"success": False, "error": "No vocals detected in this track."}

    try:
        write_lrc_atomic(lrc_path, lrc_text)
    except OSError as exc:
        logger.warning("Could not write .lrc file %s: %s", lrc_path, exc)
        return {"success": False, "error": "Could not write .lrc file; check folder permissions."}

    embedded = False
    if embed:
        try:
            from core.lyrics_client import lyrics_client
            embedded = bool(lyrics_client._embed_lyrics(audio_path, lrc_text))
        except Exception as exc:  # noqa: BLE001
            logger.debug("Could not embed Whisper lyrics into %s: %s", audio_path, exc)

    return {
        "success": True,
        "synced": lrc_text,
        "lrc_path": str(lrc_path),
        "embedded": embedded,
        "source": "whisper",
        "model": st["active_model"],
    }
