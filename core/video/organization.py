"""Video library-organisation settings: naming templates + post-process toggles.

Mirrors the MUSIC side's file-organisation standard — editable ``$token`` path
templates with per-component sanitisation and dangling-separator cleanup — but for
video's movie/episode shape, plus the optional post-process behaviours the user can
turn on and off.

Settings (persisted as JSON in video.db ``video_settings['organization']``):
  - ``movie_template``      : path template for movies   (folders via '/', last = file)
  - ``episode_template``    : path template for episodes
  - ``anime_episode_template`` : path template for an anime show's episodes
                              ('' = the episode template; see for_series_type)
  - ``verify_with_ffprobe`` : probe the real file (true quality + reject junk)
  - ``replace_existing``    : upgrade-replace a worse copy already in the library
  - ``transfer_mode``       : 'copy' (reclaim source unless torrent) | 'move'
  - ``carry_subtitles``     : bring sibling .srt/.ass alongside the video
  - ``torrent_hardlinks``   : a seeding torrent's file goes into the library as a
                              hardlink (no second copy on disk), a copy when it can't

Template tokens
  Movies:   $title $titlefirst $year $quality $resolution $source $codec $edition
            $audiolangs $sublangs $tmdbid $imdbid
  Episodes: $series $season $seasonraw $episode $episodetitle $year $quality
            $resolution $source $codec $audiolangs $sublangs $tmdbid $imdbid
            $tvdbid $airdate $absolute
            (an episode's ids are its SHOW's)
  ($season/$episode are zero-padded to 2; $seasonraw is the bare number; a
  multi-episode file renders its span through $episode — 'S01E01-E02'; $airdate
  is the episode's YYYY-MM-DD air date, for daily-show naming. $absolute is
  the episode's place in the show's aired order, specials left out, padded to
  3 ('033', a span '033-034'), for anime naming beside S$seasonE$episode; empty
  while the show's episode list doesn't hold the episode. $audiolangs /
  $sublangs are the file's audio / embedded subtitle languages as 'JA+EN',
  empty when it has no language tags -- write '[$audiolangs]' and the
  brackets go with it. An id that isn't
  known renders empty, and a brace group it leaves empty -- '{imdb-}', '{}' --
  is dropped like an empty '()' or '[]'.)

Pure data + a pure renderer (no DB, no FS) so it's unit-tested in isolation. Isolated —
stdlib + sibling video ``library_paths`` only; nothing from the music side.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from core.text.colons import COLON_MODES, replace_colons
from core.video.library_paths import sanitize, source_label

DEFAULTS = {
    "version": 1,
    "movie_template": "$title ($year)/$title ($year) $quality",
    "episode_template": "$series/Season $season/$series - S$seasonE$episode - $episodetitle $quality",
    # anime shows (set by hand, or in an anime-marked library) name their
    # episodes with this one instead; empty = the episode template above
    "anime_episode_template": "",
    # YouTube channels organise as a TV show Plex/Jellyfin can index WITHOUT any
    # online agent: channel = series, season = upload YEAR, and the ytdl-sub-style
    # $sxe token (s2026e0711) in the FILENAME. Plex's Series Scanner parses that
    # structurally — the old date-only naming ("... - 2026-07-11 - ...") only works
    # for shows a metadata agent can match, and YouTube channels aren't on TVDB,
    # so those folders never indexed (the "Plex isn't picking it up" report).
    "youtube_template": "$channel/Season $year/$channel - $sxe - $title",
    # #2466: what $resolution says per resolution ({"2160p": "4K"}). empty
    # keeps the file's own, so nothing already named reads as misnamed
    "resolution_labels": {},
    # what a ':' in a title becomes (SeadogsBooty): file systems refuse it, so it
    # was always dropped ("Dexter Resurrection"). delete keeps that, so nothing
    # already named reads as misnamed after an update.
    "colon_replacement": "delete",
    "verify_with_ffprobe": True,
    "replace_existing": True,
    "transfer_mode": "copy",
    "carry_subtitles": True,
    # radarr's "use hardlinks instead of copy": a torrent keeps seeding the
    # same file the library plays, so it doesn't take the disk twice
    "torrent_hardlinks": True,
    "save_artwork": True,    # nfo + artwork sidecars on by default (cheap, local) — best-in-class
    "write_nfo": True,
    "download_subtitles": True,    # on by default for new imports: fetches from the subtitle providers (external, rate-limited)
    "subtitle_langs": "en",
    "subtitle_provider_order": '["opensubtitles"]',   # JSON list string: provider fetch chain, most-preferred first
    "subtitle_min_score": 24.0,      # candidate score gate: below this a subtitle is a miss, never downloaded
    "subtitle_hi_forced": "off",      # hearing-impaired preference: off | prefer_hi (tiebreak only, never a filter)
    "subtitle_forced": False,         # also grab a forced (foreign-parts-only) track per language, on top of the full one
    # "have it" rules (bazarr parity): embedded tracks count as present unless
    # switched off, and bitmap/ass codecs can be ignored the same way bazarr does.
    "subtitle_use_embedded": True,
    "subtitle_ignore_pgs": False,
    "subtitle_ignore_vobsub": False,
    "subtitle_ignore_ass": False,
    "subtitle_autosync": False,       # opt-in: ffsubsync downloaded subs against the video audio (worker only)
    "subtitle_worker_interval_min": 30,  # wanted-loop retry cadence (minutes)
    "subtitle_worker_batch": 10,     # max wanted rows attempted per worker cycle
    "subtitle_daily_quota": 20,      # max subtitle DOWNLOADS per provider per day (UTC)
    "subtitle_upgrade_min_delta": 15.0,  # upgrade loop: a new candidate must beat the current subtitle's history score by this much to replace it
    # Whisper local transcription (Phase 4): fully optional, off by default.
    # Nothing downloads or transcribes unless the user enables it AND downloads
    # a model via the settings UI. The *_downloaded/*_path/*_size_bytes/
    # *_downloaded_at keys are written by the model-download endpoint and
    # echoed back by the settings page (same echo pattern as
    # subtitle_provider_order) so a settings save never wipes them.
    "whisper_enabled": False,         # transcribe locally as a last resort
    "whisper_model": "small",          # tiny .. large-v3-turbo (allowlisted, see WHISPER_MODELS)
    "whisper_device": "auto",          # auto (the gpu when ctranslate2 sees one) | cpu | cuda
    # ai subtitles queue: hours a wanted language waits for a human subtitle
    # before whisper makes one, whether background jobs wait while someone
    # watches, and the cpu threads a job may use (0 = all cores but one)
    "ai_subs_wait_hours": 24,
    "ai_subs_pause_while_watching": True,
    "ai_subs_threads": 0,
    "whisper_model_downloaded": False,
    "whisper_model_path": "",
    "whisper_model_size_bytes": 0,
    "whisper_model_downloaded_at": "",
    # Recycle bin: deletes (upgrade-replaced copies, retention-cleaned YouTube
    # episodes, dismissed imports) move into an ss_recycle folder under the
    # file's library root instead of unlinking; purged after recycle_keep_days.
    "recycle_deletes": True,
    "recycle_keep_days": 7,
    "recycle_path": "",            # optional override folder; blank = auto per-library
    # YouTube downloads (ytdl-sub parity): SponsorBlock chapter handling and
    # embedded subtitles, baked into the file at download time.
    "youtube_sponsorblock": "off",     # off | mark (chapters) | remove (cut segments)
    "youtube_embed_subs": False,       # embed subs (subtitle_langs) into the container
    "min_free_disk_gb": 0,             # refuse new grabs when the target drive has less (0 = off)
    # How many recent videos following a YouTube channel backfills — and the rolling
    # "keep the last N current" net the watchlist-channels scan uses. One knob for both
    # so they stay consistent (Settings → Library). 0 = follow with no backfill (only
    # new uploads after you follow).
    "youtube_follow_count": 5,
}

_TRANSFER_MODES = ("copy", "move")

# The pre-$sxe default (see youtube_template above) — recognised and upgraded at
# render time so existing saved settings get the Plex-indexable naming too.
_LEGACY_YOUTUBE_TEMPLATE = "$channel/Season $year/$channel - $date - $title"


def default_settings() -> dict:
    d = dict(DEFAULTS)
    d["resolution_labels"] = {}
    return d


# the resolutions a label can be set for, by quality_eval's rank
RESOLUTION_KEYS = ("2160p", "1080p", "720p", "480p")
_RANK_KEY = {4: "2160p", 3: "1080p", 2: "720p", 1: "480p"}
_LABEL_JUNK = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def clean_resolution_labels(raw: Any) -> dict:
    """{key: label} for the keys above; a label can't hold a path separator
    (it would make a folder) or anything a file name can't, and is kept short"""
    out = {}
    if isinstance(raw, dict):
        for key in RESOLUTION_KEYS:
            label = _LABEL_JUNK.sub("", str(raw.get(key) or "")).strip()[:24].strip()
            if label:
                out[key] = label
    return out


