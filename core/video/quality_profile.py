"""Video quality profile — ONE unified, Radarr/Sonarr-class profile applied to
every video download source (slskd / torrent / usenet).

Unlike the music side (where quality is bitrate density), video quality is a
**source×resolution tier** parsed from a release title, refined by codec / HDR /
audio preferences. The (later-phase) download engine uses this profile to pick the
best candidate and to decide when a library item is "good enough" (the cutoff).

The model (rich-curated — Radarr-competitive without a full custom-formats engine):

  - ``tiers``         : the source×resolution quality ladder (Remux-2160p … SDTV)
                        as ONE ranked list; each tier enabled + ordered best→worst.
  - ``cutoff``        : once the library holds a tier at/above this rank, stop
                        upgrading (prevents endless re-grabbing).
  - ``rejects``       : hard blocks — never grab these (cam / screener / workprint /
                        3d / optionally x264).
  - preferences (SOFT — they score/tie-break, they never reject on their own):
      ``prefer_codec`` (any|hevc|av1), ``prefer_hdr`` (off|prefer|require),
      ``prefer_audio`` (any|surround|lossless|atmos), ``prefer_repack`` (bool).
  - ``audio_language_mode`` (off|prefer|require) + ``audio_languages`` : dubbed /
                        MULTI releases. require is a real filter, prefer ranks.
  - ``max_movie_gb`` / ``max_episode_gb`` : size guard per item (0 = no limit).
  - ``preferred_movie_gb`` / ``preferred_episode_gb`` : a tie-break, closer to
                        it ranks higher (0 = off).
  - ``anime_sizes`` : anime shows get their own four TV sizes (``ANIME_SIZES``)
                        in place of the TV ones. off = one set for both.
  - ranking order (core/video/release_rank): tier on this ladder + the soft
                        preferences, then custom formats, then tie-breaks.
  - ``library``     : main|4k. 4k files new titles on this profile in the optional
                        4K library (Settings → Folders), when that one is switched on.

Pure data + normalize/validate here (no DB, no network) so it's unit-tested in
isolation. Persisted as a JSON blob in video.db's ``video_settings['quality_profile']``.
This module is isolated — it imports nothing from the music side.
"""

from __future__ import annotations

import json
from typing import Any, Optional

# The quality ladder, ordered best→worst. ``key`` = ``<source>-<resolution>`` (plus
# the two resolution-less SD tiers). This is the default ranking the UI renders.
#
# The ladder MUST cover everything ``quality_eval.tier_key`` can name, or those
# releases are unreachable — no toggle can accept them. That was a real hole:
# WEBRip existed only at 1080p, so every 720p WEBRip (one of the commonest TV
# release shapes) was rejected as "isn't in your enabled tiers" no matter how the
# profile was configured. ``test_quality_tier_keyspace`` now pins the two sets
# together, so adding a source or a resolution to the parser fails loudly here.
TIERS = (
    "remux-2160p", "bluray-2160p", "web-2160p", "webrip-2160p", "hdtv-2160p",
    "remux-1080p", "bluray-1080p", "web-1080p", "webrip-1080p", "hdtv-1080p",
    "bluray-720p", "web-720p", "webrip-720p", "hdtv-720p",
    "dvd", "sdtv",
)

# Default-enabled tiers: solid 1080p + 720p coverage. 4K tiers off (size) and the
# SD tiers (dvd/sdtv) off — users opt into those deliberately.
#
# ``webrip-720p`` is ON by default like its 1080p sibling: it is a mainstream TV
# quality, and it only became togglable when the ladder gained it, so leaving it
# off would silently preserve the bug it was added to fix.
_DEFAULT_ON = frozenset({
    "remux-1080p", "bluray-1080p", "web-1080p", "webrip-1080p", "hdtv-1080p",
    "bluray-720p", "web-720p", "webrip-720p", "hdtv-720p",
})

# Hard rejects (never grabbed). x264 is offered but OFF by default (rejecting it
# would drop most releases) — power users who only want HEVC/AV1 can enable it.
REJECTS = ("cam", "screener", "workprint", "3d", "x264")

