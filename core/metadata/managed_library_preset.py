"""'Managed library' onboarding preset (Phase 13).

One setup choice that turns on SoulSync's best tagging, repair, and library
defaults while keeping every single setting individually switchable afterward.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class PresetSetting:
    key: str
    value: Any
    label: str
    category: str
    description: str


MANAGED_LIBRARY_PRESET_SETTINGS: Tuple[PresetSetting, ...] = (
    # Repair & maintenance jobs
    PresetSetting(
        key="repair.jobs.album_tag_consistency.enabled",
        value=True,
        label="Album tag consistency",
        category="repair",
        description="Align album titles, dates, labels, and MusicBrainz release IDs across tracks.",
    ),
    PresetSetting(
        key="repair.jobs.album_release_year_repair.enabled",
        value=True,
        label="Release-year repair",
        category="repair",
        description="Fix missing or wrong album release years from verified sources.",
    ),
    PresetSetting(
        key="repair.jobs.metadata_gap_filler.enabled",
        value=True,
        label="Metadata gap filler",
        category="repair",
        description="Fill missing ISRCs, credits, labels, and MusicBrainz IDs.",
    ),
    PresetSetting(
        key="repair.jobs.artist_nfo_backfill.enabled",
        value=True,
        label="Artist .nfo and artwork",
        category="repair",
        description="Generate Kodi/Jellyfin artist.nfo files and backfill artist artwork.",
    ),
    PresetSetting(
        key="repair.jobs.replaygain_filler.enabled",
        value=True,
        label="ReplayGain loudness tags",
        category="repair",
        description="Compute and embed ReplayGain track and album gain tags.",
    ),
    PresetSetting(
        key="repair.jobs.missing_lyrics.enabled",
        value=True,
        label="Missing synced lyrics",
        category="repair",
        description="Fetch and embed synced and plain lyrics for tracks missing them.",
    ),
    PresetSetting(
        key="repair.jobs.missing_cover_art.enabled",
        value=True,
        label="Missing cover and artist art",
        category="repair",
        description="Find high-resolution album covers and verified artist photos.",
    ),
    # Metadata & tagging behavior
    PresetSetting(
        key="metadata_enhancement.single_to_album",
        value=True,
        label="Single-to-album grouping",
        category="tagging",
        description="Group downloaded singles under their parent studio album when available.",
    ),
    PresetSetting(
        key="metadata_enhancement.album_art_order",
        value=["itunes", "deezer", "caa", "audiodb"],
        label="High-res free cover art order",
        category="artwork",
        description="Prefer Apple/iTunes, Deezer, Cover Art Archive, and TheAudioDB.",
    ),
    PresetSetting(
        key="metadata_enhancement.embed_art_max_size",
        value=1400,
        label="Embed <=1400px cover art",
        category="artwork",
        description="Keep embedded covers compact (<=1400px JPEG) while saving full-res cover.jpg.",
    ),
    PresetSetting(
        key="metadata_enhancement.classical_composer_first_sort",
        value=True,
        label="Classical composer-first sort",
        category="tagging",
        description="Sort classical releases by composer surname and group multi-movement works.",
    ),
    PresetSetting(
        key="metadata_enhancement.tags.write_multi_artist",
        value=True,
        label="Multi-value ARTISTS tags",
        category="tagging",
        description="Write individual artist entries so Navidrome and Jellyfin link every collaborator.",
    ),
    PresetSetting(
        key="metadata_enhancement.atomic_publish",
        value=True,
        label="Atomic album publish",
        category="imports",
        description="Stage and tag downloads atomically before moving them into the library.",
    ),
)


_JOB_SWITCH = re.compile(r"repair\.jobs\.([^.]+)\.enabled$")


def describe_managed_library_preset(config_manager: Any = None) -> Dict[str, Any]:
    """Return the full preset checklist annotated with current config values."""
    items: List[Dict[str, Any]] = []
    enabled_count = 0
    for spec in MANAGED_LIBRARY_PRESET_SETTINGS:
        current = config_manager.get(spec.key, None) if config_manager is not None else None
        already = current == spec.value
        if already:
            enabled_count += 1
        items.append({
            "key": spec.key,
            "label": spec.label,
            "category": spec.category,
            "description": spec.description,
            "target_value": spec.value,
            "current_value": current,
            "already_set": already,
        })
    return {
        "preset_id": "managed_library",
        "title": "Managed library",
        "description": (
            "Turns on SoulSync's best tagging, cover art, lyrics, and repair defaults. "
            "Every option stays individually switchable afterward."
        ),
        "total": len(items),
        "already_set_count": enabled_count,
        "fully_applied": enabled_count == len(items),
        "settings": items,
    }


def apply_managed_library_preset(
    config_manager: Any,
    *,
    exclude_keys: Iterable[str] = (),
    overrides: Optional[Dict[str, Any]] = None,
    set_job_enabled: Optional[Callable[[str, bool], Any]] = None,
) -> Dict[str, Any]:
    """Apply the Managed library preset to ``config_manager``.

    Each setting is written to its own normal config key so the user can toggle
    any individual option off or on independently afterward.

    ``set_job_enabled(job_id, on)`` switches a repair job the way its Tools
    switch does. the setting alone left the job's automation off, so it never
    ran, and the next start took the setting back (#3035).
    """
    excluded = {str(k).strip() for k in (exclude_keys or ()) if k}
    override_map = dict(overrides or {})
    applied: List[str] = []
    skipped: List[str] = []

    for spec in MANAGED_LIBRARY_PRESET_SETTINGS:
        if spec.key in excluded:
            skipped.append(spec.key)
            continue
        val = override_map.get(spec.key, spec.value)
        config_manager.set(spec.key, val)
        job = _JOB_SWITCH.match(spec.key)
        if job and set_job_enabled is not None:
            set_job_enabled(job.group(1), bool(val))
        applied.append(spec.key)

    return {
        "success": True,
        "preset_id": "managed_library",
        "applied": applied,
        "skipped": skipped,
        "total": len(MANAGED_LIBRARY_PRESET_SETTINGS),
    }


__all__ = [
    "PresetSetting",
    "MANAGED_LIBRARY_PRESET_SETTINGS",
    "describe_managed_library_preset",
    "apply_managed_library_preset",
]
