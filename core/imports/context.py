"""Helpers for normalizing and reading import contexts.

These functions keep the single-import pipeline source-agnostic while still
accepting legacy `spotify_*` payloads from older callers.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from core.context_sentinels import CONTEXT_SENTINEL_IDS
from utils.logging_config import get_logger

logger = get_logger("imports.context")


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


# Album values that mean "no album known", not an album name. Sources that
# cannot supply an album (Spotify public-embed paste-link playlists store
# album_name=None, discovery-pool rows ingested without one, TXT playlist
# imports whose lines carry only artist/title) end up with this literal in
# the track's stored album slot. Everywhere downstream it must be treated
# as the ABSENCE of an album: before this, album detection accepted it as
# an identified album, smart grouping grouped under it, and the tagger
# stamped it over the downloaded file's own (correct) album tag.
PLACEHOLDER_ALBUM_NAMES = frozenset({"unknown album"})


def is_placeholder_album(value: Any) -> bool:
    """Whether ``value`` is the 'no album known' placeholder literal.

    Tradeoff, consciously taken: an album genuinely titled "Unknown Album"
    is indistinguishable from the placeholder in stored data and is treated
    as album-less. The codebase already made this call elsewhere
    (tag_writer's placeholder set, the candidates.py sentinel compare);
    the reverse error — stamping the placeholder over real albums — is
    the one that destroyed user tags.
    """
    if not isinstance(value, str):
        return False
    normalized = " ".join(value.strip().lower().split())
    if normalized in PLACEHOLDER_ALBUM_NAMES:
        return True
    # Media servers render untagged albums bracketed ('[Unknown Album]') —
    # the same placeholder wearing brackets (cf. tag_writer.is_placeholder_meta).
    if normalized.startswith("[") and normalized.endswith("]"):
        return normalized[1:-1].strip() in PLACEHOLDER_ALBUM_NAMES
    return False


def has_real_album_name(value: Any) -> bool:
    """Whether ``value`` is a usable album name (present and not a placeholder)."""
    return isinstance(value, str) and bool(value.strip()) and not is_placeholder_album(value)


def _first_value(mapping: Dict[str, Any], *keys: str, default: Any = "") -> Any:
    for key in keys:
        if key in mapping:
            value = mapping.get(key)
            if value not in (None, ""):
                return value
    return default


def _first_id_value(*values: Any) -> str:
    for value in values:
        if value in (None, ""):
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _first_source_aware_id(source: str, *values: Any) -> str:
    source_name = (source or "").strip().lower()
    for value in values:
        if value in (None, ""):
            continue
        text = str(value).strip()
        if not text:
            continue
        if source_name.startswith("spotify") and text.isdigit():
            continue
        return text
    return ""


# Album-id values the pipeline itself invents when it has no real provider id.
# Built from the canonical sentinel set (core/context_sentinels.py) plus the
# album-flow-only 'wishlist_album' placeholder — they must never be treated
# as a genuine shared album identity (e.g. by the #1567 poisoned-batch
# guards). R3F1: a local copy here drifted from CONTEXT_SENTINEL_IDS, so
# 'auto_import'/'explicit_artist' counted as REAL ids and silently bypassed
# every distrust wire.
_PLACEHOLDER_ALBUM_IDS = frozenset(CONTEXT_SENTINEL_IDS) | {"wishlist_album"}
_NAME_FALLBACK_ALBUM_ID_PREFIX = "_name_"


def is_real_provider_album_id(value: Any) -> bool:
    """True when ``value`` looks like a real provider album id, not one of the
    placeholder ids the download/import pipeline invents (the
    ``CONTEXT_SENTINEL_IDS`` sentinels — ``auto_import``, ``explicit_album``,
    ``explicit_artist``, ``from_sync_modal`` — plus ``wishlist_album`` and the
    ``_name_<album>`` fallbacks)."""
    text = str(value or "").strip()
    if not text:
        return False
    lowered = text.casefold()
    if lowered in _PLACEHOLDER_ALBUM_IDS:
        return False
    if lowered.startswith(_NAME_FALLBACK_ALBUM_ID_PREFIX):
        return False
    return True


def is_the_albums_id(artist_id: Any, album: Any, *others: Any) -> bool:
    """an artist's id that is really the album's. the search page sent the
    album's when the source gave the artist none (#3172), and a wish or a
    download from then still says so. ``others``: more ids of the album"""
    if not is_real_provider_album_id(artist_id):
        return False
    album = album if isinstance(album, dict) else {}
    held = [*others, *(album.get(key) for key in (
        "id", "musicbrainz_release_id", "release_group_id", "musicbrainz_release_group_id"))]
    for ids in (album.get("provider_ids"), album.get("external_ids")):
        held.extend(ids.values() if isinstance(ids, dict) else ())
    wanted = str(artist_id).strip().casefold()
    return any(wanted == str(value).strip().casefold() for value in held if value)


def extract_artist_name(artist: Any) -> str:
    if isinstance(artist, dict):
        return str(artist.get("name", "") or "")
    if hasattr(artist, "name"):
        return str(artist.name or "")
    return str(artist) if artist else ""


def normalize_import_context(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Normalize an import context to neutral fields in place and drop legacy aliases."""
    if not isinstance(context, dict):
        return {}

    source = context.get("source") or context.get("_source") or ""
    artist = _as_dict(context.get("artist") or context.get("spotify_artist"))
    album = _as_dict(context.get("album") or context.get("spotify_album"))
    track_info = _as_dict(context.get("track_info"))
    original_search = _as_dict(context.get("original_search_result"))
    search_result = _as_dict(context.get("search_result"))
    normalized_search = original_search or search_result

    if source:
        context["source"] = source
    context["artist"] = artist
    context["album"] = album
    context["track_info"] = track_info
    context["original_search_result"] = normalized_search
    context.pop("_source", None)
    context.pop("spotify_artist", None)
    context.pop("spotify_album", None)

    for clean_key, legacy_key in (
        ("clean_title", "spotify_clean_title"),
        ("clean_album", "spotify_clean_album"),
        ("clean_artist", "spotify_clean_artist"),
    ):
        if clean_key not in normalized_search or normalized_search.get(clean_key) in (None, ""):
            legacy_value = normalized_search.get(legacy_key)
            if legacy_value not in (None, ""):
                normalized_search[clean_key] = legacy_value
        normalized_search.pop(legacy_key, None)

    has_clean = bool(context.get("has_clean_metadata", context.get("has_clean_spotify_data", False)))
    has_full = bool(context.get("has_full_metadata", context.get("has_full_spotify_metadata", False)))
    context["has_clean_metadata"] = has_clean
    context["has_full_metadata"] = has_full
    context.pop("has_clean_spotify_data", None)
    context.pop("has_full_spotify_metadata", None)

    return context


def get_import_context_artist(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(context, dict):
        return {}
    return _as_dict(context.get("artist") or context.get("spotify_artist"))


def get_import_context_album(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(context, dict):
        return {}
    return _as_dict(context.get("album") or context.get("spotify_album"))


def get_import_track_info(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(context, dict):
        return {}
    return _as_dict(context.get("track_info"))


def get_import_original_search(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(context, dict):
        return {}
    return _as_dict(context.get("original_search_result"))


def get_import_search_result(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(context, dict):
        return {}
    return _as_dict(context.get("search_result"))


def get_import_source(context: Optional[Dict[str, Any]]) -> str:
    # Several track payloads carry the metadata source under "_source" rather
    # than "source" (the discography/wishlist dicts, frontend search results).
    # Only the context-level "_source" was honored (normalize_import_context);
    # the nested dicts were checked for "source" alone, so a Deezer-sourced
    # Download Now resolved to '' and source-specific metadata logic (the
    # Deezer contributors upgrade for multi-artist tags) never ran (Netti93).
    if not isinstance(context, dict):
        return ""

    source = context.get("source") or context.get("_source")
    if source:
        return str(source)

    track_info = get_import_track_info(context)
    source = _first_value(track_info, "source", "_source", default="")
    if source:
        return str(source)

    original_search = get_import_original_search(context)
    source = _first_value(original_search, "source", "_source", default="")
    if source:
        return str(source)

    album = get_import_context_album(context)
    source = _first_value(album, "source", "_source", default="")
    if source:
        return str(source)

    artist = get_import_context_artist(context)
    source = _first_value(artist, "source", "_source", default="")
    return str(source) if source else ""


def get_import_clean_title(
    context: Optional[Dict[str, Any]],
    album_info: Optional[Dict[str, Any]] = None,
    default: str = "Unknown Track",
) -> str:
    original_search = get_import_original_search(context)
    title = _first_value(
        original_search,
        "clean_title",
        "title",
        default="",
    )
    if not title and album_info:
        title = _first_value(album_info, "clean_track_name", "track_name", default="")
    if not title:
        track_info = get_import_track_info(context)
        title = _first_value(track_info, "name", "title", default="")
    title = str(title or default)
    # a metadata title's leading numbers are real ("02 Panic Room"); raw contexts carry the old flag
    if isinstance(context, dict) and context.get(
        "has_clean_metadata", context.get("has_clean_spotify_data", False)
    ):
        return title
    # #890: strip a leading track-number prefix that leaked from a filename stem
    # (e.g. "01 - Sun It Rises" → "Sun It Rises") so it matches the canonical title.
    # Conservative — clean source titles ("7 Rings" etc.) pass through untouched.
    from core.imports.paths import strip_leading_track_number
    return strip_leading_track_number(title)


def _selected_release_album_name(context: Optional[Dict[str, Any]]) -> str:
    """Real name of a release the user selected, when every track must share it.

    An explicit album, EP or compilation download stores that release on the
    album context (``_is_explicit_album_download``). Each track's search
    result can still name its own single, or the album the recording was
    first released on. Search-first resolution then splits one release into
    several. A real selected name is returned for that confirmed import.

    A standalone single and a placeholder release name return "" so the
    caller keeps the existing search-then-context order. Individual
    downloads never set the explicit-release flag, so they keep it too.

    Spotify stores every EP as ``album_type="single"``. The single decision
    is the path builder's track-count-aware type (``get_album_type_display``,
    the same owner ``$albumtype`` uses), and only a one-track resolved
    single yields to the search result.
    """
    track_info = get_import_track_info(context)
    if not track_info.get("_is_explicit_album_download"):
        return ""

    album_ctx = get_import_context_album(context)
    try:
        total_tracks = int(album_ctx.get("total_tracks") or 0)
    except (TypeError, ValueError):
        total_tracks = 0
    # Reuse the path builder's resolution instead of reading the raw
    # album_type. Spotify's "single" becomes EP/Album once the count is
    # known; a source that labels EPs keeps the word it used. ``album`` is
    # the default written when a source never said, and one track of that
    # default resolves to a single.
    from core.imports.paths import get_album_type_display
    resolved = get_album_type_display(
        album_ctx.get("album_type"),
        total_tracks,
        get_import_source(context),
    ).strip().lower()
    # A one-track resolved single is its own release. Its search-result
    # album stays authoritative, the same as an individual download. A
    # missing count (0) still yields when the resolver says single. An EP
    # or compilation the resolver still names stays selected even at one
    # track. More than one track keeps the selected name, including a
    # Spotify EP whose raw album_type is "single".
    if resolved == "single" and total_tracks <= 1:
        return ""

    name = album_ctx.get("name")
    if not has_real_album_name(name):
        return ""
    return str(name).strip()


def get_import_clean_album(
    context: Optional[Dict[str, Any]],
    album_info: Optional[Dict[str, Any]] = None,
    default: str = "Unknown Album",
) -> str:
    selected = _selected_release_album_name(context)
    if selected:
        return selected
    original_search = get_import_original_search(context)
    album = _first_value(
        original_search,
        "clean_album",
        "album",
        default="",
    )
    # A stored placeholder ('Unknown Album') is the absence of an album, not
    # a name — it must not shadow a real album carried by the other sources.
    if not has_real_album_name(album):
        album = ""
    if not album and album_info:
        album = _first_value(album_info, "album_name", "clean_album_name", default="")
        if not has_real_album_name(album):
            album = ""
    if not album:
        album_ctx = get_import_context_album(context)
        album = _first_value(album_ctx, "name", default="")
        if not has_real_album_name(album):
            album = ""
    if not album and is_placeholder_album(default):
        # A placeholder default (one caller builds it from the album
        # context's name, which may itself be the placeholder) is not a
        # fallback name — it is the same absence wearing a default's clothes.
        return ""
    return str(album or default)


def get_import_clean_artist(context: Optional[Dict[str, Any]], default: str = "Unknown Artist") -> str:
    original_search = get_import_original_search(context)
    artist = _first_value(
        original_search,
        "clean_artist",
        "artist",
        default="",
    )
    if not artist:
        artist_ctx = get_import_context_artist(context)
        artist = _first_value(artist_ctx, "name", default="")
    return str(artist or default)


def get_import_has_clean_metadata(context: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(context, dict):
        return False
    return bool(context.get("has_clean_metadata", False))


def get_import_has_full_metadata(context: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(context, dict):
        return False
    return bool(context.get("has_full_metadata", False))


def get_import_source_ids(context: Optional[Dict[str, Any]]) -> Dict[str, str]:
    source = get_import_source(context)
    track_info = get_import_track_info(context)
    original_search = get_import_original_search(context)
    search_result = get_import_search_result(context)
    artist = get_import_context_artist(context)
    album = get_import_context_album(context)

    return {
        "track_id": _first_source_aware_id(
            source,
            _first_value(track_info, "id", "track_id", "trackId", "source_track_id", default=""),
            _first_value(track_info, "spotify_track_id", "itunes_track_id", "deezer_id", "deezer_track_id", "discogs_id", "soul_id", default=""),
            _first_value(original_search, "id", "track_id", "source_track_id", default=""),
            _first_value(original_search, "spotify_track_id", "itunes_track_id", "deezer_id", "deezer_track_id", "discogs_id", "soul_id", default=""),
            _first_value(search_result, "id", "track_id", "source_track_id", default=""),
            _first_value(search_result, "spotify_track_id", "itunes_track_id", "deezer_id", "deezer_track_id", "discogs_id", "soul_id", default=""),
        ),
        "artist_id": _first_source_aware_id(
            source,
            _first_value(artist, "id", "artist_id", "source_artist_id", default=""),
            _first_value(artist, "spotify_artist_id", "itunes_artist_id", "deezer_id", "deezer_artist_id", "discogs_id", "soul_id", default=""),
            _first_value(original_search, "artist_id", "source_artist_id", default=""),
            _first_value(original_search, "spotify_artist_id", "itunes_artist_id", "deezer_id", "deezer_artist_id", "discogs_id", "soul_id", default=""),
            _first_value(search_result, "artist_id", "source_artist_id", default=""),
            _first_value(search_result, "spotify_artist_id", "itunes_artist_id", "deezer_id", "deezer_artist_id", "discogs_id", "soul_id", default=""),
        ),
        "album_id": _first_source_aware_id(
            source,
            _first_value(album, "id", "album_id", "collectionId", "source_album_id", default=""),
            _first_value(album, "spotify_album_id", "itunes_album_id", "deezer_id", "deezer_album_id", "discogs_id", "soul_id", "album_soul_id", "hydrabase_album_id", default=""),
            _first_value(original_search, "album_id", "source_album_id", default=""),
            _first_value(original_search, "spotify_album_id", "itunes_album_id", "deezer_id", "deezer_album_id", "discogs_id", "soul_id", "album_soul_id", "hydrabase_album_id", default=""),
            _first_value(track_info, "album_id", "source_album_id", default=""),
            _first_value(track_info, "spotify_album_id", "itunes_album_id", "deezer_id", "deezer_album_id", "discogs_id", "soul_id", "album_soul_id", "hydrabase_album_id", default=""),
            _first_value(search_result, "album_id", "source_album_id", default=""),
            _first_value(search_result, "spotify_album_id", "itunes_album_id", "deezer_id", "deezer_album_id", "discogs_id", "soul_id", "album_soul_id", "hydrabase_album_id", default=""),
        ),
    }


def get_provider_source_ids(context: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """`get_import_source_ids`, as ids the provider itself would recognise.

    Use this for a provider lookup, a tag or a library id column. The plain
    version keeps the pipeline's own keys, which the wishlist needs to find
    the row a download came from; see `core.context_sentinels.provider_id`."""
    from core.context_sentinels import provider_id
    from core.various_artists_ids import is_various_artists_id
    ids = {key: provider_id(value) for key, value in get_import_source_ids(context).items()}
    # a compilation's "Various Artists" id is nobody's: not a tag, not a
    # library artist's id, not a lookup (#2229)
    if is_various_artists_id(ids.get("artist_id"), get_import_source(context)) or is_the_albums_id(
            ids.get("artist_id"), get_import_context_album(context), ids.get("album_id")):
        ids["artist_id"] = ""
    return ids


def get_source_tag_names(source: str) -> Dict[str, Optional[str]]:
    source_name = (source or "").strip().lower()
    if source_name == "spotify":
        return {"track": "SPOTIFY_TRACK_ID", "artist": "SPOTIFY_ARTIST_ID", "album": "SPOTIFY_ALBUM_ID"}
    if source_name == "itunes":
        return {"track": "ITUNES_TRACK_ID", "artist": "ITUNES_ARTIST_ID", "album": "ITUNES_ALBUM_ID"}
    if source_name == "deezer":
        return {"track": "DEEZER_TRACK_ID", "artist": "DEEZER_ARTIST_ID", "album": None}
    if source_name == "hydrabase":
        return {"track": None, "artist": None, "album": None}
    if source_name == "discogs":
        return {"track": None, "artist": None, "album": None}
    if source_name == "hifi":
        return {"track": "HIFI_TRACK_ID", "artist": "HIFI_ARTIST_ID", "album": None}
    return {"track": None, "artist": None, "album": None}


def get_library_source_id_columns(source: str) -> Dict[str, Optional[str]]:
    source_name = (source or "").strip().lower()
    if source_name == "spotify":
        return {"artist": "spotify_artist_id", "album": "spotify_album_id", "track": "spotify_track_id"}
    if source_name == "itunes":
        return {"artist": "itunes_artist_id", "album": "itunes_album_id", "track": "itunes_track_id"}
    if source_name == "deezer":
        return {"artist": "deezer_id", "album": "deezer_id", "track": "deezer_id"}
    if source_name == "hydrabase":
        return {"artist": "soul_id", "album": "soul_id", "track": "soul_id", "track_album": "album_soul_id"}
    if source_name == "discogs":
        return {"artist": "discogs_id", "album": "discogs_id", "track": None}
    if source_name == "hifi":
        return {"artist": "hifi_artist_id", "album": None, "track": "hifi_track_id"}
    return {}


def build_import_album_info(
    context: Optional[Dict[str, Any]],
    *,
    album_info: Optional[Dict[str, Any]] = None,
    force_album: bool = False,
) -> Dict[str, Any]:
    """Build the album-info payload used by post-processing."""
    album_ctx = get_import_context_album(context)
    track_info = get_import_track_info(context)
    original_search = get_import_original_search(context)
    artist_ctx = get_import_context_artist(context)

    track_number = (
        (album_info or {}).get("track_number")
        or track_info.get("track_number")
        or original_search.get("track_number")
        # "Track 01" bug: default to 0 (the codebase's "unknown" sentinel,
        # same as total_tracks below), NOT 1. A fabricated 1 looks
        # authoritative and blocks the pipeline's downstream recovery
        # (embedded file tag / resolve chain); 0 lets it fall through.
        or 0
    )
    disc_number = (
        (album_info or {}).get("disc_number")
        or track_info.get("disc_number")
        or original_search.get("disc_number")
        or 1
    )

    clean_track_name = get_import_clean_title(context, album_info=album_info, default=original_search.get("title", "Unknown Track"))
    album_name = get_import_clean_album(context, album_info=album_info, default=original_search.get("album", "Unknown Album"))
    # The placeholder is not a name: blank it so it can't satisfy the
    # is_album evidence check below (which would skip album detection and
    # file/tag the track under a literal 'Unknown Album').
    if is_placeholder_album(album_name):
        album_name = ""
    album_image_url = (
        (album_info or {}).get("album_image_url")
        or album_ctx.get("image_url")
        or ""
    )
    # Total tracks: prefer the album-level count. A 0 means "unknown" — it
    # must NOT fall through to track_info's count via `or` (0 is falsy).
    # The track's total_tracks is per-track tag data (often 1), not the
    # album's track count; using it here filed 6-track EPs as Single when
    # the album list didn't carry a count (e.g. Deezer's /artist/albums
    # endpoint omits nb_tracks). Only use track_info's count if the album
    # context has no count at all (None), not when it's 0 (unknown).
    def _as_count(v):
        try:
            iv = int(v)
            return iv if iv > 0 else None
        except (TypeError, ValueError):
            return None

    album_total = album_ctx.get("total_tracks")
    if album_total is None:
        # No album-level count at all; try the other album-level sources,
        # then track_info as a last resort.
        total_tracks = (
            _as_count((album_info or {}).get("total_tracks"))
            or _as_count(track_info.get("total_tracks"))
            or 0
        )
    else:
        # Album context has a count (possibly 0=unknown); use it if valid,
        # otherwise 0. Do NOT fall through to the per-track count.
        total_tracks = _as_count(album_total) or 0
    album_type = (album_ctx.get("album_type") or track_info.get("album_type") or "album")
    source = get_import_source(context)

    artist_name = artist_ctx.get("name") or original_search.get("artist") or get_import_clean_artist(context)
    normalized_album = str(album_name or "").strip().lower()
    normalized_title = str(clean_track_name or "").strip().lower()
    normalized_artist = str(artist_name or "").strip().lower()

    # Route through album_path when the metadata source has explicitly
    # identified the release type (single / EP / compilation). The
    # ``total_tracks > 1`` heuristic below catches normal multi-track
    # albums even without explicit type info, but it can't catch
    # singles (1 track, album name often equal to title) so they
    # used to fall through to single_path — which doesn't honour the
    # ``$albumtype`` template variable. Result: users with a
    # ``${albumtype}s/...`` template saw an "Albums" folder and never
    # any "Singles" or "EPs" folder. ``"album"`` is excluded from this
    # check because it's the default fallback when album_type is
    # missing — only treat values that came from a real source as
    # explicit.
    explicit_release_type = (album_type or "").strip().lower() in ("single", "ep", "compilation")

    is_album = bool(
        force_album
        or explicit_release_type
        or (
            normalized_album
            and total_tracks
            and int(total_tracks) > 1
            and normalized_album != normalized_title
            and normalized_album != normalized_artist
        )
    )

    # #980: an explicit single can reach import with NO album name — the source's
    # collection name never made it into the context (e.g. an iTunes single). With
    # an empty album the track lands in "Unknown Artist/Unknown Album", gets no
    # album tag, and won't match its release in the discography. A single's album
    # is effectively its title (how iTunes/streaming model singles), so fall back
    # to the track title rather than dropping it into Unknown.
    if (
        is_album
        and not normalized_album
        and (album_type or "").strip().lower() == "single"
        and clean_track_name
        and clean_track_name != "Unknown Track"
    ):
        album_name = clean_track_name

    return {
        "is_album": is_album,
        "album_name": album_name,
        "track_number": int(track_number) if str(track_number).isdigit() else track_number,
        "disc_number": int(disc_number) if str(disc_number).isdigit() else disc_number,
        "clean_track_name": clean_track_name,
        "album_image_url": album_image_url,
        "confidence": (album_info or {}).get("confidence", 1.0 if is_album or force_album else 0.0),
        "source": source,
        "album_type": album_type,
        "total_tracks": int(total_tracks) if str(total_tracks).isdigit() else total_tracks,
    }


def detect_album_info_web(context, artist_context=None):
    """Best-effort album detection for single-track downloads."""
    context = normalize_import_context(context)
    if artist_context is None:
        artist_context = context.get("artist") or {}

    album_info = build_import_album_info(context)
    if album_info.get("is_album"):
        return album_info

    album_ctx = get_import_context_album(context)
    track_info = get_import_track_info(context)
    original_search = get_import_original_search(context)

    # First REAL album name wins. A placeholder in an earlier slot is the
    # absence of an album, not an identified one — accepting it here made
    # detection "succeed" with 'Unknown Album' as a genuine album and the
    # track was grouped, filed and tagged under the placeholder.
    album_name = next(
        (
            candidate
            for candidate in (
                album_ctx.get("name"),
                track_info.get("album"),
                original_search.get("album"),
            )
            if has_real_album_name(candidate)
        ),
        "",
    )
    track_name = (
        track_info.get("name")
        or original_search.get("title")
        or ""
    )
    artist_name = extract_artist_name(artist_context) or get_import_clean_artist(context, default="")

    if album_name and track_name and album_name.strip().lower() not in {
        track_name.strip().lower(),
        artist_name.strip().lower(),
    }:
        _tn = track_info.get("track_number")
        _dn = track_info.get("disc_number")
        # The album is identified but discovery often doesn't carry the per-track
        # POSITION — Deezer's search/track and MusicBrainz's recording lookups omit
        # it (only their album endpoint has it). Without a position the pipeline
        # falls through to the default-1 floor and files an album track as 01/1
        # (e.g. Deezer says "Obelisk" is track 9 of The Grand Mirage). Resolve the
        # REAL position from the album's own track list when we have its id.
        # Fail-safe: leaves the numbers untouched on any miss, so behaviour is
        # never worse than the old preserve-None-and-fall-through.
        if _tn is None:
            _tn, _dn = _resolve_album_position_from_source(context, artist_context, _dn)
        return build_import_album_info(
            context,
            album_info={
                "album_name": album_name,
                "track_number": _tn,
                "disc_number": _dn,
                "album_image_url": album_ctx.get("image_url", ""),
                "confidence": 0.5,
            },
            force_album=True,
        )

    # Last resort: the track matched a SINGLE with no usable album context —
    # look up the parent ALBUM that actually contains it (gated, fail-safe).
    return _resolve_single_to_parent_album(context, artist_context)


def _resolve_album_position_from_source(context, artist_context, current_disc):
    """Look up a track's real ``(track_number, disc_number)`` from its album's track
    list, for the case where the album is known but discovery didn't carry a
    position (Deezer/MusicBrainz search omit it).

    Uses the SAME album id discovery already resolved (``get_import_source_ids`` →
    ``album_id``), so it re-homes the track onto its own album with no re-search and
    no edition guessing. Matches by ISRC → source track id → title via the pure
    ``core.imports.album_position`` seam. Returns ``(None, current_disc)`` on any
    miss/error so the caller falls back exactly as before — never worse than today.
    """
    try:
        source = get_import_source(context)
        ids = get_import_source_ids(context)
        album_id = str(ids.get("album_id") or "")
        if not source or not album_id:
            return None, current_disc

        from core.metadata.album_tracks import get_album_tracks_for_source
        payload = get_album_tracks_for_source(source, album_id) or {}
        tracks = payload.get("tracks") or []
        if not tracks:
            return None, current_disc

        track_info = get_import_track_info(context)
        original_search = get_import_original_search(context)
        title = (track_info.get("name") or original_search.get("title") or "").strip()
        isrc = str(track_info.get("isrc") or original_search.get("isrc") or "")

        from core.imports.album_position import resolve_track_position_in_album
        tn, dn = resolve_track_position_in_album(
            tracks, title=title, track_id=str(ids.get("track_id") or ""), isrc=isrc)
        if tn is not None:
            logger.info("album-position: resolved '%s' to track %s/disc %s from album %s (%s)",
                        title, tn, dn, album_id, source)
            return tn, (dn if dn is not None else current_disc)
        return None, current_disc
    except Exception as e:
        logger.debug("album-position resolution failed: %s", e)
        return None, current_disc


def _resolve_single_to_parent_album(context, artist_context):
    """A single-matched track -> a promoted album_info for its parent album, or
    None. GATED by ``metadata_enhancement.single_to_album`` (default OFF — it's a
    per-import metadata lookup, so it's opt-in). Fail-safe: any miss/error returns
    None so the track stays exactly as it was matched (never worse than today)."""
    try:
        from core.metadata.common import get_config_manager
        if not get_config_manager().get("metadata_enhancement.single_to_album", False):
            return None
    except Exception:
        return None

    try:
        source = get_import_source(context)
        track_info = get_import_track_info(context)
        original_search = get_import_original_search(context)
        track_title = (track_info.get("name") or original_search.get("title") or "").strip()
        artist_name = (extract_artist_name(artist_context)
                       or get_import_clean_artist(context, default="")).strip()
        if not source or not track_title or not artist_name:
            return None
        # a provider's artist id: never a "Various Artists" one, whose
        # albums are every compilation the provider has (#2229)
        artist_id = str(get_provider_source_ids(context).get("artist_id") or "")

        from core.metadata.album_tracks import (
            get_artist_albums_for_source,
            get_artist_album_tracks,
        )
        from core.imports.single_to_album import resolve_single_to_album

        def _acc(o, *ks):
            for k in ks:
                v = o.get(k) if isinstance(o, dict) else getattr(o, k, None)
                if v:
                    return v
            return None

        def fetch_candidates():
            albums = get_artist_albums_for_source(
                source, artist_id, artist_name=artist_name,
                album_type="album", limit=20) or []
            return [{"name": _acc(a, "name", "title"),
                     "album_type": _acc(a, "album_type") or "album",
                     "id": _acc(a, "id", "album_id")} for a in albums]

        def fetch_tracks(alb):
            payload = get_artist_album_tracks(
                str(alb.get("id") or ""), artist_name=artist_name,
                album_name=alb.get("name") or "") or {}
            return [(_acc(t, "title", "name", "track_name") or "")
                    for t in (payload.get("tracks") or [])]

        album = resolve_single_to_album(
            track_title,
            fetch_album_candidates=fetch_candidates,
            fetch_album_tracks=fetch_tracks)
        if not album or not album.get("name"):
            return None
        logger.info("single->album: re-homed '%s' onto parent album '%s'",
                    track_title, album["name"])
        promoted = build_import_album_info(
            context,
            album_info={
                "album_name": album["name"],
                "track_number": track_info.get("track_number"),
                "disc_number": track_info.get("disc_number"),
                "album_image_url": "",
                "confidence": 0.5,
            },
            force_album=True,
        )
        # build_import_album_info resolves album_name via get_import_clean_album,
        # which prefers original_search.album (the SINGLE's name); override it
        # with the resolved parent album so grouping + tags use the album.
        promoted["album_name"] = album["name"]
        return promoted
    except Exception as e:
        logger.debug("single->album resolution failed: %s", e)
        return None