def _with_resolution_label(values: dict, settings: Any) -> dict:
    """$resolution as the user labels it (#2466), the file's own otherwise"""
    labels = (settings or {}).get("resolution_labels") if isinstance(settings, dict) else None
    res = values.get("resolution")
    if not labels or not res:
        return values
    from core.video.quality_eval import resolution_rank
    label = labels.get(_RANK_KEY.get(resolution_rank(res), ""))
    return dict(values, resolution=label) if label else values


def normalize(raw: Any) -> dict:
    """Coerce stored/posted settings to a valid shape, filling gaps from the default.
    Blank templates fall back to the default; never raises."""
    d = default_settings()
    if not isinstance(raw, dict):
        return d
    for key in ("movie_template", "episode_template", "youtube_template"):
        v = raw.get(key)
        if isinstance(v, str) and v.strip():
            d[key] = v.strip()
    # unlike the others, blank is a real value here: no anime template of its own
    if isinstance(raw.get("anime_episode_template"), str):
        d["anime_episode_template"] = raw["anime_episode_template"].strip()
    if "resolution_labels" in raw:
        d["resolution_labels"] = clean_resolution_labels(raw.get("resolution_labels"))
    sb = str(raw.get("youtube_sponsorblock") or "").strip().lower()
    if sb in ("off", "mark", "remove"):
        d["youtube_sponsorblock"] = sb
    for key in ("verify_with_ffprobe", "replace_existing", "carry_subtitles", "torrent_hardlinks",
                "save_artwork", "write_nfo", "download_subtitles", "recycle_deletes",
                "youtube_embed_subs"):
        if key in raw:
            d[key] = bool(raw.get(key))
    if "recycle_keep_days" in raw:
        try:
            d["recycle_keep_days"] = max(1, min(365, int(raw.get("recycle_keep_days"))))
        except (TypeError, ValueError):
            pass
    if "subtitle_min_score" in raw:
        try:
            d["subtitle_min_score"] = max(0.0, min(200.0, float(raw.get("subtitle_min_score"))))
        except (TypeError, ValueError):
            pass
    if "subtitle_hi_forced" in raw:
        from core.video.subtitles.scoring import HI_FORCED_PREFS
        _pref = str(raw.get("subtitle_hi_forced") or "").strip().lower()
        if _pref in HI_FORCED_PREFS:
            d["subtitle_hi_forced"] = _pref
        elif _pref == "prefer_forced" and "subtitle_forced" not in raw:
            # the old "prefer forced" meant "i want forced subs" — that's the
            # also-grab-forced toggle now
            d["subtitle_forced"] = True
    for _key in ("subtitle_forced", "subtitle_use_embedded", "subtitle_ignore_pgs",
                 "subtitle_ignore_vobsub", "subtitle_ignore_ass"):
        if _key in raw:
            d[_key] = bool(raw.get(_key))
    if "subtitle_autosync" in raw:
        d["subtitle_autosync"] = bool(raw.get("subtitle_autosync"))
    if "subtitle_upgrade_min_delta" in raw:
        try:
            d["subtitle_upgrade_min_delta"] = max(0.0, min(200.0, float(raw.get("subtitle_upgrade_min_delta"))))
        except (TypeError, ValueError):
            pass
    for _key, _lo, _hi in (("subtitle_worker_interval_min", 5, 1440),
                           ("subtitle_worker_batch", 1, 200),
                           ("subtitle_daily_quota", 1, 1000)):
        if _key in raw:
            try:
                d[_key] = max(_lo, min(_hi, int(raw.get(_key))))
            except (TypeError, ValueError):
                pass
    if "recycle_path" in raw:
        d["recycle_path"] = str(raw.get("recycle_path") or "").strip()
    if "min_free_disk_gb" in raw:
        try:
            d["min_free_disk_gb"] = max(0, min(10000, float(raw.get("min_free_disk_gb") or 0)))
        except (TypeError, ValueError):
            pass
    if "youtube_follow_count" in raw:
        try:
            d["youtube_follow_count"] = max(0, min(100, int(raw.get("youtube_follow_count"))))
        except (TypeError, ValueError):
            pass
    cm = str(raw.get("colon_replacement") or "").strip().lower()
    if cm in COLON_MODES:
        d["colon_replacement"] = cm
    tm = str(raw.get("transfer_mode") or "").strip().lower()
    if tm in _TRANSFER_MODES:
        d["transfer_mode"] = tm
    if "subtitle_langs" in raw:
        from core.video.subtitles import parse_langs
        # parse_langs DROPS tokens that aren't valid language codes: a code
        # flows into the sidecar filename (srt_name), so '../../evil' here
        # would otherwise write outside the media folder (path traversal).
        d["subtitle_langs"] = ",".join(parse_langs(raw.get("subtitle_langs")))
    if "subtitle_provider_order" in raw:
        from core.video.subtitles import parse_provider_order
        d["subtitle_provider_order"] = json.dumps(
            parse_provider_order(raw.get("subtitle_provider_order")))
    # Whisper local transcription (Phase 4). The model name is allowlisted —
    # a bad value keeps the default rather than flowing anywhere. The
    # downloaded-state keys are echoed by the settings page; a save that
    # omits them must not wipe them (they're only in raw when echoed).
    if "whisper_enabled" in raw:
        d["whisper_enabled"] = bool(raw.get("whisper_enabled"))
    if "whisper_model" in raw:
        from core.video.subtitles.providers.whisper import valid_model_name
        _wm = valid_model_name(raw.get("whisper_model"))
        if _wm is not None:
            d["whisper_model"] = _wm
    if str(raw.get("whisper_device") or "").strip().lower() in ("auto", "cpu", "cuda"):
        d["whisper_device"] = str(raw.get("whisper_device")).strip().lower()
    if "ai_subs_pause_while_watching" in raw:
        d["ai_subs_pause_while_watching"] = bool(raw.get("ai_subs_pause_while_watching"))
    for _key, _lo, _hi in (("ai_subs_wait_hours", 0, 720), ("ai_subs_threads", 0, 64)):
        if _key in raw:
            try:
                d[_key] = max(_lo, min(_hi, int(raw.get(_key))))
            except (TypeError, ValueError):
                pass
    if "whisper_model_downloaded" in raw:
        d["whisper_model_downloaded"] = bool(raw.get("whisper_model_downloaded"))
    if "whisper_model_path" in raw:
        d["whisper_model_path"] = str(raw.get("whisper_model_path") or "")
    if "whisper_model_size_bytes" in raw:
        try:
            d["whisper_model_size_bytes"] = max(
                0, int(raw.get("whisper_model_size_bytes") or 0))
        except (TypeError, ValueError):
            pass
    if "whisper_model_downloaded_at" in raw:
        d["whisper_model_downloaded_at"] = str(
            raw.get("whisper_model_downloaded_at") or "")
    return d