CODECS = ("any", "hevc", "av1")              # SOFT codec preference (tie-breaker)
HDR_MODES = ("off", "prefer", "require")     # require = HDR-only (a real filter)
AUDIO_MODES = ("any", "surround", "lossless", "atmos")
# audio language (dubbed / MULTI). off = don't look, prefer = rank releases
# tagged with one of the languages (or MULTI) first, require = skip the rest.
# a release with no tag is the original audio, so require skips it.
LANGUAGE_MODES = ("off", "prefer", "require")
# #2556, all opt in: a profile left alone ranks and imports exactly as before
UNTAGGED_AUDIO = ("english", "unknown")   # what a release with no language tag is
MULTI_AUDIO = ("match", "unknown")        # whether MULTI / dual audio counts as a match
# which library a title on this profile is filed in: the main Movies / TV
# folder, or the 4K one (Settings > Folders > Video, off until switched on)
LIBRARIES = ("main", "4k")
AUDIO_LANGUAGES = ("fr", "de", "it", "es", "pt", "ja", "ko", "zh", "ru", "pl", "nl",
                   "sv", "da", "no", "fi", "hi", "tr", "cs", "hu", "ar", "uk", "en")
MAX_SIZE_CAP_GB = 200                        # slider ceiling; 0 means "no limit"
MAX_MIN_SEEDERS = 100                        # slider ceiling; 0 means "no floor"

# The cutoff is a LOOSE resolution target (Radarr-style "upgrade until"): once the
# library holds an item at this resolution or better, stop chasing upgrades. ""
# (empty) means "best available — always upgrade". Always offered in full, regardless
# of which specific tiers are toggled on.
RESOLUTIONS = ("2160p", "1080p", "720p", "480p")

_TIER_SET = frozenset(TIERS)

# the TV sizes an anime show can have its own of: {TV key: anime's key}
ANIME_SIZES = {
    "max_episode_gb": "anime_max_episode_gb",
    "preferred_episode_gb": "anime_preferred_episode_gb",
    "max_season_pack_gb": "anime_max_season_pack_gb",
    "max_season_pack_episode_gb": "anime_max_season_pack_episode_gb",
}


def default_profile() -> dict:
    """A sensible best-in-class default: full 1080p/720p ladder, loose cutoff at
    1080p, junk rejected, HEVC + HDR preferred (soft)."""
    return {
        "version": 2,
        "tiers": [{"key": k, "enabled": k in _DEFAULT_ON} for k in TIERS],
        "cutoff_resolution": "1080p",
        "rejects": ["cam", "screener", "workprint", "3d"],
        "prefer_codec": "hevc",
        "prefer_hdr": "prefer",
        "prefer_audio": "any",
        "prefer_repack": True,
        "audio_language_mode": "off",
        "audio_languages": [],
        # #2556: the fallback policy. untagged / MULTI read as a match today;
        # 'unknown' gives them no points and lets the after-download check decide
        "untagged_audio": "english",
        "multi_audio": "match",
        # the original audio with full subtitles in this language is acceptable
        "audio_fallback": False,
        "fallback_subtitle_language": "en",
        # the audio you want ranks above a better quality tier
        "language_first": False,
        # read the file's audio and subtitle tracks after it downloads, and
        # leave it unresolved when neither the audio nor the fallback is met
        "verify_languages": False,
        "library": "main",
        "max_movie_gb": 0,      # per-item size guard, split by runtime (0 = no limit)
        "max_episode_gb": 0,
        # season pack preferences & size caps (#2345):
        # prefer_packs | prefer_episodes | packs_only | episodes_only
        "season_pack_preference": "prefer_packs",
        "season_pack_min_missing": 3,
        "max_season_pack_gb": 0,
        "max_season_pack_episode_gb": 0,
        # preferred size (#2033): a tie-break only, closer ranks higher among
        # releases that tie on quality and custom formats. 0 = off
        "preferred_movie_gb": 0,
        "preferred_episode_gb": 0,
        # anime's own sizes (ANIME_SIZES), used in place of the TV ones for an
        # anime show while the switch is on. None = never set, the TV number
        # counts. they stay when the switch goes off
        "anime_sizes": False,
        "anime_max_episode_gb": None,
        "anime_preferred_episode_gb": None,
        "anime_max_season_pack_gb": None,
        "anime_max_season_pack_episode_gb": None,
        "format_scores": {},    # custom-format score overrides (P3): {format_id: score}
        "min_format_score": 0,  # hard floor on the summed format score (0 = off)
        # Torrent health floor, the *arr apps' "minimum seeders". A swarm with no
        # seeders cannot finish: the client parks on 'downloading metadata' or
        # stalls at 0% forever. Grabbing them anyway is how a client fills up with
        # dead torrents while the wishlist row reports a fruitless search. Applies
        # ONLY where a seeder count exists (torrents) — usenet and Soulseek have no
        # such thing and are never gated. 0 = no floor.
        "min_seeders": 1,
    }


