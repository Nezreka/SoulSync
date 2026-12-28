"""Evaluate a video file/release against the quality profile.

Two consumers, one source of truth:
  - the Download modal — to tell the user whether the copy they already own meets
    their quality target (or is eligible for an upgrade), and
  - the (later-phase) download engine — to filter/score search results.

Pure functions (no DB, no network) so they're unit-tested in isolation. Isolated —
imports only the sibling video ``quality_profile`` constants; nothing from music.
"""

from __future__ import annotations

import re
from typing import Any

from core.video.quality_profile import TIERS as _QP_TIERS

# Resolution ranking (higher = better). The loose cutoff and the owned-vs-target
# check both compare on this rank, so "1920x1080", "1080p" and "1080" all agree.
_RES_RANK = (("2160", 4), ("4k", 4), ("1440", 3), ("2k", 3), ("1080", 3),
             ("720", 2), ("576", 1), ("480", 1), ("sd", 1))
# a bare frame height ('1038p', '800p', '1600p') a server stored for a cropped
# film. bucketed the way a cropped frame sits under its full one: a 2.40 1080p
# film is 800 tall, a 2.40 4K one 1600 (#2025)
_BARE_HEIGHT = re.compile(r"^\s*(\d{3,4})\s*p?\s*$")
_RES_LABEL = {4: "4K", 3: "1080p", 2: "720p", 1: "SD", 0: ""}


def _as_year(v: Any):
    """Coerce a wanted-year hint (int / '2026' / '2026-07-01') to an int, or None."""
    try:
        return int(str(v)[:4]) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _year_in_want_titles(year: int, want_title: Any) -> bool:
    """True when ``year`` is literally part of the wanted show's own title
    (e.g. 'Blade Runner 2099' aired 2026, '1923' aired 2022, '1883' aired 2021)."""
    if not want_title:
        return False
    items = [want_title] if isinstance(want_title, str) else list(want_title)
    pat = re.compile(r"(?<!\d)%d(?!\d)" % int(year))
    return any(pat.search(str(t or "")) for t in items)


def tv_year_mismatch(release_year: Any, show_year: Any, want_title: Any = None) -> bool:
    """True when a release's year says it's a DIFFERENT show than the wanted
    one ("Dark Matter (2015)" vs "Dark Matter (2024)"). a year off by one
    either way is the same show: a first-air date late in the year, a pilot,
    or a miniseries year the scene uses ("Battlestar.Galactica.2003" for the
    2004 series). unknown on either side is no judgement.

    If ``release_year`` is already part of ``want_title`` (e.g. 'Blade Runner
    2099' airing in 2026, '1923' in 2022), it is the show's own name rather
    than a conflicting disambiguation year.

    callers pass the year in the release's TITLE region (title_region_year):
    that's where the scene puts a show's disambiguating year. a year after the
    SxxExx ('Natural High S03E03 2025 1080p') is the air year, not the show's."""
    py, wy = _as_year(release_year), _as_year(show_year)
    if not (py and wy and abs(py - wy) > 1):
        return False
    if _year_in_want_titles(py, want_title):
        return False
    return True


def resolution_rank(res: Any) -> int:
    """Map a raw resolution token to a rank int (4=4K … 1=SD, 0=unknown)."""
    s = str(res or "").strip().lower()
    for token, rank in _RES_RANK:
        if token in s:
            return rank
    m = _BARE_HEIGHT.match(s)
    if m:
        h = int(m.group(1))
        if h > 1200:
            return 4
        if h > 720:
            return 3
        if h > 576:
            return 2
        return 1 if h > 0 else 0
    return 0


def resolution_label(res: Any) -> str:
    """A friendly resolution label ('4K' / '1080p' / '720p' / 'SD' / '')."""
    return _RES_LABEL.get(resolution_rank(res), "")


def _cutoff_label(cutoff: str) -> str:
    return _RES_LABEL.get(resolution_rank(cutoff), "best")