def load(db) -> dict:
    raw = db.get_setting("organization")
    settings = default_settings()
    if raw:
        try:
            settings = normalize(json.loads(raw))
        except (ValueError, TypeError):
            pass
    naming = _library_naming(db)
    if naming:
        settings[LIBRARY_NAMING_KEY] = naming
    return settings


# #2466: libraries with templates of their own, read with the settings so
# every renderer gets them without being told. a file's library is the one
# whose folder it's filed under (render_path's root), the same answer for
# the importer, mass rename and the naming check, so they can't disagree
LIBRARY_NAMING_KEY = "_library_naming"


def _library_naming(db) -> list:
    try:
        from core.video.libraries import list_libraries
        libs = list_libraries(db)
    except Exception:   # noqa: BLE001 - no libraries: the templates in Settings
        return []
    out = []
    for lib in libs or []:
        own = (lib.get("options") or {}).get("naming") or {}
        path = str(lib.get("path") or "").strip()
        if own and path:
            out.append({"path": path, "kind": lib.get("kind"), "templates": dict(own)})
    return out


def _path_key(path: Any) -> str:
    text = os.path.normpath(str(path or "").strip()).replace("\\", "/").rstrip("/")
    return text.lower() if os.name == "nt" else text


def library_of(settings: Any, root: Any) -> dict | None:
    """the library with templates of its own that ``root`` is filed under
    (its folder, or a folder inside it), the deepest one; None for the rest"""
    libs = (settings or {}).get(LIBRARY_NAMING_KEY) if isinstance(settings, dict) else None
    key = _path_key(root) if root else ""
    if not libs or not key:
        return None
    best = None
    for lib in libs:
        base = _path_key(lib.get("path"))
        if base and (key == base or key.startswith(base + "/")):
            if best is None or len(base) > len(_path_key(best.get("path"))):
                best = lib
    return best