def _coerce_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clamp_size(value: Any) -> int:
    return min(MAX_SIZE_CAP_GB, max(0, _coerce_int(value, 0)))


def _clamp_pack_episode(value: Any) -> float:
    try:
        gb = round(max(0.0, min(50.0, float(value or 0))), 1)
    except (TypeError, ValueError):
        gb = 0.0
    return int(gb) if gb == int(gb) else gb


def _clamp_preferred(value: Any, cap: int) -> float:
    try:
        gb = round(float(value), 1)
    except (TypeError, ValueError):
        return 0
    if gb != gb or gb <= 0:          # nan / off
        return 0
    gb = min(float(MAX_SIZE_CAP_GB), gb)
    if cap:
        gb = min(float(cap), gb)
    return int(gb) if gb == int(gb) else gb


def normalize_tiers(value: Any) -> list:
    """Rebuild the ranked tier ladder: keep the caller's order for known tiers,
    coerce each ``enabled``, drop junk/dupes, then append any missing tiers in
    canonical order so the ladder is always complete. Defaults from ``_DEFAULT_ON``."""
    enabled = {k: (k in _DEFAULT_ON) for k in TIERS}
    order: list = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                k = str(item.get("key") or "").strip().lower()
            else:
                k = str(item or "").strip().lower()
            if k in _TIER_SET and k not in order:
                order.append(k)
                if isinstance(item, dict) and "enabled" in item:
                    enabled[k] = bool(item.get("enabled"))
    for k in TIERS:                      # complete the ladder, canonical order
        if k not in order:
            order.append(k)
    return [{"key": k, "enabled": enabled[k]} for k in order]


