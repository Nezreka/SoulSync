"""Source metadata extraction and source-ID embedding helpers."""

from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Optional

import requests

from core.imports.context import (
    extract_artist_name,
    get_import_clean_artist,
    get_import_clean_title,
    get_import_context_album,
    get_import_original_search,
    get_import_source,
    get_provider_source_ids,
    get_import_track_info,
    get_source_tag_names,
    has_real_album_name,
    is_real_provider_album_id,
    normalize_import_context,
)
from core.imports.collab_artist import collab_primary
from core.library2.artist_lookup import credit_knowledge
from core.imports.compilation import VARIOUS_ARTIST_NAMES
from core.imports.library_names import library_names, swap_credit, swap_names
from core.metadata.artist_resolution import resolve_track_artists
from core.metadata import tagfields
from core.metadata.registry import get_itunes_client
from database.music_database import get_database
from core.metadata.common import (
    get_config_manager,
    get_mutagen_symbols,
    is_vorbis_like,
)
from utils.logging_config import get_logger as _create_logger

__all__ = [
    "extract_source_metadata",
    "embed_source_ids",
    "normalize_album_cache_key",
    "mb_release_cache",
    "mb_release_cache_lock",
    "mb_release_detail_cache",
    "mb_release_detail_cache_lock",
]

_MB_RELEASE_CACHE_MAX_ENTRIES = 4096
_MB_RELEASE_DETAIL_CACHE_MAX_ENTRIES = 4096
_MB_ARTIST_CACHE_MAX_ENTRIES = 1024
_MB_ARTIST_DETAIL_CACHE_MAX_ENTRIES = 1024

mb_release_cache: "OrderedDict[tuple, str]" = OrderedDict()
mb_release_cache_lock = threading.RLock()
mb_release_detail_cache: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
mb_release_detail_cache_lock = threading.RLock()
# L4: per-track MusicBrainz artist lookups for one album's tracks all ask
# about the same artist. Bounded + locked, keyed by normalized identity.
mb_artist_cache: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
mb_artist_cache_lock = threading.RLock()
mb_artist_detail_cache: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
mb_artist_detail_cache_lock = threading.RLock()
# #1513: Last.fm artist top-tags used as a genre fallback. Cached per
# (normalized artist name, whitelist hash) so an album's tracks hit Last.fm
# once, not per track, and config changes don't serve stale genres.
_LFM_ARTIST_TAGS_CACHE_MAX_ENTRIES = 1024
lfm_artist_tags_cache: "OrderedDict[tuple, list[str]]" = OrderedDict()
lfm_artist_tags_cache_lock = threading.RLock()
logger = _create_logger("metadata.source")

_SOURCE_NETWORK_EXCEPTIONS = (requests.RequestException, socket.timeout, TimeoutError)

_EDITION_PAREN_RE = re.compile(
    r'\s*[\(\[]\s*(?:deluxe|expanded|remaster(?:ed)?|anniversary|special|collector|'
    r'limited|bonus|platinum|gold|super\s*deluxe|standard)'
    r'(?:\s+(?:edition|version))?[^)\]]*[\)\]]',
    re.IGNORECASE,
)
_EDITION_BARE_RE = re.compile(
    r'\s+(?:-\s+)?(?:deluxe|expanded|remaster(?:ed)?|anniversary|special|collector|'
    r'limited|bonus|platinum|gold|super\s*deluxe|standard)'
    r'(?:\s+(?:edition|version))?\s*$',
    re.IGNORECASE,
)
def normalize_album_cache_key(album_name: str) -> str:
    result = _EDITION_PAREN_RE.sub("", album_name or "")
    result = _EDITION_BARE_RE.sub("", result)
    return result.lower().strip()


def _bounded_cache_get(cache, key):
    value = cache.get(key)
    if value is not None and hasattr(cache, "move_to_end"):
        cache.move_to_end(key)
    return value


def _bounded_cache_set(cache, key, value, max_entries: int) -> None:
    cache[key] = value
    if hasattr(cache, "move_to_end"):
        cache.move_to_end(key)
        while len(cache) > max_entries:
            cache.popitem(last=False)


def _whole_count(value) -> Optional[int]:
    """a positive song count, or None (a total can arrive as '12' or '3/12')"""
    try:
        count = int(str(value).split('/')[-1])
    except (TypeError, ValueError):
        return None
    return count if count > 0 else None


def _call_source_lookup(label: str, func, *args, **kwargs):
    # Timed: these lookups are where import post-processing silently stalls
    # when an upstream is sick or contended (measured 4m+/track against a
    # degraded MusicBrainz). A slow source must NAME itself in the log.
    started = time.time()
    try:
        return func(*args, **kwargs)
    except _SOURCE_NETWORK_EXCEPTIONS as exc:
        logger.warning("%s lookup failed (network): %s", label, exc)
        return None
    finally:
        elapsed = time.time() - started
        if elapsed > 2.0:
            logger.warning("%s lookup took %.1fs — upstream slow or contended", label, elapsed)


SOURCE_TAG_CONFIG = {
    "SPOTIFY_TRACK_ID": "spotify.tags.track_id",
    "SPOTIFY_ARTIST_ID": "spotify.tags.artist_id",
    "SPOTIFY_ALBUM_ID": "spotify.tags.album_id",
    "ITUNES_TRACK_ID": "itunes.tags.track_id",
    "ITUNES_ARTIST_ID": "itunes.tags.artist_id",
    "ITUNES_ALBUM_ID": "itunes.tags.album_id",
    "MUSICBRAINZ_RECORDING_ID": "musicbrainz.tags.recording_id",
    "MUSICBRAINZ_ARTIST_ID": "musicbrainz.tags.artist_id",
    "MUSICBRAINZ_RELEASE_ID": "musicbrainz.tags.release_id",
    "MUSICBRAINZ_ALBUMCOMMENT": "musicbrainz.tags.release_comment",
    "MUSICBRAINZ_TRACKCOMMENT": "musicbrainz.tags.recording_comment",
    "MUSICBRAINZ_RELEASEGROUPID": "musicbrainz.tags.release_group_id",
    "MUSICBRAINZ_ALBUMARTISTID": "musicbrainz.tags.album_artist_id",
    "MUSICBRAINZ_RELEASETRACKID": "musicbrainz.tags.release_track_id",
    "MUSICBRAINZ_WORKID": "musicbrainz.tags.work_id",
    "MUSICBRAINZ_LABELID": "musicbrainz.tags.label_id",
    "ACOUSTID_ID": "acoustid.tags.id",
    "RELEASETYPE": "musicbrainz.tags.release_type",
    "ORIGINALDATE": "musicbrainz.tags.original_date",
    "ORIGINALYEAR": "musicbrainz.tags.original_date",
    "ORIGINALALBUM": "musicbrainz.tags.original_album",
    "DISCSUBTITLE": "musicbrainz.tags.disc_subtitle",
    "DATE": "musicbrainz.tags.release_date",
    "LABEL": "musicbrainz.tags.label",
    "ARTISTSORT": "musicbrainz.tags.artist_sort",
    "ALBUMARTISTSORT": "musicbrainz.tags.album_artist_sort",
    "ARTISTS": "musicbrainz.tags.artists",
    "RELEASESTATUS": "musicbrainz.tags.release_status",
    "RELEASECOUNTRY": "musicbrainz.tags.release_country",
    "BARCODE": "musicbrainz.tags.barcode",
    "MEDIA": "musicbrainz.tags.media",
    "TOTALDISCS": "musicbrainz.tags.total_discs",
    "CATALOGNUMBER": "musicbrainz.tags.catalog_number",
    "SCRIPT": "musicbrainz.tags.script",
    "ASIN": "musicbrainz.tags.asin",
    "DEEZER_TRACK_ID": "deezer.tags.track_id",
    "DEEZER_ARTIST_ID": "deezer.tags.artist_id",
    "DEEZER_ALBUM_ID": "deezer.tags.album_id",
    "JIOSAAVN_TRACK_ID": "jiosaavn.tags.track_id",
    "JIOSAAVN_ARTIST_ID": "jiosaavn.tags.artist_id",
    "JIOSAAVN_ALBUM_ID": "jiosaavn.tags.album_id",
    "AUDIODB_TRACK_ID": "audiodb.tags.track_id",
    "TIDAL_TRACK_ID": "tidal.tags.track_id",
    "TIDAL_ARTIST_ID": "tidal.tags.artist_id",
    "HIFI_TRACK_ID": "hifi.tags.track_id",
    "HIFI_ARTIST_ID": "hifi.tags.artist_id",
    "QOBUZ_TRACK_ID": "qobuz.tags.track_id",
    "QOBUZ_ARTIST_ID": "qobuz.tags.artist_id",
    "GENIUS_TRACK_ID": "genius.tags.track_id",
}

# beatport goes last: it looks a track up by the isrc the sources before it found
DEFAULT_SOURCE_ORDER = ["musicbrainz", "deezer", "audiodb", "jiosaavn", "tidal", "hifi", "qobuz", "lastfm", "genius", "bandcamp", "beatport"]

ID3_TAG_MAP = {
    "MUSICBRAINZ_RECORDING_ID": ("UFID", "http://musicbrainz.org"),
    "MUSICBRAINZ_ARTIST_ID": ("TXXX", "MusicBrainz Artist Id"),
    "MUSICBRAINZ_RELEASE_ID": ("TXXX", "MusicBrainz Album Id"),
    "MUSICBRAINZ_ALBUMCOMMENT": ("TXXX", "MusicBrainz Album Comment"),
    "MUSICBRAINZ_TRACKCOMMENT": ("TXXX", "MusicBrainz Track Comment"),
    "MUSICBRAINZ_RELEASEGROUPID": ("TXXX", "MusicBrainz Release Group Id"),
    "MUSICBRAINZ_ALBUMARTISTID": ("TXXX", "MusicBrainz Album Artist Id"),
    "MUSICBRAINZ_RELEASETRACKID": ("TXXX", "MusicBrainz Release Track Id"),
    "MUSICBRAINZ_WORKID": ("TXXX", "MusicBrainz Work Id"),
    "MUSICBRAINZ_LABELID": ("TXXX", "MusicBrainz Label Id"),
    "ACOUSTID_ID": ("TXXX", "Acoustid Id"),
    "RELEASETYPE": ("TXXX", "MusicBrainz Album Type"),
    "RELEASESTATUS": ("TXXX", "MusicBrainz Album Status"),
    "RELEASECOUNTRY": ("TXXX", "MusicBrainz Album Release Country"),
    "ORIGINALDATE": ("TDOR", None),
    "ORIGINALALBUM": ("TOAL", None),
    "DISCSUBTITLE": ("TSST", None),
    "MEDIA": ("TMED", None),
    "ARTISTS": ("TXXX", "Artists"),
    "ORIGINALYEAR": ("TXXX", "originalyear"),
}

VORBIS_TAG_MAP = {
    "MUSICBRAINZ_RECORDING_ID": "MUSICBRAINZ_TRACKID",
    "MUSICBRAINZ_ARTIST_ID": "MUSICBRAINZ_ARTISTID",
    "MUSICBRAINZ_RELEASE_ID": "MUSICBRAINZ_ALBUMID",
    "MUSICBRAINZ_RELEASEGROUPID": "MUSICBRAINZ_RELEASEGROUPID",
    "MUSICBRAINZ_ALBUMARTISTID": "MUSICBRAINZ_ALBUMARTISTID",
    "MUSICBRAINZ_RELEASETRACKID": "MUSICBRAINZ_RELEASETRACKID",
}

MP4_TAG_MAP = {
    "MUSICBRAINZ_RECORDING_ID": "MusicBrainz Track Id",
    "MUSICBRAINZ_ARTIST_ID": "MusicBrainz Artist Id",
    "MUSICBRAINZ_RELEASE_ID": "MusicBrainz Album Id",
    "MUSICBRAINZ_ALBUMCOMMENT": "MusicBrainz Album Comment",
    "MUSICBRAINZ_TRACKCOMMENT": "MusicBrainz Track Comment",
    "MUSICBRAINZ_RELEASEGROUPID": "MusicBrainz Release Group Id",
    "MUSICBRAINZ_ALBUMARTISTID": "MusicBrainz Album Artist Id",
    "MUSICBRAINZ_RELEASETRACKID": "MusicBrainz Release Track Id",
    "MUSICBRAINZ_WORKID": "MusicBrainz Work Id",
    "MUSICBRAINZ_LABELID": "MusicBrainz Label Id",
    "ACOUSTID_ID": "Acoustid Id",
    "RELEASETYPE": "MusicBrainz Album Type",
    "RELEASESTATUS": "MusicBrainz Album Status",
    "RELEASECOUNTRY": "MusicBrainz Album Release Country",
    "LABEL": "LABEL",
    "ORIGINALDATE": "ORIGINALDATE",
    "ORIGINALYEAR": "ORIGINALYEAR",
}


def _tag_enabled(cfg, path: str) -> bool:
    return cfg.get(path, True) is not False


def _names_match(a: str, b: str, threshold: float = 0.75) -> bool:
    if not a or not b:
        return False
    # any script, and two names that fold to nothing never match (#1306:
    # two japanese titles both emptied to "" and read as a 1.0 match)
    from core.text.fold import title_similarity
    return title_similarity(a, b) >= threshold