def for_root(settings: Any, root: Any) -> dict:
    """the settings a file filed under ``root`` is named by: its library's
    own templates over the ones in Settings. an anime show keeps the anime
    template (for_series_type), its library's anime one when it has one"""
    if not isinstance(settings, dict):
        return settings
    lib = library_of(settings, root)
    if lib is None:
        return settings
    own = lib.get("templates") or {}
    out = dict(settings)
    if own.get("movie_template"):
        out["movie_template"] = own["movie_template"]
    if settings.get(_ANIME_KEY):
        if own.get("anime_episode_template"):
            out["episode_template"] = own["anime_episode_template"]
    elif own.get("episode_template"):
        out["episode_template"] = own["episode_template"]
    return out


def templates_in_use(settings: Any, kind: Any) -> list:
    """every template a ``kind`` ('movie' or anything else for episodes) may
    be named by: Settings' and each library's own. for the questions asked
    before naming (does any template need the imdb id, the absolute number)"""
    settings = settings if isinstance(settings, dict) else {}
    movie = str(kind or "").lower() == "movie"
    keys = ("movie_template",) if movie else ("episode_template", "anime_episode_template")
    out = [str(settings.get(k) or "") for k in keys]
    for lib in settings.get(LIBRARY_NAMING_KEY) or []:
        out += [str((lib.get("templates") or {}).get(k) or "") for k in keys]
    return [t for t in out if t]


