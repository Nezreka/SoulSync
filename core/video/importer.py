"""Post-process a finished video download into the library — the Radarr/Sonarr step.

On completion the monitor hands us the located file. We:
  1. parse the release + SANITY-GATE it (reject non-video / samples / wrong episode /
     multi-file packs we can't safely place),
  2. build the canonical library path (``library_paths``),
  3. decide IMPORT vs UPGRADE-replace vs not-an-upgrade by looking at what is already
     in the destination folder — the filesystem is the source of truth (like Radarr),
     which avoids leaning on DB columns the schema doesn't have,
  4. COPY it in (renamed), carry sibling subtitles, on an upgrade delete the worse
     existing file, and remove the source unless it's a torrent (preserve seeding).

``plan_import`` is pure (directory reads injected via ``list_dir``); ``run_import``
executes the plan through an injected ``fs`` facade so orchestration is unit-tested
without touching disk. Isolated — sibling video modules + stdlib only; no music imports.
"""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import threading
import uuid
from typing import Any, Callable

from core.video import hardlinks, organization
from core.video.download_pipeline import basename_of
from core.video.library_paths import quality_full
from core.video.quality_eval import resolution_rank
from core.video.release_parse import parse_release
from utils.logging_config import get_logger

logger = get_logger("video.importer")

VIDEO_EXTS = frozenset({
    ".mkv", ".mp4", ".avi", ".m4v", ".mov", ".ts", ".wmv",
    ".mpg", ".mpeg", ".webm", ".flv", ".m2ts",
})
SUB_EXTS = frozenset({".srt", ".sub", ".ass", ".ssa", ".idx", ".vtt", ".smi"})

_SAMPLE_MAX_BYTES = 150 * 1024 * 1024   # a "sample"-named file under this is a sample
_SAMPLE = re.compile(r"(^|[.\-_ ])sample([.\-_ ]|$)", re.I)

# A probed runtime under this (seconds) is a sample/clip, not the real thing. Movies
# get a generous floor; episodes vary wildly (shorts/cartoons) so only the absurdly
# short get caught.
_RUNTIME_FLOOR = {"movie": 15 * 60, "episode": 90}


def _episode_sample_limit(expected_sec: float) -> float:
    """Below this a file is a sample, not the episode. Sonarr's own tiers, keyed
    off the show's runtime: 15s for a short under 3 min, 90s up to 10 min, 5 min
    up to 30 min, 10 min for anything longer."""
    minutes = (expected_sec or 0) / 60
    if minutes <= 3:
        return 15
    if minutes <= 10:
        return 90
    if minutes <= 30:
        return 300
    return 600

# Source ranking for the upgrade comparison (mirrors the quality ladder order).
_SRC_RANK = {"remux": 6, "bluray": 5, "web-dl": 4, "webrip": 3, "hdtv": 2, "dvd": 1}


def ext_of(path: Any) -> str:
    """Lower-cased extension (with dot) of a path's basename, '' if none."""
    return os.path.splitext(basename_of(path))[1].lower()


def _as_int(v: Any) -> int | None:
    """Coerce a year-ish value (int / '2024' / '2024-07-01') to an int, or None."""
    if v is None:
        return None
    if isinstance(v, int):
        return v
    s = str(v).strip()
    if not s:
        return None
    try:
        return int(s[:4]) if len(s) >= 4 and s[:4].isdigit() else int(s)
    except (TypeError, ValueError):
        return None


def is_video(path: Any) -> bool:
    return ext_of(path) in VIDEO_EXTS


def is_sample(name: Any, size_bytes: Any) -> bool:
    """A 'sample'-tagged file that's also small (or of unknown size) is a sample."""
    if not _SAMPLE.search(basename_of(name)):
        return False
    try:
        sz = int(size_bytes or 0)
    except (TypeError, ValueError):
        sz = 0
    return sz == 0 or sz < _SAMPLE_MAX_BYTES


def quality_score(parsed: Any) -> int:
    """A self-contained quality score (resolution dominates, source breaks ties) used
    only for the local upgrade comparison. Higher = better."""
    parsed = parsed if isinstance(parsed, dict) else {}
    return resolution_rank(parsed.get("resolution")) * 10 + _SRC_RANK.get(parsed.get("source"), 0)


def _scope_of(dl: dict) -> str:
    """The import scope from the search context, falling back to the download kind.
    Only 'movie', 'episode', and client-backed 'youtube' rows are placeable; packs are gated out upstream."""
    ctx = _search_ctx(dl)
    sc = str(ctx.get("scope") or "").lower()
    if sc in ("movie", "episode", "season", "series"):
        return sc
    k = str(dl.get("kind") or "").lower()
    if k == "movie":
        return "movie"
    if k in ("show", "tv", "episode"):
        return "episode"
    if k == "youtube":
        return "youtube"
    return k or "movie"


def _search_ctx(dl: dict) -> dict:
    try:
        ctx = json.loads((dl or {}).get("search_ctx") or "{}")
        return ctx if isinstance(ctx, dict) else {}
    except (ValueError, TypeError):
        return {}


def _ctx(dl: dict) -> dict:
    sc = _search_ctx(dl)
    return {
        "title": sc.get("title") or (dl or {}).get("title") or "",
        "year": sc.get("year") if sc.get("year") is not None else (dl or {}).get("year"),
        "season": sc.get("season"),
        "episode": sc.get("episode"),
        "episode_title": sc.get("episode_title"),
        "air_date": sc.get("air_date"),
        "channel": sc.get("channel"),
        "video_title": sc.get("video_title"),
        "published_at": sc.get("published_at"),
        "youtube_id": sc.get("youtube_id"),
        "picked_by_user": bool(sc.get("picked_by_user")),
        # the scene (TVDB) numbering, when it differs (core/video/numbering.py)
        "alt_season": sc.get("alt_season"),
        "alt_episode": sc.get("alt_episode"),
        "alt_exclusive": sc.get("alt_exclusive"),
    }