def normalize(raw: Any) -> dict:
    """Coerce a stored/posted profile to a valid shape, filling gaps from the
    default. Unknown keys dropped; invalid values fall back. Never raises."""
    d = default_profile()
    if not isinstance(raw, dict):
        return d

    d["tiers"] = normalize_tiers(raw.get("tiers"))

    if "cutoff_resolution" in raw:
        cr = str(raw.get("cutoff_resolution") or "").strip().lower()
        if cr in RESOLUTIONS or cr == "":   # "" = best available / always upgrade
            d["cutoff_resolution"] = cr

    rj = raw.get("rejects")
    if isinstance(rj, list):
        chosen = {str(x or "").strip().lower() for x in rj}
        d["rejects"] = [r for r in REJECTS if r in chosen]   # canonical order, valid only

    if raw.get("prefer_codec") in CODECS:
        d["prefer_codec"] = raw["prefer_codec"]
    if raw.get("prefer_hdr") in HDR_MODES:
        d["prefer_hdr"] = raw["prefer_hdr"]
    if raw.get("prefer_audio") in AUDIO_MODES:
        d["prefer_audio"] = raw["prefer_audio"]
    d["prefer_repack"] = bool(raw.get("prefer_repack", d["prefer_repack"]))
    if raw.get("audio_language_mode") in LANGUAGE_MODES:
        d["audio_language_mode"] = raw["audio_language_mode"]
    if raw.get("untagged_audio") in UNTAGGED_AUDIO:
        d["untagged_audio"] = raw["untagged_audio"]
    if raw.get("multi_audio") in MULTI_AUDIO:
        d["multi_audio"] = raw["multi_audio"]
    for key in ("audio_fallback", "language_first", "verify_languages"):
        if key in raw:
            d[key] = bool(raw.get(key))
    fsl = str(raw.get("fallback_subtitle_language") or "").strip().lower()
    if fsl in AUDIO_LANGUAGES:
        d["fallback_subtitle_language"] = fsl
    if str(raw.get("library") or "").strip().lower() in LIBRARIES:
        d["library"] = str(raw["library"]).strip().lower()
    al = raw.get("audio_languages")
    if isinstance(al, list):
        chosen = {str(x or "").strip().lower() for x in al}
        d["audio_languages"] = [c for c in AUDIO_LANGUAGES if c in chosen]

    d["max_movie_gb"] = _clamp_size(raw.get("max_movie_gb"))
    d["max_episode_gb"] = _clamp_size(raw.get("max_episode_gb"))
    # season pack preferences & size limits (#2345)
    sp_pref = str(raw.get("season_pack_preference") or "").strip().lower()
    sp_aliases = {"prefer": "prefer_packs", "never": "episodes_only", "auto": "prefer_packs"}
    sp_pref = sp_aliases.get(sp_pref, sp_pref)
    if sp_pref in ("prefer_packs", "prefer_episodes", "packs_only", "episodes_only"):
        d["season_pack_preference"] = sp_pref
    d["season_pack_min_missing"] = max(1, min(50, _coerce_int(raw.get("season_pack_min_missing"), d["season_pack_min_missing"])))
    d["max_season_pack_gb"] = _clamp_size(raw.get("max_season_pack_gb"))
    d["max_season_pack_episode_gb"] = _clamp_pack_episode(raw.get("max_season_pack_episode_gb"))
    # preferred size, in tenths of a GB (episodes live under 1 GB). never above
    # the hard cap, a target past it could never be grabbed
    for pref, cap in (("preferred_movie_gb", "max_movie_gb"),
                      ("preferred_episode_gb", "max_episode_gb")):
        d[pref] = _clamp_preferred(raw.get(pref), d[cap])

    # anime's own sizes, held to the same ranges. one never set stays unset: the
    # switch changes only itself, with_anime_sizes falls back to the TV number
    d["anime_sizes"] = bool(raw.get("anime_sizes"))
    for key, clamp in (("anime_max_episode_gb", _clamp_size),
                       ("anime_max_season_pack_gb", _clamp_size),
                       ("anime_max_season_pack_episode_gb", _clamp_pack_episode)):
        d[key] = None if raw.get(key) is None else clamp(raw[key])
    pref = raw.get("anime_preferred_episode_gb")
    d["anime_preferred_episode_gb"] = (
        None if pref is None else _clamp_preferred(pref, d["anime_max_episode_gb"] or 0))

    # Custom formats (P3): per-profile score overrides {format_id: score} and
    # an optional hard floor on the summed format score (0 = off).
    fs = raw.get("format_scores")
    if isinstance(fs, dict):
        clean = {}
        for k, v in fs.items():
            try:
                clean[str(int(k))] = max(-1000, min(1000, int(v)))
            except (TypeError, ValueError):
                continue
        d["format_scores"] = clean
    d["min_format_score"] = max(-1000, min(1000, _coerce_int(raw.get("min_format_score"), 0)))
    # Absent from a stored profile → the default floor of 1, so installs written
    # before the gate existed gain it on the next read rather than keeping the
    # old grab-anything behaviour. An explicit 0 is honoured as "no floor".
    d["min_seeders"] = min(MAX_MIN_SEEDERS, max(0, _coerce_int(raw.get("min_seeders"), d["min_seeders"])))
    return d


def load(db) -> dict:
    """Read + normalize the stored profile, or the default if none/garbage."""
    raw = db.get_setting("quality_profile")
    if raw:
        try:
            return normalize(json.loads(raw))
        except (ValueError, TypeError):
            pass
    return default_profile()


def save(db, raw: Any) -> dict:
    """Normalize + persist; returns the normalized profile that was stored."""
    prof = normalize(raw)
    db.set_setting("quality_profile", json.dumps(prof))
    return prof