def save(db, raw: Any) -> dict:
    s = normalize(raw)
    db.set_setting("organization", json.dumps(s))
    return s


# ── the template engine (the music $token standard, video tokens) ─────────────
def _str(v: Any) -> str:
    if v is None:
        return ""
    return str(v)


def _pad2(v: Any) -> str:
    try:
        return "%02d" % int(v)
    except (TypeError, ValueError):
        return _str(v)


def _pad3(v: Any) -> str:
    """an absolute episode number at 3 digits, wider past 999; '' for none"""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return ""
    return "%03d" % n if n > 0 else ""


def _plausible_year(v: Any) -> bool:
    try:
        return 1870 <= int(v) <= 2999
    except (TypeError, ValueError):
        return False


def _imdb(v: Any) -> str:
    """An IMDb id as 'tt1234567' (a bare number gains its 'tt'); '' if none."""
    t = _str(v).strip()
    return "tt" + t if t.isdigit() else t


def _ext(ext: Any) -> str:
    e = str(ext or "").strip().lower()
    if not e:
        return ""
    return e if e.startswith(".") else "." + e


def _langs(v) -> str:
    """a file's languages for a name: ['ja', 'en'] -> 'JA+EN' (sonarr's
    MediaInfo AudioLanguages shape). '' when it has none."""
    from core.video.mediainfo import language_list
    return "+".join(code.upper() for code in language_list(v))


