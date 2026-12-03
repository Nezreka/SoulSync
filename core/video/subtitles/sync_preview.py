"""Auto-sync preview & atomic apply for subtitle timing (AI Subtitles Phase 2).

Lets the UI preview the exact timing shift from ffsubsync (or a manual offset)
before modifying the .srt file on disk.
"""

from __future__ import annotations

import os
import statistics
from pathlib import Path
from typing import Any, Dict, Optional

from core.video.subtitles import autosync
from core.video.subtitles.translate import parse_srt, shift_srt


def preview_sync(
    srt_path: str,
    *,
    video_path: Optional[str] = None,
    offset_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """Compute a preview of syncing ``srt_path`` (by manual ``offset_ms`` or ffsubsync)."""
    p = Path(srt_path)
    if not p.is_file():
        raise FileNotFoundError(f"Subtitle file not found: {srt_path}")
    original = p.read_text(encoding="utf-8", errors="replace")
    orig_cues = parse_srt(original)
    if not orig_cues:
        raise ValueError("Subtitle file has no parseable SRT cues.")

    if offset_ms is not None:
        synced = shift_srt(original, int(offset_ms))
        method = "manual"
    else:
        if not video_path or not os.path.isfile(video_path):
            raise FileNotFoundError("Video file is required for automatic audio sync.")
        synced = autosync.sync_subtitle_text(original, video_path)
        if synced is None:
            raise RuntimeError("Automatic sync unavailable or low-confidence (is ffsubsync installed?).")
        method = "ffsubsync"

    new_cues = parse_srt(synced)
    diffs = [
        nc.start_ms - oc.start_ms
        for oc, nc in zip(orig_cues, new_cues, strict=False)
    ]
    median_shift_ms = int(round(statistics.median(diffs))) if diffs else 0
    return {
        "method": method,
        "changed": synced != original,
        "cue_count": len(new_cues),
        "median_shift_ms": median_shift_ms,
        "sample_before": [
            {"start_ms": c.start_ms, "end_ms": c.end_ms, "text": c.text} for c in orig_cues[:5]
        ],
        "sample_after": [
            {"start_ms": c.start_ms, "end_ms": c.end_ms, "text": c.text} for c in new_cues[:5]
        ],
        "synced_srt": synced,
    }


def apply_sync(
    srt_path: str,
    *,
    synced_srt: Optional[str] = None,
    offset_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """Atomically write a synced/shifted SRT back to ``srt_path``."""
    p = Path(srt_path)
    if not p.is_file():
        raise FileNotFoundError(f"Subtitle file not found: {srt_path}")
    if synced_srt is None:
        if offset_ms is None:
            raise ValueError("Provide synced_srt or offset_ms.")
        original = p.read_text(encoding="utf-8", errors="replace")
        synced_srt = shift_srt(original, int(offset_ms))
    if not parse_srt(synced_srt):
        raise ValueError("Refusing to write empty or invalid SRT.")
    tmp = str(p) + ".sync.tmp"
    Path(tmp).write_text(synced_srt, encoding="utf-8")
    os.replace(tmp, str(p))
    return {"path": str(p), "cues": len(parse_srt(synced_srt))}