def _codec_family(codec: Any) -> str:
    """Normalise a stored video codec to a reject-list key ('x264'/'hevc'/'av1')."""
    s = str(codec or "").strip().lower()
    if not s:
        return ""
    if "av1" in s:
        return "av1"
    if "265" in s or "hevc" in s:
        return "hevc"
    if "264" in s or "avc" in s:
        return "x264"
    return ""


def meets_cutoff(resolution: Any, profile: dict) -> bool:
    """Does an owned item's resolution already satisfy the loose cutoff target?
    An empty cutoff ('always upgrade') is never 'good enough'."""
    cut = (profile or {}).get("cutoff_resolution", "")
    if not cut:
        return False
    return resolution_rank(resolution) >= resolution_rank(cut)


def evaluate_owned(file: Any, profile: Any) -> dict:
    """Verdict for a copy the user already owns, vs their quality profile.

    Returns ``{"meets": bool, "resolution_label": str, "reasons": [{ok, text}]}``
    — ``meets`` False means it's eligible for an upgrade. ``reasons`` is an ordered,
    render-ready list of the checks (ok=True is reassuring, ok=False explains why
    an upgrade would help)."""
    file = file if isinstance(file, dict) else {}
    profile = profile if isinstance(profile, dict) else {}
    reasons: list = []
    meets = True

    res = file.get("resolution")
    cut = profile.get("cutoff_resolution", "")
    if not cut:
        meets = False
        reasons.append({"ok": False, "text": "You're set to always chase the best — eligible for an upgrade."})
    elif resolution_rank(res) >= resolution_rank(cut):
        reasons.append({"ok": True, "text": "Meets your " + _cutoff_label(cut) + " target."})
    else:
        meets = False
        reasons.append({"ok": False, "text": "Below your " + _cutoff_label(cut) + " target — eligible for an upgrade."})

    fam = _codec_family(file.get("video_codec"))
    if fam and fam in (profile.get("rejects") or []):
        meets = False
        reasons.append({"ok": False, "text": "Its " + fam + " codec is on your reject list."})

    return {
        "meets": meets,
        "resolution_label": resolution_label(res),
        "reasons": reasons,
    }


# ── release (search hit) evaluation ───────────────────────────────────────────
# Map a parsed source → the tier-key prefix used in the quality profile's ladder.
_SRC_TIER = {"remux": "remux", "bluray": "bluray", "web-dl": "web",
             "webrip": "webrip", "hdtv": "hdtv", "dvd": "dvd"}
# points per ladder SLOT, best slot first. a tier earns the points of the slot
# it holds in the profile's own order, so moving web-1080p above bluray-1080p
# in Settings really ranks it higher (the order used to be ignored, #2033).
# the default ladder gets the same resolution + source points it always had.
_SLOT_POINTS = (490, 470, 455, 440, 425, 390, 370, 355, 340, 325,
                270, 255, 240, 225, 125, 110)
_TIER_LABEL = {
    "remux-2160p": "Remux 4K", "bluray-2160p": "BluRay 4K", "web-2160p": "WEB-DL 4K",
    "webrip-2160p": "WEBRip 4K", "hdtv-2160p": "HDTV 4K",
    "remux-1080p": "Remux 1080p", "bluray-1080p": "BluRay 1080p", "web-1080p": "WEB-DL 1080p",
    "webrip-1080p": "WEBRip 1080p", "hdtv-1080p": "HDTV 1080p",
    "bluray-720p": "BluRay 720p", "web-720p": "WEB-DL 720p", "webrip-720p": "WEBRip 720p",
    "hdtv-720p": "HDTV 720p", "dvd": "DVD", "sdtv": "SDTV",
}
# the profile's prefer_audio choice -> the parsed audio tags that satisfy it.
# the name collapses atmos-on-truehd to 'atmos', so atmos counts as lossless
_AUDIO_PREF = {
    "surround": frozenset({"atmos", "truehd", "dts-hd", "dts", "eac3", "ac3"}),
    "lossless": frozenset({"atmos", "truehd", "dts-hd"}),
    "atmos": frozenset({"atmos"}),
}
_LANG_NAME = {"en": "English", "fr": "French", "de": "German", "it": "Italian",
              "es": "Spanish", "pt": "Portuguese", "ja": "Japanese", "ko": "Korean"}