# ── named profiles (per-title assignment; arr-parity P2) ─────────────────────
# The classic single profile stays exactly where it is ('quality_profile') and
# is always profile id 0, "Default" — every existing reader keeps working.
# EXTRA named profiles live in the schema's day-one ``quality_profiles`` TABLE
# (movies/shows reference it by real FOREIGN KEY with ON DELETE SET NULL; the
# migrated columns on video_wishlist/video_downloads are plain ints that
# degrade via :func:`profile_by_id`). The table's ``items`` column holds the
# FULL normalized profile blob as JSON.

DEFAULT_PROFILE_ID = 0


def list_profiles(db) -> list:
    """Every selectable profile, Default first:
    [{'id': 0, 'name': 'Default', 'profile': <the classic one>}, ...named]."""
    out = [{"id": DEFAULT_PROFILE_ID, "name": "Default", "profile": load(db)}]
    for row in db.named_quality_profiles():
        out.append({"id": row["id"], "name": row["name"],
                    "profile": _profile_from_row(row)})
    return out


def profile_tags(prof: Any, name: Any = "") -> list:
    """display tags for a profile (#2168): "4k" when it files into the 4K
    library or any 2160p tier is on (it can fetch 4K, so "4K always asks"
    covers it), "extended" when its name says so. read from the blob, never
    stored."""
    tags = []
    prof = prof if isinstance(prof, dict) else {}
    tiers = prof.get("tiers") or []
    uhd = any(isinstance(t, dict) and t.get("enabled") and "2160p" in str(t.get("key") or "")
              for t in tiers)
    if str(prof.get("library") or "").lower() == "4k" or uhd:
        tags.append("4k")
    if "extended" in str(name or "").lower():
        tags.append("extended")
    return tags


_RANGE_ORDER = ("SD", "720p", "1080p", "2160p")


def profile_range(prof: Any) -> str:
    """a short line for what a profile fetches (#2166): "720p to 1080p",
    "1080p", "SD to 4K". from its enabled tiers, never stored. empty when
    nothing is on."""
    prof = prof if isinstance(prof, dict) else {}
    seen = set()
    for t in prof.get("tiers") or []:
        if not (isinstance(t, dict) and t.get("enabled")):
            continue
        key = str(t.get("key") or "")
        res = key.rsplit("-", 1)[-1] if "-" in key else "SD"
        if res in _RANGE_ORDER:
            seen.add(res)
    if not seen:
        return ""
    ranked = [r for r in _RANGE_ORDER if r in seen]
    words = ["4K" if r == "2160p" else r for r in (ranked[0], ranked[-1])]
    return words[0] if words[0] == words[1] else "%s to %s" % (words[0], words[1])


def quality_options(db) -> list:
    """every profile a request can name, without its blob: [{id, name,
    media_type, tags, range}], Default (id 0, both kinds) first. what the
    request resolver, a member's quality list and the people editor are
    built from."""
    default = load(db)
    out = [{"id": DEFAULT_PROFILE_ID, "name": "Default", "media_type": None,
            "tags": profile_tags(default, "Default"), "range": profile_range(default)}]
    for row in db.named_quality_profiles():
        prof = _profile_from_row(row)
        out.append({"id": row["id"], "name": row["name"], "media_type": row.get("media_type") or None,
                    "tags": profile_tags(prof, row["name"]), "range": profile_range(prof)})
    return out


# the media types a profile may carry for each kind to be offered for it
# (None, both, always fits). anime shows take the anime profiles and the tv
# ones, so nothing a tv profile did for anime stops working; a tv show never
# gets an anime-only one
MEDIA_TYPES_FOR = {"movie": ("movie",), "show": ("tv",), "anime": ("anime", "tv")}


def media_types_for(kind: Any) -> tuple:
    """the media types that fit a kind: movie, anime, else a show's."""
    if str(kind or "").strip().lower() == "anime":
        return MEDIA_TYPES_FOR["anime"]
    return MEDIA_TYPES_FOR["movie" if title_kind(kind) == "movie" else "show"]


def options_for_kind(options: list, kind: Any) -> list:
    """the options a movie, a show or an anime show can use: a media type
    that fits it (media_types_for) or both."""
    want = media_types_for(kind)
    return [o for o in options if (o.get("media_type") or None) in (None,) + want]


def _profile_from_row(row: Any) -> dict:
    try:
        return normalize(json.loads(row["items"] or "{}"))
    except (ValueError, TypeError, KeyError):
        return default_profile()