def for_series_type(settings: Any, series_type: Any) -> dict:
    """the settings an episode of a show of this series type is named by: an
    anime show's episodes take the anime episode template when one is set,
    every other show (and an anime one with none set) the episode template.
    Everything that renders or reads the episode template takes these, so
    one swap covers the importer, mass rename and the naming check. Any
    other show's settings come back as they were given, not copied."""
    if not isinstance(settings, dict) or str(series_type or "").strip().lower() != "anime":
        return settings
    anime = str(settings.get("anime_episode_template") or "").strip()
    own_anime = any((lib.get("templates") or {}).get("anime_episode_template")
                    for lib in settings.get(LIBRARY_NAMING_KEY) or [])
    if not anime and not own_anime:
        return settings
    # marked, so a library's own anime template can take over by root (#2466)
    out = dict(settings, **{_ANIME_KEY: True})
    if anime:
        out["episode_template"] = anime
    return out


def languages_unknown(scope: Any, fields: dict, settings: Any) -> bool:
    """the template names a language this file hasn't been probed for yet,
    so its right name isn't known: mass rename and the naming check leave it
    alone instead of stripping a '[JA]' it may well deserve."""
    if scope not in ("movie", "episode"):
        return False
    s = normalize(settings)
    tpl = str(s.get("movie_template" if scope == "movie" else "episode_template") or "")
    return (("$audiolangs" in tpl and fields.get("audio_languages") is None)
            or ("$sublangs" in tpl and fields.get("subtitle_languages") is None))


_ID_TOKENS = {"movie": ("tmdbid", "imdbid"), "episode": ("tmdbid", "imdbid", "tvdbid")}
ID_LABELS = {"tmdbid": "TMDB id", "imdbid": "IMDb id", "tvdbid": "TVDB id"}


def missing_ids(scope: Any, fields: dict, settings: Any) -> list:
    """the title ids ($imdbid, $tmdbid, $tvdbid) the template names that this
    title has no stored value for, as their token names. Mass rename and the
    naming check leave such a file alone instead of stripping the
    '{imdb-tt...}' its folder already carries, and the naming check says so.
    A title missing an id is one enrichment hasn't filled, not one without."""
    tokens = _ID_TOKENS.get(scope)
    if not tokens:
        return []
    s = normalize(settings)
    tpl = str(s.get("movie_template" if scope == "movie" else "episode_template") or "")
    return [t for t in tokens
            if re.search(r"\$\{?" + t + r"(?![A-Za-z0-9_])", tpl) and not _str(fields.get(t)).strip()]


def _has_absolute(fields: dict) -> bool:
    """a numbered episode of a numbered season. a special (season 0) or an
    unnumbered episode never has an absolute number, so it is named without
    one rather than waiting on it"""
    try:
        return int(fields.get("season")) >= 1 and int(fields.get("episode")) >= 1
    except (TypeError, ValueError):
        return False


def absolute_unknown(scope: Any, fields: dict, settings: Any) -> bool:
    """the episode template names $absolute and this episode's absolute
    number isn't known (its show's episode list doesn't hold it yet): mass
    rename and the naming check leave the file alone instead of renaming it
    without a number it will have once the list fills in. a special never
    has one, so it never waits."""
    if scope != "episode" or not _has_absolute(fields):
        return False
    s = normalize(settings)
    tpl = str(s.get("episode_template") or "")
    return ("$absolute" in tpl or "${absolute}" in tpl) and fields.get("absolute") is None


def _movie_values(f: dict) -> dict:
    title = f.get("title") or "Unknown"
    return {
        "title": title,
        "titlefirst": (str(title)[:1] or "U").upper(),
        "year": _str(f.get("year")) if _plausible_year(f.get("year")) else "",
        "quality": _str(f.get("quality")),
        "resolution": _str(f.get("resolution")),
        "source": source_label(f.get("source")),
        "codec": _str(f.get("codec")).upper(),
        "edition": _str(f.get("edition")),
        "audiolangs": _langs(f.get("audio_languages")),
        "sublangs": _langs(f.get("subtitle_languages")),
        "tmdbid": _str(f.get("tmdbid")),
        "imdbid": _imdb(f.get("imdbid")),
    }