# Everything the release parser folds into "SD". ``release_parse`` normalises both
# 480p and 576p to "480p", but the set is spelled out so a parser that later keeps
# 576p distinct still lands on the SD tiers instead of falling off the ladder.
_SD_RESOLUTIONS = frozenset({"480p", "576p"})

# When a (source, resolution) pair has no tier of its own, snap to the nearest
# source the ladder DOES define at that resolution. Ordered nearest-first; a
# remux with no remux tier is disc-sourced, so bluray describes it best.
_SRC_FALLBACK = {
    "remux": ("bluray", "web"),
    "bluray": ("web",),
    "web": ("webrip", "hdtv"),
    "webrip": ("web", "hdtv"),
    "hdtv": ("webrip", "web"),
}


# The ladder itself, as the set tier_key validates against. The dependency is
# one-way (quality_profile imports nothing from here), so a plain import is safe
# and keeps the invariant checkable without a function call per hit.
_LADDER = frozenset(_QP_TIERS)


def tier_key(source, resolution) -> str:
    """The quality-ladder key for a parsed (source, resolution), or '' if it isn't a
    ladder tier (junk sources like cam/screener have no tier).

    **Invariant: the result is always '' or a member of ``quality_profile.TIERS``.**
    It used to be a plain ``source + '-' + resolution`` concatenation, which could
    name tiers the ladder never defined — ``webrip-720p``, ``hdtv-2160p``,
    ``web-480p``. Those releases were then rejected as "isn't in your enabled
    tiers" with no toggle anywhere that could accept them, and the ``sdtv`` tier
    in the UI was a dead switch because nothing could ever produce that key. Two
    rules close it: SD collapses onto the ladder's deliberately source-less SD
    tiers, and any remaining gap snaps to the nearest defined source at the same
    resolution. ``test_quality_tier_keyspace`` walks the whole product space."""
    pre = _SRC_TIER.get(source)
    if not pre:
        # A loosely-named release with a known resolution but NO recognised source
        # (very common — lots of releases tag '1080p' but not the source) → assume web
        # so it still lands on a tier instead of being rejected as 'unknown quality'.
        # ffprobe verifies the real quality after download.
        if resolution and not source:
            pre = "web"
        else:
            return ""
    if pre == "dvd":
        return "dvd"
    if not resolution:
        # 'Show.S15E14.HDTV.x264-GRP' with no resolution is the classic SD
        # broadcast release, which Sonarr reads as SDTV. it used to die as
        # "Unknown / unsupported quality" with no setting that could take it.
        return "sdtv" if pre == "hdtv" else ""
    if resolution in _SD_RESOLUTIONS:
        # The ladder collapses SD deliberately: below 720p the source barely
        # matters and the two source-less tiers (dvd / sdtv) are what the UI
        # offers. Anything SD that isn't disc-sourced is broadcast-grade.
        return "sdtv"
    key = pre + "-" + resolution
    if key in _LADDER:
        return key
    for alt in _SRC_FALLBACK.get(pre, ()):        # snap to the nearest defined source
        if (alt + "-" + resolution) in _LADDER:
            return alt + "-" + resolution
    return ""


def _wanted_names(want_title) -> str:
    """the names a release was refused against, short: with every language's
    title in the list (#2234) the whole of it is a wall of text"""
    if isinstance(want_title, str) or not want_title:
        return str(want_title or "")
    names = [str(t) for t in want_title]
    if len(names) <= 4:
        return str(names)
    return "%s +%d more" % (names[:4], len(names) - 4)


def names_other_title(parsed, want_title, want_year=None) -> bool:
    """the release confidently names some other film or show. one test for
    the title gate and for what manual search leaves out (#2399)"""
    if not want_title:
        return False
    from core.video.release_parse import titles_match
    return not titles_match((parsed or {}).get("title"), want_title, want_year)