def _user_replace_policy(dl: dict) -> bool:
    """True when the row came from a direct user click rather than the background drain.

    This is deliberately narrower than forced manual import: the normal sanity gates
    still protect the library, but valid equal-quality replacements are allowed so a
    corrupt copy can be recovered without pretending the new file is an upgrade.
    """
    ctx = _search_ctx(dl)
    return str(ctx.get("import_policy") or "").lower() == "user_replace"


def title_locked(db, dl: dict) -> bool:
    """the download's title is padlocked in the library (reviewed and locked:
    automation leaves its files alone)"""
    try:
        kind = "movie" if _scope_of(dl) == "movie" else "show"
        item = int(str((dl or {}).get("media_id") or "").strip())
        if str((dl or {}).get("media_source") or "tmdb") == "library":
            return bool(db.is_hands_off(kind, item))
        return item in db.hands_off_tmdb_ids()[kind]
    except Exception:   # noqa: BLE001 - no id or no answer means not locked
        return False


def _unique_dest(dest: dict, names: list[str]) -> dict:
    existing = {str(n).casefold() for n in (names or [])}
    filename = str(dest.get("filename") or "")
    if filename.casefold() not in existing:
        return dest
    stem, ext = os.path.splitext(filename)
    for n in range(2, 1000):
        candidate = f"{stem} ({n}){ext}"
        if candidate.casefold() not in existing:
            return {**dest, "filename": candidate,
                    "path": os.path.join(dest["dir"], candidate)}
    suffix = uuid.uuid4().hex[:8]
    candidate = f"{stem} ({suffix}){ext}"
    return {**dest, "filename": candidate, "path": os.path.join(dest["dir"], candidate)}


def _adopt_existing_case(dest: dict, root: str, list_dir: Callable) -> dict:
    """Use a folder that already exists under ``root`` when it differs from the
    rendered one only by letter case. Linux filesystems are case-sensitive, so a
    grab titled 'YAGA' would otherwise start a second show folder beside an
    existing 'Yaga'. Walks each folder below the root: an exact name is kept;
    otherwise the ONE existing folder whose name matches case-insensitively is
    used. No match, two or more, or a candidate that lists nothing (a file, or an
    empty folder) keeps the rendered name. The filename is never changed."""
    root = str(root or "")
    d = str(dest.get("dir") or "")
    if not root or not d:
        return dest
    try:
        rel = os.path.relpath(d, root)
    except ValueError:
        return dest
    if rel == "." or rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return dest
    cur = root
    changed = False
    for seg in rel.split(os.sep):
        try:
            names = [str(n) for n in (list_dir(cur) or [])]
        except Exception:   # noqa: BLE001 - adoption is best-effort
            names = []
        if seg not in names:
            want = seg.casefold()
            hits = [n for n in names if n.casefold() == want]
            if len(hits) == 1:
                cand = os.path.join(cur, hits[0])
                try:
                    usable = bool(list(list_dir(cand) or []))
                except Exception:   # noqa: BLE001
                    usable = False
                if usable:
                    seg = hits[0]
                    changed = True
        cur = os.path.join(cur, seg)
    if not changed:
        return dest
    filename = str(dest.get("filename") or "")
    return {**dest, "dir": cur, "path": os.path.join(cur, filename)}


def _reject(reason: str, bad_release: bool = False) -> dict:
    """``bad_release=True`` marks rejects where the FILE ITSELF is junk (sample /
    corrupt / fake / not a video) — the monitor auto-blocklists those releases so
    the next search never re-picks them. Context rejects (pack, wrong episode,
    not-an-upgrade, already owned) stay untagged: the release is fine."""
    return {"action": "reject", "reason": reason, "manual": True, "bad_release": bad_release}


def _names_this_episode(text: Any, ctx: dict, episode_titles: Callable[[], list]) -> bool:
    """true when a name that isn't the show's is still the wanted episode: it
    names no show ('S05E01 - Step Mother.mkv'), or it is the episode's own
    title beside the number (#3206). another number is never this episode."""
    from core.video.numbering import ctx_alt
    from core.video.release_parse import names_episode, starts_with_number
    p = parse_release(text)
    if p.get("season") is not None:
        first, last = p.get("episode"), p.get("episode_end") or p.get("episode")
        if first is None:
            return False
        alt = ctx_alt(ctx)
        wanted = [(ctx.get("season"), ctx.get("episode"))] + ([alt[:2]] if alt else [])
        if not any(s == p["season"] and e is not None and first <= e <= last for s, e in wanted):
            return False
        if starts_with_number(text):
            return True
    return names_episode(text, episode_titles())


def _span(parsed: dict, ctx: dict) -> tuple:
    """(first, last) episode a file is named by. a double carries both, the
    row behind it only one of them. when the release is numbered by the
    scene's order, both are moved over to the library's numbers."""
    from core.video.numbering import ctx_alt
    season, ep = ctx.get("season"), ctx.get("episode")
    first, last = parsed.get("episode"), parsed.get("episode_end")
    if first is None or not last or ep is None:
        return ep, None
    alt = ctx_alt(ctx)
    own = parsed.get("season") == season and first <= ep <= last
    if alt and parsed.get("season") == alt[0] and first <= alt[1] <= last and (len(alt) > 2 or not own):
        off = ep - alt[1]
        return (first + off, last + off) if first + off > 0 else (ep, None)
    return (first, last) if parsed.get("season") == season else (ep, None)


def _names_other_title(dl: dict, name: str, probe: dict | None, want_titles: Any,
                       episode_titles: Any = None) -> str | None:
    """the title a download names when it is not the one wanted, or None.

    the search gate checks the release name, but a grab can get past it (a
    hand pick, an alias that once folded wrong) and then The.100.S01E01 was
    filed as 100 Days of Deception. so the import checks again: the release
    name, the file's own name and the title tag inside the file. a file name
    or tag only counts when it carries SxxExx or a year beside the title, so
    'ep01.mkv' or a tag of 'Pilot' never refuse a good file. an episode may
    also go by its own title (_names_this_episode); ``episode_titles`` are its
    names, or a callable for them, asked only when nothing else matched."""
    titles = want_titles
    if not titles:
        titles = _search_ctx(dl).get("titles")
    if not titles:
        return None
    from core.video.release_parse import extract_title, title_region_year, titles_match
    ctx = _ctx(dl)
    year = ctx.get("year")

    def own_names() -> list:
        more = episode_titles() if callable(episode_titles) else episode_titles
        return [t for t in [ctx.get("episode_title"), *(more or [])] if t]

    names = [dl.get("release_title")]
    for extra in (name, (probe or {}).get("container_title")):
        p = parse_release(extra) if extra else {}
        if p.get("season") is not None or title_region_year(extra):
            names.append(extra)
    for n in names:
        if n and not titles_match(n, titles, year):
            if _scope_of(dl) == "episode" and _names_this_episode(n, ctx, own_names):
                continue
            return extract_title(n) or str(n)
    return None


