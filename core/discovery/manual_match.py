"""Helpers for Fix-popup manual match persistence.

When the user manually fixes a mirrored-playlist discovery via the Fix
popup, two questions land at the web_server route layer that are easier
to test in isolation:

1. *Which metadata source did the manual match come from?* — the popup
   cascade queries the user's primary source first, then Spotify /
   Deezer / iTunes / MusicBrainz as fallbacks; each search endpoint
   stamps `source` on its rows but the MBID-paste lookup uses a lean
   flat shape that doesn't carry it. `derive_manual_match_provider`
   collapses the fallback chain into a single string.

2. *Should the discovery layer re-run for this track when the current
   active provider differs from the cached one?* — re-running silently
   overwrites the user's deliberate pick with whatever the auto-search
   ranks first, so manual matches are exempt regardless of provider
   drift. `is_drifted_for_redo` encapsulates the decision.

3. *Should the Playlist Pipeline pre-scan (re)discover this track at all?*
   — `should_rediscover` encapsulates that gate, with the manual match
   checked FIRST so a leftover Wing It flag can't override the user's pick.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


import re

_MBID_UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', re.IGNORECASE)


def derive_manual_match_provider(
    payload_track: Dict[str, Any],
    active_provider: Optional[str],
) -> str:
    """Return the provider string to stamp on a manually-fixed match.

    Resolution order:
        1. ``payload_track['source']`` or ``payload_track['provider']`` —
           explicit source identifier.
        2. MusicBrainz MBID UUID format on track id (the MBID-paste lookup).
        3. ``active_provider`` — what the user has configured as their
           primary discovery source.
        4. ``'spotify'`` — last-ditch default matching the historic
           hardcode.
    """
    if not isinstance(payload_track, dict):
        payload_track = {}
    source = payload_track.get('source') or payload_track.get('provider')
    if source:
        return source
    track_id = str(payload_track.get('id') or '').strip()
    if track_id and _MBID_UUID_RE.match(track_id):
        return 'musicbrainz'
    if active_provider:
        return active_provider
    return 'spotify'


def is_drifted_for_redo(
    extra_data: Optional[Dict[str, Any]],
    active_provider: Optional[str],
) -> bool:
    """Return True when a cached discovery entry should be treated as
    stale because the user's active provider has changed since it was
    cached AND the entry isn't a manual match.

    Manual matches are *always* considered fresh: re-running discovery
    against the current source would overwrite the user's deliberate
    pick with whatever auto-search ranks first. The first Playlist
    Pipeline run after a manual fix used to clobber it for exactly
    this reason — the check lives here now so it's pinned by tests.
    """
    if not isinstance(extra_data, dict):
        return False
    if extra_data.get('manual_match') or extra_data.get('exact_upload'):
        return False
    cached_provider = extra_data.get('provider', 'spotify')
    return cached_provider != active_provider


def should_rediscover(extra_data: Optional[Dict[str, Any]]) -> bool:
    """Return True when a mirrored track needs (re)discovery, False to skip it.

    This is the gate the Playlist Pipeline pre-scan runs over every mirrored
    track before discovering. The **ordering is the fix**: a manual match is
    authoritative and is checked FIRST.

    ``extra_data`` is *merged* on save (see ``update_mirrored_track_extra_data``),
    so a track that was a Wing It stub and is then manually fixed still carries
    ``wing_it_fallback: True`` alongside the new ``manual_match: True``. The old
    pre-scan tested ``wing_it_fallback`` before ``manual_match``, so the stale
    flag won and the pipeline re-discovered the track — silently reverting the
    user's pick to Wing It. Checking ``manual_match`` first makes the fix stick.

    Decision order:
      * manual_match            -> skip   (authoritative; never re-discover)
      * exact_upload            -> skip   (one soundcloud upload, no catalog has it)
      * wing_it_fallback        -> redo   (stub — keep trying for a real match)
      * discovered + complete   -> skip   (full metadata already stored)
      * discovered + incomplete -> redo   (backfill track_number / album fields)
      * unmatched_by_user       -> skip   (user deliberately removed the match)
      * never discovered        -> redo   (first-time discovery)

    M12 exception to the incomplete rule: a fresh match that completed with
    ``track_number=None`` because the provider doesn't know it carries
    ``track_number_unknown_enrichment_attempted: True``; the track-number leg
    is then treated as resolved so the match converges instead of looping.
    """
    extra = extra_data if isinstance(extra_data, dict) else {}

    if extra.get('discovered'):
        if extra.get('manual_match') or extra.get('exact_upload'):
            return False
        if extra.get('wing_it_fallback'):
            return True
        # Otherwise re-discover only when the stored match is missing the
        # enriched fields (track_number + release_date/album.id) that older
        # discoveries dropped via the Track dataclass.
        matched = extra.get('matched_data')
        matched = matched if isinstance(matched, dict) else {}
        album = matched.get('album')
        album = album if isinstance(album, dict) else {}
        has_track_num = matched.get('track_number')
        has_release = album.get('release_date')
        has_album_id = album.get('id')
        # M12: a fresh match can complete with track_number=None when the
        # provider genuinely doesn't know it. The discovery worker persists
        # a 'track_number_unknown_enrichment_attempted' marker in that case —
        # treat the track-number leg as resolved so the match converges
        # instead of being re-discovered (and rewritten identically) on
        # every pipeline run. The marker only excuses the track-number leg:
        # missing album metadata is still worth re-trying. Requiring the key
        # to be present (the new always-include shape) keeps legacy rows —
        # which omitted the key entirely — on the old re-discover path.
        track_num_resolved = bool(has_track_num) or (
            extra.get('track_number_unknown_enrichment_attempted')
            and 'track_number' in matched
        )
        return not (track_num_resolved and (has_release or has_album_id))

    if extra.get('unmatched_by_user'):
        return False
    return True