def _profile_for_titles(row: Any) -> dict:
    """a named profile as its titles are judged by it. one used only for anime
    or only for movies has no anime sizes switch on the settings page, so one
    left on from before counts for nothing."""
    prof = _profile_from_row(row)
    if (row.get("media_type") or None) in ("anime", "movie"):
        prof["anime_sizes"] = False
    return prof


def with_anime_sizes(db, prof: dict, series_type: Any) -> dict:
    """``prof`` as a show of this type is judged by it: anime's own sizes in
    place of the TV ones when the profile keeps them apart (``anime_sizes``)
    and there is an anime library. ``series_type`` is the show's routing type,
    what files it under Anime, or a callable for it, asked only when it
    matters. Every reader of the sizes then needs to know nothing of anime."""
    if not isinstance(prof, dict) or not prof.get("anime_sizes") or not db.anime_side_on():
        return prof
    kind = series_type() if callable(series_type) else series_type
    if kind != "anime":
        return prof
    own = {tv: prof.get(tv) if prof.get(key) is None else prof[key] for tv, key in ANIME_SIZES.items()}
    # tv's target under anime's own smaller max
    own["preferred_episode_gb"] = _clamp_preferred(own["preferred_episode_gb"], own["max_episode_gb"] or 0)
    return {**prof, **own}


# The profile a title of each kind gets when nothing else assigns one (instead
# of the classic Default): "Movie 720p/1080p" for movies, "TV 720p/1080p" for
# shows. Unset (or a deleted profile) is the Default, exactly as before.
_KIND_DEFAULT_SETTINGS = {"movie": "quality_default_profile_movie",
                          "show": "quality_default_profile_show"}


def title_kind(kind: Any) -> Optional[str]:
    """'movie' or 'show' for anything naming one (episode/season/series/tv
    are a show's), else None."""
    k = str(kind or "").strip().lower()
    if k == "movie":
        return "movie"
    if k in ("show", "tv", "episode", "season", "series"):
        return "show"
    return None


def kind_default_id(db, kind: Any) -> Optional[int]:
    """The named profile set as this kind's default, or None (the Default).
    A setting naming a deleted profile reads as unset."""
    k = title_kind(kind)
    if not k:
        return None
    try:
        pid = int(db.get_setting(_KIND_DEFAULT_SETTINGS[k]) or 0)
    except Exception:  # noqa: BLE001 - an unreadable setting is no default, never a failed search
        return None
    if pid <= DEFAULT_PROFILE_ID:
        return None
    try:
        return pid if db.get_named_quality_profile(pid) else None
    except Exception:  # noqa: BLE001 - an unreadable default is the Default
        return None


def kind_defaults(db) -> dict:
    """{'movie': id, 'show': id}; 0 means the Default."""
    return {k: kind_default_id(db, k) or DEFAULT_PROFILE_ID for k in _KIND_DEFAULT_SETTINGS}