def _existing_match(scope: str, dest_dir: str, ctx: dict, list_dir: Callable) -> str | None:
    """The basename of a file ALREADY in the destination folder that represents this
    same item (any video for a movie; a matching SxxExx for an episode), or None.
    ``list_dir(dir)`` yields basenames; a missing dir yields nothing."""
    try:
        names = [str(n) for n in (list_dir(dest_dir) or [])]
    except Exception:   # noqa: BLE001 - a missing/denied dir simply means "nothing there"
        return None
    vids = [n for n in names if ext_of(n) in VIDEO_EXTS and not is_sample(n, None)]
    if scope == "movie":
        return max(vids, key=len) if vids else None
    if scope == "episode":
        try:
            ws, we = int(ctx.get("season")), int(ctx.get("episode"))
        except (TypeError, ValueError):
            return None
        for n in vids:
            # span-aware (P8): an existing 'S01E01-E02' file already covers E02
            p = parse_release(n)
            if p.get("season") == ws and p.get("episode") is not None and not p.get("dash_episode") \
                    and p["episode"] <= we <= (p.get("episode_end") or p["episode"]):
                return n
        return None
    return None


def _fallback_ids(dl: dict, override: dict, force: bool) -> dict:
    """Ids for the naming template when the caller resolved none: only a TMDB
    id we can be sure of. A download's ``media_id`` is a TMDB id only when it
    was grabbed from TMDB (a library re-grab carries SoulSync's own row id),
    and a manual placement's ``media_id`` is the picked result's TMDB id."""
    mid = override.get("media_id") if force else dl.get("media_id")
    src = "tmdb" if force else str(dl.get("media_source") or "").lower()
    return {"tmdb_id": mid} if (mid and src == "tmdb") else {}


def _absolute(absolute_of, scope, season, episode):
    """an episode's absolute number for $absolute, or None. never raises: a
    number is a naming nicety, never a reason to fail an import."""
    if scope != "episode" or absolute_of is None or season is None or episode is None:
        return None
    try:
        return absolute_of(season, episode)
    except Exception:   # noqa: BLE001 - see above
        return None


def _naming_year(ctx_year, ids):
    """The year the template names a title by: the grab's own, else the one
    resolved for the title (``ids['year']``). Empty values count as missing."""
    if ctx_year not in (None, ""):
        return ctx_year
    return (ids or {}).get("year")


