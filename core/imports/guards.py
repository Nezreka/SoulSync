"""Import post-processing guards and quarantine helpers."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from core.settings import config_manager
from core.imports.context import (
    get_import_clean_artist,
    get_import_clean_title,
    get_import_context_artist,
    get_import_original_search,
    get_import_track_info,
    normalize_import_context,
)
from core.imports.file_ops import safe_move_file
from utils.logging_config import get_logger


logger = get_logger("imports.guards")


def _get_config_manager():
    return config_manager


def move_to_quarantine(file_path: str, context: dict, reason: str, automation_engine=None, *, trigger: str = "unknown") -> str:
    """Move a file to the quarantine folder and write a metadata sidecar.

    `trigger` identifies which check fired (`integrity` / `acoustid` /
    `bit_depth` / `unknown`) and is persisted in the sidecar so
    one-click Approve can set the matching `_skip_quarantine_check`
    bypass when re-running the pipeline.

    Sidecar also persists a JSON-safe snapshot of the full `context`
    dict via `serialize_quarantine_context`, enabling in-place approve
    without losing the matched-track metadata. Legacy sidecars (written
    before this expansion) lack the `context` field — Approve falls
    back to `recover_to_staging` for those.
    """
    from core.imports.quarantine import serialize_quarantine_context

    # dd28-49: every OTHER quarantine consumer (retry, cleanup, approve, list,
    # clear) resolves the download path through ``docker_resolve_path`` first.
    # Writing entries to the unresolved path meant that on Docker with a
    # Windows-style drive path configured, files landed where nothing could
    # find them again.
    from core.imports.paths import docker_resolve_path

    download_dir = docker_resolve_path(
        _get_config_manager().get("soulseek.download_path", "./downloads")
    )
    quarantine_dir = Path(download_dir) / "ss_quarantine"
    quarantine_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    original_name = Path(file_path).stem
    file_ext = Path(file_path).suffix

    # dd28-50: a second-resolution timestamp collides whenever two candidates
    # for the same track are quarantined in the same second — the normal shape
    # of a multi-candidate retry walk. ``safe_move_file`` overwrites its
    # destination, so the loser (and its sidecar) simply disappeared. Suffix
    # until the name is free; the stem stays shared by file and sidecar.
    entry_stem = f"{timestamp}_{original_name}"
    if (quarantine_dir / f"{entry_stem}{file_ext}.quarantined").exists() or (
        quarantine_dir / f"{entry_stem}.json"
    ).exists():
        for suffix in range(1, 1000):
            candidate = f"{timestamp}_{original_name}_{suffix}"
            if not (quarantine_dir / f"{candidate}{file_ext}.quarantined").exists() \
                    and not (quarantine_dir / f"{candidate}.json").exists():
                entry_stem = candidate
                break

    quarantine_filename = f"{entry_stem}{file_ext}.quarantined"
    quarantine_path = quarantine_dir / quarantine_filename

    safe_move_file(file_path, str(quarantine_path))

    metadata_path = quarantine_dir / f"{entry_stem}.json"
    context = normalize_import_context(context)
    original_search = get_import_original_search(context)
    artist_context = get_import_context_artist(context)

    metadata = {
        "original_filename": Path(file_path).name,
        "quarantine_reason": reason,
        "timestamp": datetime.now().isoformat(),
        "expected_track": get_import_clean_title(context, default=original_search.get("title", "Unknown")),
        "expected_artist": get_import_clean_artist(context, default=(artist_context.get("name", "") if isinstance(artist_context, dict) else "Unknown")),
        "context_key": context.get("context_key", "unknown"),
        "trigger": trigger,
        "context": serialize_quarantine_context(context),
    }

    try:
        with open(metadata_path, "w", encoding="utf-8") as f:
            json.dump(metadata, f, indent=2, ensure_ascii=False)
    except Exception as exc:
        logger.warning("Failed to write quarantine metadata: %s", exc)

    # #652: also record the source in the db. the sidecar used to be the only
    # thing remembering this upload was bad, and approve/delete/clear all delete
    # sidecars, so clearing the review list handed the same broken file straight
    # back to the picker. the db row outlives the folder.
    _blocked_user = str(original_search.get("username") or "")
    _blocked_file = str(original_search.get("filename") or "")
    # one that only waits for AcoustID isn't bad: deleted, it may be fetched again
    if _blocked_user and _blocked_file and not context.get("_acoustid_not_asked"):
        try:
            from core.downloads.same_file import evidence
            from database.music_database import MusicDatabase
            MusicDatabase().add_quarantine_source_block(
                _blocked_user, _blocked_file, trigger=trigger,
                expected_artist=metadata.get("expected_artist", ""),
                expected_track=metadata.get("expected_track", ""),
                **evidence(quarantine_path, original_search, context, trigger),
            )
        except Exception as exc:
            # never let this stop the quarantine move. the sidecar still gates
            # it until someone clears the folder.
            logger.warning("Failed to record quarantine source block: %s", exc)

    try:
        from core.acquisition.pipeline_callback import (
            notify_pipeline_import_quarantined,
        )
        notify_pipeline_import_quarantined(
            context,
            trigger=trigger,
            reason=reason,
        )
    except Exception:
        logger.exception("Failed to journal acquisition quarantine state")

    try:
        from core.acquisition.pipeline_callback import (
            notify_manual_grab_quarantined,
        )
        notify_manual_grab_quarantined(
            context,
            trigger=trigger,
            reason=reason,
        )
    except Exception:
        logger.exception("Failed to journal manual grab quarantine state")

    logger.warning("File quarantined: %s - Reason: %s", quarantine_path, reason)

    if automation_engine:
        try:
            ti = context.get("track_info", {})
            artists = ti.get("artists", [])
            artist_name = ""
            if artists:
                first = artists[0]
                artist_name = first.get("name", str(first)) if isinstance(first, dict) else str(first)
            from core.automation.owners import owned
            from core.imports.paths import import_profile_id
            automation_engine.emit(
                "download_quarantined",
                owned({
                    "artist": artist_name,
                    "title": ti.get("name", ""),
                    "reason": reason or "Unknown",
                }, import_profile_id(context)),
            )
        except Exception as e:
            logger.debug("emit download_quarantined failed: %s", e)

    return str(quarantine_path)


def check_flac_bit_depth(file_path: str, context: dict) -> Optional[str]:
    """Legacy wrapper — delegates to check_quality_target.

    Kept for callers that still pass trigger='bit_depth'; the new guard
    covers bit_depth as part of the full quality target check.
    """
    return check_quality_target(file_path, context)


def check_quality_target(file_path: str, context: dict) -> Optional[str]:
    """Return a rejection message when the downloaded file does not satisfy
    the user's quality priority list.

    Probes the actual file with mutagen (ground-truth sample_rate,
    bit_depth, bitrate) and checks it against the profile's
    ``ranked_targets``.  Falls back gracefully when fallback_enabled=True.

    There is deliberately no separate "run this check at all" master toggle:
    an empty ``ranked_targets`` list (or ``fallback_enabled=True``) already
    means "accept anything" via the `if not targets` / fallback branches
    below, so a redundant on/off switch would just be a second way to say the
    same thing — compose "accept everything" through the profile instead.

    When ``context['track_info']`` carries its own ``quality_profile_id`` (a
    wishlist row — see ``add_to_wishlist``/``core/downloads/master.py``), THAT
    profile's targets/fallback/downsample settings are used instead of the
    global default, so per-item profile assignment actually changes import
    acceptance. Falls back to the global profile when absent (manual
    downloads, staging imports — unaffected).

    Works for all formats and all download sources — no Soulseek-specific
    logic here.
    """
    from core.imports.file_ops import probe_audio_quality
    from core.quality.selection import targets_from_profile, quality_meets_profile, load_profile_by_id

    aq = probe_audio_quality(file_path)
    if aq is None:
        logger.debug("[QualityGuard] Could not probe %s — skipping check", os.path.basename(file_path))
        return None

    track_info = context.get("track_info")
    if not isinstance(track_info, dict):
        track_info = {}
    profile = load_profile_by_id(track_info.get("quality_profile_id"))
    targets, fallback_enabled = targets_from_profile(profile)

    if not targets:
        return None

    downsample_enabled = bool(profile.get(
        "downsample_enabled", _get_config_manager().get("lossy_copy.downsample_hires", False)
    ))

    matched = quality_meets_profile(aq, targets)

    track_name = track_info.get("name", os.path.basename(file_path))
    actual_label = aq.label()

    if matched:
        logger.info("[QualityGuard] %s meets profile: %s", track_name, actual_label)
        return None

    # #2496: a lossy file the profile converts after the import (Also convert
    # lossy downloads) is judged by what it becomes, at no more than its own
    # bitrate: an aac 320 for an mp3-320-only list passes as the mp3 320 it
    # will be, a 128 kbps one doesn't
    if profile.get("lossy_copy_enabled") and profile.get("lossy_copy_from_lossy"):
        from core.imports.file_ops import lossy_conversion_plan
        from core.quality.model import AudioQuality
        plan = lossy_conversion_plan(aq, profile.get("lossy_copy_codec"), profile.get("lossy_copy_bitrate"))
        if plan is not None:
            predicted = AudioQuality(plan[0], int(plan[1]), None, None)
            if quality_meets_profile(predicted, targets):
                logger.info("[QualityGuard] %s is %s and will be converted to %s: accepted",
                            track_name, actual_label, predicted.label())
                return None

    # No target matched
    best_label = targets[0].label if targets else "?"
    if fallback_enabled or downsample_enabled:
        logger.warning(
            "[QualityGuard] %s did not match any target (got %s, wanted %s) — accepting via fallback",
            track_name, actual_label, best_label,
        )
        return None

    return (
        f"Quality mismatch: file is {actual_label}, "
        f"does not satisfy any configured target (best wanted: {best_label})"
    )