def _daily_short_name_ok(parsed, scope, want_title, want_date) -> bool:
    """A daily show's release under the host's short name (#2797):
    'Seth.Meyers.2026.12.15' for Late Night with Seth Meyers. Taken only for
    an episode wanted by air date, with that exact date in the release, and
    the whole short name as the release's title: a different show sharing a
    first name, or another day's episode, is still the wrong one."""
    if scope != "episode" or not want_date or not want_title:
        return False
    if (parsed or {}).get("air_date") != want_date:
        return False
    from core.video.release_parse import daily_short_names, titles_match
    shorts = daily_short_names(want_title)
    return bool(shorts) and titles_match((parsed or {}).get("title"), shorts)


def _scope_ok(parsed, scope, want_season, want_episode, want_year=None, want_title=None,
              want_date=None, want_absolute=None, want_alt=None, only_season=None):
    from core.video.release_parse import title_region_year
    """Validate a hit actually matches what was searched (Sonarr/Radarr-style): the
    TITLE must match the wanted film/show (not just be a substring — 'The Cloverfield
    Paradox 2018' must NOT satisfy a search for 'Paradox (2017)'), an episode search
    wants SxxExx, a season search wants the whole season PACK, a show search wants a
    complete-series pack, and a movie's release YEAR must match the wanted year (±1 for
    production-vs-release slop)."""
    # Title gate first — applies to every scope. Rejects a confident title mismatch;
    # an unknown/unisolable title passes through to the scope/year checks below.
    if names_other_title(parsed, want_title, want_year) and not _daily_short_name_ok(
            parsed, scope, want_title, want_date):
        from core.video.release_parse import extract_title
        return None, "Wrong title (%s — wanted %s)" % (
            extract_title(parsed.get("title")) or "?", _wanted_names(want_title))
    season, episode = parsed.get("season"), parsed.get("episode")
    if scope == "movie":
        if season is not None:
            return None, "This is a TV release, not the movie"
        py, wy = parsed.get("year"), _as_year(want_year)
        # An EARLIER-year release is a different, older film ("Moana 2 … 2025" for the 2026
        # "Moana", "Troy The Odyssey 2017" for the 2026 one). A slightly later year is allowed
        # (a film's home release can land the next calendar year). Unknown year → no judgement.
        if wy and py and (py < wy or py > wy + 1):
            return None, "Wrong year (%s — wanted %s)" % (py, wy)
        return None, None
    if scope == "episode":
        if episode is None:
            # Daily series (Sonarr-style): releases are named by AIR DATE, not SxxExx
            # ('The.Daily.Show.2026.07.08...'). A date match IS the episode identity.
            if want_date and parsed.get("air_date") == want_date:
                return None, None
            # Anime (Sonarr's absolute numbering): releases are named by ABSOLUTE
            # episode number, no season ('[SubsPlease] One Piece - 1071 (1080p)').
            # The wanted absolute number appearing in the title region IS a match.
            if want_absolute:
                from core.video.release_parse import has_absolute_episode
                if has_absolute_episode(parsed.get("title"), want_absolute):
                    return None, None
            return None, "Not a single episode"
        # A multi-episode file (S01E01E02 / E01-03) satisfies any episode it spans.
        ep_end = parsed.get("episode_end") or episode
        # the scene's own (TVDB) numbering for this episode, when it differs
        # from TMDB's: a release named by it is this episode too
        alt_ok = exclusive = False
        a_s = None
        if want_alt:
            try:
                a_s, a_e = int(want_alt[0]), int(want_alt[1])
                alt_ok = season == a_s and episode <= a_e <= ep_end
                exclusive = len(want_alt) > 2 and bool(want_alt[2])
            except (TypeError, ValueError, IndexError):
                alt_ok = False
        # some groups count 'S2 - 17' from the show's first episode
        if parsed.get("dash_episode") and want_absolute and season in (want_season, a_s):
            alt_ok = alt_ok or str(episode) == str(want_absolute)
        if exclusive and not alt_ok:
            # the TMDB number names a different episode in the scene's
            # numbering, so only the scene number (or the air date) is this one
            if want_date and parsed.get("air_date") == want_date:
                return None, None
            return None, "Wrong episode (scene numbering is S%02dE%02d)" % (a_s, a_e)
        if want_season is not None and season != want_season and not alt_ok:
            # A date match trumps a numbering mismatch — scene season numbering for
            # dailies rarely agrees with TMDB's, but the air date is unambiguous.
            if want_date and parsed.get("air_date") == want_date:
                return None, None
            return None, "Wrong season"
        if (not alt_ok and want_episode is not None
                and not (episode <= want_episode <= ep_end)):
            if want_date and parsed.get("air_date") == want_date:
                return None, None
            return None, "Wrong episode"
        # Show-identity gate (the "Dark Matter" case): two different shows can share
        # a name AND an SxxExx — "Dark Matter (2015)" and "Dark Matter (2024)" both
        # have an S02E06. When the release name carries a year and it disagrees with
        # the wanted show's first-air year, it's the wrong show. Same rule as movies
        # (earlier year, or >1 later, is a different show); an unknown year passes
        # because TV scene releases usually omit it. Skipped when the match came via
        # air date (the year token there is the air date itself, not disambiguation).
        show_year = title_region_year(parsed.get("title"))
        if tv_year_mismatch(show_year, want_year, want_title=want_title):
            return None, "Wrong year (%s — wanted %s)" % (show_year, _as_year(want_year))
        return None, None
    if scope == "season":
        if not parsed.get("is_season_pack"):
            return None, "Not a full-season pack"
        if want_season is not None and season != want_season:
            return None, "Wrong season"
        # Same show-identity gate as episodes: a year-tagged pack for the wrong
        # show's season must not satisfy this show's season search.
        show_year = title_region_year(parsed.get("title"))
        if tv_year_mismatch(show_year, want_year, want_title=want_title):
            return None, "Wrong year (%s — wanted %s)" % (show_year, _as_year(want_year))
        return None, None
    if scope == "series":
        # a show with one season: its whole season IS the whole show
        # ('Chernobyl.S01.COMPLETE' for Chernobyl)
        whole_one = (only_season is not None and parsed.get("is_season_pack")
                     and parsed.get("season") == only_season)
        if not parsed.get("is_series_pack") and not whole_one:
            return None, "Not a complete-series pack"
        # Same show-identity gate: a year-tagged complete pack for the wrong show.
        show_year = title_region_year(parsed.get("title"))
        if tv_year_mismatch(show_year, want_year, want_title=want_title):
            return None, "Wrong year (%s — wanted %s)" % (show_year, _as_year(want_year))
        return None, None
    return None, None