def plan_import(dl: dict, src_path: str, *, list_dir: Callable, probe: dict | None = None,
                settings: dict | None = None, force: bool = False,
                override: dict | None = None, library_dir: str | None = None,
                expected_duration_sec: float | None = None,
                ids: dict | None = None, series_name: str | None = None,
                locked: bool = False,
                absolute_of: Callable[[Any, Any], Any] | None = None,
                series_type: str | None = None,
                want_titles: Any = None,
                episode_titles: Any = None,
                language_profile: dict | None = None,
                subtitle_fetch_languages: Any = ()) -> dict:
    """Decide what to do with a finished download. Returns one of:

      {"action": "import",  "dest": {...}, "quality_label": str}
      {"action": "upgrade", "dest": {...}, "replace_path": str, "quality_label": str}
      {"action": "reject",  "reason": str, "manual": True}

    Pure: all directory reads go through ``list_dir`` (injected). ``probe`` is the
    ffprobe ``mediainfo`` result (or None when ffprobe is unavailable) — when present
    we trust the FILE's real resolution over the scene name and reject corrupt /
    too-short junk. ``settings`` are the user's organisation settings (naming templates
    + replace policy); None = defaults. ``expected_duration_sec`` is the item's known
    runtime (TMDB, resolved by the caller): a probed file running far shorter is a
    truncated download or the wrong file entirely, and is rejected. ``ids`` are
    the title's {tmdb_id, imdb_id, tvdb_id} for the $tmdbid/$imdbid/$tvdbid
    tokens (an episode's are its show's); None = only a TMDB id we're sure of.
    ``series_name`` is what $series renders as for a show the library does not
    own yet, when its plain title's folder is already another show's
    (core.video.show_folder, #2052); None = the title. ``absolute_of(season,
    episode)`` gives an episode's absolute number for $absolute (None when
    it isn't known); None = $absolute renders empty. ``series_type`` is the
    show's routing type: 'anime' names the episode by the anime episode
    template when one is set. ``want_titles`` are every name the title goes
    by (its own, TMDB's aliases, yours); None = the search context's list.
    a release or file that names a different show is refused.
    ``episode_titles`` are the names the episode itself goes by, or a callable
    for them: a title tag often holds the episode's title (#3206).

    MANUAL placement: ``force=True`` with an ``override`` ({scope, title, year, season,
    episode, episode_title, target_dir, media_id}) trusts the user's chosen identity —
    it skips the auto sanity-gates (sample / wrong-episode / pack / not-an-upgrade) and
    files the file exactly where they said, replacing any worse copy. ffprobe is still
    used for the true resolution, but never to reject."""
    dl = dl or {}
    settings = organization.for_series_type(organization.normalize(settings), series_type)
    override = override or {}
    scope = str(override.get("scope") or _scope_of(dl)).lower() if force else _scope_of(dl)
    name = basename_of(src_path)
    ext = ext_of(src_path)
    parsed = parse_release(dl.get("release_title") or name)
    ctx = _ctx(dl)
    if force:   # the user told us what it is — let their identity win
        for k in ("title", "year", "season", "episode", "episode_title"):
            if override.get(k) is not None:
                ctx[k] = override.get(k)
        if override.get("season") is not None or override.get("episode") is not None:
            # a hand-picked episode: the stored scene numbering was for another one
            ctx["alt_season"] = ctx["alt_episode"] = None

    if not is_video(src_path):   # can't place a non-video, even on a forced import
        return _reject("Not a video file (%s)" % (ext or "no extension"), bad_release=True)
    if not force:
        if is_sample(name, dl.get("size_bytes")):
            return _reject("Looks like a sample, not the feature", bad_release=True)
        if scope not in ("movie", "episode", "youtube"):
            return _reject("Season/complete packs need manual import")
        if scope in ("movie", "episode") and not ctx.get("picked_by_user"):
            other = _names_other_title(dl, name, probe, want_titles, episode_titles)
            if other:
                return _reject("This is %s, not %s" % (other, ctx.get("title") or "this title"),
                               bad_release=True)
        if scope == "episode":
            if ctx.get("season") is None or ctx.get("episode") is None:
                return _reject("Missing season/episode info")
            # If the release name itself names a DIFFERENT episode, don't mis-file it.
            # A multi-episode file (S01E01E02, P8) counts as a match for any episode
            # it spans; a date-named daily file matches on the episode's air date.
            # 'S2 - 17' can count from the show's first episode, or by the pack's
            # own order: whoever chose it for this episode knew better.
            if parsed.get("episode") is not None and not parsed.get("dash_episode"):
                span_end = parsed.get("episode_end") or parsed.get("episode")
                season_ok = (parsed.get("season") is None
                             or parsed.get("season") == ctx.get("season"))
                numbering_ok = (season_ok
                                and parsed.get("episode") <= ctx.get("episode") <= span_end)
                from core.video.numbering import ctx_alt
                alt = ctx_alt(ctx)
                alt_season_ok = bool(alt and (parsed.get("season") is None
                                              or parsed.get("season") == alt[0]))
                alt_ok = bool(alt_season_ok
                              and parsed.get("episode") <= alt[1] <= span_end)
                if alt and len(alt) > 2 and alt[2]:
                    # the wished number is another episode in the scene's
                    # numbering: only the scene number is this one
                    numbering_ok = alt_ok
                elif not numbering_ok:
                    # named by the scene's (TVDB) numbering for this episode:
                    # still this episode, filed under the number it was wished as
                    numbering_ok = alt_ok
                date_ok = bool(ctx.get("air_date")
                               and parsed.get("air_date") == ctx.get("air_date"))
                if not numbering_ok and not date_ok:
                    return _reject("Release is S%02dE%02d, not the episode requested"
                                   % (parsed.get("season") or 0, parsed.get("episode") or 0))
                # Show-identity gate (the "Dark Matter" case): two shows can share a
                # name AND an SxxExx. When the numbering matched but the release name
                # carries a year that disagrees with the wanted show's year, it's the
                # wrong show — reject rather than mis-file it. Skipped when the match
                # came via air date (the year token there is the air date, and the
                # date itself is the stronger identity).
                if numbering_ok:
                    from core.video.quality_eval import tv_year_mismatch
                    from core.video.release_parse import title_region_year
                    want_year = _as_int(ctx.get("year"))
                    rel_year = title_region_year(parsed.get("title"))
                    if tv_year_mismatch(rel_year, want_year,
                                        want_title=want_titles or ctx.get("title")):
                        return _reject("Release is from %s, not %s (%s)"
                                       % (rel_year, ctx.get("title") or "this show", want_year))
    else:
        if scope not in ("movie", "episode", "youtube"):
            return _reject("Pick a movie, an episode, or a YouTube video to place this file")
        if scope == "episode" and (ctx.get("season") is None or ctx.get("episode") is None):
            return _reject("Pick a season and episode to place this file")

    # ffprobe verification — best-effort; on a forced placement we use the real
    # resolution but never reject on it (the user has decided).
    if probe is not None:
        if not force:
            if not probe.get("ok"):
                return _reject("No readable video stream — corrupt or fake file", bad_release=True)
            dur = probe.get("duration_sec") or 0
            floor = _RUNTIME_FLOOR.get(scope)
            if floor and 0 < dur < floor:
                return _reject("Runtime is only %d min — looks like a sample/clip, not the %s"
                               % (int(dur // 60), scope), bad_release=True)
            # #2556: the profile's language check, off the file's own tracks.
            # a miss isn't filed: blocklisted, the wish stays, the file waits
            # on the Import page
            if language_profile:
                from core.video.language_check import check as language_check
                from core.video.language_check import sidecar_languages
                try:
                    beside = list_dir(os.path.dirname(src_path)) or []
                except Exception:   # noqa: BLE001 - no listing: no sidecars
                    beside = []
                ok, why, _outcome = language_check(
                    language_profile, probe,
                    sidecars=sidecar_languages(src_path, [str(n) for n in beside]),
                    fetch_languages=subtitle_fetch_languages or ())
                if not ok:
                    return _reject(why, bad_release=True)
        # Trust the FILE over the (often lying) scene name: real resolution always,
        # real codec only when the name didn't carry one.
        parsed = dict(parsed)
        if probe.get("resolution"):
            parsed["resolution"] = probe["resolution"]
        if probe.get("aspect"):
            parsed["aspect"] = probe["aspect"]
        if probe.get("video_codec") and not parsed.get("codec"):
            parsed["codec"] = probe["video_codec"]

    # Duration-vs-expected. TV runtime metadata cannot be trusted to reject a file:
    # a new episode carries a placeholder (Name That Tune S06E02 listed at 159 min,
    # title "TBA"), a slot-length runtime gets stored for one episode (Halloween
    # Baking Championship S12E04 at 85 min for a 43 min show), and specials are
    # whatever length they are. Every one of those failed a perfectly good file,
    # over and over. So episodes do what Sonarr does: the expected runtime only
    # picks a SAMPLE threshold (a 10 min floor for an hour show, not "65% of 85").
    # Movies keep a check, because a film's runtime is reliable, but only for a
    # file under half of it: a truncated download or the wrong file, never a cut.
    # Soulseek truncations are caught by the advertised-size check either way.
    # Unknown expected runtime: the absolute floor above has already run.
    if probe is not None and not force and expected_duration_sec:
        actual = probe.get("duration_sec") or 0
        if probe.get("ok") and actual > 0:
            want = float(expected_duration_sec)
            if scope == "episode":
                limit = _episode_sample_limit(want)
                if actual < limit:
                    return _reject("Runtime is only %d min — looks like a sample/clip, not the episode"
                                   % int(actual // 60), bad_release=True)
            elif scope == "movie" and want > 0 and actual < 0.5 * want:
                return _reject("Runs %d of %d min — truncated download or the wrong file"
                               % (int(actual // 60), int(want // 60)))

    root = (override.get("target_dir") if force else None) or dl.get("target_dir") or ""
    if not root:
        return _reject("No library folder configured for this type")

    media_id = override.get("media_id") if force else dl.get("media_id")
    if ids is None:
        ids = _fallback_ids(dl, override, force)
    quality = quality_full(parsed)
    # A multi-episode file is NAMED by its full span (S01E01-E02, the Sonarr/Plex
    # convention) even though the download row's identity is one episode of it.
    ep, ep_end = _span(parsed, ctx) if scope == "episode" else (ctx.get("episode"), None)
    if scope == "youtube":
        fields = {
            "channel": ctx.get("channel") or ctx.get("title") or dl.get("title"),
            "title": ctx.get("video_title") or ctx.get("title") or dl.get("title"),
            "published_at": ctx.get("published_at") or ctx.get("air_date") or dl.get("year"),
            "date": ctx.get("published_at") or ctx.get("air_date") or dl.get("year"),
            "youtube_id": ctx.get("youtube_id") or media_id,
        }
    else:
        fields = {
            # the grab's own year wins; a show not in the library yet and a
            # repair grab carry none, so the title's year is used to NAME it
            "title": ctx.get("title"), "year": _naming_year(ctx.get("year"), ids),
            "series": (series_name if (series_name and not force and not library_dir)
                       else ctx.get("title")),
            "season": ctx.get("season"),
            "episode": ep, "episode_end": ep_end, "episode_title": ctx.get("episode_title"),
            "air_date": ctx.get("air_date"),
            "absolute": _absolute(absolute_of, scope, ctx.get("season"), ep),
            "absolute_end": _absolute(absolute_of, scope, ctx.get("season"), ep_end),
            "quality": quality, "resolution": parsed.get("resolution"),
            "source": parsed.get("source"), "codec": parsed.get("codec"),
            "audio_languages": (probe or {}).get("audio_languages"),
            "subtitle_languages": (probe or {}).get("subtitle_languages"),
            "tmdbid": ids.get("tmdb_id"), "imdbid": ids.get("imdb_id"),
            "tvdbid": ids.get("tvdb_id") if scope == "episode" else None,
        }
    dest = organization.render_path(scope, root, fields, settings, ext)
    # The library already owns this item at a REAL, resolved location
    # (``library_dir`` — the server-stored path re-rooted by the video path
    # resolver): upgrades must land beside/replace THAT copy, not fork a
    # second one in the template location. Templated filename kept; a forced
    # manual placement still goes exactly where the user pointed.
    if library_dir and not force:
        dest = {"dir": library_dir, "filename": dest["filename"],
                "path": os.path.join(library_dir, dest["filename"])}
    elif not force:
        # not owned yet: a folder that exists already under another letter
        # case is the same title, so it gets this file instead of a twin folder
        dest = _adopt_existing_case(dest, root, list_dir)
    # Where poster.jpg goes: the movie folder, or the SHOW root for an episode
    # (parent of the Season folder) — so it isn't dropped per-season.
    artwork_dir = dest["dir"] if scope in ("movie", "youtube") else os.path.dirname(dest["dir"])

    existing_names = []
    try:
        existing_names = [str(n) for n in (list_dir(dest["dir"]) or [])]
    except Exception:   # noqa: BLE001 - collision avoidance is best-effort
        existing_names = []
    if scope == "youtube":
        want = str(dest.get("filename") or "").casefold()
        existing = next((n for n in existing_names
                         if ext_of(n) in VIDEO_EXTS and str(n).casefold() == want), None)
    else:
        existing = _existing_match(scope, dest["dir"], ctx, lambda _d: existing_names)
    if existing:
        # A forced placement replaces whatever's there (the user chose to put it here).
        if force:
            return {"action": "upgrade", "dest": dest, "quality_label": quality,
                    "replace_path": os.path.join(dest["dir"], existing), "artwork_dir": artwork_dir}
        new_score = quality_score(parsed)
        old_score = quality_score(parse_release(existing))
        if _user_replace_policy(dl):
            if new_score >= old_score:
                return {"action": "upgrade", "dest": dest, "quality_label": quality,
                        "replace_path": os.path.join(dest["dir"], existing), "artwork_dir": artwork_dir}
            return {"action": "import", "dest": _unique_dest(dest, existing_names),
                    "quality_label": quality, "artwork_dir": artwork_dir,
                    "kept_existing": os.path.join(dest["dir"], existing)}
        # Idempotent re-import: the file already sits at the EXACT path we'd write. This is
        # the crash-recovery case - an import that finished the copy but died before the row
        # flipped to 'completed' (e.g. a restart), so the monitor re-drives it. The goal (this
        # item in the library, here) is already met -> report it done instead of the misleading
        # "not an upgrade" failure that would otherwise leave a landed download looking failed.
        if existing == dest["filename"]:
            return {"action": "already_placed", "dest": dest, "quality_label": quality,
                    "artwork_dir": artwork_dir}
        if not settings.get("replace_existing", True):
            return _reject("Already in the library (%s) - replace is turned off" % existing)
        if locked:
            # the padlock: only a replace the user asked for (forced, or their
            # own grab above) takes the copy a locked title has
            return _reject("This title is locked, so the copy it has (%s) is kept" % existing)
        if new_score > old_score:
            return {"action": "upgrade", "dest": dest, "quality_label": quality,
                    "replace_path": os.path.join(dest["dir"], existing), "artwork_dir": artwork_dir}
        return _reject("Not an upgrade over the copy already in the library (%s)" % existing)

    return {"action": "import", "dest": _unique_dest(dest, existing_names),
            "quality_label": quality, "artwork_dir": artwork_dir}


def plan_subs(src_path: str, dest_path: str, list_dir: Callable) -> list:
    """Sibling subtitle files to carry alongside the video, renamed to match the
    destination stem (preserving any language suffix, e.g. '.en.srt'). Returns a list
    of (src_abs, dest_abs) pairs. ``list_dir`` lists the SOURCE directory."""
    src_dir = os.path.dirname(src_path) or "."
    v_stem = os.path.splitext(basename_of(src_path))[0]
    d_stem = os.path.splitext(basename_of(dest_path))[0]
    d_dir = os.path.dirname(dest_path)
    out = []
    try:
        names = [str(n) for n in (list_dir(src_dir) or [])]
    except Exception:   # noqa: BLE001
        return out
    for n in names:
        if ext_of(n) not in SUB_EXTS:
            continue
        stem, ext = os.path.splitext(n)
        if stem == v_stem:
            extra = ""                                  # movie.srt → <dest>.srt
        elif stem.startswith(v_stem + "."):
            extra = stem[len(v_stem):]                  # movie.en.srt → <dest>.en.srt
        else:
            continue
        out.append((os.path.join(src_dir, n), os.path.join(d_dir, d_stem + extra + ext)))
    return out


def run_import(dl: dict, src_path: str, *, fs: Any, prober: Callable | None = None,
               settings: dict | None = None, force: bool = False,
               override: dict | None = None, library_dir: str | None = None,
               recycle: Callable | None = None,
               expected_duration_sec: float | None = None,
               plan: dict | None = None, ids: dict | None = None,
               series_name: str | None = None, locked: bool = False,
               absolute_of: Callable[[Any, Any], Any] | None = None,
               series_type: str | None = None) -> dict:
    """Execute the import and return a DB patch dict for the download row.

    ``fs`` is an injected facade with: ``list_dir(dir)->iterable[name]``,
    ``makedirs(dir)``, ``copy(src, dst)``, ``move(src, dst)``, ``remove(path)``.
    ``prober(path)->mediainfo`` is an optional ffprobe hook (None = skip verification).
    ``recycle(path)`` (optional) replaces the upgrade-delete of the old library
    copy with a move-to-trash (core.video.recycle.discarder); None = hard remove.
    ``settings`` are the user's organisation settings (transfer mode, subtitle carry);
    None = defaults. ``force``/``override`` drive a MANUAL placement (see ``plan_import``).
    ``expected_duration_sec`` is the item's known runtime for the duration check.
    ``plan`` is a pre-computed ``plan_import`` result — when given, the internal
    planning (and probing) is skipped. The caller may have persisted the plan's
    destination BEFORE the file moves, so a crash mid-import stays recoverable.
    A reject becomes an ``import_failed`` row with ``dest_path`` pointing at the file's
    current (unplaced) location so the Import page can resolve it; a success becomes a
    ``completed`` row with ``dest_path`` set to its final home.

    The download copy is NOT reclaimed here. On success in copy mode the patch carries
    a transient ``_cleanup_source`` (stripped by update_video_download like the other
    underscore keys); the caller removes it AFTER the row is persisted. Deleting before
    the persist meant a restart in between left a correctly-placed library file with a
    stuck 'importing' row that aged into a misleading 'failed'."""
    settings = organization.normalize(settings)
    if plan is None:
        probe_info = None
        if prober is not None:
            try:
                probe_info = prober(src_path)
            except Exception:   # noqa: BLE001 - a probe crash must not block the import
                probe_info = None
        plan = plan_import(dl, src_path, list_dir=fs.list_dir, probe=probe_info,
                           settings=settings, force=force, override=override,
                           library_dir=library_dir, expected_duration_sec=expected_duration_sec,
                           ids=ids, series_name=series_name, locked=locked,
                           absolute_of=absolute_of, series_type=series_type)
    if plan["action"] == "reject":
        # Leave the file where it is; remember WHERE so manual import can find it.
        # _bad_release is transient (stripped by update_video_download): it tells
        # the monitor to blocklist this exact release so it's never re-picked.
        return {"status": "import_failed", "progress": 100.0, "error": plan["reason"],
                "dest_path": src_path, "_bad_release": bool(plan.get("bad_release"))}

    if plan["action"] == "already_placed":
        # The file is already at its destination (a re-driven, crash-interrupted import) —
        # nothing to copy, and it's not an upgrade. Report completed at the placed path so a
        # download whose file genuinely landed stops showing as in-progress / failed.
        return {"status": "completed", "progress": 100.0, "dest_path": plan["dest"]["path"],
                "quality_label": plan.get("quality_label") or dl.get("quality_label")}

    dest = plan["dest"]
    # a torrent is never moved, whatever the setting: the client is still
    # seeding that file, and taking it away broke the torrent (missing files,
    # re-download) and left the seeding cleanup deleting nothing. radarr does
    # the same: torrents are copied while they seed.
    is_torrent = str(dl.get("source") or "").lower() == "torrent"
    # a manual import from a title's page (#2793) says how the file goes in:
    # "keep" leaves the original where it is (a hardlink where the disk allows,
    # else a copy), "move" moves it. no choice: the setting, as for a download
    transfer = _manual_transfer(dl)
    keep_source = is_torrent or transfer == "keep"
    move_mode = (transfer == "move" or settings.get("transfer_mode") == "move") and not keep_source
    try:
        fs.makedirs(dest["dir"])
        replace_path = plan.get("replace_path")
        same_replace = bool(replace_path) and os.path.normcase(os.path.abspath(replace_path)) == \
            os.path.normcase(os.path.abspath(dest["path"]))
        if same_replace:
            try:
                (recycle or fs.remove)(replace_path)
            except Exception:   # noqa: BLE001 - a failed pre-recycle falls through to copy error/manual import
                pass
        linked = False
        link_info = None
        if move_mode:
            fs.move(src_path, dest["path"])
        elif keep_source and (transfer == "keep" or settings.get("torrent_hardlinks", True)) \
                and hasattr(fs, "link"):
            # the library and the seeding torrent share one file on disk
            # (radarr's hardlinks). safe because nothing writes into a library
            # video in place: renames and moves keep the link. a link can't
            # cross mounts (two docker volumes on one disk too) or every share:
            # then it's a copy, and that is said where the user sees it (#2763)
            link_error = None
            try:
                fs.link(src_path, dest["path"])
                linked = True
            except OSError as e:
                link_error = e
                fs.copy(src_path, dest["path"])
            # after the link or the copy, never inside its try: a failure
            # here must not turn a made link into a copy over it
            try:
                link_info = hardlinks.note_result(src_path, dest["path"], linked, link_error)
            except Exception:   # noqa: BLE001 - a status line, never the import
                logger.debug("video import: couldn't note the hardlink result", exc_info=True)
        else:
            fs.copy(src_path, dest["path"])
        if settings.get("carry_subtitles", True):
            for sub_src, sub_dst in plan_subs(src_path, dest["path"], fs.list_dir):
                try:
                    fs.copy(sub_src, sub_dst)
                except Exception:   # noqa: BLE001 - a subtitle that won't copy isn't fatal
                    pass
        if plan["action"] == "upgrade" and plan.get("replace_path") and not same_replace:
            try:
                (recycle or fs.remove)(plan["replace_path"])
            except Exception:   # noqa: BLE001 - failing to delete the old file isn't fatal
                pass
    except Exception as e:   # noqa: BLE001 - any copy/mkdir failure → manual import
        return {"status": "import_failed", "progress": 100.0, "error": "Import failed: " + str(e),
                "dest_path": src_path}

    if linked:
        logger.info("video import: hardlinked %s into the library (the torrent seeds the same file)",
                    os.path.basename(str(dest["path"])))
    patch = {"status": "completed", "progress": 100.0, "dest_path": dest["path"],
             # how the file went in, for the download row (#2763)
             "import_note": _transfer_note(move_mode, keep_source, linked, link_info, settings,
                                           kept=transfer == "keep"),
             # transient: the organizer keeps the link outcome for the settings row
             "_hardlink": link_info if is_torrent else None,
             "quality_label": plan.get("quality_label") or dl.get("quality_label"),
             # transient (underscore = stripped by update_video_download): lets the
             # monitor fire the 'Quality Upgrade Landed' event trigger
             "_upgraded": plan["action"] == "upgrade",
             # transient too: the copy an upgrade replaced, so the library drops
             # its file row as the new one is written (core/video/library_ingest.py)
             "_replaced": plan.get("replace_path") if plan["action"] == "upgrade" else None}
    # Copy mode reclaims the download copy UNLESS it's a torrent (keep seeding);
    # move mode already relocated it. Deferred: the caller removes the source only
    # AFTER the completed row is persisted (see docstring).
    if not move_mode and not keep_source:
        patch["_cleanup_source"] = src_path
    return patch


def _manual_transfer(dl: dict) -> str | None:
    """"keep" or "move" when a manual import (#2793) chose, else None"""
    ctx = dl.get("search_ctx")
    if not isinstance(ctx, dict):
        try:
            ctx = json.loads(ctx or "{}")
        except (TypeError, ValueError):
            return None
    value = str((ctx or {}).get("transfer") or "").lower() if isinstance(ctx, dict) else ""
    return value if value in ("keep", "move") else None


def _transfer_note(move_mode: bool, is_torrent: bool, linked: bool, link_info: dict | None,
                   settings: dict, *, kept: bool = False) -> str:
    """the download row's note on how the file went into the library (#2763)"""
    if move_mode:
        return hardlinks.transfer_note("move", "Moved into the library.")
    if kept:
        return hardlinks.transfer_note(
            "hardlink" if linked else "copy",
            "Hardlinked: the original stays where it was." if linked
            else "Copied: the original stays where it was.")
    if linked:
        return hardlinks.transfer_note("hardlink", (link_info or {}).get("message") or
                                       "Hardlinked: one file on disk under two names.")
    if is_torrent:
        if link_info:
            return hardlinks.transfer_note("copy", "Copied. " + (link_info.get("message") or ""))
        return hardlinks.transfer_note(
            "copy", "Copied: the torrent keeps seeding its own copy"
            + (" (hardlinks are off in Settings)." if not settings.get("torrent_hardlinks", True) else "."))
    return hardlinks.transfer_note("copy", "Copied into the library, then the download copy is removed.")


_UMASK_LOCK = threading.Lock()


def _current_umask() -> int:
    """Read the process umask without racing other threads on Linux."""
    try:
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("Umask:"):
                    return int(line.split(":", 1)[1].strip(), 8)
    except OSError:
        pass
    with _UMASK_LOCK:
        umask = os.umask(0o022)
        os.umask(umask)
        return umask


def ensure_accessible_mode(path: str) -> None:
    """Repair broken file permissions (such as mode 000 from a torrent client or
    archive extractor) using the process's active UMASK so SoulSync and media
    servers can always read imported files. Best-effort on SMB/NFS shares."""
    if os.name == "nt":
        return
    try:
        st = os.stat(path)
        if (st.st_mode & 0o600) == 0o600:
            return
        umask = _current_umask()
        want = 0o666 & ~umask
        if (want & 0o600) != 0o600:
            want |= 0o644
        os.chmod(path, want)
    except OSError as e:
        logger.debug("video import: could not adjust permissions on %s (%s)", os.path.basename(str(path)), e)


def _copy_timestamps_only(src: str, dst: str) -> None:
    """Copy atime/mtime without copying broken source permission bits like 000."""
    try:
        st = os.stat(src)
        os.utime(dst, (st.st_atime, st.st_mtime))
    except OSError as e:
        logger.info("video import: kept the copy of %s without its timestamps (%s)",
                    os.path.basename(str(dst)), e)


def atomic_verified_copy(src: str, dst: str) -> None:
    """Copy ``src`` to ``dst`` without ever exposing a partial file at the
    final name, and refuse to accept a short copy.

    The library folders are watched by Plex/Jellyfin: a bare
    ``shutil.copy2(src, final_name)`` leaves the final ``.mkv`` name as a
    growing partial file for the whole multi-GB copy (minutes over SMB), so
    the server can index/analyze a truncated file — playback then skips
    like corruption even after the copy finished — and an interrupted copy
    leaves a permanently truncated file that looks complete. Same disease
    the music side cured with ``atomic_copy_to_staging``.

    The in-flight file is ``<dest>.tmp.<random>`` in the DESTINATION
    directory (so the final ``os.replace`` is a same-filesystem atomic
    rename, and the random suffix means media servers never index it).
    The byte count is verified before the rename — a silently short copy
    (SMB hiccup that didn't raise) must never be promoted to the real name.
    """
    d = str(dst)
    tmp = os.path.join(os.path.dirname(d) or ".",
                       os.path.basename(d) + ".tmp." + uuid.uuid4().hex[:8])
    try:
        # copy bytes first, then timestamps only (never copystat mode bits: a
        # torrent download with mode 000 would stamp 000 onto the library copy).
        shutil.copyfile(src, tmp)
        _copy_timestamps_only(src, tmp)
        ensure_accessible_mode(tmp)
        src_size = os.path.getsize(src)
        tmp_size = os.path.getsize(tmp)
        if src_size != tmp_size:
            raise OSError(
                f"short copy: {tmp_size} of {src_size} bytes for {os.path.basename(d)}")
        os.replace(tmp, d)
    except BaseException:
        _drop_temp(tmp)
        raise


def atomic_hardlink(src: str, dst: str) -> None:
    """Hardlink ``src`` at ``dst``: the same file under a second name, no
    bytes copied. Linked under a temp name then renamed, so an existing copy
    at ``dst`` (an upgrade in place) is replaced in one step. Raises OSError
    when the two can't share a file (different drives, a share or file
    system without links); the caller copies instead."""
    d = str(dst)
    os.makedirs(os.path.dirname(d) or ".", exist_ok=True)
    if not os.path.lexists(d):
        # nothing to replace: link straight at the name. a link is complete
        # the moment it exists, so there's no partial file to hide, and no
        # rename: Windows refuses to rename a file another process holds open
        # (the torrent client seeding it, WinError 32), which left the temp
        # link behind beside the copy the import fell back to, the whole
        # file's size again once the torrent let go of its own copy
        os.link(str(src), d)
        try:
            ensure_accessible_mode(d)
        except OSError:
            pass
        return
    tmp = os.path.join(os.path.dirname(d) or ".",
                       os.path.basename(d) + ".tmp." + uuid.uuid4().hex[:8])
    try:
        os.link(str(src), tmp)
        ensure_accessible_mode(tmp)
        os.replace(tmp, d)
    except BaseException:
        _drop_temp(tmp)
        raise


# temp files a failed import couldn't delete (still held open by another
# process): retried by the download monitor until they go
_stuck_temps: set = set()
_stuck_lock = threading.Lock()


def _drop_temp(tmp: str) -> None:
    """delete an import's temp file, or remember it for a later try"""
    try:
        if os.path.lexists(tmp):
            os.remove(tmp)
    except OSError:
        with _stuck_lock:
            _stuck_temps.add(tmp)
        logger.info("video import: %s is in use, will remove it once it's free", os.path.basename(tmp))


def retry_stuck_temps() -> int:
    """try the temp files a failed import couldn't delete again. returns how
    many went"""
    with _stuck_lock:
        pending = list(_stuck_temps)
    gone = 0
    for tmp in pending:
        try:
            if os.path.lexists(tmp):
                os.remove(tmp)
            gone += 1
        except OSError:
            continue
        with _stuck_lock:
            _stuck_temps.discard(tmp)
    if gone:
        logger.info("video import: removed %d leftover temp file(s)", gone)
    return gone


def atomic_verified_move(src: str, dst: str) -> None:
    """Move with the same guarantees as ``atomic_verified_copy``.

    Same filesystem → one atomic ``os.replace`` (instant, nothing partial
    ever exists). Cross-device (download drive → SMB library) → verified
    copy to a temp name + atomic rename, and the source is removed only
    AFTER the destination verified — never lose the only good copy."""
    os.makedirs(os.path.dirname(str(dst)) or ".", exist_ok=True)
    try:
        os.replace(str(src), str(dst))
        ensure_accessible_mode(str(dst))
        return
    except OSError as e:
        if getattr(e, "errno", None) != errno.EXDEV:
            raise            # real error (perms/space/missing) — not cross-device
    atomic_verified_copy(src, dst)
    # the library copy is verified and in place. a download folder we may not
    # delete from (slskd owns its files) leaves the old copy behind; that is
    # not a failed import
    try:
        os.remove(str(src))
    except OSError as e:
        logger.warning("video import: placed %s but couldn't remove the download copy (%s)",
                       os.path.basename(str(dst)), e)


class _RealFS:
    """The production filesystem facade for ``run_import`` (os/shutil)."""

    @staticmethod
    def list_dir(path):
        try:
            return os.listdir(str(path or ""))
        except OSError:
            return []

    @staticmethod
    def makedirs(path):
        os.makedirs(str(path or "."), exist_ok=True)

    @staticmethod
    def copy(src, dst):
        atomic_verified_copy(src, dst)

    @staticmethod
    def move(src, dst):
        atomic_verified_move(src, dst)

    @staticmethod
    def link(src, dst):
        atomic_hardlink(src, dst)

    @staticmethod
    def save_url(url, dst):
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "SoulSync"})
        with urllib.request.urlopen(req, timeout=20) as resp, open(dst, "wb") as f:
            shutil.copyfileobj(resp, f)

    @staticmethod
    def write_text(path, content):
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    @staticmethod
    def remove(path):
        os.remove(path)


def real_fs() -> _RealFS:
    return _RealFS()


__all__ = [
    "VIDEO_EXTS", "SUB_EXTS", "ext_of", "is_video", "is_sample", "quality_score",
    "plan_import", "plan_subs", "run_import", "real_fs",
]