def _episode_values(f: dict) -> dict:
    series = f.get("series") or f.get("title") or "Unknown"
    # A multi-episode file renders its whole span through the ordinary $episode
    # token: episode=1 + episode_end=2 → '01-E02', so the default template's
    # 'S$seasonE$episode' comes out as 'S01E01-E02' (the Sonarr/Plex convention).
    episode = _pad2(f.get("episode"))
    if f.get("episode_end"):
        episode = "%s-E%s" % (episode, _pad2(f.get("episode_end")))
    # $absolute: Sonarr's {absolute:000}, and its span the same way ('033-034')
    absolute = _pad3(f.get("absolute"))
    if absolute and f.get("absolute_end"):
        absolute = "%s-%s" % (absolute, _pad3(f.get("absolute_end")))
    return {
        "series": series,
        "season": _pad2(f.get("season")),
        "seasonraw": _str(f.get("season")),
        "episode": episode,
        "episodetitle": _str(f.get("episode_title")),
        # daily-show naming (P8): $airdate = the episode's YYYY-MM-DD air date
        "airdate": str(f.get("air_date") or "")[:10],
        "absolute": absolute,
        "year": _str(f.get("year")) if _plausible_year(f.get("year")) else "",
        "quality": _str(f.get("quality")),
        "resolution": _str(f.get("resolution")),
        "source": source_label(f.get("source")),
        "codec": _str(f.get("codec")).upper(),
        "audiolangs": _langs(f.get("audio_languages")),
        "sublangs": _langs(f.get("subtitle_languages")),
        "tmdbid": _str(f.get("tmdbid")),
        "imdbid": _imdb(f.get("imdbid")),
        "tvdbid": _str(f.get("tvdbid")),
    }


def _youtube_values(f: dict) -> dict:
    """Template values for a YouTube upload — channel-as-show, season=year, date-named
    episode (Plex 'TV by date'). ``published_at``/``date`` is 'YYYY-MM-DD'."""
    channel = f.get("channel") or f.get("series") or f.get("title") or "Unknown"
    pub = str(f.get("published_at") or f.get("date") or "")[:10]
    y = m = d = ""
    if len(pub) == 10 and pub[4] == "-" and pub[7] == "-":
        y, m, d = pub[0:4], pub[5:7], pub[8:10]
    has_year = _plausible_year(y)
    return {
        "channel": channel,
        "title": _str(f.get("title")) or "Unknown",
        "year": y if has_year else "",
        "date": pub if has_year else "",     # only a trustworthy full date
        "month": m if has_year else "",
        "day": d if has_year else "",
        # ytdl-sub-style season/episode token: s<year>e<MMDD>. The one thing that
        # lets Plex's Series Scanner index a YouTube channel with no online agent.
        "sxe": ("s%se%s%s" % (y, m, d)) if (has_year and m and d) else "",
        "videoid": _str(f.get("youtube_id")),
    }


def render_template(template: Any, values: dict, colon: Any = "delete") -> str:
    """Substitute ``$token`` / ``${token}`` from ``values`` into ``template``. Each
    value is path-sanitised first (so a title with '/' can't spawn a folder), and
    tokens are replaced longest-name-first ($episodetitle before $episode).
    ``colon`` is the colon_replacement setting."""
    clean = {k: sanitize(replace_colons(v, colon) if isinstance(v, str) else v)
             for k, v in (values or {}).items()}
    out = str(template or "")
    for tok in sorted(clean, key=len, reverse=True):
        out = out.replace("${" + tok + "}", clean[tok])
    for tok in sorted(clean, key=len, reverse=True):
        out = out.replace("$" + tok, clean[tok])
    return out