def evaluate_release(parsed, profile, *, scope="movie", want_season=None,
                     want_episode=None, size_gb=None, want_year=None, want_title=None,
                     want_date=None, want_absolute=None, seeders=None, want_alt=None,
                     pack_episode_count=None, only_season=None) -> dict:
    """Judge a parsed search hit against the quality profile + the search scope.

    Returns ``{accepted, score, rejected, tier, quality_label}`` — ``accepted`` False
    means it's filtered out (``rejected`` says why); ``score`` ranks the keepers.

    ``seeders`` is the swarm health for TORRENT hits, and ``None`` for anything
    without the concept (usenet, Soulseek) — those are never gated on it.

    ``only_season`` is the show's one season when it has just one: a series
    search then takes that season's pack as the whole show."""
    parsed = parsed if isinstance(parsed, dict) else {}
    profile = profile if isinstance(profile, dict) else {}
    res, source = parsed.get("resolution"), parsed.get("source")
    rejects = profile.get("rejects") or []
    rejected = None

    # Resolution inference — Soulseek files (and plenty of loose torrents) often
    # carry NO resolution token at all ('90.Day.Fiance.S12E09.HEVC.mkv'), which used
    # to dead-end as 'Unknown / unsupported quality' even when the file was clearly a
    # real episode. Sonarr rejects those too — but unlike an indexer we always know
    # the FILE SIZE, so infer a conservative resolution from it (movie/episode only;
    # packs are cumulative so sizes mean nothing there). ffprobe verifies the true
    # quality after download (the existing invariant for sourceless names), and the
    # import rejects fakes — so a wrong guess self-corrects instead of losing a grab.
    inferred = False
    if not res and size_gb and scope in ("movie", "episode"):
        res = _infer_resolution(scope, size_gb)
        inferred = res is not None

    # 1) hard rejects — junk source / 3D / rejected codec
    if source in ("cam", "screener", "workprint") and source in rejects:
        rejected = source + " is on your reject list"
    fam = _codec_family(parsed.get("codec"))
    if not rejected and fam and fam in rejects:
        rejected = fam + " codec is on your reject list"
    if not rejected and parsed.get("three_d") and "3d" in rejects:
        rejected = "3D is on your reject list"
    # a full disc image can never be imported, so it isn't a profile choice
    if not rejected and parsed.get("disc_image"):
        rejected = "Full disc image (ISO / BDMV), nothing in it SoulSync can import"

    # 2) must be an enabled ladder tier
    tier = tier_key(source, res)
    if not rejected:
        enabled = {t.get("key") for t in (profile.get("tiers") or []) if t.get("enabled")}
        if not tier:
            rejected = "Unknown / unsupported quality"
        elif tier not in enabled:
            rejected = (resolution_label(res) or "This quality") + " " + (source or "") + " isn't in your enabled tiers"

    # 3) HDR required (a real filter when set)
    if not rejected and profile.get("prefer_hdr") == "require" and not parsed.get("hdr"):
        rejected = "HDR required but this is SDR"

    # 3b) audio language (dubbed / MULTI). require skips a release that names
    # only other languages; no tag reads as english (see _language_hit)
    lang_hit = _language_hit(parsed, profile)
    # #2556: the original audio with full subtitles in your language is an
    # acceptable fallback when the profile says so; it ranks below a match
    if lang_hit is False and _subtitle_fallback(parsed, profile):
        lang_hit = "fallback"
    if not rejected and lang_hit is False and profile.get("audio_language_mode") == "require":
        want = "/".join(c.upper() for c in profile.get("audio_languages") or [])
        tagged = parsed.get("languages") or []
        rejected = (("Tagged " + "/".join(c.upper() for c in tagged) + " audio, you want " + want + " (or MULTI)")
                    if tagged else ("No " + want + " audio tag (or MULTI)"))

    # 4) scope validation (episode vs season pack vs series pack; movie year match)
    if not rejected:
        _, scope_reason = _scope_ok(parsed, scope, want_season, want_episode, want_year, want_title,
                                    want_date, want_absolute, want_alt, only_season)
        if scope_reason:
            rejected = scope_reason

    # 4b) swarm health — a torrent nobody is seeding cannot finish. The client
    # parks it on 'downloading metadata' or stalls it at 0% indefinitely, and
    # the wishlist row then reports a fruitless search forever while the dead
    # torrent accumulates in the client. Radarr/Sonarr call this minimum
    # seeders; only torrents carry the number, so None is never judged.
    if not rejected and seeders is not None:
        floor = (profile or {}).get("min_seeders")
        floor = 0 if floor is None else floor
        try:
            have = int(seeders)
        except (TypeError, ValueError):
            have = 0
        if floor and have < floor:
            rejected = ("No seeders — nobody is sharing this" if have <= 0 else
                        "Only %d seeder(s) — your floor is %d" % (have, floor))

    # 5) size guard (movie, episode, and season pack total + average episode caps: #2345)
    if not rejected and size_gb:
        if scope == "season":
            pack_cap = profile.get("max_season_pack_gb") or 0
            ep_avg_cap = profile.get("max_season_pack_episode_gb") or 0
            if pack_cap and float(size_gb) > float(pack_cap):
                rejected = "Over your %s GB season pack size cap" % _gb(pack_cap)
            elif ep_avg_cap:
                ep_cnt = max(1, int(pack_episode_count or 10))
                avg_gb = float(size_gb) / ep_cnt
                if avg_gb > float(ep_avg_cap):
                    rejected = "Over your %s GB average episode size cap (%s GB/ep)" % (
                        _gb(ep_avg_cap), _gb(avg_gb))
        else:
            cap = profile.get("max_movie_gb") if scope == "movie" else (profile.get("max_episode_gb") if scope == "episode" else 0)
            if cap and size_gb > cap:
                rejected = "Over your " + str(cap) + " GB size cap"

    # score (higher = better). three groups, compared in this order and never
    # summed across (#2033): quality (the ladder tier + the profile's own
    # preferences), then custom formats (added by release_rank), then small
    # tie-breaks. one flat sum let a tagged-english or bigger release outweigh
    # a +100 custom format, so a group only matters when the one above ties.
    breakdown: list = []

    def _add(group, label, points):
        breakdown.append({"group": group, "label": label, "points": points})

    tier_pts = tier_points(tier, profile)
    if tier_pts:
        _add("quality", "%s tier (#%d on your ladder)" % (
            _TIER_LABEL.get(tier, tier), tier_position(tier, profile) + 1), tier_pts)
    if profile.get("prefer_codec") not in (None, "any") and fam == profile.get("prefer_codec"):
        _add("quality", "Preferred codec (%s)" % fam.upper(), 40)
    if parsed.get("hdr") and profile.get("prefer_hdr") in ("prefer", "require"):
        _add("quality", "HDR (%s)" % str(parsed.get("hdr")).upper(), 30)
    if profile.get("prefer_repack") and (parsed.get("repack") or parsed.get("proper")):
        _add("quality", "Repack / proper", 10)
    want_audio = profile.get("prefer_audio")
    if want_audio in _AUDIO_PREF and parsed.get("audio") in _AUDIO_PREF[want_audio]:
        _add("quality", "Preferred audio (%s)" % str(parsed.get("audio")).upper(), 30)
    if lang_hit is True:
        # the audio you asked for beats a resolution step; with language first
        # (#2556) it beats the whole ladder
        _add("quality", _language_label(parsed, profile), 5000 if profile.get("language_first") else 150)
    elif lang_hit == "fallback":
        _add("quality", "Original audio with %s subtitles (fallback)"
             % _lang_names([profile.get("fallback_subtitle_language") or "en"]), 50)
    elif lang_hit == "unknown":
        _add("tiebreak", "Audio language unknown, checked after download", 0)
    if parsed.get("audio") in ("atmos", "truehd", "dts-hd"):
        _add("tiebreak", "Lossless / object audio (%s)" % str(parsed.get("audio")).upper(), 15)

    # preferred size: a tie-break only, closer to the target ranks higher.
    # for season packs, compare average GB/episode against preferred_episode_gb (#2345)
    size_fit = 0
    pref = _preferred_gb(profile, "episode" if scope == "season" else scope)
    if pref and size_gb:
        try:
            eff_gb = float(size_gb) / max(1, int(pack_episode_count or 10)) if scope == "season" else float(size_gb)
            dist = abs(eff_gb - pref)
        except (TypeError, ValueError):
            dist = None
        if dist is not None:
            size_fit = -int(round(dist * 1000))
            _add("tiebreak", "%s GB is %s GB from your %s GB preferred size" % (
                _gb(eff_gb), _gb(dist), _gb(pref)), 0)

    quality = sum(b["points"] for b in breakdown if b["group"] == "quality")
    tiebreak = sum(b["points"] for b in breakdown if b["group"] == "tiebreak")
    score = quality + tiebreak

    res_lab = resolution_label(res)
    if inferred and res_lab:
        res_lab += "~"          # size-inferred, not from the name — ffprobe confirms on import
    label = " · ".join([x for x in [res_lab,
                        (source or "").upper() if source else "", fam.upper() if fam else ""] if x])
    return {"accepted": rejected is None, "score": score, "rejected": rejected,
            "tier": tier, "quality_label": label, "breakdown": breakdown,
            "parts": {"quality": quality, "formats": 0, "tiebreak": tiebreak,
                      "size_fit": size_fit}}