def set_kind_default(db, kind: Any, profile_id: Any) -> dict:
    """Set (or with 0/None clear) a kind's default profile. Returns kind_defaults."""
    k = title_kind(kind)
    if not k:
        raise ValueError("kind must be movie or show")
    try:
        pid = int(profile_id or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("profile_id must be a number") from exc
    if pid > DEFAULT_PROFILE_ID and not db.get_named_quality_profile(pid):
        raise ValueError("no such quality profile")
    db.set_setting(_KIND_DEFAULT_SETTINGS[k], str(max(pid, DEFAULT_PROFILE_ID)))
    return kind_defaults(db)


def profile_by_id(db, profile_id: Any, kind: Any = None) -> dict:
    """The profile a title resolved to — Default for None/0/unknown ids, so a
    deleted profile degrades safely instead of wedging acquisition. With
    ``kind``, a title with no profile of its own gets that kind's default."""
    try:
        pid = int(profile_id)
    except (TypeError, ValueError):
        pid = DEFAULT_PROFILE_ID
    if pid > DEFAULT_PROFILE_ID:
        row = db.get_named_quality_profile(pid)
        if row:
            return _profile_for_titles(row)
    fallback = kind_default_id(db, kind) if kind is not None else None
    if fallback:
        row = db.get_named_quality_profile(fallback)
        if row:
            return _profile_for_titles(row)
    return load(db)


def save_named(db, profile_id: Any, name: str, raw: Any) -> dict:
    """Create (profile_id None) or update a named profile. id 0 routes to the
    classic default. Returns the stored entry."""
    if profile_id is not None and str(profile_id) in ("", "0"):
        return {"id": DEFAULT_PROFILE_ID, "name": "Default", "profile": save(db, raw)}
    prof = normalize(raw)
    pid = db.upsert_named_quality_profile(
        None if profile_id is None else int(profile_id),
        name, json.dumps(prof), prof.get("cutoff_resolution") or None)
    row = db.get_named_quality_profile(pid) if pid else None
    if not row:
        return {"id": DEFAULT_PROFILE_ID, "name": "Default", "profile": load(db)}
    return {"id": row["id"], "name": row["name"], "profile": prof}


def delete_named(db, profile_id: Any) -> bool:
    """Remove a named profile. Owned titles are FK-cleared to Default by the
    schema (ON DELETE SET NULL); wishlist/download rows degrade via
    :func:`profile_by_id`. id 0 is undeletable."""
    try:
        pid = int(profile_id)
    except (TypeError, ValueError):
        return False
    if pid <= DEFAULT_PROFILE_ID:
        return False
    return db.delete_named_quality_profile(pid)


def load_for_item(db, item: Any) -> dict:
    """The profile for a drain/RSS/manual-search item dict — honors the
    ``quality_profile_id`` the wishlist queries annotate (COALESCEd from the
    wishlist row and the library row), else its library's default, else its
    kind's default (new movies use / new shows use), else Default.

    the wishlist rows carry no ``kind``, so it's read from the row's shape the
    way :func:`library_profile_for_item` does (``show_tmdb_id`` -> a show).
    without that the kind's default never reached the drain, rss or search
    now, though the cutoff check on landing used it.

    an anime show gets anime's sizes where the profile has its own
    (:func:`with_anime_sizes`)."""
    pid = kind = None
    if isinstance(item, dict):
        pid = item.get("quality_profile_id")
        kind = item.get("kind") or ("movie" if item.get("show_tmdb_id") is None else "show")
        if not pid:
            # no profile of its own: its video library's default (#2029)
            pid = library_profile_for_item(db, item)
    prof = profile_by_id(db, pid, kind=kind)
    if title_kind(kind) != "show":
        return prof
    return with_anime_sizes(
        db, prof, lambda: db.routing_series_type(tmdb_id=item.get("show_tmdb_id") or item.get("tmdb_id")))


def library_profile_for_item(db, item: Any) -> Optional[int]:
    """The default quality profile of the video library a wished item files
    into (#2029), or None. Reads the drain / RSS item shape (tmdb_id for a
    movie, show_tmdb_id for an episode) and a copy's video_library_id."""
    if not isinstance(item, dict):
        return None
    try:
        from core.video.libraries import default_profile_for
        is_movie = item.get("show_tmdb_id") is None and str(item.get("kind") or "movie") == "movie"
        return default_profile_for(
            db, "movie" if is_movie else "show",
            tmdb_id=item.get("tmdb_id") if is_movie else item.get("show_tmdb_id"),
            explicit_id=item.get("video_library_id"),
            title=item.get("title") if is_movie else (item.get("show_title") or item.get("title")))
    except Exception:   # noqa: BLE001 - no library default: the defaults as before
        return None


__all__ = [
    "TIERS", "REJECTS", "CODECS", "HDR_MODES", "AUDIO_MODES", "RESOLUTIONS", "LIBRARIES",
    "MAX_SIZE_CAP_GB", "MAX_MIN_SEEDERS", "DEFAULT_PROFILE_ID", "default_profile", "normalize",
    "normalize_tiers", "load", "save", "list_profiles", "profile_by_id",
    "save_named", "delete_named", "load_for_item",
    "title_kind", "kind_default_id", "kind_defaults", "set_kind_default",
    "ANIME_SIZES", "with_anime_sizes",
    "profile_tags", "quality_options", "options_for_kind", "MEDIA_TYPES_FOR", "media_types_for",
]