def _tidy_component(part: str) -> str:
    """Clean one path segment: drop a ' - ' left dangling by an empty token, remove
    empty ()/[] left by an empty $year and an empty {}/{imdb-} left by an empty id,
    collapse whitespace, trim stray dashes and Windows-hostile trailing dots/spaces."""
    p = re.sub(r"\{\s*(?:[A-Za-z]+-)?\s*\}", "", part)   # '{imdb-}' / '{}' from an empty id
    p = re.sub(r"\s+-\s+(?=(\s|$))", " ", p)   # ' - ' before an empty token
    p = re.sub(r"\(\s*\)", "", p)                 # empty ( ) from a missing $year
    p = re.sub(r"\[\s*\]", "", p)
    # a title that already ends in a year ("Treasure Island (2026)", "Battlestar
    # Galactica (2003)", as Plex names them) followed by $year: the title's own
    # year is part of its name, so it stays and the appended one goes
    p = re.sub(r"\((\d{4})\)(?:\s*\(\d{4}\))+", r"(\1)", p)
    p = re.sub(r"\s+", " ", p).strip()
    p = p.strip("-").strip()
    return p.rstrip(". ")


_SERIES_TOKEN = re.compile(r"\$(?:\{series\}|series(?![A-Za-z0-9_]))")


_ANIME_KEY = "_anime"


def episode_folders_below_series(settings: Any, fields: dict, root: Any = None) -> list | None:
    """The episode template's folders BELOW the series folder, rendered and tidied
    for ``fields`` (the default template gives ['Season 03']). None when no
    folder segment of the template carries $series, i.e. there is no series
    folder to place a new episode under. The file name is never included."""
    settings = for_root(settings if isinstance(settings, dict) else {}, root)
    tmpl = settings.get("episode_template") or DEFAULTS["episode_template"]
    folders = str(tmpl).split("/")[:-1]
    # the FIRST folder naming the series is the series folder: a season folder
    # may repeat the name ('Firefly/Firefly Season 1/') and must not be taken for it
    idx = next((i for i, seg in enumerate(folders) if _SERIES_TOKEN.search(seg)), None)
    if idx is None:
        return None
    values = _with_resolution_label(_episode_values(fields if isinstance(fields, dict) else {}), settings)
    out = []
    for seg in folders[idx + 1:]:
        part = _tidy_component(render_template(seg, values, settings.get("colon_replacement")))
        if part:
            out.append(part)
    return out


def render_path(scope: Any, root: Any, fields: dict, settings: Any, ext: Any) -> dict:
    """Render the destination for a finished download from the user's templates.
    Returns ``{"dir", "filename", "path"}`` (same shape as ``library_paths.plan_path``).
    An unsupported scope falls back to a flat drop so a file is never lost."""
    root = str(root or "")
    settings = for_root(settings if isinstance(settings, dict) else {}, root)
    fields = fields if isinstance(fields, dict) else {}
    sc = str(scope or "").lower()

    if sc == "movie":
        tmpl = settings.get("movie_template") or DEFAULTS["movie_template"]
        values = _with_resolution_label(_movie_values(fields), settings)
    elif sc == "episode":
        tmpl = settings.get("episode_template") or DEFAULTS["episode_template"]
        values = _with_resolution_label(_episode_values(fields), settings)
    elif sc == "youtube":
        tmpl = settings.get("youtube_template") or DEFAULTS["youtube_template"]
        # Saved settings snapshot the default, so simply changing DEFAULTS would
        # strand everyone who never customised the template on the old broken
        # naming. A stored value that IS the old default upgrades to the new one;
        # anything the user actually edited is untouched.
        if tmpl == _LEGACY_YOUTUBE_TEMPLATE:
            tmpl = DEFAULTS["youtube_template"]
        values = _youtube_values(fields)
    else:
        base = (sanitize(fields.get("title")) or "download") + _ext(ext)
        return {"dir": root, "filename": base, "path": os.path.join(root, base)}

    rendered = render_template(tmpl, values, settings.get("colon_replacement"))
    parts = [p for p in (_tidy_component(seg) for seg in rendered.split("/")) if p]
    if not parts:
        parts = ["download"]
    d = os.path.join(root, *parts[:-1]) if len(parts) > 1 else root
    filename = parts[-1] + _ext(ext)
    return {"dir": d, "filename": filename, "path": os.path.join(d, filename)}


__all__ = [
    "DEFAULTS", "default_settings", "normalize", "load", "save",
    "render_template", "render_path", "episode_folders_below_series", "for_series_type",
    "for_root", "library_of", "templates_in_use", "LIBRARY_NAMING_KEY",
    "COLON_MODES", "replace_colons",
]