def _normalize_release_date_tag(value: Any) -> str:
    """Return a tag-safe release date without inventing missing precision."""
    raw = str(value or "").strip()
    if not raw:
        return ""

    # Source APIs commonly return ISO timestamps. Audio DATE/TDRC tags should
    # receive only the date precision the source actually provided.
    raw = raw.split("T", 1)[0].strip()
    match = re.match(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$", raw)
    if not match:
        return ""

    year, month, day = match.groups()
    if day:
        return f"{year}-{month}-{day}"
    if month:
        return f"{year}-{month}"
    return year


def _collect_source_ids(metadata: dict, cfg) -> dict:
    source_ids = {}
    source = (metadata.get("source") or "").strip().lower()
    if source:
        source_tag_names = get_source_tag_names(source)
        source_track_id = metadata.get("source_track_id")
        source_artist_id = metadata.get("source_artist_id")
        source_album_id = metadata.get("source_album_id")
        if cfg.get(f"{source}.embed_tags", True) is not False:
            if source_tag_names.get("track") and source_track_id:
                source_ids[source_tag_names["track"]] = source_track_id
            if source_tag_names.get("artist") and source_artist_id:
                source_ids[source_tag_names["artist"]] = source_artist_id
            if source_tag_names.get("album") and source_album_id:
                source_ids[source_tag_names["album"]] = source_album_id

    if not source_ids:
        if cfg.get("spotify.embed_tags", True) is not False:
            if metadata.get("spotify_track_id"):
                source_ids["SPOTIFY_TRACK_ID"] = metadata["spotify_track_id"]
            if metadata.get("spotify_artist_id"):
                source_ids["SPOTIFY_ARTIST_ID"] = metadata["spotify_artist_id"]
            if metadata.get("spotify_album_id"):
                source_ids["SPOTIFY_ALBUM_ID"] = metadata["spotify_album_id"]
        if cfg.get("itunes.embed_tags", True) is not False:
            if metadata.get("itunes_track_id"):
                source_ids["ITUNES_TRACK_ID"] = metadata["itunes_track_id"]
            if metadata.get("itunes_artist_id"):
                source_ids["ITUNES_ARTIST_ID"] = metadata["itunes_artist_id"]
            if metadata.get("itunes_album_id"):
                source_ids["ITUNES_ALBUM_ID"] = metadata["itunes_album_id"]

    # Native catalogue callers carry every already confirmed identity. Use
    # the existing namespace/frame map and each provider's embed switch.
    for provider, ids in (metadata.get('known_source_ids') or {}).items():
        if not isinstance(ids, dict) or cfg.get(f'{provider}.embed_tags', True) is False:
            continue
        names = get_source_tag_names(provider)
        for kind in ('track', 'artist', 'album'):
            tag = names.get(kind) or f'{provider.upper()}_{kind.upper()}_ID'
            if (ids.get(kind) and (names.get(kind) or tag in SOURCE_TAG_CONFIG)
                    and cfg.get(SOURCE_TAG_CONFIG.get(tag, f'{provider}.tags.{kind}_id'), True) is not False):
                source_ids[tag] = ids[kind]
    return source_ids


def _says_whose(metadata: dict, artist_name: str) -> str:
    """the title that tells which of several artists of one name is meant
    (#3216): the album, or the song itself where the album says nothing about
    them (somebody else's, a compilation, one of the "Greatest Hits")"""
    from core.library2.artist_id_names import names_agree
    from core.library2.whose_artist import of_a_name
    from core.musicbrainz_service import strip_featuring_credit

    album = str(metadata.get("album") or "").strip()
    of = str(metadata.get("album_artist") or "").strip()
    if not of or names_agree(of, artist_name) or names_agree(of, metadata.get("artist")):
        if of_a_name(artist_name, "musicbrainz", [album]).known:
            return album
    return strip_featuring_credit(str(metadata.get("title") or "")).strip() or album


def _cached_mb_artist(mb_service, artist_name: str, title: str = "") -> Optional[Dict[str, Any]]:
    """L4: ``match_artist`` result cached by normalized artist name and the
    title that says which artist of that name it is. One album's tracks all
    resolve the same artist — the network is hit once, not once per track.
    Only successful results are cached.

    by the name alone the best-scored namesake was taken, and its id and
    genres went into the file and from there onto the library artist (#3216)"""
    key = str(artist_name or "").strip().lower()
    if not key:
        return None
    if title:
        key = f"{key}\x00{title.casefold()}"
    with mb_artist_cache_lock:
        cached = _bounded_cache_get(mb_artist_cache, key)
        if cached is not None:
            return cached
    result = _call_source_lookup("MusicBrainz artist", mb_service.match_artist, artist_name,
                                 owned_titles=[title] if title else None)
    if result:
        with mb_artist_cache_lock:
            _bounded_cache_set(mb_artist_cache, key, result, _MB_ARTIST_CACHE_MAX_ENTRIES)
    return result


def _cached_mb_artist_details(mb_service, artist_mbid: str) -> Optional[Dict[str, Any]]:
    """L4: ``get_artist`` (genre fallback) result cached by artist MBID —
    the normalized identity for this lookup. Same once-per-album
    semantics as :func:`_cached_mb_artist`."""
    key = str(artist_mbid or "").strip()
    if not key:
        return None
    with mb_artist_detail_cache_lock:
        cached = _bounded_cache_get(mb_artist_detail_cache, key)
        if cached is not None:
            return cached
    detail = _call_source_lookup(
        "MusicBrainz artist details",
        mb_service.mb_client.get_artist,
        key,
        includes=["genres"],
    )
    if detail:
        with mb_artist_detail_cache_lock:
            _bounded_cache_set(
                mb_artist_detail_cache, key, detail, _MB_ARTIST_DETAIL_CACHE_MAX_ENTRIES
            )
    return detail


def _isrc_tag_value(audio) -> Optional[str]:
    """The ISRC out of an already-parsed mutagen file object, or None."""
    for key in ("TSRC", "ISRC", "isrc", "WM/ISRC", "----:com.apple.iTunes:ISRC"):
        try:
            value = audio.get(key)
        except Exception:  # noqa: BLE001, S112 — one bad frame says nothing about the others
            continue
        if not value:
            continue
        if isinstance(value, (list, tuple)):
            value = value[0] if value else None
        if isinstance(value, bytes):
            value = value.decode("utf-8", "ignore")
        text = str(value or "").strip()
        if text:
            return text
    return None


def _audio_file_path(audio_file) -> Optional[str]:
    """the path of the file a probe was handed: a path, or the OPENED
    mutagen file enrichment passes (its ``filename``). never ``str()`` of an
    opened file: that is its tag list, not its path, so the probe opened
    nothing and the #1509 duration gate and the #1705 ISRC lookup were both
    dead from the day they shipped."""
    if isinstance(audio_file, (str, os.PathLike)):
        return os.fspath(audio_file)
    name = getattr(audio_file, "filename", None)
    return os.fspath(name) if isinstance(name, (str, os.PathLike)) else None


def _length_ms(audio) -> Optional[int]:
    length = getattr(getattr(audio, "info", None), "length", None)
    try:
        if length and float(length) > 0:
            return int(float(length) * 1000)
    except (TypeError, ValueError):
        pass
    return None


def _file_probe(pp: dict, audio_file) -> tuple:
    """``_audio_file_probes``, read once however many sources ask for it"""
    if "_file_probe" not in pp:
        pp["_file_probe"] = _audio_file_probes(audio_file)
    return pp["_file_probe"]


def _audio_file_probes(audio_file):
    """(isrc, duration_ms) for the MusicBrainz pass from ONE parse.

    `_process_musicbrainz_source` needs both values for the same file;
    parsing it twice (once per probe) doubled the mutagen I/O on every
    post-processed download. Same fail-soft contract as the individual
    probes: (None, None) when anything is unknown or unreadable.

    The file is read from DISK: by the time this runs enrichment has cleared
    the opened file's tags in memory and not yet saved, so the file on disk
    is the only place the download's own ISRC still is.
    """
    # (`is None`, never `not`: an opened file whose tags were just cleared is
    # an empty mapping, and empty is falsy. that alone kept this from running.)
    if audio_file is None or audio_file == "":
        return None, None
    try:
        symbols = get_mutagen_symbols()
        if not symbols:
            return None, None
        path = _audio_file_path(audio_file)
        if not path:
            # an opened file with no path behind it: its length is still known
            return None, _length_ms(audio_file)
        audio = symbols.File(path)
        if audio is None:
            return None, None
        return _isrc_tag_value(audio), _length_ms(audio)
    except Exception:  # noqa: BLE001, S110 — probe failure means 'unknown', never a reject
        return None, None


def _audio_file_duration_ms(audio_file) -> Optional[int]:
    """Best-effort duration (ms) of the downloaded file for the MusicBrainz
    recording match (#1509 duration gate). None when unknown — the gate
    simply doesn't apply. Never raises: mutagen may be missing and files may
    be unreadable; either way the match falls back to name/identity only.
    """
    if audio_file is None or audio_file == "":
        return None
    try:
        symbols = get_mutagen_symbols()
        if not symbols:
            return None
        path = _audio_file_path(audio_file)
        if not path:
            return _length_ms(audio_file)
        return _length_ms(symbols.File(path))
    except Exception:  # noqa: BLE001, S110 — probe failure means 'unknown', never a reject
        pass
    return None


def _mb_artist_lookup_names(metadata: dict, artist_name: str) -> list:
    """the names to ask MusicBrainz for the track's artist, in order.

    the artist list says who the first artist is, so it is asked for as it
    is: "Tyler, The Creator" is one artist, "The Weeknd, Daft Punk" is two.
    without a list the display string is all there is: it is asked whole
    first, and only when that finds nobody is its first comma part tried.
    the string used to be cut at its first comma outright, so Tyler was
    looked up as "Tyler" and Earth, Wind & Fire as "Earth", and the artist
    that came back gated the recording match (#1509) on the wrong identity."""
    listed = [str(n).strip() for n in (metadata.get("_artists_list") or []) if str(n or "").strip()]
    if listed:
        return [listed[0]]
    name = str(metadata.get("artist") or artist_name or "").strip()
    if not name:
        return []
    names = [name]
    if ", " in name:
        first = name.split(", ")[0].strip()
        if first and first not in names:
            names.append(first)
    return names


def _resolve_mb_artist_named(mb_service, metadata: dict, artist_name: str) -> tuple:
    """``(match, the name it was found under)`` for the track's artist: the
    first of the lookup names MusicBrainz has. ``(None, first name)`` when it
    has none of them."""
    names = _mb_artist_lookup_names(metadata, artist_name)
    for name in names:
        result = _cached_mb_artist(mb_service, name, _says_whose(metadata, name))
        if result and result.get("mbid"):
            return result, name
    return None, (names[0] if names else artist_name)


def _resolve_mb_artist(mb_service, metadata: dict, artist_name: str) -> Optional[Dict[str, Any]]:
    """the track artist's MusicBrainz match, by the first name that has one"""
    return _resolve_mb_artist_named(mb_service, metadata, artist_name)[0]


def _process_musicbrainz_source(pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str, audio_file=None) -> None:
    if cfg.get("musicbrainz.embed_tags", True) is False:
        return
    if not track_title or not artist_name:
        return

    mb_worker = getattr(runtime, "mb_worker", None)
    mb_service = mb_worker.mb_service if mb_worker else None
    if not mb_service:
        return

    pinned_release = metadata.get("musicbrainz_release_id")

    # Resolve the artist identity FIRST: the recording lookup below takes it
    # as a hard gate (#1509 — a same-named band's recording can otherwise
    # outscore the real artist's on printed-credit text alone).
    # (the name the artist MBID belongs to: the release-by-artist check below
    # compares a release's credits against it)
    track_artist_name = (_mb_artist_lookup_names(metadata, artist_name) or [artist_name])[0]
    artist_result = None
    if not pinned_release:
        artist_result, track_artist_name = _resolve_mb_artist_named(mb_service, metadata, artist_name)
    if artist_result and artist_result.get("mbid"):
        pp["artist_mbid"] = artist_result["mbid"]
        pp["id_tags"]["MUSICBRAINZ_ARTIST_ID"] = pp["artist_mbid"]
    # Phase 10: when preferred_script is english or romanised, resolve MusicBrainz
    # artist aliases (with locale + primary) and apply the preferred script name
    # before on_resolved writes core tags.
    if pp.get("artist_mbid") and hasattr(mb_service, "resolve_artist_aliases_detailed"):
        try:
            from core.metadata.script_preference import (
                get_preferred_script,
                normalize_script_preference,
                select_preferred_name,
            )
            raw_pref = cfg.get("metadata_enhancement.preferred_script", None) if cfg else None
            pref_script = (
                normalize_script_preference(raw_pref)
                if raw_pref is not None
                else get_preferred_script()
            )
            if pref_script in ("english", "romanised"):
                detailed_aliases = mb_service.resolve_artist_aliases_detailed(pp["artist_mbid"])
                if detailed_aliases:
                    cur_artist = metadata.get("artist") or track_artist_name
                    chosen = select_preferred_name(
                        cur_artist, aliases=detailed_aliases, preference=pref_script
                    )
                    if chosen and chosen != cur_artist:
                        metadata["artist"] = chosen
                        if metadata.get("_artists_list"):
                            metadata["_artists_list"] = [
                                chosen if a == cur_artist else a for a in metadata["_artists_list"]
                            ]
                        if metadata.get("album_artist") == cur_artist:
                            metadata["album_artist"] = chosen
                        if metadata.get("_album_artists_list"):
                            metadata["_album_artists_list"] = [
                                chosen if a == cur_artist else a
                                for a in metadata["_album_artists_list"]
                            ]
        except Exception as exc:  # noqa: BLE001
            logger.debug("Preferred script alias resolution skipped: %s", exc)
    # §2.4 gating: when MusicBrainz's own artist lookup came back
    # empty, pp["artist_mbid"] can only have been seeded by the
    # depot consult (a promoted artist MBID) — and it GATES the
    # recording match below (match_recording's hard artist gate)
    # and the release artist check (release_by_artist). Everything
    # those gated lookups find was reached BY WAY OF the promoted
    # ID, so embed_source_ids marks it fetched_via_promoted_id.
    depot_block = pp.get("_depot") or {}
    depot_artist_gate = bool(
        not artist_result and not pinned_release and pp.get("artist_mbid")
        and any(m[2] == "artist_mbid" and str(m[3]) == str(pp["artist_mbid"])
                for m in depot_block.get("marks") or []))
    if depot_artist_gate:
        pp["_mb_release_gated"] = True

    details = {}
    searched_recording = None
    # #1705: the track's ISRC, from wherever this pipeline already knows
    # it. The downloaded file's own embedded tag is probed FIRST: it
    # describes these exact bytes, while source metadata describes the
    # listing the download claimed to be — when the two disagree (a
    # radio-edit ISRC on an album-version listing), the file is the one
    # being matched. The remaining sources, in order: the download's
    # source metadata, then the pp ISRC slots seeded from the download's
    # cached metadata before the source loop (tidal/hifi; the deezer /
    # qobuz slots are also read for custom post-process orders that run
    # those sources before musicbrainz — in the default order they are
    # still empty here). Nothing is probed when a release is pinned:
    # the recording lookup is skipped entirely then, and a mutagen
    # parse spent on a value nobody reads is waste.
    track_isrc = None
    file_duration_ms = None
    if not pinned_release:
        file_isrc, file_duration_ms = _file_probe(pp, audio_file)
        track_isrc = (
            file_isrc
            or metadata.get("isrc")
            or pp.get("tidal_isrc") or pp.get("hifi_isrc")
            or pp.get("deezer_isrc") or pp.get("qobuz_isrc")
        )
    result = None if pinned_release else _call_source_lookup(
        "MusicBrainz recording", mb_service.match_recording, track_title, artist_name,
        artist_mbid=pp.get("artist_mbid"),
        duration_ms=file_duration_ms,
        isrc=track_isrc)
    if result and result.get("mbid"):
        pp["recording_mbid"] = result["mbid"]
        searched_recording = result["mbid"]
        pp["id_tags"]["MUSICBRAINZ_RECORDING_ID"] = pp["recording_mbid"]
        if result.get("recording_disambiguation") is not None:
            pp["recording_disambiguation"] = str(result["recording_disambiguation"]).strip()
        # A depot ID can also arrive through the release step
        # below: the tracklist slot's recording replaces this one.
        # Remember the search-only value so the marks block can
        # tell "found by the gated search" apart from "found via
        # the gated release".
        pp["_mb_searched_recording"] = pp["recording_mbid"]
        details = _call_source_lookup(
            "MusicBrainz recording details",
            mb_service.mb_client.get_recording,
            pp["recording_mbid"],
            includes=["isrcs", "genres", "artist-credits"],
        ) or {}   # a 503 comes back None; the release step below reads off this
        if details:
            isrcs = details.get("isrcs", [])
            if isrcs:
                pp["isrc"] = isrcs[0]
            pp["mb_genres"] = [g["name"] for g in sorted(details.get("genres", []), key=lambda x: x.get("count", 0), reverse=True)]

    album_name_for_mb = metadata.get("album", "")
    if album_name_for_mb or pinned_release:
        artist_key = (pp.get("batch_artist_name") or artist_name).lower().strip()
        normalized_album_key = normalize_album_cache_key(album_name_for_mb)
        rc_key_norm = (normalized_album_key, artist_key)
        rc_key_exact = (album_name_for_mb.lower().strip(), artist_key)
        release_mbid = metadata.get("musicbrainz_release_id")
        if not release_mbid:
            with mb_release_cache_lock:
                cached = _bounded_cache_get(mb_release_cache, rc_key_norm)
                if cached is None:
                    cached = _bounded_cache_get(mb_release_cache, rc_key_exact)
                if cached:
                    release_mbid = cached
                else:
                    # Persistent cache check BEFORE the live MB lookup. If a
                    # previous SoulSync run already resolved this album's
                    # release MBID, reuse it — guarantees every track of the
                    # same album gets the SAME MUSICBRAINZ_ALBUMID tag, even
                    # across server restarts and after the in-memory bounded
                    # cache evicts the entry. Strictly additive: any failure
                    # in the persistent lookup falls through to the live MB
                    # query exactly as today.
                    try:
                        from core.metadata import album_mbid_cache as _persisted_cache
                        persisted = _persisted_cache.lookup(normalized_album_key, artist_key)
                    except Exception:
                        persisted = None

                    if persisted:
                        release_mbid = persisted
                    else:
                        barcode_for_mb = metadata.get("barcode") or metadata.get("upc")
                        if barcode_for_mb and hasattr(mb_service.mb_client, "search_release_by_barcode"):
                            b_res = _call_source_lookup("MusicBrainz barcode", mb_service.mb_client.search_release_by_barcode, barcode_for_mb)
                            if b_res and b_res[0].get("id"):
                                release_mbid = b_res[0]["id"]
                        if not release_mbid:
                            # the synced release's song count tells same-titled
                            # releases apart (a digital album and its vinyl, #2475)
                            rc_result = _call_source_lookup("MusicBrainz release", mb_service.match_release,
                                                            album_name_for_mb, artist_name,
                                                            track_count=_whole_count(metadata.get("total_tracks")))
                            if rc_result and rc_result.get("mbid"):
                                release_mbid = rc_result["mbid"]

                    if release_mbid:
                        _bounded_cache_set(mb_release_cache, rc_key_norm, release_mbid, _MB_RELEASE_CACHE_MAX_ENTRIES)
                        _bounded_cache_set(mb_release_cache, rc_key_exact, release_mbid, _MB_RELEASE_CACHE_MAX_ENTRIES)
                        # Also persist for future SoulSync runs. Defensive
                        # try/except so a DB write failure can't block the
                        # in-memory store + tag write that follow.
                        try:
                            from core.metadata import album_mbid_cache as _persisted_cache
                            _persisted_cache.record(normalized_album_key, artist_key, release_mbid)
                        except Exception as e:
                            logger.debug("MBID cache persist failed: %s", e)
        pp["release_mbid"] = release_mbid or ""
        if pp["release_mbid"]:
            pp["id_tags"]["MUSICBRAINZ_RELEASE_ID"] = pp["release_mbid"]

    if pp["release_mbid"]:
        with mb_release_detail_cache_lock:
            release_detail = _bounded_cache_get(mb_release_detail_cache, pp["release_mbid"])
        if release_detail is None:
            release_detail = _call_source_lookup(
                "MusicBrainz release details",
                mb_service.mb_client.get_release,
                pp["release_mbid"],
                includes=["release-groups", "labels", "media", "artist-credits", "recordings", "genres"],
            ) or {}
            if release_detail and (not pinned_release or release_detail.get("id") == pinned_release):
                with mb_release_detail_cache_lock:
                    _bounded_cache_set(mb_release_detail_cache, pp["release_mbid"], release_detail, _MB_RELEASE_DETAIL_CACHE_MAX_ENTRIES)
        if pinned_release and release_detail.get("id") != pinned_release:
            release_detail = {}
        # a release found by name has to be by this artist. the album preflight
        # and match_release both go by title, so "Mammoth" by Mammoth Mammoth
        # handed its date, label and recordings to every track (#1426)
        from core.metadata.musicbrainz_tags import release_by_artist
        expected_artists = [pp.get("batch_artist_name"), artist_name, metadata.get("album_artist")]
        if (release_detail and not pinned_release
                and not release_by_artist(release_detail, expected_artists, pp.get("artist_mbid"),
                                          mbid_name=track_artist_name)):
            logger.info("MusicBrainz release %s is not by '%s'; not using it",
                        pp["release_mbid"], pp.get("batch_artist_name") or artist_name)
            release_detail = {}
            pp["release_mbid"] = ""
            pp["id_tags"].pop("MUSICBRAINZ_RELEASE_ID", None)
        if release_detail:
            rg = release_detail.get("release-group", {})
            original_date = rg.get("first-release-date", "")
            if not pp["release_year"] and original_date[:4].isdigit():
                pp["release_year"] = original_date[:4]
            media_list = release_detail.get("media", [])
            track_num = metadata.get("track_number")
            disc_num = metadata.get("disc_number") or 1
            if track_num and media_list:
                try:
                    track_num_int = int(track_num)
                    disc_num_int = int(disc_num)
                    for medium in media_list:
                        if medium.get("position", 1) == disc_num_int:
                            for mtrack in (medium.get("tracks") or medium.get("track-list", [])):
                                if mtrack.get("position") == track_num_int:
                                    from core.metadata.musicbrainz_tags import track_matches_title, track_title_agrees
                                    # the slot must hold this song, or another edition's
                                    # recording and credits land on it (#1426)
                                    agrees = track_matches_title if pinned_release else track_title_agrees
                                    if not agrees(track_title, mtrack):
                                        break
                                    if mtrack.get("id"):
                                        pp["id_tags"]["MUSICBRAINZ_RELEASETRACKID"] = mtrack["id"]
                                    release_recording = mtrack.get("recording", {})
                                    if release_recording.get("id"):
                                        pp["recording_mbid"] = release_recording["id"]
                                        pp["id_tags"]["MUSICBRAINZ_RECORDING_ID"] = release_recording["id"]
                                        pp["recording_disambiguation"] = (
                                            release_recording.get("disambiguation") or ""
                                        ).strip()
                                    break
                            break
                except (ValueError, TypeError):
                    pass

    if pp["release_mbid"] and release_detail:
        from core.metadata.musicbrainz_tags import release_tags, credit_tags, media_by_disc
        # #2259: When a release has an explicit release-level artist-credit (e.g.
        # "12th Planet" on an EP where track 2 is by "DJ Evol"), ensure album_artist
        # reflects the release artist rather than leaking the track artist into
        # ALBUMARTIST.
        _rel_ac = [c for c in (release_detail.get("artist-credit") or []) if isinstance(c, dict)]
        # #1510's sort names follow the album artist(s) the PRIMARY source
        # settled on, so they're read before #2259 can replace the album artist
        # with the release's credit (a credit string matches no single artist,
        # which silently dropped ALBUMARTISTSORT)
        _primary_album_names = [n for n in dict.fromkeys(
            [metadata.get("album_artist")] + list(metadata.get("_album_artists_list") or [])) if n]
        if _rel_ac:
            _rel_parts = []
            for _c in _rel_ac:
                # the name the release is credited under, same as the leak
                # check below. the artist's own name (铁痕电台-MSR) split the
                # album from tracks tagged "Metal Scar Radio" (#2389)
                _cname = _c.get("name") or (_c.get("artist") or {}).get("name") or ""
                if _cname:
                    _rel_parts.append(_cname + (_c.get("joinphrase") or ""))
            _rel_artist = "".join(_rel_parts).strip()
            _cur_aa = (metadata.get("album_artist") or "").strip()
            _cur_tr = (metadata.get("artist") or "").strip()
            # the album artist is only a LEAK of the track artist when the
            # track's artist isn't one of the release's own artists (DJ Evol
            # on 12th Planet's EP). when it is one of them (Duquesa on
            # "Duquesa & Jovem Dex"), the primary source chose the release's
            # primary artist on purpose, and #1510's sort names follow it:
            # replacing it with the whole credit dropped ALBUMARTISTSORT.
            # both the name the release is credited under and the artist's own
            # name count. an artist filed under another script (铁痕电台-MSR,
            # credited "Metal Scar Radio") read as a leak and lost the right
            # album artist (#2389)
            _rel_names = {str(_n).casefold()
                          for _c in _rel_ac
                          for _n in (_c.get("name"), (_c.get("artist") or {}).get("name"))
                          if _n}
            _fixed = release_album_artist(_cur_aa, _cur_tr, _rel_artist, _rel_names)
            if _fixed:
                metadata["album_artist"] = _fixed
        # #1510: ALBUMARTISTSORT names the sort names of the album artist(s)
        # the primary source settled on (album_artist, plus the full list when
        # the album context names more than one) — or is left out entirely
        # when no credit matches, instead of sorting under the whole credit.
        album_names = _primary_album_names
        rel_tags = release_tags(release_detail, album_artist_names=album_names or None)
        pp["id_tags"].update(rel_tags)
        # every disc's format, for $media (the MEDIA tag only names the first)
        pp["release_media"] = media_by_disc(release_detail)
        if "MUSICBRAINZ_ALBUMCOMMENT" not in rel_tags:
            pp.setdefault("clear_tags", set()).add("MUSICBRAINZ_ALBUMCOMMENT")
        # Recording details must correspond to the final release recording,
        # not the earlier name-search result (which can be a different version).
        if pp["recording_mbid"]:
            final_recording = (details if searched_recording == pp["recording_mbid"] else _call_source_lookup(
                "MusicBrainz selected recording", mb_service.mb_client.get_recording,
                pp["recording_mbid"], includes=["isrcs", "genres", "artist-credits"],
            )) or {}
            pp["isrc"] = (final_recording.get("isrcs") or [None])[0]
            pp["mb_isrcs"] = final_recording.get("isrcs") or []
            pp["mb_genres"] = [g["name"] for g in sorted(final_recording.get("genres", []), key=lambda g: g.get("count", 0), reverse=True)]
            recording_disambiguation = (final_recording.get("disambiguation") or "").strip()
            if "disambiguation" in final_recording:
                pp["recording_disambiguation"] = recording_disambiguation
            # #1510: ARTISTSORT keeps only the sort names of the credited
            # artists that match the primary source's artist list — or is
            # left out entirely when nothing matches — so the sort tag names
            # the same artists ARTIST/ARTISTS do (#1425 did ARTISTS).
            pp["id_tags"].update(credit_tags(final_recording.get("artist-credit"),
                                             expected_names=metadata.get("_artists_list")))
            # #1536: the recording's disambiguation ("acoustic", "live") —
            # track-level mirror of MUSICBRAINZ_ALBUMCOMMENT. Already in the
            # fetched recording dict; no extra lookup needed.
            if recording_disambiguation:
                pp["id_tags"]["MUSICBRAINZ_TRACKCOMMENT"] = recording_disambiguation
            elif final_recording:
                pp.setdefault("clear_tags", set()).add("MUSICBRAINZ_TRACKCOMMENT")

    # Genre fallback chain: most MusicBrainz recordings don't carry genres at
    # the track level, but releases and artists usually do. If the recording
    # came back empty, try the release; if that's empty too, fetch the artist
    # with `includes=['genres']` and use that.
    _release_detail_for_genres = locals().get("release_detail")
    if not pp["mb_genres"] and _release_detail_for_genres:
        pp["mb_genres"] = [
            g["name"] for g in sorted(
                _release_detail_for_genres.get("genres", []), key=lambda x: x.get("count", 0), reverse=True,
            )
        ]
    if not pp["mb_genres"] and pp.get("artist_mbid"):
        artist_detail = _cached_mb_artist_details(mb_service, pp["artist_mbid"])
        if artist_detail:
            pp["mb_genres_from_artist"] = True
            pp["mb_genres"] = [
                g["name"] for g in sorted(
                    artist_detail.get("genres", []), key=lambda x: x.get("count", 0), reverse=True,
                )
            ]


def _note_id_tag_name(pp: dict, tag: str, name: Any) -> None:
    """the provider's own name for the artist id a source put in ``tag``"""
    if isinstance(name, str) and name.strip():
        pp.setdefault("id_tag_names", {})[tag] = name.strip()


# a provider artist-id tag, and the tag that names that artist beside it
_ALBUM_ARTIST_ID_TAGS = frozenset({"MUSICBRAINZ_ALBUMARTISTID"})


def _artist_id_tag_provider(tag: str) -> str:
    if tag == "MUSICBRAINZ_ALBUMARTISTID":
        return "musicbrainz"
    return tag[:-len("_ARTIST_ID")].lower() if tag.endswith("_ARTIST_ID") else ""


def drop_misfit_artist_id_tags(pp: dict, metadata: dict, context: Optional[dict]) -> list:
    """A provider artist-id tag is left out (or swapped for the right id)
    when it is provably someone else's than the artist the file names beside
    it: ARTIST for a track artist id, ALBUMARTIST for an album artist id
    (#2762).

    The Mulan soundtrack's songs were tagged ARTIST "Lea Salonga, ..." with
    DEEZER_ARTIST_ID 159582732, the track's main artist "Mulan - Cast": a file
    that told anything reading it the cast's id was hers. The names an id goes
    by are what the source said for it (``pp["id_tag_names"]``) and every name
    the download pairs it with. Proof that it's someone else's: one of them is
    a production's group credit, or another artist this file or download
    credits apart from the tag's. Then the credited artist's own id from the
    source's credit list takes its place (``pp["id_tag_choices"]``), else the
    tag is left out. A spelling difference ("P!nk" / "Pink") is no proof and
    the id stays. A list-valued id (musicbrainz' per-credit ids) was matched
    to the credits by name already. Returns the tags changed."""
    from core.library2.artist_id_names import (
        could_be,
        distinct_markers,
        download_id_names,
        id_names_fit_credits,
        is_ensemble_credit,
        names_agree,
    )
    tags = pp.get("id_tags") or {}
    known = pp.get("id_tag_names") or {}
    choices = pp.get("id_tag_choices") or {}
    swap = metadata.get("_library_names") if isinstance(metadata.get("_library_names"), dict) else {}
    track_credits = [metadata.get("artist")] + list(metadata.get("_artists_list") or [])
    album_credits = [metadata.get("album_artist")] + list(metadata.get("_album_artists_list") or [])
    ctx_credits = []
    _credit_list = (context or {}).get("_source_track_credits") if isinstance(context, dict) else None
    if isinstance(_credit_list, dict):
        ctx_credits = [a.get("name") for a in _credit_list.get("artists") or [] if isinstance(a, dict)]
    changed = []
    for tag in list(tags):
        provider = _artist_id_tag_provider(tag)
        value = tags.get(tag)
        if not provider or not isinstance(value, str) or not value.strip():
            continue
        album_tag = tag in _ALBUM_ARTIST_ID_TAGS
        credits = [c for c in (album_credits if album_tag else track_credits)
                   if isinstance(c, str) and c.strip()]
        if not credits:
            continue
        names = [known[tag]] if known.get(tag) else []
        names += download_id_names(context or {}, value.strip(), source=provider)
        if id_names_fit_credits(names, credits, library_names=swap):
            continue
        others = [c for c in (track_credits if album_tag else album_credits) + ctx_credits
                  + [n for _pid, n in choices.get(tag, ())]
                  if isinstance(c, str) and c.strip()
                  and not any(could_be(c, mine) for mine in credits)]
        proof = next((n for n in names if is_ensemble_credit(n)
                      or any(names_agree(n, other) for other in others)
                      # the act's "Jr." or a tribute to it: someone else
                      or any(could_be(n, c) and distinct_markers(n) != distinct_markers(c)
                             for c in credits)), None)
        if not proof:
            continue            # spelled another way: not proof, the id stays
        own = next((pid for pid, name in choices.get(tag, ())
                    if pid != value and any(names_agree(name, c) for c in credits)), None)
        if own:
            tags[tag] = own
            logger.info("Metadata: %s %s is %r, not the file's %r: the credited artist's %s instead (#2762)",
                        tag, value, proof, credits[0], own)
        else:
            tags.pop(tag, None)
            logger.info("Metadata: %s %s is %r, not the file's %r: left out (#2762)",
                        tag, value, proof, credits[0])
        changed.append(tag)
    return changed


def _deezer_upgrade_track_id(source: Any, source_ids: dict, track_info: Any,
                             original_search: Any) -> tuple:
    """the deezer track whose contributors can give a one-artist credit its
    full list, and whether it came only from where the file was downloaded.

    a deezer-sourced import's own track id; else a track dict that says its
    provider is deezer (a search hit carries "provider", which the import's
    source never read); else the deezer download the file came from. a single
    song from search got "Lea Salonga" for a duet the album download would
    have credited in full (#2785)"""
    if str(source or "").strip().lower() == "deezer" and source_ids.get("track_id"):
        return str(source_ids["track_id"]), False
    for payload in (track_info, original_search):
        if not isinstance(payload, dict):
            continue
        said = str(payload.get("provider") or payload.get("source") or payload.get("_source") or "")
        if said.strip().lower() == "deezer" and str(payload.get("id") or "").strip().isdigit():
            return str(payload["id"]).strip(), False
    meta = original_search.get("_source_metadata") if isinstance(original_search, dict) else None
    provenance = _deezer_provenance_id(meta)
    if provenance:
        return provenance, True
    return "", False


def _deezer_track_contributors(track_id: str) -> Optional[dict]:
    """a deezer track's title and every artist it credits, for the contributors
    upgrade. any cached /track/<id> answer with a contributors list will do
    (the full-payload check get_track_details makes is for its other fields,
    and its album artist lookup can cost a second call); otherwise one call
    through the client, inside the shared deezer budget (#2785)"""
    try:
        from core.metadata.cache import get_metadata_cache
        cached = get_metadata_cache().get_entity('deezer', 'track', str(track_id))
    except Exception:  # noqa: BLE001 - no cache: ask deezer
        cached = None
    if isinstance(cached, dict) and isinstance(cached.get('contributors'), list) and cached.get('title'):
        from core.deezer_client import contributor_names
        artist = cached.get('artist') if isinstance(cached.get('artist'), dict) else {}
        return {'name': cached['title'], 'raw_data': cached,
                'artists': contributor_names(cached['contributors'], artist.get('name') or '')}
    from core.metadata import get_deezer_client
    deezer = get_deezer_client()
    return deezer.get_track_details(str(track_id)) if deezer else None


def _deezer_provenance_id(provenance) -> str:
    """The deezer track id of the item the user actually picked, or "".

    Only when the download CAME from deezer. A tidal download carries a tidal
    id, and using it to ask deezer about a track would be worse than the text
    search it replaces.
    """
    if not isinstance(provenance, dict):
        return ""
    if (provenance.get("source") or "").strip().lower() != "deezer":
        return ""
    return str(provenance.get("track_id") or "").strip()


def _process_deezer_source(pp: dict, metadata: dict, cfg, runtime, track_title: str,
                           artist_name: str, provenance=None, audio_file=None) -> None:
    if cfg.get("deezer.embed_tags", True) is False:
        return

    deezer_worker = getattr(runtime, "deezer_worker", None)
    dz_client = deezer_worker.client if deezer_worker else None
    if not dz_client:
        return

    # If the download came from deezer we already know exactly which track this
    # is - it is the one the user picked, and its id rode along on the search
    # result. Asking deezer to find it again by artist and title is guesswork
    # over a fact: it is a text query, and a remix suffix or a differently
    # credited artist can hide the song from it. When that happened no deezer id was
    # embedded at all, for a track downloaded from deezer.
    #
    # This is the same trade tidal and hifi already make, one step short: their
    # download response carries the whole tag set so they skip the api entirely,
    # while deezer's carries only ids, so the details call still happens. It
    # just asks about a known id instead of a guessed one.
    dz_track_id = _deezer_provenance_id(provenance)
    dz_result = None

    if not dz_track_id:
        if not track_title or not artist_name:
            return
        dz_result = _own_song(pp, metadata, "Deezer", track_title, artist_name, audio_file,
                              by_isrc=dz_client.tracks_by_isrc, picking=dz_client.search_track)
        if not dz_result:
            return
        dz_track_id = dz_result["id"]

    pp["id_tags"]["DEEZER_TRACK_ID"] = str(dz_track_id)

    dz_artist_id = None
    if dz_result is not None:
        dz_artist_id = dz_result.get("artist", {}).get("id")
    elif isinstance(provenance, dict):
        dz_artist_id = provenance.get("artist_id")
    if dz_artist_id:
        pp["id_tags"]["DEEZER_ARTIST_ID"] = str(dz_artist_id)
        if dz_result is not None:
            _note_id_tag_name(pp, "DEEZER_ARTIST_ID", (dz_result.get("artist") or {}).get("name"))

    dz_details = _call_source_lookup("Deezer track details", dz_client.get_track_details, dz_track_id)
    if dz_details:
        # whose id the main-artist id is, and the song's own credits with
        # theirs: the tag must name the artist the file does (#2762)
        _raw = dz_details.get("raw_data") if isinstance(dz_details.get("raw_data"), dict) else {}
        _main = _raw.get("artist") if isinstance(_raw.get("artist"), dict) else {}
        if dz_artist_id and str(_main.get("id") or "") == str(dz_artist_id):
            _note_id_tag_name(pp, "DEEZER_ARTIST_ID", _main.get("name"))
        _choices = [(str(c.get("id")), str(c.get("name"))) for c in (_raw.get("contributors") or [])
                    if isinstance(c, dict) and c.get("id") and c.get("name")]
        if _main.get("id") and _main.get("name"):
            _choices.append((str(_main["id"]), str(_main["name"])))
        if _choices:
            pp.setdefault("id_tag_choices", {})["DEEZER_ARTIST_ID"] = _choices
        bpm_val = dz_details.get("bpm")
        if bpm_val and bpm_val > 0:
            pp["deezer_bpm"] = bpm_val
        dz_isrc = dz_details.get("isrc")
        if dz_isrc:
            pp["deezer_isrc"] = dz_isrc

    if not pp["release_year"]:
        # The search path reads the album off the search result, exactly as it
        # always did. The details call is consulted ONLY on the provenance path,
        # where there is no search result to read - deliberately not used as an
        # extra fallback for the search path, so that path stays byte for byte
        # what it was before provenance existed.
        if dz_result is not None:
            dz_album = dz_result.get("album", {})
        else:
            dz_album = (dz_details or {}).get("album", {})
        dz_release = (dz_album.get("release_date", "") if isinstance(dz_album, dict) else "") or ""
        if len(dz_release) >= 4 and dz_release[:4].isdigit():
            pp["release_year"] = dz_release[:4]


def _process_jiosaavn_source(pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str,
                             audio_file=None) -> None:
    from core.metadata.registry import get_jiosaavn_client, is_jiosaavn_enabled
    if not is_jiosaavn_enabled():
        return
    if cfg.get("jiosaavn.embed_tags", True) is False:
        return
    if not track_title or not artist_name:
        return

    jiosaavn_worker = getattr(runtime, "jiosaavn_worker", None)
    js_client = jiosaavn_worker.client if jiosaavn_worker else None
    if not js_client:
        js_client = get_jiosaavn_client()
    if not js_client:
        return

    js_result = _own_song(pp, metadata, "JioSaavn", track_title, artist_name, audio_file,
                          lambda artist, title: js_client.search_tracks(f"{artist} {title}", 5))
    if js_result:
        pp["id_tags"]["JIOSAAVN_TRACK_ID"] = str(js_result.id)
        details = _call_source_lookup(
            "JioSaavn track details", js_client.get_track_details, str(js_result.id),
        )
        if details:
            album_id = details.get("album_id")
            if album_id:
                pp["id_tags"]["JIOSAAVN_ALBUM_ID"] = str(album_id)
            if cfg.get("jiosaavn.tags.artist_id", True):
                artist_id = details.get("artist_id")
                if artist_id:
                    pp["id_tags"]["JIOSAAVN_ARTIST_ID"] = str(artist_id)
        if not pp["release_year"]:
            release = (getattr(js_result, 'release_date', None) or '') or ''
            if len(str(release)) >= 4 and str(release)[:4].isdigit():
                pp["release_year"] = str(release)[:4]


def _process_audiodb_source(pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str,
                            audio_file=None) -> None:
    if cfg.get("audiodb.embed_tags", True) is False:
        return
    if not track_title or not artist_name:
        return

    audiodb_worker = getattr(runtime, "audiodb_worker", None)
    adb_client = audiodb_worker.client if audiodb_worker else None
    if not adb_client:
        return
    from core.audiodb_client import as_record

    def search(artist, title):
        found = as_record(adb_client.search_track(artist, title))
        return [found] if found else []

    # its MusicBrainz ids go into the file, so a remix must not pass for the song
    adb_result = _own_song(pp, metadata, "AudioDB", track_title, artist_name, audio_file, search)
    if adb_result:
        adb_track_id = adb_result.get("idTrack")
        if adb_track_id:
            pp["id_tags"]["AUDIODB_TRACK_ID"] = str(adb_track_id)
        adb_mb_track = adb_result.get("strMusicBrainzID")
        if adb_mb_track and "MUSICBRAINZ_RECORDING_ID" not in pp["id_tags"]:
            pp["id_tags"]["MUSICBRAINZ_RECORDING_ID"] = adb_mb_track
            pp["recording_mbid"] = adb_mb_track
        adb_mb_artist = adb_result.get("strMusicBrainzArtistID")
        if adb_mb_artist and "MUSICBRAINZ_ARTIST_ID" not in pp["id_tags"]:
            pp["id_tags"]["MUSICBRAINZ_ARTIST_ID"] = adb_mb_artist
            pp["artist_mbid"] = adb_mb_artist
        pp["audiodb_mood"] = adb_result.get("strMood") or None
        pp["audiodb_style"] = adb_result.get("strStyle") or None
        pp["audiodb_genre"] = adb_result.get("strGenre") or None


def _own_song(pp: dict, metadata: dict, label: str, track_title: str, artist_name: str, audio_file,
              search=None, by_isrc=None, picking=None) -> Any:
    """What a service has for this song, None when it has nothing of it.

    A search answers with whatever is called the same, its best title first:
    another artist's song one time in three, and that one's isrc and copyright
    went into the file (#2974). ``search`` gets an artist and a title,
    ``by_isrc`` an isrc; ``picking`` is a search that takes the choice too.

    docs/library-v2-data-flow.md, "Is this really it?"."""
    from core.library2.ours import Ours
    from core.library2.whose import real_names
    names = real_names((artist_name, metadata.get("artist")))
    if not names:
        return None
    isrc, length = _file_probe(pp, audio_file)
    codes = [code for code in (isrc, metadata.get("isrc")) if code]
    ours = Ours.named(label.lower(), names, codes=codes, length=length)

    def pick(answer):
        return ours.pick(track_title, answer, lambda title: _names_match(title, track_title))

    code = next(iter(codes), pp.get("isrc"))
    found = pick(_call_source_lookup(f"{label} track by isrc", by_isrc, str(code))) if by_isrc and code else None
    if not found and picking:
        return _call_source_lookup(f"{label} track", picking, names[0], track_title, pick)
    return found or pick(_call_source_lookup(f"{label} track", search, names[0], track_title))


def _process_tidal_source(pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str,
                          audio_file=None) -> None:
    if cfg.get("tidal.embed_tags", True) is False:
        return
    if not track_title or not artist_name:
        return

    tidal_client = getattr(runtime, "tidal_client", None)
    if not (tidal_client and tidal_client.is_authenticated()):
        return
    song = _own_song(pp, metadata, "Tidal", track_title, artist_name, audio_file,
                     tidal_client.find_tracks, tidal_client.tracks_by_isrc)
    if not song:
        return
    pp["id_tags"]["TIDAL_TRACK_ID"] = str(song["id"])
    artists = [(artist["id"], artist["name"]) for artist in song.get("artists") or []]
    if artists:
        pp["id_tags"]["TIDAL_ARTIST_ID"] = artists[0][0]
        _note_id_tag_name(pp, "TIDAL_ARTIST_ID", artists[0][1])
        pp.setdefault("id_tag_choices", {})["TIDAL_ARTIST_ID"] = artists
    pp["tidal_isrc"] = song.get("isrc")
    td_bpm = song.get("bpm")
    if td_bpm and td_bpm > 0:
        pp["tidal_bpm"] = td_bpm
    td_copyright = song.get("copyright")
    if isinstance(td_copyright, dict):
        td_copyright = td_copyright.get("text", td_copyright.get("name", ""))
    pp["tidal_copyright"] = td_copyright or None


def _process_hifi_source(pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str,
                         audio_file=None) -> None:
    if cfg.get("hifi.embed_tags", True) is False:
        return
    if not track_title or not artist_name:
        return

    hifi_client = getattr(runtime, "hifi_client", None)
    if not hifi_client:
        return
    hifi_track = _own_song(pp, metadata, "HiFi", track_title, artist_name, audio_file,
                           lambda artist, title: hifi_client.search_tracks(title, artist))
    if not hifi_track:
        return
    hifi_track_id = hifi_track.get("id")
    if hifi_track_id:
        pp["id_tags"]["HIFI_TRACK_ID"] = str(hifi_track_id)
    hifi_artist_id = hifi_track.get("artist_id")
    if hifi_artist_id:
        pp["id_tags"]["HIFI_ARTIST_ID"] = str(hifi_artist_id)
        _note_id_tag_name(pp, "HIFI_ARTIST_ID", hifi_track.get("artist"))
    if hifi_track_id:
        hifi_details = _call_source_lookup("HiFi track details", hifi_client.get_track_info, hifi_track_id)
        if hifi_details:
            hifi_isrc = hifi_details.get("isrc")
            if hifi_isrc:
                pp["hifi_isrc"] = hifi_isrc
            hifi_bpm = hifi_details.get("bpm")
            if hifi_bpm and hifi_bpm > 0:
                pp["hifi_bpm"] = hifi_bpm
            hifi_copyright = hifi_details.get("copyright")
            if hifi_copyright:
                pp["hifi_copyright"] = hifi_copyright
    if not pp["release_year"]:
        hifi_album_id = hifi_track.get("album_id")
        if hifi_album_id:
            hifi_album = _call_source_lookup("HiFi album", hifi_client.get_album, hifi_album_id)
            if hifi_album:
                hifi_release = str(hifi_album.get("release_date", "") or "")
                if len(hifi_release) >= 4 and hifi_release[:4].isdigit():
                    pp["release_year"] = hifi_release[:4]


def _process_qobuz_source(pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str,
                          audio_file=None) -> None:
    if cfg.get("qobuz.embed_tags", True) is False:
        return
    if not track_title or not artist_name:
        return

    qobuz_worker = getattr(runtime, "qobuz_enrichment_worker", None)
    qz_client = qobuz_worker.client if qobuz_worker else None
    if not (qz_client and qz_client.is_authenticated()):
        return
    qz_result = _own_song(pp, metadata, "Qobuz", track_title, artist_name, audio_file, qz_client.find_tracks)
    if not qz_result:
        return
    qz_performer = qz_result.get("performer") or {}
    if not isinstance(qz_performer, dict):
        qz_performer = {}
    qz_track_id = qz_result.get("id")
    if qz_track_id:
        pp["id_tags"]["QOBUZ_TRACK_ID"] = str(qz_track_id)
    if qz_performer.get("id"):
        pp["id_tags"]["QOBUZ_ARTIST_ID"] = str(qz_performer["id"])
        _note_id_tag_name(pp, "QOBUZ_ARTIST_ID", qz_performer.get("name"))
    qz_isrc = qz_result.get("isrc")
    if isinstance(qz_isrc, dict):
        qz_isrc = qz_isrc.get("value", qz_isrc.get("id", ""))
    if qz_isrc:
        pp["qobuz_isrc"] = qz_isrc
    qz_copyright = qz_result.get("copyright")
    if isinstance(qz_copyright, dict):
        qz_copyright = qz_copyright.get("text", qz_copyright.get("name", ""))
    if isinstance(qz_copyright, str):
        pp["qobuz_copyright"] = qz_copyright
    qz_album = qz_result.get("album", {})
    if isinstance(qz_album, dict):
        qz_label_info = qz_album.get("label", {})
        if isinstance(qz_label_info, dict) and qz_label_info.get("name"):
            pp["qobuz_label"] = qz_label_info["name"]
        if not pp["release_year"]:
            qz_release = str(qz_album.get("release_date_original", "") or "")
            if not qz_release:
                qz_ts = qz_album.get("released_at")
                if qz_ts and isinstance(qz_ts, (int, float)) and qz_ts > 0:
                    import datetime as _dt

                    qz_release = str(_dt.datetime.utcfromtimestamp(qz_ts).year)
            if len(qz_release) >= 4 and qz_release[:4].isdigit():
                pp["release_year"] = qz_release[:4]


def _process_lastfm_source(pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str) -> None:
    if cfg.get("lastfm.embed_tags", True) is False:
        return
    if not track_title or not artist_name:
        return

    lastfm_worker = getattr(runtime, "lastfm_worker", None)
    lf_client = lastfm_worker.client if lastfm_worker else None
    if not lf_client:
        return
    lf_result = _call_source_lookup("Last.fm track", lf_client.get_track_info, artist_name, track_title)
    if lf_result:
        lf_url = lf_result.get("url")
        if lf_url:
            pp["lastfm_url"] = lf_url
        lf_toptags = lf_result.get("toptags", {})
        if isinstance(lf_toptags, dict):
            tag_list = lf_toptags.get("tag", [])
            if isinstance(tag_list, list):
                pp["lastfm_tags"] = [tag.get("name", "") for tag in tag_list if isinstance(tag, dict) and tag.get("name")]
            elif isinstance(tag_list, dict) and tag_list.get("name"):
                pp["lastfm_tags"] = [tag_list["name"]]


def _process_genius_source(pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str,
                           audio_file=None) -> None:
    if cfg.get("genius.embed_tags", True) is False:
        return
    if not track_title or not artist_name:
        return

    import core.genius_client as _genius_module

    if time.time() < _genius_module._rate_limit_until:
        logger.info("Genius rate-limited, skipping (non-blocking)")
        return
    genius_worker = getattr(runtime, "genius_worker", None)
    g_client = genius_worker.client if genius_worker else None
    if not g_client:
        return
    g_result = _own_song(pp, metadata, "Genius", track_title, artist_name, audio_file, lambda artist, title: [
        _genius_module.as_record(hit["result"]) for hit in g_client.search(f"{artist} {title}", per_page=5) or ()
        if hit.get("result")])
    if g_result:
        g_id = g_result.get("id")
        if g_id:
            pp["id_tags"]["GENIUS_TRACK_ID"] = str(g_id)
        g_url = g_result.get("url")
        if g_url:
            pp["genius_url"] = g_url


def _process_bandcamp_source(pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str,
                             audio_file=None) -> None:
    from core.metadata.registry import is_source_enabled
    if not is_source_enabled("bandcamp"):
        return
    if cfg.get("bandcamp.embed_tags", True) is False:
        return
    if not track_title or not artist_name:
        return

    bandcamp_worker = getattr(runtime, "bandcamp_worker", None)
    bc_client = bandcamp_worker.client if bandcamp_worker else None
    if not bc_client:
        return

    def one(search):
        return lambda artist, title: [found] if (found := search(artist, title)) else []

    bc_result = _own_song(pp, metadata, "Bandcamp", track_title, artist_name, audio_file, one(bc_client.search_track))
    if not bc_result:
        # Fall back to the containing album — a release's JSON-LD is the
        # richer object (full tracklist + tags/label/credits in one fetch),
        # so a track that doesn't independently surface in track search
        # often still resolves via its album.
        album_name = metadata.get("album", "")
        if album_name:
            bc_result = _own_song(pp, metadata, "Bandcamp", album_name, artist_name, None, one(bc_client.search_album))

    if bc_result:
        bc_url = bc_result.get("url")
        if bc_url:
            pp["bandcamp_url"] = bc_url
        bc_tags = bc_result.get("tags")
        if bc_tags:
            pp["bandcamp_tags"] = list(bc_tags)
        bc_label = bc_result.get("label")
        if bc_label:
            pp["bandcamp_label"] = bc_label


def _known_isrc(pp: dict, metadata: dict, audio_file=None) -> Optional[str]:
    """the isrc any earlier source, the download or the file already has."""
    for value in (pp.get("isrc"), pp.get("deezer_isrc"), pp.get("tidal_isrc"), pp.get("hifi_isrc"),
                  pp.get("qobuz_isrc"), metadata.get("isrc")):
        if value:
            return str(value)
    if audio_file is not None:
        try:
            return _isrc_tag_value(audio_file)
        except Exception:
            return None
    return None


def _process_beatport_source(pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str,
                             audio_file=None) -> None:
    """bpm, key, label, catalog number and genre from beatport, for the exact
    recording (core/beatport/enrich.py). free when the track came in through a
    beatport list; a beatport search only for tracks that look electronic,
    unless beatport.search_all_tracks is on."""
    if cfg.get("beatport.embed_tags", True) is False:
        return
    isrc = _known_isrc(pp, metadata, audio_file)
    if not isrc:
        return
    from core.beatport.enrich import lookup, looks_electronic
    genres = (list(pp.get("mb_genres") or []) + list(pp.get("lastfm_tags") or [])
              + list(pp.get("bandcamp_tags") or [])
              + [pp.get("audiodb_genre"), pp.get("audiodb_style"), metadata.get("genre")])
    allow_search = cfg.get("beatport.search_all_tracks", False) is True or looks_electronic(genres)
    result = _call_source_lookup("Beatport track", lookup, isrc, artist_name, track_title,
                                 allow_search=allow_search)
    if result:
        pp["beatport"] = result


def _write_initial_key(audio_file, key: str, symbols) -> None:
    tagfields.write(audio_file, symbols, "key", key)


def _process_source_enrichment(source_name: str, pp: dict, metadata: dict, cfg, runtime, track_title: str, artist_name: str, provenance=None, audio_file=None, track_artist_name: str = None) -> None:
    # #1567: lastfm/genius do TRACK-level lookups (track info / song search)
    # — key them on the track artist, not the album artist. Every other
    # source keeps the album_artist-preferred name.
    _track_artist = track_artist_name or artist_name
    if source_name == "musicbrainz":
        _process_musicbrainz_source(pp, metadata, cfg, runtime, track_title, artist_name, audio_file=audio_file)
    elif source_name == "deezer":
        _process_deezer_source(pp, metadata, cfg, runtime, track_title, artist_name, provenance=provenance,
                               audio_file=audio_file)
    elif source_name == "audiodb":
        _process_audiodb_source(pp, metadata, cfg, runtime, track_title, artist_name, audio_file=audio_file)
    elif source_name == "jiosaavn":
        _process_jiosaavn_source(pp, metadata, cfg, runtime, track_title, artist_name, audio_file=audio_file)
    elif source_name == "tidal":
        _process_tidal_source(pp, metadata, cfg, runtime, track_title, artist_name, audio_file=audio_file)
    elif source_name == "hifi":
        _process_hifi_source(pp, metadata, cfg, runtime, track_title, artist_name, audio_file=audio_file)
    elif source_name == "qobuz":
        _process_qobuz_source(pp, metadata, cfg, runtime, track_title, artist_name, audio_file=audio_file)
    elif source_name == "lastfm":
        _process_lastfm_source(pp, metadata, cfg, runtime, track_title, _track_artist)
    elif source_name == "genius":
        _process_genius_source(pp, metadata, cfg, runtime, track_title, _track_artist, audio_file=audio_file)
    elif source_name == "bandcamp":
        _process_bandcamp_source(pp, metadata, cfg, runtime, track_title, artist_name, audio_file=audio_file)
    elif source_name == "beatport":
        _process_beatport_source(pp, metadata, cfg, runtime, track_title, _track_artist, audio_file=audio_file)


def _depot_pick(depot, db, subject, field, **verdict_kwargs):
    """The strongest depot candidate for one field that clears §8's
    promotion floor, or None. Candidates are tried strongest-first;
    the floor itself refuses when more than one survives leg (c),
    when agreement is all a value has, or when a network-reflected
    value lacks this node's own strong verification."""
    if not subject:
        return None
    seen = set()
    for row in depot.get_fields(db, subject, field):
        if row["is_local"]:
            continue
        key = json.dumps(row["value"], sort_keys=True, ensure_ascii=False)
        if key in seen:
            continue
        seen.add(key)
        ok, leg = depot.promotion_verdict(db, subject, field, row["value"],
                                          **verdict_kwargs)
        if ok:
            return row["value"], leg
    return None


def _process_metasync_depot_source(pp: dict, metadata: dict, cfg, runtime,
                                   track_title: str, artist_name: str,
                                   context=None, db=None) -> None:
    """MetaSync depot — the tagging pipeline's FIRST source
    (DESIGN-METADATA §1, §13 step 8).

    The depot holds what the user's MetaSync node collected from the
    metadata network, as labelled candidates. This processor consults
    it before any live search runs; a live search still happens for
    everything the depot cannot promote. Consultation is exact: the
    SoulIDs are computed from the names already matched for this
    file, and on a depot miss with a node connected, one exact ask
    goes to the node and its answer is deposited for the next run.

    Nothing is filled on the network's say-so. Every value goes
    through core.metasync_depot.promotion_verdict (§8's floor):
    strong-verified by the node, or confirmed by a local provider
    fetch checked against an independent key, or the single survivor
    picked by a verified anchor. Fills are empty slots only, and
    every fill is recorded in pp["_depot"]["marks"] so
    embed_source_ids can write the §2.4 network mark — a promoted
    value must never pass itself off as the user's own data.
    """
    if cfg.get("metasync.depot_enabled", True) is False:
        return
    if db is None:
        return
    from core import metasync_depot as depot
    from core.soulid_worker import generate_soul_id

    if depot.is_idle(db, cfg.get):
        # no node and nothing in the depot: most installs, and no work here
        return

    album_title = metadata.get("album") or ""
    artist_sid = generate_soul_id("artist", artist_name) if artist_name else ""
    album_sid = (generate_soul_id("album", artist_name, album_title)
                 if artist_name and album_title else "")
    track_sid = (generate_soul_id("track", artist_name, track_title)
                 if artist_name and track_title else "")
    if not (artist_sid or album_sid or track_sid):
        return

    def _have(subject):
        return bool(subject) and bool(
            depot.get_fields(db, subject))

    if not _have(track_sid) and not _have(album_sid):
        # Depot miss: one exact ask of the node's OWN data and answer
        # cache (instant), deposited for this run. The network ask
        # holds the node's relay round open for its collection window
        # (6s by default), so it never runs here: the misses go to the
        # background asker, which deposits the network's answers for
        # the next file of this album and the next run. An import never
        # waits on the network. A silent network (or no node) is a
        # normal miss.
        subjects = {}
        if track_sid:
            subjects.setdefault("track", []).append(track_sid)
        if album_sid:
            subjects.setdefault("album", []).append(album_sid)
        if artist_sid:
            subjects.setdefault("artist", []).append(artist_sid)
        try:
            depot.collect_subjects(db, cfg.get, subjects, network=False)
        except Exception as e:  # noqa: BLE001 - depot is an optimisation
            logger.debug("metasync depot collect failed: %s", e)
        still_missing = {kind: [s for s in sids if not _have(s)]
                         for kind, sids in subjects.items()}
        still_missing = {k: v for k, v in still_missing.items() if v}
        if still_missing:
            depot.ask_network_soon(db, cfg.get, still_missing)

    marks = []

    def _mark(kind, soul_id, field, value, via="promoted"):
        # pp["_depot"] is published at the FIRST fill, not at the
        # end of the consult: the caller (embed_source_ids) catches
        # this processor's exceptions, so anything published only on
        # successful completion would strand every earlier fill —
        # promoted values written to tags with no §2.4 mark, the
        # exact laundering the mark exists to prevent. The marks
        # list is shared by reference, so later fills keep landing
        # in the published container.
        if not pp.get("_depot"):
            pp["_depot"] = {"marks": marks,
                            "pending_marks": [],
                            "track_sid": track_sid,
                            "album_sid": album_sid,
                            "artist_sid": artist_sid}
        marks.append((kind, soul_id, field, value, via))

    def _mark_pending(kind, soul_id, field, group):
        # A GATED value the pipeline does not own yet (§2.4): the
        # depot supplies the MusicBrainz ID that gates a lookup,
        # and whatever the lookup lands becomes a library value
        # only when the pipeline actually adopts it. The mark is
        # therefore PENDING, keyed by adoption group ("recording"
        # / "release"): embed_source_ids resolves the group against
        # the ID the pipeline ended with and marks only on a match.
        # Published with the first fill like `marks`, for the same
        # stranding reason.
        if not pp.get("_depot"):
            pp["_depot"] = {"marks": marks,
                            "pending_marks": [],
                            "track_sid": track_sid,
                            "album_sid": album_sid,
                            "artist_sid": artist_sid}
        pp["_depot"]["pending_marks"].append(
            (kind, soul_id, field, group))

    def _mb_seed(group, depot_id):
        # The depot hands MusicBrainz a provider ID it did NOT
        # search by name (§2.4's gated lookups): a recording MBID
        # it may fetch details for directly, or an artist MBID
        # that gates match_recording / release_by_artist. Values
        # adopted through the gate carry the mark; the gate ID
        # itself is already marked by the caller's _mark.
        #
        # Who reads what: the MB processor never reads this dict.
        # It detects the artist gate itself — its own artist
        # lookup came back empty, and a depot mark names the
        # artist MBID it is holding — and flags
        # pp["_mb_release_gated"] (plus _mb_searched_recording).
        # The marks block in embed_source_ids reads this dict for
        # exactly one check, the "recording" adoption group: it
        # holds only while the pipeline's recording MBID is still
        # the seeded one. The by-artist pending marks below key
        # off the processor's flag, not this dict.
        pp.setdefault("_mb_depot_ids", {})[group] = str(depot_id)
        if group == "recording":
            _mark_pending("track", track_sid, "isrc", "recording")
            _mark_pending("album", album_sid, "genres", "recording")
        elif group == "artist":
            _mark_pending("track", track_sid, "recording_mbid",
                          "recording_by_artist")
            _mark_pending("album", album_sid, "release_group_mbid",
                          "release_by_artist")
            _mark_pending("album", album_sid, "year",
                          "release_by_artist")
            _mark_pending("track", track_sid, "year",
                          "release_by_artist")

    disc = metadata.get("disc_number") or 1
    track_no = metadata.get("track_number")

    # Local, non-network keys for floor leg (b): what the download's
    # own match already established about this file.
    track_info = get_import_track_info(context)
    local_keys = {}
    file_isrc = (track_info.get("isrc") or "").strip()
    if file_isrc:
        local_keys["isrc"] = file_isrc
    if metadata.get("musicbrainz_recording_id"):
        local_keys["mbid"] = str(metadata["musicbrainz_recording_id"])
    local_album_id = ""
    if (metadata.get("source") or "").strip().lower() == "deezer":
        local_album_id = str(metadata.get("source_album_id") or "")
    elif metadata.get("deezer_album_id"):
        local_album_id = str(metadata["deezer_album_id"])
    if local_album_id and track_no:
        local_keys["album_id"] = local_album_id
        try:
            local_keys["position"] = [int(disc), int(track_no)]
        except (TypeError, ValueError):
            local_keys.pop("album_id", None)

    verdict_ctx = {"album_subject": album_sid or None,
                   "disc": disc, "position": track_no}

    # -- track candidates -------------------------------------------------
    deezer_pick = None
    if track_sid:
        pick = _depot_pick(depot, db, track_sid, "spotify_id", **verdict_ctx)
        if pick and cfg.get("spotify.embed_tags", True) is not False:
            pp["id_tags"].setdefault("SPOTIFY_TRACK_ID", str(pick[0]))
            _mark("track", track_sid, "spotify_id", pick[0])
        deezer_pick = _depot_pick(depot, db, track_sid, "deezer_id",
                                  **verdict_ctx)
        if deezer_pick is None and local_keys:
            # Floor leg (b): spend ONE confirmation fetch by the
            # candidate's own ID, checked against a local key —
            # never against the name or the duration.
            worker = getattr(runtime, "deezer_worker", None)
            dz_client = worker.client if worker else None
            candidates = [r for r in depot.get_fields(db, track_sid, "deezer_id")
                          if not r["is_local"]]
            if dz_client and candidates:
                candidate = str(candidates[0]["value"])
                details = _call_source_lookup(
                    "Deezer track details (depot confirmation)",
                    dz_client.get_track_details, candidate)
                if details:
                    album = details.get("album") or {}
                    response = {
                        "isrc": details.get("isrc"),
                        "album_id": str(album.get("id") or ""),
                        # The client's ENHANCED shape
                        # (deezer_client._build_enhanced_track):
                        # track_number / disc_number. The raw API
                        # names are track_position / disk_number —
                        # reading those here made the position
                        # [disc, None], and the album+position
                        # sub-leg could never pass.
                        "position": [details.get("disc_number") or 1,
                                     details.get("track_number")],
                    }
                    ok, _leg = depot.promotion_verdict(
                        db, track_sid, "deezer_id", candidates[0]["value"],
                        confirmation_response=response,
                        confirmation_fetched_id=candidate,
                        local_keys=local_keys, **verdict_ctx)
                    if ok:
                        deezer_pick = (candidates[0]["value"], "b")
        if deezer_pick:
            slot_was_empty = "DEEZER_TRACK_ID" not in pp["id_tags"]
            pp["id_tags"].setdefault("DEEZER_TRACK_ID", str(deezer_pick[0]))
            _mark("track", track_sid, "deezer_id", deezer_pick[0])
            if slot_was_empty:
                # The steered fetch (§2.4): embed_source_ids hands
                # this ID to the deezer processor as provenance, so
                # the rest of the release data is fetched BY the
                # promoted ID — and what it fills inherits the mark.
                # Only when the promoted ID is the one the file
                # carries: if the slot already held the user's own
                # ID, steering by the depot's would fetch a different
                # track's data over theirs.
                pp["_depot_deezer_id"] = str(deezer_pick[0])
        pick = _depot_pick(depot, db, track_sid, "tidal_id", **verdict_ctx)
        if pick:
            pp["id_tags"].setdefault("TIDAL_TRACK_ID", str(pick[0]))
            _mark("track", track_sid, "tidal_id", pick[0])
        pick = _depot_pick(depot, db, track_sid, "itunes_id", **verdict_ctx)
        if pick and cfg.get("itunes.embed_tags", True) is not False:
            pp["id_tags"].setdefault("ITUNES_TRACK_ID", str(pick[0]))
            _mark("track", track_sid, "itunes_id", pick[0])
        pick = _depot_pick(depot, db, track_sid, "recording_mbid",
                           **verdict_ctx)
        if pick and not pp["recording_mbid"]:
            pp["recording_mbid"] = str(pick[0])
            pp["id_tags"].setdefault("MUSICBRAINZ_RECORDING_ID", str(pick[0]))
            _mark("track", track_sid, "recording_mbid", pick[0])
            _mb_seed("recording", pick[0])
        pick = _depot_pick(depot, db, track_sid, "isrc", **verdict_ctx)
        if pick and not pp["isrc"]:
            pp["isrc"] = str(pick[0])
            _mark("track", track_sid, "isrc", pick[0])

    # -- album candidates ---------------------------------------------------
    if album_sid:
        pick = _depot_pick(depot, db, album_sid, "release_group_mbid",
                           **verdict_ctx)
        if pick:
            pp["id_tags"].setdefault("MUSICBRAINZ_RELEASEGROUPID", str(pick[0]))
            _mark("album", album_sid, "release_group_mbid", pick[0])
            # No _mb_seed for the release group: nothing adopts
            # BY a release-group ID, and a seed would register no
            # pending marks. Gated release-group marks arrive
            # through the artist seed's release_by_artist group.
        pick = _depot_pick(depot, db, album_sid, "spotify_id", **verdict_ctx)
        if pick and cfg.get("spotify.embed_tags", True) is not False:
            pp["id_tags"].setdefault("SPOTIFY_ALBUM_ID", str(pick[0]))
            _mark("album", album_sid, "spotify_id", pick[0])
        pick = _depot_pick(depot, db, album_sid, "itunes_id", **verdict_ctx)
        if pick and cfg.get("itunes.embed_tags", True) is not False:
            pp["id_tags"].setdefault("ITUNES_ALBUM_ID", str(pick[0]))
            _mark("album", album_sid, "itunes_id", pick[0])
        pick = _depot_pick(depot, db, album_sid, "year", **verdict_ctx)
        if pick and not pp["release_year"]:
            # Every other source writes a bare 4-digit year; the
            # depot value is whatever the node sent (a full date, a
            # float). Normalize to the leading year and mark THAT —
            # the value that lands — or the mark's exact comparison
            # against the library's year drops the network bit.
            year_match = re.match(r"\s*(\d{4})", str(pick[0]))
            if year_match:
                pp["release_year"] = year_match.group(1)
                _mark("album", album_sid, "year", year_match.group(1))
                # The year lands on the track too — the file's DATE
                # tag becomes the track row's year at import — so the
                # track kind carries the mark as well.
                _mark("track", track_sid, "year", year_match.group(1))

    # -- artist candidates --------------------------------------------------
    if artist_sid:
        pick = _depot_pick(depot, db, artist_sid, "artist_mbid",
                           **verdict_ctx)
        if pick and not pp["artist_mbid"]:
            pp["artist_mbid"] = str(pick[0])
            pp["id_tags"].setdefault("MUSICBRAINZ_ARTIST_ID", str(pick[0]))
            _mark("artist", artist_sid, "artist_mbid", pick[0])
            _mb_seed("artist", pick[0])
        pick = _depot_pick(depot, db, artist_sid, "spotify_id",
                           **verdict_ctx)
        if pick and cfg.get("spotify.embed_tags", True) is not False:
            pp["id_tags"].setdefault("SPOTIFY_ARTIST_ID", str(pick[0]))
            _mark("artist", artist_sid, "spotify_id", pick[0])
        pick = _depot_pick(depot, db, artist_sid, "deezer_id", **verdict_ctx)
        if pick:
            pp["id_tags"].setdefault("DEEZER_ARTIST_ID", str(pick[0]))
            _mark("artist", artist_sid, "deezer_id", pick[0])

    # -- genres (album first, then artist; each genre clears the floor
    # on its own, disputed ones never ride along) ---------------------------
    genres = []
    for kind, soul_id in (("album", album_sid), ("artist", artist_sid)):
        if not soul_id:
            continue
        kind_genres = []
        seen = set()
        for row in depot.get_fields(db, soul_id, "genres"):
            if row["is_local"]:
                continue
            key = json.dumps(row["value"], sort_keys=True, ensure_ascii=False)
            if key in seen:
                continue
            seen.add(key)
            ok, _leg = depot.promotion_verdict(
                db, soul_id, "genres", row["value"], **verdict_ctx)
            if ok and str(row["value"]) not in genres:
                genres.append(str(row["value"]))
                kind_genres.append(str(row["value"]))
        if kind_genres:
            _mark(kind, soul_id, "genres", kind_genres)
    if genres:
        # The file gets ONE merged genre list, whichever kind each
        # genre was promoted under — so the union is marked under
        # BOTH kinds as well: a genre promoted via the artist still
        # lands in the album row's genres at import, and checking
        # only the album kind's own promotions would let it export
        # as the user's own data.
        if album_sid:
            _mark("album", album_sid, "genres", genres)
        if artist_sid:
            _mark("artist", artist_sid, "genres", genres)
        # every one: the one Max genres cut comes after roll-up (#2373)
        pp["depot_genres"] = list(genres)

    if marks:
        logger.info("MetaSync depot promoted %d field(s) for '%s'",
                    len(marks), track_title)


def _more_precise_date(existing: Any, new: Any) -> str:
    """Pick the better of two dates for the DATE tag (#1451).

    When both dates share a year, the MORE precise one wins — so a full
    source date like ``1991-08-12`` is never downgraded to a year-only
    MusicBrainz edition date like ``1991``. When the years differ the new
    value wins (a genuine correction, not a precision loss).
    """
    existing_str = str(existing or "").strip()
    new_str = str(new or "").strip()
    if (
        existing_str
        and new_str
        and len(existing_str) > len(new_str)
        and existing_str[:4] == new_str[:4]
    ):
        return existing_str
    return new_str


def _lastfm_artist_genre_fallback(lf_client, artist_name: str, cfg) -> list[str]:
    """Return genre names from the artist's Last.fm top tags (#1513).

    Used when no genre source yields a genre and the
    ``lastfm.tags.artist_genre_fallback`` setting is enabled. Only tags with
    weight >= 10 are considered, filtered through the genre whitelist so
    non-genre tags ("seen live", etc.) never become genres. Results (including
    empty) are cached per normalized artist name + whitelist — one album's
    tracks hit Last.fm once, and a Last.fm outage doesn't stall every track.
    """
    key = str(artist_name or "").strip().lower()
    if not key or lf_client is None:
        return []
    # Cache key includes the whitelist so config changes don't serve stale genres.
    from core.genre_filter import DEFAULT_GENRES, _normalize_for_match
    user_genres = cfg.get("genre_whitelist.genres", None) if cfg else None
    whitelist = user_genres if isinstance(user_genres, list) and user_genres else DEFAULT_GENRES
    wl_key = hash(tuple(sorted(_normalize_for_match(g) for g in whitelist)))
    cache_key = (key, wl_key)
    with lfm_artist_tags_cache_lock:
        cached = _bounded_cache_get(lfm_artist_tags_cache, cache_key)
        if cached is not None:
            return list(cached)
    genres = []
    try:
        tags = lf_client.get_artist_top_tags(artist_name)
    except Exception:
        logger.debug("Last.fm artist tags lookup failed for %r", artist_name)
        tags = []
    if tags:
        # Weight threshold: Last.fm counts are 0-100, reporter proposed 10.
        candidates = []
        for tag in tags:
            if not isinstance(tag, dict):
                continue
            name = tag.get("name", "")
            try:
                weight = int(tag.get("count", 0))
            except (TypeError, ValueError):
                weight = 0
            if name and weight >= 10:
                candidates.append(str(name))
        # Filter through the genre whitelist. Use exact normalized matching
        # only — translate_genre's fuzzy 'accepted' would let near-misses
        # ("seen live" ~ "sea shanty") leak into the genre frame.
        lookup = {_normalize_for_match(g): g for g in whitelist}
        seen = set()
        for candidate in candidates:
            norm = _normalize_for_match(candidate)
            matched = lookup.get(norm)
            if matched and norm not in seen:
                seen.add(norm)
                genres.append(matched)
            if len(genres) >= _max_genres(cfg):
                break
    # Cache even empty results (negative caching) so a Last.fm outage or an
    # artist with no valid genres doesn't re-hit the network per track.
    with lfm_artist_tags_cache_lock:
        _bounded_cache_set(lfm_artist_tags_cache, cache_key, list(genres), _LFM_ARTIST_TAGS_CACHE_MAX_ENTRIES)
    return genres


def _max_genres(cfg) -> int:
    """the one Max genres limit (#2373, core/genre_tree.py)"""
    from core.genre_tree import max_genres
    return max_genres(cfg)


def _with_holiday_genre(genres: list[str], metadata: dict, own: list[str]) -> list[str]:
    """#2332: "Holiday" added when the setting is on and this is holiday
    music, so Navidrome and AudioMuse can filter it too. off: unchanged.
    ``own``: the song's and the album's genres. the list to write also holds
    the artist's, and those don't say what this song is"""
    from core.holiday_music import tag_genres
    meta = metadata if isinstance(metadata, dict) else {}
    return tag_genres(list(genres), {"title": meta.get("title"), "album": meta.get("album"),
                                     "artist": meta.get("album_artist") or meta.get("artist"),
                                     "genres": own}, borrowed=True)


def _write_genre_frame(audio_file, genres: list[str], cfg, symbols, source: str = "merged") -> None:
    """Write a genre list to the audio file's genre frame (ID3/TCON, Vorbis GENRE, MP4 ©gen)."""
    if not genres:
        return
    genre_string = ", ".join(genres)
    from core.metadata.multi_value import genre_values
    genres_out = genre_values(genres, bool(cfg.get("metadata_enhancement.tags.write_multi_artist", False)))
    tagfields.write(audio_file, symbols, "genre", genres_out)
    logger.info("Genres %s: %s", source, genre_string)


# every post-process value _write_embedded_metadata turns into a tag. the
# early return in embed_source_ids used to list a dozen of these by hand, and
# the rest (Last.fm genres and url, the Genius url, Qobuz/Tidal/HiFi ISRC,
# copyright and label, the MusicBrainz ISRC and genres, the release year, a
# Bandcamp label, the AudioDB genre) were fetched and then dropped whenever a
# download had no ids to embed: a Soulseek or YouTube track nothing matched.
_WRITABLE_PP_FIELDS = (
    "id_tags", "mb_genres", "depot_genres", "isrc", "mb_isrcs", "release_year",
    "deezer_bpm", "deezer_isrc", "tidal_bpm", "tidal_isrc", "tidal_copyright",
    "hifi_bpm", "hifi_isrc", "hifi_copyright",
    "qobuz_isrc", "qobuz_copyright", "qobuz_label",
    "audiodb_mood", "audiodb_style", "audiodb_genre",
    "lastfm_tags", "lastfm_url", "genius_url",
    "bandcamp_url", "bandcamp_tags", "bandcamp_label", "beatport",
)


def _has_embedded_metadata_to_write(pp: dict, metadata: dict, fallback_enabled: bool) -> bool:
    """is there anything for _write_embedded_metadata to write? the artist
    genre fallback (opt-in) may find genres with nothing else enriched, and a
    depot consult has marks to record, so either keeps the writer running."""
    if fallback_enabled or pp.get("_depot") is not None:
        return True
    return any(pp.get(field) for field in _WRITABLE_PP_FIELDS)


_GENRE_ACRONYMS = {
    "edm": "EDM", "idm": "IDM", "ebm": "EBM", "uk": "UK", "us": "US", "ost": "OST", "mpb": "MPB",
    "dj": "DJ", "dnb": "DnB", "d&b": "D&B", "r&b": "R&B", "rnb": "RnB", "nyc": "NYC", "la": "LA",
    "j-pop": "J-Pop", "k-pop": "K-Pop", "c-pop": "C-Pop", "j-rock": "J-Rock", "k-rock": "K-Rock",
    "lo-fi": "Lo-Fi", "hi-nrg": "Hi-NRG", "nu-disco": "Nu-Disco", "aor": "AOR", "nwobhm": "NWOBHM",
    "ccm": "CCM", "opm": "OPM", "2-step": "2-Step", "uk-garage": "UK-Garage",
}
_GENRE_SMALL_WORDS = {"n", "'n'", "and", "of", "the", "de", "la", "&"}


def _genre_case(genre) -> str:
    """a genre with the capitals it should have.

    str.title() made "EDM" into "Edm", "UK Garage" into "Uk Garage", "DnB"
    into "Dnb" and "80's" into "80'S". a genre that arrives in mixed case
    was written by someone who knew ("DnB", "UK Garage", "Hip-Hop"): it is
    kept. one in all lower or all upper case is cased word by word, with the
    names that are initials kept as initials."""
    text = " ".join(str(genre or "").split())
    if not text:
        return ""
    if text.casefold() in _GENRE_ACRONYMS:
        return _GENRE_ACRONYMS[text.casefold()]
    if text != text.lower() and text != text.upper():
        return text                                     # mixed case: as written

    def word(w: str, first: bool) -> str:
        low = w.lower()
        if low in _GENRE_ACRONYMS:
            return _GENRE_ACRONYMS[low]
        if not first and low in _GENRE_SMALL_WORDS:
            return low
        # each hyphenated part gets its own capital; nothing after an
        # apostrophe does ("80's", "rock 'n' roll")
        return "-".join((p[:1].upper() + p[1:].lower()) if p else p for p in low.split("-"))

    return " ".join(word(w, i == 0) for i, w in enumerate(text.split(" ")))


# a featuring credit in a title: "(feat. X)", "[ft X]", "(featuring X)", or
# after a space with its full stop or spelled out, "... ft. X", "... feat. X",
# "... featuring X". the bare words don't count: "6 ft Under" and "A Feat of
# Strength" were read as already crediting someone, so the guest was not
# added to the title while still being taken out of the artist, and was gone
# from both.
_FEATURING_IN_TITLE = re.compile(
    r"[\(\[]\s*(?:feat\.?|ft\.?|featuring)\s+\S"
    r"|\S\s+(?:feat\.|ft\.|featuring)\s+\S",
    re.IGNORECASE)


def _title_has_featuring(title, featured=()) -> bool:
    """does the title already credit its guests? ``featured`` are the guests
    about to be added: a bare "ft" or "feat" (no brackets, no full stop) only
    counts when one of them follows it, so "Song ft Daft Punk" is a credit
    and "6 ft Under" is not."""
    text = str(title or "")
    if _FEATURING_IN_TITLE.search(text):
        return True
    for name in featured or ():
        name = str(name or "").strip()
        if name and re.search(r"\b(?:feat|ft|featuring)\.?\s+" + re.escape(name), text, re.IGNORECASE):
            return True
    return False


def _guests_missing_from_title(title, featured) -> list:
    """the guests the title doesn't already credit: the ones to add.

    none when the title has a featuring credit of its own. otherwise a guest
    named inside brackets is credited already, however it is worded: "Song
    (with Rihanna)" and "Song (Rihanna Remix)" each became "... (feat.
    Rihanna)" as well. a name loose in the title is not a credit: the guest
    Future is not credited by "Back to the Future"."""
    text = str(title or "")
    guests = [str(g).strip() for g in (featured or ()) if str(g or "").strip()]
    if _title_has_featuring(text, guests):
        return []
    bracketed = " ".join(re.findall(r"[\(\[]([^\)\]]*)[\)\]]", text))
    return [g for g in guests
            if not re.search(r"(?<!\w)" + re.escape(g) + r"(?!\w)", bracketed, re.IGNORECASE)]


def _names_cover(names, wanted) -> bool:
    """every name in ``wanted`` is in ``names``, case and accents aside."""
    from core.text.fold import fold_title
    have = {fold_title(str(n), drop_brackets=False) for n in names if n}
    need = {fold_title(str(n), drop_brackets=False) for n in wanted if n}
    need.discard("")
    return bool(need) and need <= have


def _adds_featuring(title, base) -> bool:
    """``title`` is ``base`` with a featuring credit on the end."""
    title, base = str(title or ""), str(base or "").strip()
    if not base or not title.casefold().startswith(base.casefold()):
        return False
    return _title_has_featuring(title[len(base):])


# "soundtrack to your escape" is an album title, not a soundtrack
_SOUNDTRACK_TITLE = re.compile(
    r"\b(soundtrack(?!\s+to\b)|motion picture|original (?:[a-z-]+ )?cast|cast recording|"
    r"original score)\b",
    re.IGNORECASE)
# case-sensitive: "Ost" is a word ("Made in Ost", "Ost & Kjex"), OST is the abbreviation
_OST_TITLE = re.compile(r"(?<![A-Za-z])(?:OST|O\.S\.T\.?)(?![A-Za-z])")


def _reference_is_soundtrack(reference: dict, metadata: dict) -> bool:
    """is the referenced release a soundtrack or a compilation, where each song
    has a singer of its own beside the album artist? a various artists credit,
    the release's type, or a title that says so (#2785)."""
    album_artist = str(reference.get('artist_name') or '').strip().casefold()
    if album_artist in VARIOUS_ARTIST_NAMES:
        return True
    if str(reference.get('_album_type') or '').strip().lower() in ('compilation', 'soundtrack'):
        return True
    title = reference.get('album_title') or metadata.get('album') or ''
    return bool(_SOUNDTRACK_TITLE.search(str(title)) or _OST_TITLE.search(str(title)))


def _apply_metadata_reference(metadata: dict, reference: dict) -> None:
    """a metadata reference (a release the person pointed this file at)
    overrides the names and numbers. an artist it replaces takes the list
    written beside it too: the per-artist list (TXXX:Artists, ARTISTS, an
    M4A's artist atom) went on naming the artists the reference had replaced."""
    # the library row is made from the primary artist first, its guests show
    # up later. when the import's own list already names every artist the
    # reference does, the import's list is the fuller one, so it stays (#2388)
    ref_artists = [a for a in (reference.get('artists_list') or []) if a] or (
        [reference['track_artist']] if reference.get('track_artist') else [])
    # an artist the user set by hand stays theirs: a re-download must not
    # bring back a guest they took off
    hand_set = set(reference.get('_manual_fields') or {}) & {'track_artist', 'artists_list'}
    keep_import_artists = bool(ref_artists) and not hand_set and _names_cover(
        metadata.get('_artists_list') or [], ref_artists)
    # a soundtrack's or compilation's row that only knows the album artist
    # (an album download's track list that named no artist per song) is no
    # word on who sings this one: the import's own credit for the song stays
    # ("Jodi Benson; Disney" on the Little Mermaid soundtrack, not "Alan
    # Menken", #2785). on any other album the song's artist IS the album
    # artist, and a release the person picked wins: "mgk" over the import's
    # "Machine Gun Kelly", Taylor Swift over a "Kidz Bop Kids" mismatch
    if not keep_import_artists and not hand_set and ref_artists and reference.get('artist_name') \
            and metadata.get('_artists_list') and _reference_is_soundtrack(reference, metadata):
        from core.library2.artist_id_names import names_agree
        if all(names_agree(a, reference['artist_name']) for a in ref_artists) and not any(
                names_agree(a, reference['artist_name']) for a in metadata['_artists_list']):
            keep_import_artists = True
    for key, ref_key in (('title', 'title'), ('artist', 'track_artist'), ('album', 'album_title'),
                         ('album_artist', 'artist_name')):
        if key == 'artist' and keep_import_artists:
            continue
        if key == 'title' and keep_import_artists and _adds_featuring(
                metadata.get('title'), reference.get('title')):
            # feat in title moved those kept guests into the title
            continue
        if reference.get(ref_key):
            metadata[key] = reference[ref_key]
    if ref_artists and not keep_import_artists:
        # one entry per artist, not the library's joined credit as one name
        metadata['_artists_list'] = list(ref_artists)
    if reference.get('artist_name'):
        metadata['_album_artists_list'] = [reference['artist_name']]
    disc_number = reference.get('disc_number') or metadata['disc_number']
    total_discs = reference.get('total_discs') or metadata.get('total_discs')
    # the library knows a total only once every song of the edition is on it,
    # which a partly owned album usually isn't at import time (#2474). the
    # import's own count is the whole album's, so it only stands in on disc 1
    # of an album with no second disc known
    total_tracks = reference.get('track_count') or (
        metadata.get('total_tracks') if (total_discs or 1) == 1 and (disc_number or 1) == 1 else None)
    metadata.update(track_number=reference.get('track_number') or metadata['track_number'],
                    total_tracks=total_tracks, disc_number=disc_number, total_discs=total_discs)


def _write_embedded_metadata(audio_file, metadata: dict, pp: dict, cfg, symbols):
    filtered_tags: Dict[str, str] = {}
    for tag_name, value in pp["id_tags"].items():
        config_path = SOURCE_TAG_CONFIG.get(tag_name)
        if config_path and not _tag_enabled(cfg, config_path):
            continue
        filtered_tags[tag_name] = value
    # ARTISTS names the same artists as ARTIST/ALBUMARTIST, which come from the
    # primary source. musicbrainz's credit keeps the name printed on the release
    # ("Mammoth WVH"), so servers reading ARTISTS split the band in two (#1425)
    if filtered_tags.get("ARTISTS") and metadata.get("_artists_list"):
        filtered_tags["ARTISTS"] = list(metadata["_artists_list"])
    # #1451: optional beets-style "original date as DATE". When enabled and
    # MusicBrainz gave us a release-group first-release-date, it becomes the
    # DATE candidate instead of the downloaded edition's date. Falls back to
    # the normal DATE when there is no original date. This is opt-in
    # (default off).
    if cfg.get("musicbrainz.use_original_date_for_date", False):
        original_date = _normalize_release_date_tag(pp["id_tags"].get("ORIGINALDATE"))
        if original_date:
            if filtered_tags.get("DATE"):
                # The independent precision rule also governs the option:
                # a vaguer original (year-only first-release-date is common
                # on MusicBrainz) must not replace a more precise
                # same-year edition date.
                filtered_tags["DATE"] = _more_precise_date(
                    filtered_tags["DATE"], original_date)
            else:
                filtered_tags["DATE"] = original_date
    # #1451, independent of the option: never replace a more precise
    # same-year date with a vaguer one (e.g. source "1991-08-12" must not
    # become MusicBrainz edition "1991"). metadata["date"] still holds the
    # source date here; the overwrite below hasn't run yet.
    if filtered_tags.get("DATE"):
        filtered_tags["DATE"] = _more_precise_date(metadata.get("date"), filtered_tags["DATE"])

    written = []
    release_year = pp["release_year"]

    from core.metadata.musicbrainz_tags import remove_tag, write_tag
    for tag_name, value in filtered_tags.items():
        write_tag(audio_file, tag_name, value, symbols)
        written.append(tag_name)
    # #2350: Clear stale disambiguation tags when retagging onto a MusicBrainz
    # release/recording that has no disambiguation comment.
    for tag_name in (pp.get("clear_tags") or ()):
        if tag_name in filtered_tags:
            continue
        config_path = SOURCE_TAG_CONFIG.get(tag_name)
        if config_path and not _tag_enabled(cfg, config_path):
            continue
        remove_tag(audio_file, tag_name, symbols)
    if filtered_tags.get("DATE"):
        metadata["date"] = str(filtered_tags["DATE"])

    if written:
        logger.info("Embedded IDs: %s", ", ".join(written))

    if release_year and not metadata.get("date"):
        metadata["date"] = release_year
        tagfields.write(audio_file, symbols, "date", release_year)
        logger.info("Date tag: %s", release_year)

    beatport = pp.get("beatport") or {}
    bpm_candidates = []
    # beatport's bpm is the label's own, so it goes first when there is one
    if beatport.get("bpm") and _tag_enabled(cfg, "beatport.tags.bpm"):
        try:
            if float(beatport["bpm"]) > 0:
                bpm_candidates.append(("Beatport", beatport["bpm"]))
        except (TypeError, ValueError):
            pass
    if pp["deezer_bpm"] and pp["deezer_bpm"] > 0 and _tag_enabled(cfg, "deezer.tags.bpm"):
        bpm_candidates.append(("Deezer", pp["deezer_bpm"]))
    if pp["tidal_bpm"] and pp["tidal_bpm"] > 0 and _tag_enabled(cfg, "tidal.tags.bpm"):
        bpm_candidates.append(("Tidal", pp["tidal_bpm"]))
    if pp["hifi_bpm"] and pp["hifi_bpm"] > 0 and _tag_enabled(cfg, "hifi.tags.bpm"):
        bpm_candidates.append(("HiFi", pp["hifi_bpm"]))
    if bpm_candidates:
        # Store through tag_writer's _stored_bpm — the one stored form
        # every BPM writer uses and build_tag_diff compares against, so
        # an enrichment-written BPM does not preview as changed
        # afterwards (#1871). It also guards non-finite/non-numeric
        # candidates (returns None) instead of raising here; a candidate
        # with no stored form falls through to the next source rather
        # than skipping BPM entirely. Local import, matching this
        # module's style, avoids any import-order coupling with
        # core.tag_writer.
        from core.tag_writer import _stored_bpm
        bpm_int = None
        bpm_source = None
        for cand_source, bpm_val in bpm_candidates:
            stored = _stored_bpm(bpm_val)
            if stored is not None:
                bpm_source, bpm_int = cand_source, stored
                break
        if bpm_int is not None:
            tagfields.write(audio_file, symbols, "bpm", bpm_int)
            logger.info("BPM (%s): %s", bpm_source, bpm_int)

    if beatport.get("key") and _tag_enabled(cfg, "beatport.tags.key"):
        from core.beatport.enrich import standard_key
        initial_key = standard_key(beatport["key"])
        if initial_key:
            _write_initial_key(audio_file, initial_key, symbols)
            logger.info("Key (Beatport): %s", initial_key)

    if _tag_enabled(cfg, "audiodb.tags.mood") and pp["audiodb_mood"]:
        tagfields.write(audio_file, symbols, "MOOD", pp["audiodb_mood"])

    if _tag_enabled(cfg, "audiodb.tags.style") and pp["audiodb_style"]:
        tagfields.write(audio_file, symbols, "STYLE", pp["audiodb_style"])

    if _tag_enabled(cfg, "metadata_enhancement.tags.genre_merge"):
        enrichment_genres = []
        if _tag_enabled(cfg, "musicbrainz.tags.genres"):
            enrichment_genres += pp["mb_genres"]
        # musicbrainz only knew the artist's: those don't say it's holiday music
        borrowed = len(enrichment_genres) if pp.get("mb_genres_from_artist") else 0
        if pp.get("depot_genres"):
            # Depot genres cleared §8's floor one by one in
            # _process_metasync_depot_source; they merge like any
            # other enrichment source's genres.
            enrichment_genres += pp["depot_genres"]
        if pp["audiodb_genre"] and _tag_enabled(cfg, "audiodb.tags.genre"):
            enrichment_genres.append(pp["audiodb_genre"])
        if _tag_enabled(cfg, "lastfm.tags.genres"):
            enrichment_genres += pp["lastfm_tags"]
        if pp["bandcamp_tags"] and _tag_enabled(cfg, "bandcamp.tags.genre_merge"):
            enrichment_genres += pp["bandcamp_tags"]
        if beatport.get("genre") and _tag_enabled(cfg, "beatport.tags.genre_merge"):
            enrichment_genres.append(beatport["genre"])
        if enrichment_genres:
            from core.genre_filter import filter_genres as _filter_genres
            from core.genre_filter import _normalize_for_match

            names = [metadata.get("artist"), metadata.get("album_artist")]
            own_genres = _filter_genres(enrichment_genres[borrowed:], cfg, artist_names=names)
            enrichment_genres = _filter_genres(enrichment_genres, cfg, artist_names=names)
            source_genres = [g.strip() for g in str(metadata.get("genre", "")).split(",") if g.strip()]
            if not metadata.get("_genre_from_artist"):
                own_genres = [*source_genres, *own_genres]
            seen = set()
            merged = []
            for genre in source_genres + enrichment_genres:
                # #1512: dedupe on normalized genre identity so spelling
                # variants ("Hip-Hop" vs "Hip Hop", "R&B" vs "RnB") collapse
                # to the first spelling instead of surviving as duplicates.
                # Note: _normalize_for_match's alias table now doubles as tag
                # identity — any future alias added for whitelist matching
                # will also change what counts as a duplicate genre here.
                key = _normalize_for_match(genre)
                if key and key not in seen:
                    seen.add(key)
                    merged.append(_genre_case(genre))
                # the one Max genres (#2373), after roll-up and duplicates,
                # before Holiday so the limit never cuts it
                if len(merged) >= _max_genres(cfg):
                    break
            merged = _with_holiday_genre(merged, metadata, own_genres)
            if merged:
                _write_genre_frame(audio_file, merged, cfg, symbols)
        elif cfg.get("lastfm.tags.artist_genre_fallback", False):
            # #1513: no genre source yielded anything — fall back to the
            # artist's Last.fm top tags (opt-in, off by default). Source genres
            # from the download (metadata["genre"]) are kept, mirroring the
            # merge path above.
            fallback_genres = _lastfm_artist_genre_fallback(
                pp.get("_lf_client_for_genre_fallback"),
                pp.get("_artist_name_for_genre_fallback") or metadata.get("artist", ""),
                cfg,
            )
            if fallback_genres:
                source_genres = [g.strip() for g in str(metadata.get("genre", "")).split(",") if g.strip()]
                # Merge source genres + fallback, deduped, capped at 5.
                seen = set()
                merged_fallback = []
                for genre in source_genres + fallback_genres:
                    key = genre.strip().lower()
                    if key and key not in seen:
                        seen.add(key)
                        merged_fallback.append(_genre_case(genre))
                    if len(merged_fallback) >= _max_genres(cfg):
                        break
                merged_fallback = _with_holiday_genre(
                    merged_fallback, metadata, [] if metadata.get("_genre_from_artist") else source_genres)
                if merged_fallback:
                    _write_genre_frame(audio_file, merged_fallback, cfg, symbols, source="fallback")

    isrc_candidates = []
    if pp["isrc"] and _tag_enabled(cfg, "musicbrainz.tags.isrc"):
        isrc_candidates.append(("MusicBrainz", pp["isrc"]))
    if pp["deezer_isrc"] and _tag_enabled(cfg, "deezer.tags.isrc"):
        isrc_candidates.append(("Deezer", pp["deezer_isrc"]))
    if pp["tidal_isrc"] and _tag_enabled(cfg, "tidal.tags.isrc"):
        isrc_candidates.append(("Tidal", pp["tidal_isrc"]))
    if pp["hifi_isrc"] and _tag_enabled(cfg, "hifi.tags.isrc"):
        isrc_candidates.append(("HiFi", pp["hifi_isrc"]))
    if pp["qobuz_isrc"] and _tag_enabled(cfg, "qobuz.tags.isrc"):
        isrc_candidates.append(("Qobuz", pp["qobuz_isrc"]))
    if isrc_candidates:
        isrc_source, final_isrc = isrc_candidates[0]
        values = pp.get("mb_isrcs") if isrc_source == "MusicBrainz" else None
        write_tag(audio_file, "ISRC", values or final_isrc, symbols)
        logger.info("ISRC (%s): %s", isrc_source, final_isrc)

    copyright_candidates = []
    if pp["tidal_copyright"] and _tag_enabled(cfg, "tidal.tags.copyright"):
        copyright_candidates.append(("Tidal", pp["tidal_copyright"]))
    if pp["qobuz_copyright"] and _tag_enabled(cfg, "qobuz.tags.copyright"):
        copyright_candidates.append(("Qobuz", pp["qobuz_copyright"]))
    if pp["hifi_copyright"] and _tag_enabled(cfg, "hifi.tags.copyright"):
        copyright_candidates.append(("HiFi", pp["hifi_copyright"]))
    if copyright_candidates:
        copyright_source, final_copyright = copyright_candidates[0]
        tagfields.write(audio_file, symbols, "copyright", final_copyright)
        logger.info("Copyright (%s): %s", copyright_source, final_copyright[:60])

    label_candidates = []
    if pp["qobuz_label"] and _tag_enabled(cfg, "qobuz.tags.label"):
        label_candidates.append(("Qobuz", pp["qobuz_label"]))
    if pp["bandcamp_label"] and _tag_enabled(cfg, "bandcamp.tags.label"):
        label_candidates.append(("Bandcamp", pp["bandcamp_label"]))
    if (beatport.get("label") and beatport["label"] != "Unknown Label"
            and _tag_enabled(cfg, "beatport.tags.label")):
        label_candidates.append(("Beatport", beatport["label"]))
    if label_candidates and "LABEL" not in filtered_tags:
        label_source, final_label = label_candidates[0]
        # "a;b;c" from a provider is three labels, written as three values (#1305)
        from core.metadata.multi_value import split_values
        label_values = split_values(final_label) or [final_label]
        tagfields.write(audio_file, symbols, "label", label_values)
        logger.info("Label (%s): %s", label_source, final_label)

    if _tag_enabled(cfg, "lastfm.tags.url") and pp["lastfm_url"]:
        tagfields.write(audio_file, symbols, "LASTFM_URL", pp["lastfm_url"])

    if _tag_enabled(cfg, "genius.tags.url") and pp["genius_url"]:
        tagfields.write(audio_file, symbols, "GENIUS_URL", pp["genius_url"])

    if (beatport.get("catalog_number") and "CATALOGNUMBER" not in filtered_tags
            and _tag_enabled(cfg, "beatport.tags.catalog_number")):
        write_tag(audio_file, "CATALOGNUMBER", beatport["catalog_number"], symbols)
        logger.info("Catalog number (Beatport): %s", beatport["catalog_number"])

    if beatport.get("beatport_id") and _tag_enabled(cfg, "beatport.tags.track_id"):
        write_tag(audio_file, "BEATPORT_TRACK_ID", str(beatport["beatport_id"]), symbols)

    if _tag_enabled(cfg, "bandcamp.tags.url") and pp["bandcamp_url"]:
        tagfields.write(audio_file, symbols, "BANDCAMP_URL", pp["bandcamp_url"])

    return release_year


def _update_album_year_in_database(db, metadata: dict, release_year) -> None:
    if db is None:
        return
    # no year found for the release: nothing to write (int(None) was logged
    # as an error for every such import)
    try:
        release_year = int(release_year)
    except (TypeError, ValueError):
        return

    try:
        album_name_for_db = metadata.get("album", "")
        album_artist_for_db = metadata.get("album_artist", "") or metadata.get("artist", "")
        if album_name_for_db and album_artist_for_db:
            from core.library2.importer import normalize_name
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    UPDATE lib2_albums SET year = ?
                    WHERE (year IS NULL OR year = 0)
                      AND id IN (
                        SELECT al.id FROM lib2_albums al
                        JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                        WHERE LOWER(al.title) = LOWER(?) AND ar.name_key = ?
                      )
                    """,
                    (int(release_year), album_name_for_db,
                     normalize_name(album_artist_for_db)),
                )
                if cursor.rowcount > 0:
                    conn.commit()
                    logger.info("Updated album year to %s in database", release_year)
                else:
                    conn.rollback()
            finally:
                conn.close()
    except Exception as exc:
        logger.error("Could not update album year in DB: %s", exc)


def _album_artist_names(artists) -> list:
    """names off an album context's artist list, [] unless there are two or
    more real ones."""
    names = []
    for a in artists or []:
        name = a.get("name", "") if isinstance(a, dict) else (a if isinstance(a, str) else "")
        name = (name or "").strip()
        if name and name != "Unknown Artist" and name not in names:
            names.append(name)
    return names if len(names) > 1 else []


def release_album_artist(current: str, track_artist: str, release_artist: str,
                         release_names: set) -> Optional[str]:
    """#2259: the release's own credit as the album artist, when the album
    artist is missing or is only the track's artist leaked into it (the
    track's artist isn't one of the release's). None leaves it as it is.

    a release credited to Various Artists is one too (#2785): a song from
    the Aladdin soundtrack downloaded on its own kept "Lea Salonga" as the
    album artist. that one follows the compilation setting, the switch that
    files every other various-artists release"""
    from core.imports.compilation import VARIOUS_ARTISTS, _detect_enabled, is_various_artists_name
    current, track_artist = (current or "").strip(), (track_artist or "").strip()
    release_artist = (release_artist or "").strip()
    if not release_artist:
        return None
    various = is_various_artists_name(release_artist)
    if various and not _detect_enabled():
        return None
    leaked = (track_artist and current.casefold() == track_artist.casefold()
              and track_artist.casefold() not in release_names
              and release_artist.casefold() != track_artist.casefold())
    if current and not leaked:
        return None
    return VARIOUS_ARTISTS if various else release_artist


def _album_is_not_the_artists(album_ctx: Any, artist_dict: Any) -> bool:
    """the album is credited to Various Artists, or to no one this artist
    could be: its genres are the release's, not the artist's"""
    if not isinstance(album_ctx, dict) or not isinstance(artist_dict, dict):
        return False
    from core.imports.compilation import _album_credit_names, is_various_artists_credit
    if is_various_artists_credit(album_ctx):
        return True
    credits = [n for n in _album_credit_names(album_ctx) if n]
    name = str(artist_dict.get("name") or "").strip()
    if not credits or not name:
        return False
    from core.library2.artist_id_names import could_be
    return not any(could_be(name, c) for c in credits)


def _source_album_genres(album_ctx, source: str, source_ids: dict) -> list:
    """the album's own genres: from the context when it has them, else from
    deezer's /album/{id} (cached, the download already looked it up). only
    deezer is asked, other sources keep genre on the artist. never raises."""
    names = album_ctx.get("genres") if isinstance(album_ctx, dict) else None
    if isinstance(names, list) and names:
        return [str(g) for g in names if isinstance(g, str) and g.strip()]
    album_id = str((source_ids or {}).get("album_id") or "")
    if (source or "").strip().lower() != "deezer" or not album_id.isdigit():
        return []
    try:
        from core.metadata.registry import get_deezer_client
        album = get_deezer_client().get_album_metadata(album_id, include_tracks=False) or {}
        return [g for g in (album.get("genres") or []) if isinstance(g, str) and g.strip()]
    except Exception as e:
        logger.debug("deezer album genres for %s: %s", album_id, e)
        return []


# VARIOUS_ARTIST_NAMES is the codebase's single shared various-artists
# vocabulary (core/imports/compilation.py). A batch album context claiming
# one of these is a genuine compilation, never a poisoned single-artist
# claim (#1567).


def _track_own_provider_album(
    original_search: Optional[Dict[str, Any]],
    track_info: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """#1567: the track's OWN provider album, resolved WITHOUT the batch album
    context (which may be poisoned first-row-wins). Used as the fallback when
    the batch album context is distrusted: whatever the track's own payload
    names is safer than a stranger's album stamped on every track. Also used
    as the ground-truth side of the album-identity comparison.

    Returns {"name", "id", "id_source", "total_tracks", "release_date",
    "image_url"} — any of which may be empty/0 when the track's own payload
    carries no album data. ``id`` is the raw provider album id (may be a
    pipeline placeholder — compare with is_real_provider_album_id, never raw
    equality). ``id_source`` names which payload the id came from:
    "spotify" for track_info.spotify_data, "search" for the original search
    result (the download source's own payload, so its id family matches the
    download source). R3F3: callers must not write a cross-source id into a
    provider-namespaced column (a Spotify id in albums.deezer_id breaks the
    Deezer worker's honor_stored_match permanently).
    """
    name = ""
    album_id = ""
    id_source = ""
    total_tracks = 0
    release_date = ""
    image_url = ""

    def _album_dict(payload):
        alb = (payload or {}).get("album")
        if isinstance(alb, str):
            return {"name": alb}
        return alb if isinstance(alb, dict) else {}

    os_album = _album_dict(original_search if isinstance(original_search, dict) else {})
    clean_album = (original_search or {}).get("clean_album") if isinstance(original_search, dict) else None
    if isinstance(clean_album, str) and clean_album.strip():
        name = clean_album.strip()
    if not name:
        v = os_album.get("name")
        if isinstance(v, str) and v.strip():
            name = v.strip()

    ti = track_info if isinstance(track_info, dict) else {}
    sp = ti.get("spotify_data") or {}
    if isinstance(sp, str):
        try:
            sp = json.loads(sp)
        except Exception:
            sp = {}
    sp_album = _album_dict(sp if isinstance(sp, dict) else {})
    if not name:
        v = sp_album.get("name")
        if isinstance(v, str) and v.strip():
            name = v.strip()

    for src, src_name in ((sp_album, "spotify"), (os_album, "search")):
        v = src.get("id")
        if isinstance(v, int) and not isinstance(v, bool) and v:
            v = str(v)
        if isinstance(v, str) and v.strip():
            album_id = v.strip()
            id_source = src_name
            break
    for src in (sp_album, os_album):
        try:
            tt = int(src.get("total_tracks"))
        except (TypeError, ValueError):
            tt = 0
        if tt > 0:
            total_tracks = tt
            break
    for src in (sp_album, os_album):
        rd = src.get("release_date")
        if isinstance(rd, str) and rd.strip():
            release_date = rd.strip()
            break
    for src in (sp_album, os_album):
        iu = src.get("image_url")
        if isinstance(iu, str) and iu.strip():
            image_url = iu.strip()
            break
        imgs = src.get("images")
        if isinstance(imgs, list) and imgs:
            first = imgs[0]
            u = first.get("url") if isinstance(first, dict) else None
            if isinstance(u, str) and u.strip():
                image_url = u.strip()
                break

    return {"name": name, "id": album_id, "id_source": id_source,
            "total_tracks": total_tracks, "release_date": release_date,
            "image_url": image_url}


def _track_own_artist_map(
    original_search: Optional[Dict[str, Any]],
    track_info: Optional[Dict[str, Any]],
) -> Dict[str, str]:
    """The track's OWN artist names as {casefolded: display-case}, built from
    per-track provider payloads ONLY (#1567). Single source of truth for the
    two accessors below."""
    seen: Dict[str, str] = {}

    def _add(value):
        if isinstance(value, str) and value.strip():
            folded = value.strip().casefold()
            if folded and folded != "unknown artist" and folded not in seen:
                seen[folded] = value.strip()

    osrch = original_search if isinstance(original_search, dict) else {}
    ti = track_info if isinstance(track_info, dict) else {}

    for entry in osrch.get("artists") or []:
        _add(entry.get("name") if isinstance(entry, dict) else entry)
    _add(osrch.get("artist"))
    # R2 (#1567 round 3): the search payload's own album artists are part of
    # the track's own ground truth too (wishlist rows carry them).
    _os_album = osrch.get("album")
    if isinstance(_os_album, dict):
        for entry in _os_album.get("artists") or []:
            _add(entry.get("name") if isinstance(entry, dict) else entry)
    for entry in ti.get("artists") or []:
        _add(entry.get("name") if isinstance(entry, dict) else entry)

    sp = ti.get("spotify_data") or {}
    if isinstance(sp, str):
        try:
            sp = json.loads(sp)
        except Exception:
            sp = {}
    if isinstance(sp, dict):
        for entry in sp.get("artists") or []:
            _add(entry.get("name") if isinstance(entry, dict) else entry)
        sp_album = sp.get("album")
        if isinstance(sp_album, dict):
            for entry in sp_album.get("artists") or []:
                _add(entry.get("name") if isinstance(entry, dict) else entry)

    return seen


def _track_own_artist_display_names(
    original_search: Optional[Dict[str, Any]],
    track_info: Optional[Dict[str, Any]],
) -> list:
    """Case-preserving view of the track's own artist names, in stable order —
    for display fallback when the batch artist param is poisoned (#1567)."""
    return list(_track_own_artist_map(original_search, track_info).values())


def _track_own_artist_names(
    original_search: Optional[Dict[str, Any]],
    track_info: Optional[Dict[str, Any]],
) -> set:
    """#1567: the track's OWN artist names, from per-track provider payloads
    ONLY — casefolded, with ""/"unknown artist" dropped.

    Deliberately EXCLUDES everything a bundle flow can derive from the batch:
    the ``artist`` param (candidates.py builds it from ``_explicit_artist_context``,
    i.e. the poisoned first-row artist), ``_explicit_artist_context`` itself,
    and the batch album context. M1: the round-1 check unioned
    ``artist_dict.get("name")`` into the ground-truth set, so the poisoned
    claim corroborated itself and distrust could never fire.
    """
    return set(_track_own_artist_map(original_search, track_info))


def _track_own_album_artist_names(
    original_search: Optional[Dict[str, Any]],
    track_info: Optional[Dict[str, Any]],
) -> set:
    """#1567 (R3F2): the track's OWN album-artist-eligible names, casefolded —
    primary artists + the track's own album artists ONLY.

    Featured/guest artists are deliberately EXCLUDED: a pile claiming 'Eminem'
    as the album artist must not be corroborated by a victim track that merely
    features Eminem (Rihanna ft. Eminem on Rihanna's album is not an Eminem
    album). The full contributor set (_track_own_artist_names) stays the
    emptiness gate — this set only narrows the corroboration comparisons.
    """
    names: set = set()

    def _add(value):
        if isinstance(value, str) and value.strip():
            folded = value.strip().casefold()
            if folded and folded != "unknown artist":
                names.add(folded)
                return True
        return False

    def _add_first(entries):
        # First usable entry: the primary artist by provider convention
        # (Spotify lists the main artist first). Skips blank and
        # "unknown artist" placeholders so a malformed leading entry doesn't
        # hide the real primary artist.
        for entry in entries or []:
            name = entry.get("name") if isinstance(entry, dict) else entry
            if _add(name):
                return

    osrch = original_search if isinstance(original_search, dict) else {}
    ti = track_info if isinstance(track_info, dict) else {}

    # Singular primary-artist field (mirrors _track_own_artist_map's sources —
    # the narrow set must stay a strict subset of the full contributor set).
    _add(osrch.get("artist"))
    # Primary artist by array position.
    _add_first(osrch.get("artists") or [])
    _add_first(ti.get("artists") or [])

    sp = ti.get("spotify_data") or {}
    if isinstance(sp, str):
        try:
            sp = json.loads(sp)
        except Exception:
            sp = {}
    if isinstance(sp, dict):
        _add_first(sp.get("artists") or [])
        sp_album = sp.get("album")
        if isinstance(sp_album, dict):
            for entry in sp_album.get("artists") or []:
                _add(entry.get("name") if isinstance(entry, dict) else entry)

    # The track's own album artists (wishlist rows carry them).
    _os_album = osrch.get("album")
    if isinstance(_os_album, dict):
        for entry in _os_album.get("artists") or []:
            _add(entry.get("name") if isinstance(entry, dict) else entry)

    return names


def _album_release_year(value: Any) -> str:
    """The YYYY of a release_date-ish value ("" when unparseable). Year-only
    comparison keeps "2001" and "2001-09-11" in agreement — same release,
    different precision (#1567)."""
    m = re.match(r"^\s*(\d{4})", str(value or ""))
    return m.group(1) if m else ""


def _album_identity_disagrees(own_album: Dict[str, Any], album_ctx: Any) -> bool:
    """#1567 (M2): does the track's OWN provider album affirmatively contradict
    the batch album context?

    When the batch context carries a REAL provider album id, its identity is
    authoritative — the rows really are that release. The only contradiction
    that still distrusts it is the track's own album being a DIFFERENT real
    release (the track doesn't belong to this batch at all). Name/track-count/
    year nuances against a real id are edition or provider differences, not
    poison (#1607: a Deezer soundtrack album credited to its composer while
    the track is performed by someone else).

    When the batch context has NO verifiable identity (placeholder or missing
    id — the #1567 shape), any affirmative contradiction in name, track count
    or release year distrusts it: a bare name is not an album identity.

    Fail-open everywhere else: an empty/unknown side (no id, no name, 0
    tracks, unparseable date) is "unknown", never a disagreement. Pipeline
    placeholder ids (``wishlist_album``/``explicit_album``/``from_sync_modal``/
    ``_name_*``) never count as real — compare with is_real_provider_album_id.
    """
    if not isinstance(album_ctx, dict):
        return False
    own = own_album or {}

    # deezer/mirror payloads carry the album id as an int
    own_id = str(own.get("id") or "").strip()
    ctx_id = str(album_ctx.get("id") or "").strip()
    own_real = is_real_provider_album_id(own_id)
    ctx_real = is_real_provider_album_id(ctx_id)

    if ctx_real:
        return bool(own_real and own_id != ctx_id)

    own_name = (own.get("name") or "").strip().casefold()
    ctx_name = (album_ctx.get("name") or "").strip().casefold()
    if own_name and ctx_name and own_name != ctx_name:
        return True

    try:
        own_tt = int(own.get("total_tracks") or 0)
    except (TypeError, ValueError):
        own_tt = 0
    try:
        ctx_tt = int(album_ctx.get("total_tracks") or 0)
    except (TypeError, ValueError):
        ctx_tt = 0
    if own_tt > 0 and ctx_tt > 0 and own_tt != ctx_tt:
        return True

    own_year = _album_release_year(own.get("release_date"))
    ctx_year = _album_release_year(album_ctx.get("release_date"))
    if own_year and ctx_year and own_year != ctx_year:
        return True

    return False


def album_context_vouched(track_info: Any, album_ctx: Any) -> bool:
    """an album context nobody guessed: the library's own album (reorganize)
    or the album the user typed in (manual download). its artist is the
    release's album artist even when no track performs on it, a dj mix or a
    label comp ("Group Therapy" by Above & Beyond), so a track by someone
    else is not a sign the context was poisoned (#2133, #2135)."""
    if isinstance(album_ctx, dict) and album_ctx.get("_library_album"):
        return True
    return isinstance(track_info, dict) and bool(track_info.get("_manual_metadata"))


def evaluate_batch_album_distrust(original_search, track_info, album_ctx, explicit_artist):
    """Pure function (R4F3): evaluate whether the batch album context is
    poisoned, without running the full metadata extraction.

    This is the verdict that extract_source_metadata computes inline (the
    #1316-derived wire plus wires 1/2/3). Hoisted so pipeline.py can compute
    it BEFORE the filing path is built — the path builder runs before
    metadata enhancement, and a poisoned batch context would otherwise stamp
    the stranger's folder/year/type.

    Parameters are the same values extract_source_metadata derives from the
    import context:
      - original_search: get_import_original_search(context)
      - track_info: get_import_track_info(context)
      - album_ctx: get_import_context_album(context)
      - explicit_artist: track_info.get("_explicit_artist_context")

    Returns a dict:
      - "distrusted": bool — the batch album context is poisoned; do not
        stamp album/date/total_tracks/artist from it.
      - "reason": str — human-readable reason (for logging only).
      - "explicit_name": str — the batch artist hint's name.
      - "own_album_artist": str — the album context's claimed artist.
      - "own_album_artists": list|None — the album context's artist list.
      - "ctx_artist_untrusted": bool — the #1316 corroboration result.
      - "own_album": dict — _track_own_provider_album ground truth.
      - "own_artist_display_names": list — track's own display names.
      - "track_own_artists": set — full ground-truth artist names.
      - "track_own_album_artists": set — narrow corroboration set.

    No logging, no side effects — callers log the reason when acting on it.
    """
    track_info_ctx = track_info if isinstance(track_info, dict) else {}
    original_search = original_search if isinstance(original_search, dict) else {}
    album_ctx = album_ctx if isinstance(album_ctx, dict) else {}

    # The track's own album context is ground truth — resolve it first so a
    # batch-level hint below is sanity-checked instead of blindly trusted.
    own_album_artist = ""
    own_album_artists = None
    if album_ctx:
        album_artists = album_ctx.get("artists", [])
        if album_artists:
            first_album_artist = album_artists[0]
            if isinstance(first_album_artist, dict):
                candidate = first_album_artist.get("name", "")
            elif isinstance(first_album_artist, str):
                candidate = first_album_artist
            else:
                candidate = ""
            # Bug #735: an unresolved "Unknown Artist" placeholder from the
            # album context must NOT clobber the real track artist. Only
            # override when the album context names a real artist.
            if candidate and candidate != "Unknown Artist":
                own_album_artist = candidate
                own_album_artists = album_artists

    explicit_name = ""
    if isinstance(explicit_artist, dict) and explicit_artist.get("name"):
        explicit_name = str(explicit_artist["name"])
    elif isinstance(explicit_artist, str) and explicit_artist:
        explicit_name = explicit_artist

    # The track's OWN artist names — per-track provider payloads only (#1567
    # ground truth).
    track_own_artists = _track_own_artist_names(original_search, track_info_ctx)
    # R3F2: corroboration of an album-artist CLAIM uses the narrow set —
    # primary + own album artists only.
    track_own_album_artists = _track_own_album_artist_names(original_search, track_info_ctx)
    own_album = _track_own_provider_album(original_search, track_info_ctx)
    own_artist_display_names = _track_own_artist_display_names(original_search, track_info_ctx)

    # R2: corroborate the ctx artist against the track's own artists/album
    # artists first: a ctx artist that is a stranger to both, on a context
    # with no REAL provider album id, means the whole batch album context
    # is poisoned. A real shared id is a genuine release (a credit
    # disagreement there is a nuance like #1607, not poison), and a Various
    # Artists credit is a genuine multi-artist compilation — both stay
    # trusted. Empty ground truth never fires.
    _ctx_album_id = str(album_ctx.get("id") or "").strip()
    _ctx_vouched = album_context_vouched(track_info_ctx, album_ctx)
    _ctx_artist_norm = (own_album_artist or "").strip().casefold()
    _ctx_artist_untrusted = (
        not _ctx_vouched
        and bool(track_own_artists)
        and bool(_ctx_artist_norm)
        and _ctx_artist_norm != "unknown artist"
        and _ctx_artist_norm not in VARIOUS_ARTIST_NAMES
        and _ctx_artist_norm not in track_own_album_artists
        and not is_real_provider_album_id(_ctx_album_id)
    )

    batch_album_distrusted = False
    distrust_reason = ""

    # Wire 3 (#1316-derived): the #1316 check saw _explicit_artist_context
    # disagree with album_ctx's stranger artist and, finding that stranger
    # uncorroborated, distrusts the whole batch context.
    if explicit_name:
        if (own_album_artist
                and own_album_artist.strip().casefold() != explicit_name.strip().casefold()):
            if _ctx_artist_untrusted:
                batch_album_distrusted = True
                distrust_reason = (
                    f"claims album '{(album_ctx.get('name') or '?').strip()}' "
                    f"by stranger '{own_album_artist}' (no real album id) while "
                    f"the track's own artist is '{explicit_name}'"
                )

    # Wires 1 and 2 (skipped when wire 3 already fired).
    if not batch_album_distrusted and not _ctx_vouched:
        claimed_album_artist = explicit_name or own_album_artist
        claimed_norm = (claimed_album_artist or "").strip().casefold()
        ctx_album_name = (album_ctx.get("name") or "").strip()
        ctx_has_real_id = is_real_provider_album_id(_ctx_album_id)
        _reason_artist = own_artist_display_names[0] if own_artist_display_names else "?"
        # Wire 1: artist mismatch — the claimed album artist is in NONE of
        # the track's own album-artist-eligible names, and the batch context
        # carries no REAL provider album id.
        if (
            claimed_norm
            and claimed_norm != "unknown artist"
            and claimed_norm not in VARIOUS_ARTIST_NAMES
            and not ctx_has_real_id
            and track_own_artists
            and claimed_norm not in track_own_album_artists
            and (own_album_artist or "").strip().casefold() not in track_own_album_artists
        ):
            batch_album_distrusted = True
            distrust_reason = (
                f"claims album '{ctx_album_name or '?'}' by '{claimed_album_artist}' "
                f"but the track's own artist is '{_reason_artist}'"
            )
        # Wire 2: album-identity mismatch — the track's own provider album
        # affirmatively contradicts the batch album context.
        elif (
            claimed_norm
            and claimed_norm not in VARIOUS_ARTIST_NAMES
            and _album_identity_disagrees(own_album, album_ctx)
        ):
            batch_album_distrusted = True
            distrust_reason = (
                f"claims album '{ctx_album_name or '?'}' but the track's own provider "
                f"album is '{own_album.get('name') or '?'}'"
            )

    return {
        "distrusted": batch_album_distrusted,
        "reason": distrust_reason,
        "explicit_name": explicit_name,
        "own_album_artist": own_album_artist,
        "own_album_artists": own_album_artists,
        "ctx_artist_untrusted": _ctx_artist_untrusted,
        "own_album": own_album,
        "own_artist_display_names": own_artist_display_names,
        "track_own_artists": track_own_artists,
        "track_own_album_artists": track_own_album_artists,
    }


def album_artist_override(verdict: dict):
    """``(name, artists)`` when the track's own album artist outranks the
    explicit artist context (#1316): the two name different artists and the
    album context is trusted. None otherwise.

    The ALBUMARTIST tag and the folder both take it (#2222): the tag used to
    follow this rule while the folder kept the explicit context, so a
    wishlist download asked for as "Δέσποινα Βανδή" on an album credited to
    "Despina Vandi" was tagged Despina Vandi and filed under a greek folder.
    """
    if not isinstance(verdict, dict):
        return None
    explicit = str(verdict.get("explicit_name") or "").strip()
    own = str(verdict.get("own_album_artist") or "").strip()
    if (explicit and own and own.casefold() != explicit.casefold()
            and not verdict.get("ctx_artist_untrusted")):
        return own, verdict.get("own_album_artists")
    return None


def _known_total_discs(album_info: Any, album_ctx: Any, disc_number: Any) -> int:
    """the release's disc count as far as the import knows it, 1 when it
    doesn't. a track on disc 3 proves at least three."""
    def _int(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0
    found = [_int(source.get("total_discs")) for source in (album_info, album_ctx)
             if isinstance(source, dict)]
    return max([1, _int(disc_number), *found])


def extract_source_metadata(context: dict, artist: dict, album_info: dict) -> dict:
    if album_info is None:
        album_info = {}

    cfg = get_config_manager()
    context = normalize_import_context(context)
    original_search = get_import_original_search(context)
    album_ctx = get_import_context_album(context)
    track_info = get_import_track_info(context)
    source = get_import_source(context)
    # provider ids, never the pipeline's own keys: these go into the file's
    # tags and to the provider (a wishlist row key was written as the track id)
    source_ids = get_provider_source_ids(context)

    artist_dict = artist if isinstance(artist, dict) else {
        "name": extract_artist_name(artist),
        "id": getattr(artist, "id", ""),
        "genres": list(getattr(artist, "genres", []) or []),
    }

    metadata: Dict[str, Any] = {
        "source": source,
        "source_track_id": source_ids["track_id"],
        "source_artist_id": source_ids["artist_id"],
        "source_album_id": source_ids["album_id"],
    }

    from core.metadata.musicbrainz_tags import selected_release_id
    # Track which side the release id came from: when the batch album context
    # is distrusted below (#1567), an id taken from it is poisoned and must be
    # dropped, while one from the per-track album_info is kept.
    _ctx_release_id = selected_release_id(album_ctx)
    release_id = _ctx_release_id or selected_release_id(album_info)
    if release_id:
        metadata["musicbrainz_release_id"] = release_id

    metadata["title"] = get_import_clean_title(context, album_info=album_info, default=original_search.get("title", ""))
    if original_search.get("clean_title"):
        logger.info("Metadata: Using clean title: '%s'", metadata["title"])
    elif album_info.get("clean_track_name"):
        logger.info("Metadata: Using album info clean name: '%s'", metadata["title"])
    else:
        logger.warning("Metadata: Using original title as fallback: '%s'", metadata["title"])

    # the matched track's isrc, for the musicbrainz exact-id rung (#1705).
    # spotify keeps it under external_ids, deezer/tidal/itunes at the top.
    for _isrc_src in (track_info, original_search):
        _ext = _isrc_src.get("external_ids")
        _isrc = _isrc_src.get("isrc") or (_ext.get("isrc") if isinstance(_ext, dict) else None)
        if _isrc:
            metadata["isrc"] = str(_isrc).strip()
            break

    # Resolve canonical artists list. Soulseek matched-download contexts
    # only carry `original_search.artist` (singular string) — the full
    # contributors list lives on `track_info` (the matched Spotify/etc
    # track object). Deezer-direct contexts populate `original_search.artists`
    # directly. Pure helper handles all three shapes.
    all_artists = resolve_track_artists(original_search, track_info, artist_dict)
    # #2165: the library's name for each artist it knows by another one (the
    # source says "Machine Gun Kelly", the library, which finds them by id,
    # "mgk"). the same names the folder was built with
    library_artist_names = library_names(context, artist_dict)
    metadata["_library_names"] = dict(library_artist_names or {})
    if all_artists:
        # Deezer upgrade path: Deezer's `/search` endpoint only returns
        # the primary artist for each track. The full contributors
        # array (feat., remix collaborators, producers credited as
        # artists) lives on `/track/<id>` and gets parsed by
        # `_build_enhanced_track`. Without this upgrade Deezer-sourced
        # tracks never get multi-artist tags even with the right
        # settings on. One extra API call per Deezer-sourced track,
        # only when the search response had a single artist (so it's
        # a no-op when search already returned multiple).
        dz_upgrade_id, dz_from_provenance = _deezer_upgrade_track_id(
            source, source_ids, track_info, original_search)
        if len(all_artists) == 1 and dz_upgrade_id:
            try:
                full = _deezer_track_contributors(str(dz_upgrade_id))
                if full and isinstance(full.get("artists"), list) and len(full["artists"]) > 1:
                    upgraded = [a for a in full["artists"] if a]
                    if upgraded and dz_from_provenance:
                        # the deezer track the file came from, asked about a
                        # song another source matched: only when it is that
                        # song, by that song's artist (the same singer's
                        # other song has other guests)
                        from core.library2.artist_id_names import could_be
                        from core.metadata.musicbrainz_tags import track_title_agrees
                        if not any(could_be(a, all_artists[0]) for a in upgraded) \
                                or not full.get("name") \
                                or not track_title_agrees(metadata.get("title"),
                                                          {"title": full.get("name")}):
                            upgraded = []
                    if upgraded:
                        logger.info(
                            "Metadata: Deezer contributors upgrade — search returned "
                            "%d artist, /track/<id> returned %d (%s)",
                            len(all_artists), len(upgraded), upgraded,
                        )
                        all_artists = upgraded
                        # #2486: the full list, with deezer's ids, for the
                        # library's credits (autolink adds the guests the
                        # library is missing; the tags alone had them)
                        from core.deezer_client import contributor_names
                        raw = (full.get("raw_data") or {}).get("contributors") or []
                        credits, seen = [], set()
                        for c in raw if isinstance(raw, list) else []:
                            if isinstance(c, dict) and c.get("id") and c.get("name") \
                                    and str(c["id"]) not in seen:
                                seen.add(str(c["id"]))
                                credits.append({"id": str(c["id"]), "name": str(c["name"])})
                        if len(credits) > 1 and contributor_names(raw, "") == [c["name"] for c in credits]:
                            context["_source_track_credits"] = {
                                "source": "deezer", "track_id": str(dz_upgrade_id),
                                "artists": credits}
            except Exception as e:
                logger.debug("Deezer contributors upgrade failed: %s", e)

        # Store the multi-artist list so the enrichment writer can emit
        # proper multi-value ARTIST tags (TPE1 multi-value for ID3,
        # "artists" key for Vorbis) when `write_multi_artist` is on.
        # Without this assignment the field was always empty and the
        # multi-artist write path silently no-op'd.
        all_artists = swap_names(list(all_artists), library_artist_names)
        metadata["_artists_list"] = list(all_artists)

        # `feat_in_title` (when true): pull featured artists out of the
        # ARTIST tag entirely and append "(feat. X, Y)" to the title.
        # Matches Picard / Beets convention and lets media servers
        # group by primary artist instead of treating "A, B & C" as a
        # distinct artist string.
        # `artist_separator`: when feat_in_title is off (or there's
        # only one artist) and write_multi_artist is on, this is the
        # delimiter used to join all artists into the single ARTIST
        # string. Picard defaults to "; " — we default to ", " to
        # preserve historical behavior for users who haven't touched
        # the setting.
        feat_in_title = cfg.get("metadata_enhancement.tags.feat_in_title", False)
        artist_separator = cfg.get("metadata_enhancement.tags.artist_separator", ", ")

        if feat_in_title and len(all_artists) > 1:
            metadata["artist"] = all_artists[0]
            featured = all_artists[1:]
            existing_title = metadata.get("title", "") or ""
            # Don't double-append if the title already carries the
            # featured artists. Source titles vary: "(feat. X)",
            # "(featuring X)", "(ft. X)", "ft. X" (no parens), "[feat X]"
            # (no period, brackets), etc. Word-boundary regex catches
            # `feat`, `feat.`, `featuring`, `ft`, `ft.` regardless of
            # surrounding punctuation. Case-insensitive.
            # only the guests the title doesn't credit yet are added
            _to_add = _guests_missing_from_title(existing_title, featured)
            if existing_title and _to_add:
                metadata["title"] = f"{existing_title} (feat. {', '.join(_to_add)})"
            logger.info(
                "Metadata: feat_in_title — primary='%s', featured=%s, title='%s'",
                metadata["artist"], featured, metadata["title"],
            )
        else:
            metadata["artist"] = artist_separator.join(all_artists)
            logger.info(
                "Metadata: Using all artists joined with %r: '%s'",
                artist_separator, metadata["artist"],
            )
    else:
        metadata["artist"] = swap_credit(
            artist_dict.get("name", "") or get_import_clean_artist(context), library_artist_names)
        logger.info("Metadata: Using primary artist: '%s'", metadata["artist"])

    raw_album_artist = artist_dict.get("name", "") or metadata["artist"]
    track_info_ctx = track_info or {}
    explicit_artist = track_info_ctx.get("_explicit_artist_context") if isinstance(track_info_ctx, dict) else None
    album_artists_for_collab = None

    # R4F3: the batch-album distrust verdict is a pure function of the
    # per-track inputs (evaluate_batch_album_distrust, above). Pipeline.py
    # computes it BEFORE the filing path is built so the path doesn't stamp
    # the stranger's folder/year; when a verdict was already stashed on the
    # shared context dict, reuse it verbatim instead of recomputing.
    _stashed_verdict = (
        context.get("_batch_album_distrust_verdict")
        if isinstance(context, dict) else None
    )
    if isinstance(_stashed_verdict, dict) and "distrusted" in _stashed_verdict:
        _verdict = _stashed_verdict
    else:
        _verdict = evaluate_batch_album_distrust(
            original_search, track_info_ctx, album_ctx, explicit_artist)
    batch_album_distrusted = bool(_verdict.get("distrusted"))
    distrust_reason = _verdict.get("reason") or ""
    explicit_name = _verdict.get("explicit_name") or ""
    own_album_artist = _verdict.get("own_album_artist") or ""
    own_album_artists = _verdict.get("own_album_artists")
    own_album = _verdict.get("own_album") or {}
    track_own_artists = _verdict.get("track_own_artists") or set()
    track_own_album_artists = _verdict.get("track_own_album_artists") or set()
    _ctx_artist_untrusted = bool(_verdict.get("ctx_artist_untrusted"))

    if explicit_name:
        # #1316: a batch-level artist hint must never silently override the
        # track's own album artist when they name different real artists (a
        # poisoned wishlist batch stamped an unrelated artist on 899 tracks'
        # album_artist tags). On disagreement trust the track data, loudly —
        # unless the "track's own album artist" is itself an uncorroborated
        # stranger from the batch context (wire 3 above fired), in which
        # case the batch context is poisoned and gets quarantined below.
        # The folder takes the same answer (core/imports/paths.py, #2222).
        if (own_album_artist
                and own_album_artist.strip().casefold() != explicit_name.strip().casefold()):
            _override = album_artist_override(_verdict)
            if _override:
                logger.warning(
                    "Metadata: explicit artist context '%s' disagrees with the track's "
                    "own album artist '%s' — trusting the track data (#1316)",
                    explicit_name, own_album_artist,
                )
                raw_album_artist, album_artists_for_collab = _override
            # (wire 3 fired: quarantine below overrides raw_album_artist)
        else:
            raw_album_artist = explicit_name
            # the release's own list when it starts with this artist: a page
            # and a wish hand over one name, and a retry that dropped the
            # second album artist from the tags split the album in a media
            # server that groups by them (#2974)
            album_artists_for_collab = own_album_artists or (
                [explicit_artist] if isinstance(explicit_artist, dict)
                else [{"name": explicit_artist}]
            )
    elif own_album_artist:
        raw_album_artist = own_album_artist
        album_artists_for_collab = own_album_artists

    if batch_album_distrusted:
        logger.warning(
            "Metadata: batch album context %s — refusing to stamp album/date/"
            "total_tracks from the batch context, falling back to the track's "
            "own provider album (#1567)",
            distrust_reason,
        )
        # The album_artist is part of the poisoned identity too: fall back to
        # the track's own artist rather than the batch claim. all_artists can
        # itself fall back to the poisoned artist param when the track carries
        # no artist list that resolve_track_artists consults (its artist data
        # may live only in spotify_data), so prefer the track's own display
        # names and only then the resolved list.
        _own_display_names = _track_own_artist_display_names(original_search, track_info_ctx)
        raw_album_artist = (
            _own_display_names[0]
            if _own_display_names
            else (all_artists[0] if all_artists else metadata.get("artist", ""))
        )
        album_artists_for_collab = None
        # m1: the MusicBrainz release id is part of the poisoned identity too
        # — a stranger's release id must not be embedded. Only the id taken
        # from the batch album context is dropped; a per-track album_info id
        # (if any) is kept.
        if _ctx_release_id:
            metadata.pop("musicbrainz_release_id", None)

    collab_mode = cfg.get("file_organization.collab_artist_mode", "first")
    if collab_mode == "first" and raw_album_artist:
        context_artists = album_artists_for_collab or original_search.get("artists") or track_info_ctx.get("artists") or []
        # the album list can be the combined name itself while the track
        # names the primary on its own, or no list splits it at all (#2028).
        # same rule as the folder (core/imports/paths.py)
        _track_artists = original_search.get("artists") or track_info_ctx.get("artists") or []
        primary = collab_primary(
            raw_album_artist, context_artists, _track_artists,
            known_names=[n for n in (artist_dict.get("name"), *(all_artists or [])) if n],
            **credit_knowledge())
        if primary:
            raw_album_artist = primary
        elif len(context_artists) == 1 and ("," in raw_album_artist or " & " in raw_album_artist):
            artist_id = str(artist_dict.get("id", ""))
            if source == "itunes" and artist_id.isdigit():
                try:
                    itunes_client = get_itunes_client()
                    if itunes_client and hasattr(itunes_client, "resolve_primary_artist"):
                        resolved = itunes_client.resolve_primary_artist(artist_id)
                        if resolved and resolved != raw_album_artist:
                            raw_album_artist = resolved
                except Exception as e:
                    logger.debug("itunes primary artist resolve failed: %s", e)
    metadata["album_artist"] = swap_credit(raw_album_artist, library_artist_names)
    # every album artist, for the multi-value ALBUMARTISTS tag. only from an
    # album context that names more than one. track artists aren't album
    # artists, a feature doesn't make it a collab album
    metadata["_album_artists_list"] = swap_names(
        _album_artist_names(album_artists_for_collab), library_artist_names)

    # 'Unknown Album' in any slot is the no-album placeholder, not a name —
    # tracks from paste-link playlists / discovery-pool rows / TXT imports
    # carry it in place of an album, and stamping it wiped the downloaded
    # file's own (correct) album tag. Placeholder candidates fall through
    # the same rungs an album-less track takes, including the file's own
    # album tag (snapshotted by the enrichment writer onto the context as
    # ``_file_album_tag`` before it clears the file's tags), which still
    # outranks the title fallback.
    _album_info_name = album_info.get("album_name")
    if not has_real_album_name(_album_info_name):
        _album_info_name = ""
    _album_ctx_name = album_ctx.get("name") if album_ctx else ""
    if not has_real_album_name(_album_ctx_name):
        _album_ctx_name = ""
    _own_album_name = own_album.get("name")
    if not has_real_album_name(_own_album_name):
        _own_album_name = ""
    _file_album_tag = context.get("_file_album_tag")
    from core.imports.track_number import (
        embedded_album_belongs_to_track,
        embedded_album_name_is_real,
    )
    if not embedded_album_name_is_real(_file_album_tag):
        _file_album_tag = ""
    elif batch_album_distrusted:
        # #1567: in a distrusted batch the file came from the stranger's
        # bundle — its album tag is the stranger's evidence, never the
        # track's. The track's own provider album (the rung above) or
        # its title are the only honest stamps.
        _file_album_tag = ""
    elif not embedded_album_belongs_to_track(
        context.get("_file_album_artist_tag"), artist_dict.get("name"),
    ):
        # The file's album only counts as this track's album when the
        # file's album artist agrees — a various-artists compilation (or
        # another artist's album) must not be stamped onto the track.
        _file_album_tag = ""

    if album_info.get("is_album") and _album_info_name:
        # 0 = unknown (3827b0227): never invent a track 1
        metadata["track_number"] = album_info.get("track_number", 0)
        if batch_album_distrusted:
            # #1567: album_info['album_name'] is built from the same poisoned
            # batch album in bundle flows — stamp the track's own provider
            # album instead (or the title when the track carries no album of
            # its own), and never the batch's total_tracks.
            metadata["album"] = _own_album_name or metadata["title"]
            metadata["total_tracks"] = own_album.get("total_tracks")
        else:
            metadata["album"] = _album_info_name
            metadata["total_tracks"] = album_ctx.get("total_tracks") if album_ctx else None
        logger.info("[METADATA] Album track - track_number: %s, album: %s", metadata["track_number"], metadata["album"])
    else:
        if _album_ctx_name and not batch_album_distrusted:
            logger.info("[SAFEGUARD] Using album context name instead of track title for album metadata")
            metadata["album"] = _album_ctx_name
            metadata["track_number"] = album_info.get("track_number", 0) if album_info else 0
            metadata["total_tracks"] = album_ctx.get("total_tracks")
        elif batch_album_distrusted and _own_album_name:
            # #1567: the batch album context is poisoned — fall back to the
            # track's own provider album rather than stamping a stranger's
            # album on the track.
            logger.info("[SAFEGUARD] Batch album context distrusted — using the track's own provider album (#1567)")
            metadata["album"] = _own_album_name
            metadata["track_number"] = album_info.get("track_number", 0) if album_info else 0
            metadata["total_tracks"] = own_album.get("total_tracks")
        elif _file_album_tag:
            # No source named an album, but the downloaded file itself is
            # tagged with one — that tag is the track's own evidence and
            # beats modelling the track as a single named after its title.
            logger.info("[SAFEGUARD] No album in context — using the file's own album tag: %s", _file_album_tag)
            metadata["album"] = _file_album_tag
            metadata["track_number"] = album_info.get("track_number", 0) if album_info else 0
            metadata["total_tracks"] = album_info.get("total_tracks") if album_info else None
        else:
            metadata["album"] = metadata["title"]
            metadata["track_number"] = 1
            metadata["total_tracks"] = 1

    # Resolve via the SHARED resolver so the embedded tag and the "Disc N" folder
    # (computed in the import pipeline from album_info) can never disagree — same
    # function, same inputs. Floors to >=1 (a 0/''/non-numeric disc must not read
    # as disc-less and ungroup the track in Jellyfin/Plex).
    from core.imports.track_number import resolve_disc_for_track
    metadata["disc_number"] = resolve_disc_for_track(original_search, album_info)
    # the disc total the import already knows (the album context, or the path
    # builder that filed this track under "Disc 1"): it was never handed to
    # the tag writer, so every multi-disc import wrote "1" with no total and
    # Library Re-tag filed "Disc total: empty -> 3" for each track (#2217).
    # a one-disc release writes none, as before: there is nothing missing
    total_discs = _known_total_discs(
        album_info, {} if batch_album_distrusted else album_ctx, metadata["disc_number"])
    if total_discs > 1:
        metadata["total_discs"] = total_discs
    reference = context.get('_metadata_reference')
    if reference:
        _apply_metadata_reference(metadata, reference)

    if album_ctx and album_ctx.get("release_date") and not batch_album_distrusted:
        release_date = _normalize_release_date_tag(album_ctx.get("release_date"))
        if release_date:
            metadata["date"] = release_date
    elif batch_album_distrusted and own_album.get("release_date"):
        # #1567: the batch context's date is poisoned — use the track's own
        # album date when it has one, otherwise leave the date to enrichment.
        release_date = _normalize_release_date_tag(own_album.get("release_date"))
        if release_date:
            metadata["date"] = release_date

    # deezer's artist has no genres, its album does. without this every deezer
    # download got no genre unless musicbrainz or last.fm had one (#1607)
    # m1 (#1567): when the batch album context is distrusted its genres are a
    # stranger's genres — skip the album_ctx fallback (the track keeps its
    # artist genres; per-track enrichment sources can still fill the gap).
    # a soundtrack or compilation is its own genre, not its singer's: "Lea
    # Salonga" brought Pop and R&B to the Aladdin soundtrack's song (#2785).
    # only the genres the album context already carries (the download's album
    # lookup put them there): the artist's genres still save a deezer call
    album_first = not batch_album_distrusted and _album_is_not_the_artists(album_ctx, artist_dict)
    _ctx_album_genres = [g for g in (album_ctx.get("genres") or []) if isinstance(g, str) and g.strip()] \
        if album_first and isinstance(album_ctx, dict) and isinstance(album_ctx.get("genres"), list) else []
    genres = (_ctx_album_genres
              or artist_dict.get("genres") or (
        [] if batch_album_distrusted else _source_album_genres(album_ctx, source, source_ids)
    ))
    if genres:
        from core.genre_filter import filter_genres

        # every source genre goes in: cutting to the first 2 before the
        # filter lost the ones that would have rolled up (#2373)
        filtered = filter_genres(
            list(genres),
            cfg,
            artist_names=[metadata.get("artist"), metadata.get("album_artist")],
        )
        if filtered:
            metadata["genre"] = ", ".join(filtered[:_max_genres(cfg)])
            if not _ctx_album_genres and artist_dict.get("genres"):
                metadata["_genre_from_artist"] = True

    if batch_album_distrusted:
        # m1 (#1567): never take artwork from the poisoned batch — neither the
        # batch album context nor album_info['album_image_url'] (built from
        # that same batch album in bundle flows). The track's own provider
        # album art, if it has any; otherwise no art URL (enrichment may still
        # find some per-track).
        metadata["album_art_url"] = own_album.get("image_url") or None
    else:
        metadata["album_art_url"] = album_info.get("album_image_url") if album_info else None
        if not metadata["album_art_url"] and album_ctx:
            album_image = album_ctx.get("image_url")
            if not album_image and album_ctx.get("images"):
                first_image = album_ctx["images"][0]
                album_image = first_image.get("url") if isinstance(first_image, dict) else None
            metadata["album_art_url"] = album_image

    if reference:
        # the library's whole release date, as Library Re-tag writes it. its
        # year alone cut "2024-05-24" down to "2024" on every upgrade, and only
        # MusicBrainz could put it back (#2953). a year alone doesn't shorten
        # the source's date either, unless it was set by hand
        ref_date = str(reference.get('release_date') or reference.get('year') or '').strip()
        if ref_date:
            by_hand = 'year' in (reference.get('_manual_fields') or {})
            metadata['date'] = ref_date if by_hand else _more_precise_date(metadata.get('date'), ref_date)
        for key, ref_key in (('genre', 'genres'), ('album_art_url', 'thumb_url')):
            if reference.get(ref_key):
                value = reference[ref_key]
                metadata[key] = ', '.join(value) if isinstance(value, list) else str(value)

    logger.info(
        "[Metadata Summary] title='%s' | artist='%s' | album_artist='%s' | album='%s' | date=%s | track=%s/%s | disc=%s",
        metadata.get("title"),
        metadata.get("artist"),
        metadata.get("album_artist"),
        metadata.get("album"),
        metadata.get("date", ""),
        metadata.get("track_number"),
        metadata.get("total_tracks"),
        metadata.get("disc_number"),
    )

    # #1567 (round 4): record_soulsync_library_entry (core/imports/side_effects.py)
    # shares this import context dict — stash the distrust verdict here so the
    # library row writer applies the same verdict to the albums/artists rows
    # (batch-context year/track_count/art/release id must not reach the DB when
    # distrusted). The writer only acts on an explicit True; a missing key is
    # "trusted", exactly today's behavior. own_album is plain str/int data.
    if isinstance(context, dict):
        context["_batch_album_distrusted"] = bool(batch_album_distrusted)
        context["_track_own_provider_album"] = (
            dict(own_album) if isinstance(own_album, dict) else {}
        )
        # R4F1: the library row writer also needs the track's own artist when
        # the batch artist is distrusted (the batch artist_context is a
        # stranger's). Plain str data, like own_album above.
        context["_track_own_artist_display_names"] = list(
            _track_own_artist_display_names(original_search, track_info_ctx)
        )

    return metadata


def known_source_id_tags(metadata: dict, cfg=None) -> dict:
    """The exact, configured identity tags shared by preview and writing."""
    cfg = cfg or get_config_manager()
    tags = _collect_source_ids(metadata, cfg)
    if cfg.get('musicbrainz.embed_tags', True) is not False:
        for key, tag in [('musicbrainz_recording_id', 'MUSICBRAINZ_RECORDING_ID'),
                         ('musicbrainz_release_id', 'MUSICBRAINZ_RELEASE_ID'),
                         ('musicbrainz_release_group_id', 'MUSICBRAINZ_RELEASEGROUPID')]:
            if metadata.get(key):
                tags[tag] = metadata[key]
    return {tag: value for tag, value in tags.items()
            if _tag_enabled(cfg, SOURCE_TAG_CONFIG.get(tag, ''))}


def embed_known_source_ids(audio_file, metadata: dict) -> list:
    """Embed ALREADY-KNOWN source IDs into a file's tags, no API re-fetch.

    For the library re-tag / "Write Tags" paths: ``metadata`` carries flat id
    keys already stored in the DB (``spotify_track_id``, ``spotify_album_id``,
    ``itunes_track_id``, ``itunes_album_id``, ``musicbrainz_recording_id``,
    ``musicbrainz_release_id``, ``musicbrainz_release_group_id``, …). Reuses
    the SAME canonical, format-specific,
    Picard-compatible frame writer as the import post-process
    (``_write_embedded_metadata``) so the frames never diverge — it just skips
    the heavy multi-source re-search that ``embed_source_ids`` does.

    The caller is responsible for saving the file. Returns the canonical tag
    names written (for logging/diagnostics).
    """
    cfg = get_config_manager()
    symbols = get_mutagen_symbols()
    if not symbols or audio_file is None:
        return []
    try:
        id_tags = known_source_id_tags(metadata, cfg)
        from core.metadata.musicbrainz_tags import (RELEASE_GROUP_TAG, RELEASE_ID_TAG,
                                                    group_goes_in, read_tag)
        if RELEASE_GROUP_TAG in id_tags:
            # the one id that never replaces the file's own (#2979)
            held = {tag: read_tag(audio_file, tag, symbols) for tag in (RELEASE_ID_TAG, RELEASE_GROUP_TAG)}
            if not group_goes_in(held, id_tags, metadata.get('musicbrainz_release_id')):
                id_tags.pop(RELEASE_GROUP_TAG)
        if not id_tags:
            return []
        pp = _blank_post_process_state()
        pp["id_tags"] = id_tags
        _write_embedded_metadata(audio_file, metadata, pp, cfg, symbols)
        return list(id_tags.keys())
    except Exception as exc:
        logger.debug("embed_known_source_ids failed: %s", exc)
        return []


def _blank_post_process_state() -> dict:
    """A fully-defaulted post-process state so _write_embedded_metadata can run
    with only id_tags set (every enrichment branch no-ops on the blanks)."""
    return {
        "id_tags": {}, "track_title": "", "artist_name": "", "batch_artist_name": None,
        "metadata": {}, "recording_mbid": None, "artist_mbid": None, "release_mbid": "",
        "mb_genres": [], "isrc": None, "deezer_bpm": None, "deezer_isrc": None,
        "tidal_bpm": None, "hifi_bpm": None, "hifi_copyright": None, "audiodb_mood": None,
        "audiodb_style": None, "audiodb_genre": None, "tidal_isrc": None,
        "tidal_copyright": None, "hifi_isrc": None, "qobuz_isrc": None,
        "qobuz_copyright": None, "qobuz_label": None, "lastfm_tags": [],
        "lastfm_url": None, "genius_url": None, "release_year": None,
        "bandcamp_url": None, "bandcamp_tags": [], "bandcamp_label": None, "beatport": None,
    }


def source_release_type(context: Any, metadata: dict) -> str:
    """"single", "ep", "album" or "compilation": what the source of a download
    calls its release, for a file musicbrainz has no type for (#2982). "" when
    the source didn't say.

    an "album" alone isn't an answer, it's what stands there until somebody
    looks. a folder has to be called something. a tag doesn't, so it's never
    a guess."""
    from core.imports.paths import get_album_type_display
    from core.metadata.release_type import SONGS_SAY_ALBUM

    context = context if isinstance(context, dict) else {}
    if context.get("_batch_album_distrusted"):
        return ""               # another song's album is in there (#1567)
    album = get_import_context_album(context)
    said = str(album.get("album_type") or "").strip().lower()
    locked = bool(album.get("album_type_locked"))
    source = str(metadata.get("source") or "").strip().lower()
    release = metadata.get("source_album_id")
    if not locked:
        if not is_real_provider_album_id(release):
            return ""
        if said in ("", "album") and source in SONGS_SAY_ALBUM:
            from core.metadata.registry import get_client_for_source
            client = get_client_for_source(source)
            own = (client.get_album(str(release), include_tracks=False) if client else None) or {}
            if source == "deezer" and not (own.get("_raw_data") or {}).get("record_type"):
                own = {}        # a search result's leftovers, they don't say
            if own.get("album_type"):
                said, locked = str(own["album_type"]).strip().lower(), True
    try:
        count = int(album.get("total_tracks") or 0)
    except (TypeError, ValueError):
        count = 0
    if said not in ("single", "ep", "album", "compilation") or (said == "album" and not locked and count <= 6):
        return ""
    # spotify has no ep, it calls one a single: the number of songs tells
    return get_album_type_display(said, count, source, locked).lower()


def embed_source_ids(audio_file, metadata: dict, context: dict = None, runtime=None, on_resolved=None):
    """ask every metadata source about this track, then write what they said.

    two halves. the first only LOOKS: it fills ``pp`` and corrects
    ``metadata`` (the album artist a release really has, a fuller date).
    the second only WRITES ``pp`` into the file. ``on_resolved`` is called
    between them, exactly once, whether or not the lookups worked: the
    tagger writes its core tags there, from metadata as the sources left it.
    it used to write them first, and a correction made here stayed in memory
    while the file kept the value from before it (#2259).

    an error in ``on_resolved`` is the caller's and is raised to it; an
    error in either half is logged and tagging goes on."""
    cfg = get_config_manager()
    symbols = get_mutagen_symbols()
    if not symbols:
        return

    try:
        context = normalize_import_context(context)
        source_ids = _collect_source_ids(metadata, cfg)

        track_title = metadata.get("title", "")
        artist_name = metadata.get("album_artist", "") or metadata.get("artist", "")
        # #1567: track-level lookups (Last.fm track info, Genius song search)
        # must key on the TRACK artist, not the album artist — a poisoned
        # batch album artist stamped .../Nickelback/_/<Track> lastfm_urls on
        # 11 unrelated tracks. Album-level lookups keep album_artist.
        track_artist_name = metadata.get("artist", "") or artist_name
        track_info = get_import_track_info(context)
        explicit_artist = (track_info or {}).get("_explicit_artist_context") if isinstance(track_info, dict) else None
        batch_artist_name = None
        if isinstance(explicit_artist, dict) and explicit_artist.get("name"):
            batch_artist_name = explicit_artist["name"]
        elif isinstance(explicit_artist, str) and explicit_artist:
            batch_artist_name = explicit_artist

        pp = {
            "id_tags": source_ids,
            "track_title": track_title,
            "artist_name": artist_name,
            "batch_artist_name": batch_artist_name,
            "metadata": metadata,
            "recording_mbid": None,
            "artist_mbid": None,
            "release_mbid": "",
            "mb_genres": [],
            "isrc": None,
            "deezer_bpm": None,
            "deezer_isrc": None,
            "tidal_bpm": None,
            "hifi_bpm": None,
            "hifi_copyright": None,
            "audiodb_mood": None,
            "audiodb_style": None,
            "audiodb_genre": None,
            "tidal_isrc": None,
            "tidal_copyright": None,
            "hifi_isrc": None,
            "qobuz_isrc": None,
            "qobuz_copyright": None,
            "qobuz_label": None,
            "lastfm_tags": [],
            "lastfm_url": None,
            "genius_url": None,
            "release_year": None,
            "bandcamp_url": None,
            "bandcamp_tags": [],
            "bandcamp_label": None,
            "beatport": None,
            "depot_genres": [],
        }

        source_order = cfg.get("metadata_enhancement.post_process_order", None)
        if not isinstance(source_order, list) or not source_order:
            source_order = DEFAULT_SOURCE_ORDER

        # If this download came from HiFi, use cached metadata from the download
        # pipeline instead of re-searching the HiFi API.
        original_search = get_import_original_search(context)
        cached_meta = original_search.get("_source_metadata") or {}
        if cached_meta.get("source") == "hifi":
            if _tag_enabled(cfg, "hifi.embed_tags"):
                if cfg.get("hifi.tags.track_id", True) and cached_meta.get("track_id"):
                    pp["id_tags"]["HIFI_TRACK_ID"] = str(cached_meta["track_id"])
                if cfg.get("hifi.tags.artist_id", True) and cached_meta.get("artist_id"):
                    pp["id_tags"]["HIFI_ARTIST_ID"] = str(cached_meta["artist_id"])
                    _note_id_tag_name(pp, "HIFI_ARTIST_ID", original_search.get("artist"))
                if cfg.get("hifi.tags.isrc", True) and cached_meta.get("isrc"):
                    pp["hifi_isrc"] = cached_meta["isrc"]
                if cfg.get("hifi.tags.bpm", True) and cached_meta.get("bpm"):
                    pp["hifi_bpm"] = cached_meta["bpm"]
                if cfg.get("hifi.tags.copyright", True) and cached_meta.get("copyright"):
                    pp["hifi_copyright"] = cached_meta["copyright"]
            source_order = [s for s in source_order if s != "hifi"]

        # If this download came from Tidal, use cached metadata from the download
        # pipeline instead of re-searching the Tidal API.
        if cached_meta.get("source") == "tidal":
            if _tag_enabled(cfg, "tidal.embed_tags"):
                if cfg.get("tidal.tags.track_id", True) and cached_meta.get("track_id"):
                    pp["id_tags"]["TIDAL_TRACK_ID"] = str(cached_meta["track_id"])
                if cfg.get("tidal.tags.artist_id", True) and cached_meta.get("artist_id"):
                    pp["id_tags"]["TIDAL_ARTIST_ID"] = str(cached_meta["artist_id"])
                    _note_id_tag_name(pp, "TIDAL_ARTIST_ID", original_search.get("artist"))
                if cfg.get("tidal.tags.isrc", True) and cached_meta.get("isrc"):
                    pp["tidal_isrc"] = cached_meta["isrc"]
                if cfg.get("tidal.tags.bpm", True) and cached_meta.get("bpm"):
                    pp["tidal_bpm"] = cached_meta["bpm"]
                if cfg.get("tidal.tags.copyright", True) and cached_meta.get("copyright"):
                    pp["tidal_copyright"] = cached_meta["copyright"]
            source_order = [s for s in source_order if s != "tidal"]

        from core.metadata.registry import is_jiosaavn_enabled, is_source_enabled
        if not is_jiosaavn_enabled():
            source_order = [s for s in source_order if s != "jiosaavn"]
        if not is_source_enabled("bandcamp"):
            source_order = [s for s in source_order if s != "bandcamp"]
        # a saved order from before beatport existed still gets it, last
        if "beatport" not in source_order:
            source_order = list(source_order) + ["beatport"]

        db = get_database()

        # MetaSync depot FIRST (DESIGN-METADATA §1: the depot is the
        # tagging pipeline's first source; a live search happens only
        # on a depot miss). It fills only empty slots, only above §8's
        # promotion floor, and records its fills in pp["_depot"] for
        # the §2.4 network marks below.
        try:
            _process_metasync_depot_source(pp, metadata, cfg, runtime,
                                           track_title, artist_name,
                                           context=context, db=db)
        except Exception as e:  # noqa: BLE001 - a depot failure must never fail tagging
            logger.debug("metasync depot consult failed: %s", e)
        _depot_snapshot = {key: pp.get(key) for key in
                           ("isrc", "deezer_isrc", "mb_genres", "release_year")}

        for source_name in source_order:
            provenance = cached_meta
            if source_name == "deezer" and pp.get("_depot_deezer_id") \
                    and not _deezer_provenance_id(cached_meta):
                # §2.4's steered fetch: the deezer processor fetches
                # BY the depot-promoted ID instead of searching, and
                # what it fills inherits the network mark below.
                provenance = {"source": "deezer",
                              "track_id": pp["_depot_deezer_id"]}
            _process_source_enrichment(source_name, pp, metadata, cfg, runtime, track_title, artist_name,
                                       provenance=provenance, audio_file=audio_file,
                                       track_artist_name=track_artist_name)

        # #1513: stash the Last.fm client + artist name for the genre fallback
        # in _write_embedded_metadata (opt-in, only fetched if no genre source
        # yields anything).
        fallback_enabled = cfg.get("lastfm.tags.artist_genre_fallback", False)
        if fallback_enabled:
            lastfm_worker = getattr(runtime, "lastfm_worker", None)
            pp["_lf_client_for_genre_fallback"] = lastfm_worker.client if lastfm_worker else None
            pp["_artist_name_for_genre_fallback"] = artist_name

    except Exception as exc:
        logger.error("Error embedding source IDs (non-fatal): %s", exc)
        if on_resolved is not None:
            on_resolved()
        return

    # everything the sources had to say is in `metadata` and `pp` now
    if on_resolved is not None:
        on_resolved()

    try:
        drop_misfit_artist_id_tags(pp, metadata, context)
    except Exception as exc:  # noqa: BLE001 - a check that fails leaves the tags as they were
        logger.debug("artist id tag check failed: %s", exc)

    try:
        # musicbrainz's own wins, it knows more kinds (live, soundtrack). with its
        # tags switched off, the settings say that none of them is written
        if (not pp["id_tags"].get("RELEASETYPE") and cfg.get("musicbrainz.embed_tags", True) is not False
                and _tag_enabled(cfg, SOURCE_TAG_CONFIG["RELEASETYPE"])):
            kind = source_release_type(context, metadata)
            if kind:
                pp["id_tags"]["RELEASETYPE"] = kind
    except Exception as exc:  # noqa: BLE001 - one tag less, never no tags
        logger.debug("no release type from the source: %s", exc)

    try:
        # Skip the early return when the genre fallback is on — there may be
        # genres to write even if no other metadata was enriched.
        if not _has_embedded_metadata_to_write(pp, metadata, fallback_enabled):
            return

        # §2.4 network marks, recorded BEFORE the tag write below:
        # a mark for a value that never lands is inert (the
        # export compares the mark against the row's current
        # value), while a value written first and marked after
        # can be stranded unmarked if the write raises partway
        # — and an unmarked network value exports as the
        # user's own data. Everything the depot promoted — and
        # what live sources filled BY WAY OF a promoted ID — is
        # marked in SoulSync's own data, so the MetaSync export
        # emits those values with source 'network' and they can
        # never launder themselves into independent support.
        if pp.get("_depot"):
            try:
                from core import metasync_depot as _depot
                _marks = list(pp["_depot"]["marks"])
                _mbid_promoted = any(m[2] in ("recording_mbid", "artist_mbid",
                                              "release_group_mbid")
                                     for m in _marks)
                # Fetched-via inheritance compares VALUES, not
                # emptiness: if a steered or gated fetch REPLACED a
                # value that was already there (the user's own, or
                # one the depot itself promoted), the replacement is
                # just as network-derived as a fill of an empty slot.
                if pp.get("_depot_deezer_id") and pp.get("deezer_isrc") \
                        and pp["deezer_isrc"] != _depot_snapshot.get("deezer_isrc"):
                    _marks.append(("track", pp["_depot"]["track_sid"], "isrc",
                                   pp["deezer_isrc"], "fetched_via_promoted_id"))
                if _mbid_promoted and pp.get("isrc") \
                        and pp["isrc"] != _depot_snapshot.get("isrc"):
                    _marks.append(("track", pp["_depot"]["track_sid"], "isrc",
                                   pp["isrc"], "fetched_via_promoted_id"))
                if _mbid_promoted and pp.get("mb_genres") \
                        and pp["mb_genres"] != _depot_snapshot.get("mb_genres"):
                    _marks.append(("album", pp["_depot"]["album_sid"], "genres",
                                   list(pp["mb_genres"]), "fetched_via_promoted_id"))
                if pp.get("_depot_deezer_id") and pp.get("release_year") \
                        and pp["release_year"] != _depot_snapshot.get("release_year"):
                    # The steered deezer fetch also fills the year
                    # off the promoted ID's album (§2.4 names this
                    # case: a steered fetch does not launder). The
                    # snapshot was taken after the depot consult, so
                    # a year the DEPOT promoted itself is already in
                    # it — and already carries its own mark above;
                    # only a year the fetch changed or newly filled
                    # reaches this branch.
                    # Tracks export year too, and the year written
                    # into the file's DATE tag becomes the track
                    # row's year: the track kind is marked as well.
                    _marks.append(("album", pp["_depot"]["album_sid"], "year",
                                   pp["release_year"], "fetched_via_promoted_id"))
                    _marks.append(("track", pp["_depot"]["track_sid"], "year",
                                   pp["release_year"], "fetched_via_promoted_id"))
                # Gated MusicBrainz values (§2.4): the depot handed
                # the MB processor an ID it never searched by name —
                # a recording MBID whose details it fetched directly,
                # or an artist MBID that gated match_recording /
                # release_by_artist when MB's own artist lookup came
                # back empty. What those gated lookups landed is
                # network-derived and inherits the mark. The consult
                # registered the candidates as PENDING marks keyed
                # by adoption group; each resolves here against the
                # ID the pipeline actually ended with, so a value
                # the pipeline never adopted (a search outscored
                # the gate, a release was vetoed) is never marked.
                _gated = pp.get("_mb_depot_ids") or {}
                _rg_tag = pp["id_tags"].get("MUSICBRAINZ_RELEASEGROUPID")
                _adoptions = {
                    "recording": bool(
                        _gated.get("recording")
                        and pp.get("recording_mbid") == _gated["recording"]),
                    "recording_by_artist": bool(
                        pp.get("_mb_release_gated")
                        and pp.get("_mb_searched_recording")
                        and pp.get("recording_mbid")),
                    "release_by_artist": bool(pp.get("_mb_release_gated")),
                }
                _gated_values = {
                    ("track", "recording_mbid"): pp.get("recording_mbid"),
                    ("track", "isrc"): pp.get("isrc"),
                    ("track", "year"): pp.get("release_year"),
                    ("album", "genres"): (list(pp["mb_genres"])
                                          if pp.get("mb_genres") else None),
                    ("album", "release_group_mbid"): _rg_tag,
                    ("album", "year"): pp.get("release_year"),
                }
                _marked_gated = set()
                for _kind, _sid, _field, _group in \
                        pp["_depot"].get("pending_marks") or []:
                    if not _adoptions.get(_group):
                        continue
                    _value = _gated_values.get((_kind, _field))
                    if not _value or (_kind, _field) in _marked_gated:
                        continue
                    if _group == "release_by_artist" and _field == "year" \
                            and _depot_snapshot.get("release_year") \
                            and _value == _depot_snapshot.get("release_year"):
                        continue  # the year predates the gated lookup
                    _marked_gated.add((_kind, _field))
                    _marks.append((_kind, _sid, _field, _value,
                                   "fetched_via_promoted_id"))
                for _kind, _sid, _field, _value, _via in _marks:
                    if _sid:
                        try:
                            _depot.record_mark(db, _kind, _sid, _field,
                                               _value, via=_via)
                        except Exception as _mark_err:  # noqa: BLE001 - one bad mark must not drop the rest
                            logger.warning("metasync depot mark failed "
                                         "for %s/%s: %s",
                                         _kind, _field, _mark_err)
            except Exception as e:  # noqa: BLE001 - marking must never fail tagging
                logger.warning("metasync depot mark recording failed: %s", e)
        release_year = _write_embedded_metadata(audio_file, metadata, pp, cfg, symbols)

        release_id = pp["release_mbid"]
        if release_id:
            metadata["musicbrainz_release_id"] = release_id
            _update_album_year_in_database(db, metadata, release_year)

        # Expose the final ID tag set + per-source values back to the
        # import context so downstream side-effects (notably
        # ``record_download_provenance``) can persist them to the
        # ``track_downloads`` table without re-collecting. Without this,
        # the watchlist scanner would have to wait for the async
        # enrichment workers to backfill ``tracks.spotify_track_id`` etc.
        # before recognizing freshly downloaded files.
        if isinstance(context, dict):
            try:
                context["_embedded_id_tags"] = dict(pp.get("id_tags") or {})
                context["_recording_disambiguation"] = pp.get("recording_disambiguation")
                # the release's format per disc, disc order ([] with no release)
                context["_release_media"] = list(pp.get("release_media") or [])
                isrc_value = (
                    pp.get("isrc") or pp.get("deezer_isrc") or pp.get("tidal_isrc")
                    or pp.get("hifi_isrc") or pp.get("qobuz_isrc")
                )
                if isrc_value:
                    context["_isrc"] = str(isrc_value)
            except Exception as e:
                logger.debug("context isrc copy failed: %s", e)

    except Exception as exc:
        logger.error("Error embedding source IDs (non-fatal): %s", exc)