def tier_position(tier, profile) -> int:
    """Where a tier sits on the profile's ladder, 0 = best. a ladder missing
    tiers is completed in canonical order, the way normalize_tiers does."""
    order = []
    for t in (profile or {}).get("tiers") or []:
        k = t.get("key") if isinstance(t, dict) else t
        if k in _LADDER and k not in order:
            order.append(k)
    order += [k for k in _QP_TIERS if k not in order]
    return order.index(tier) if tier in order else len(order)


def tier_points(tier, profile) -> int:
    """The quality points a tier earns from its slot on the profile's ladder."""
    if not tier:
        return 0
    pos = tier_position(tier, profile)
    return _SLOT_POINTS[pos] if pos < len(_SLOT_POINTS) else 0


def _gb(v) -> str:
    try:
        return ("%.1f" % float(v)).rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return "?"


def _preferred_gb(profile, scope) -> float:
    key = {"movie": "preferred_movie_gb", "episode": "preferred_episode_gb"}.get(scope)
    try:
        return max(0.0, float((profile or {}).get(key) or 0)) if key else 0.0
    except (TypeError, ValueError):
        return 0.0


def _lang_names(codes) -> str:
    return "/".join(_LANG_NAME.get(c, str(c).upper()) for c in codes)


def _language_label(parsed, profile) -> str:
    if parsed.get("multi"):
        return "MULTI / dual audio"
    tagged = [c for c in parsed.get("languages") or [] if c in (profile.get("audio_languages") or [])]
    if tagged:
        return "%s audio" % _lang_names(tagged)
    return "No language tag, read as English audio"


