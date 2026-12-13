"""Which wishlist tracks a scheduled run retries, by release type (#2685).

The Watchlist decides what to add by release type and version (albums, EPs,
singles, compilations, live, remixes, acoustic, instrumental). The wishlist
retried everything it held. Now a scheduled Process Wishlist run can retry
only some of it:

- ``all`` (the default): every track, as before;
- ``watchlist``: the Watchlist's default release rules;
- ``custom``: rules of its own (``wishlist.auto_release_rules``).

A Process Wishlist action can override the setting. A track a run leaves out
stays on the wishlist: it isn't searched and no failed try is counted, and
a run you start yourself still takes everything.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

MODES = ("all", "watchlist", "custom")
SETTING = "wishlist.auto_release_filter"
CUSTOM = "wishlist.auto_release_rules"

# custom rules start where a fresh Watchlist does
from core.watchlist_defaults import INCLUDE_DEFAULTS  # noqa: E402

RULE_KEYS = tuple(k for k in INCLUDE_DEFAULTS if k != "include_other_artists")


def mode_of(config_manager: Any, override: Any = None) -> str:
    if override in MODES:
        return str(override)
    try:
        raw = config_manager.get(SETTING, "all") if config_manager is not None else "all"
    except Exception:  # noqa: BLE001 - a config hiccup keeps today's behaviour
        raw = "all"
    return raw if raw in MODES else "all"


def rules_for(config_manager: Any, override: Any = None) -> Optional[Dict[str, Any]]:
    """the release rules a scheduled run follows, or None for everything"""
    mode = mode_of(config_manager, override)
    if mode == "all":
        return None
    if mode == "watchlist":
        from core.watchlist_defaults import default_values
        rules = default_values(config_manager)
    else:
        try:
            saved = config_manager.get(CUSTOM, {}) or {}
        except Exception:  # noqa: BLE001
            saved = {}
        saved = saved if isinstance(saved, dict) else {}
        rules = {k: bool(saved.get(k, INCLUDE_DEFAULTS[k])) for k in RULE_KEYS}
    return {k: rules.get(k, INCLUDE_DEFAULTS[k]) for k in RULE_KEYS}


def why_left_out(track: Dict[str, Any], rules: Optional[Dict[str, Any]]) -> Optional[str]:
    """the reason a scheduled run leaves this track out ('singles', 'live',
    'compilation'...), or None to retry it. a release whose size is unknown
    is never judged by its type, only by its titles"""
    if not rules:
        return None
    from core.metadata.discography_filters import content_exclusion_reason, release_kind_for_scan
    from core.wishlist.classification import _extract_track_data

    data = _extract_track_data(track)
    album = data.get("album") if isinstance(data.get("album"), dict) else {}
    name = str(data.get("name") or track.get("name") or track.get("track_name") or "")
    album_name = str(album.get("name") or track.get("album_name") or "")
    kind = release_kind_for_scan(album.get("total_tracks"))
    if str(album.get("album_type") or "").lower() == "compilation" and not rules.get("include_compilations"):
        return "compilation"
    return content_exclusion_reason(rules, name, album_name, kind)


def split(tracks, rules: Optional[Dict[str, Any]]):
    """(kept, {reason: count}) for a scheduled run"""
    if not rules:
        return list(tracks), {}
    kept, left = [], {}
    for track in tracks:
        reason = why_left_out(track, rules)
        if reason:
            left[reason] = left.get(reason, 0) + 1
        else:
            kept.append(track)
    return kept, left