def _language_hit(parsed, profile):
    """None when the profile doesn't care about audio language, else whether
    the release carries one of its languages or a MULTI / dual audio tag.

    a release with no tag is the original audio, and the scene only tags
    audio that isn't english (the arr apps' parser reads it the same way). so
    for a profile that wants english, no tag is a match: it used to lose 150
    points to a release that spelled out ENGLISH (#2033). a profile that
    wants only other languages still skips untagged releases, they're the
    english original."""
    mode = profile.get("audio_language_mode")
    wanted = set(profile.get("audio_languages") or [])
    if mode not in ("prefer", "require") or not wanted:
        return None
    tagged = set(parsed.get("languages") or [])
    if wanted & tagged:
        return True
    if parsed.get("multi"):
        # #2556: a MULTI tag doesn't say which tracks: 'unknown' leaves it to
        # the check after download
        return "unknown" if profile.get("multi_audio") == "unknown" else True
    if not tagged:
        if profile.get("untagged_audio") == "unknown":
            return "unknown"
        return "en" in wanted
    return False


def _subtitle_fallback(parsed, profile) -> bool:
    """the release names full subtitles in the profile's fallback language,
    and the profile takes the original audio with them (#2556)"""
    if not profile.get("audio_fallback"):
        return False
    lang = str(profile.get("fallback_subtitle_language") or "en").lower()
    return lang in {str(c).lower() for c in parsed.get("subs") or []}


def _infer_resolution(scope, size_gb):
    """Conservative size→resolution guess for a release whose NAME carries no
    resolution token. Thresholds sit at the low edge of each tier's typical size so
    we under-promise (a 1.4GB episode reads as 1080p web, an 800MB one as 720p) —
    the post-download ffprobe measures the truth."""
    try:
        gb = float(size_gb)
    except (TypeError, ValueError):
        return None
    if gb <= 0:
        return None
    if scope == "episode":
        if gb < 0.25:
            return "480p"
        if gb < 0.85:
            return "720p"
        if gb < 4.0:
            return "1080p"
        return "2160p"
    # movie
    if gb < 0.95:
        return "480p"
    if gb < 2.5:
        return "720p"
    if gb < 12.0:
        return "1080p"
    return "2160p"


__all__ = ["resolution_rank", "resolution_label", "meets_cutoff", "evaluate_owned",
           "tier_key", "tier_position", "tier_points", "evaluate_release"]
