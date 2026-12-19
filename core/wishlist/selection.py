"""Wishlist track selection helpers."""

from __future__ import annotations

from typing import Any, Callable, Iterable

from core.wishlist.classification import classify_wishlist_track
from core.wishlist.payloads import sanitize_track_data_for_processing


def _dedupe_owner(track: dict[str, Any]) -> tuple[str, Any]:
    """Whose copy a wishlist track is. The LIBRARY it fills when the caller
    tagged it (``_wishlist_library``): two profiles on the shared library want
    one download, but a profile with a library of its own wants its own copy
    even when the shared library is getting one too (#1199, E-06). Untagged,
    the profile that wished it (H10)."""
    if '_wishlist_library' in track:
        return ('library', track.get('_wishlist_library'))
    return ('profile', track.get('profile_id'))


def sanitize_and_dedupe_wishlist_tracks(
    raw_tracks: Iterable[dict[str, Any]],
    *,
    sanitizer: Callable[[dict[str, Any]], dict[str, Any]] = sanitize_track_data_for_processing,
) -> tuple[list[dict[str, Any]], int]:
    """Sanitize wishlist tracks and drop duplicate track IDs.

    Duplicates are per (track, owner) -- see :func:`_dedupe_owner`: the same
    track for two owners is two requests, not a duplicate (H10), and each must
    survive to be batched under its own profile and downloaded into its own
    library.
    """
    sanitized_tracks: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, Any]] = set()
    duplicates_found = 0

    for track in raw_tracks:
        sanitized_track = sanitizer(track)
        spotify_track_id = (
            sanitized_track.get('track_id')
            or sanitized_track.get('spotify_track_id')
            or sanitized_track.get('id')
        )
        dedupe_key = (spotify_track_id, _dedupe_owner(sanitized_track))

        if spotify_track_id and dedupe_key in seen_keys:
            duplicates_found += 1
            continue

        sanitized_tracks.append(sanitized_track)
        if spotify_track_id:
            seen_keys.add(dedupe_key)

    return sanitized_tracks, duplicates_found


def filter_wishlist_tracks_by_category(
    tracks: Iterable[dict[str, Any]],
    category: str,
    *,
    classifier: Callable[[dict[str, Any]], str] = classify_wishlist_track,
) -> tuple[list[dict[str, Any]], int]:
    """Filter wishlist tracks by category and return the matches plus total count.

    Dedupes per (track, owner) like :func:`sanitize_and_dedupe_wishlist_tracks`
    (H10): the same track in this category for two owners is two requests and
    both must reach their owner's batch.
    """
    filtered_tracks: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, Any]] = set()

    for track in tracks:
        track_category = classifier(track)
        spotify_track_id = track.get('track_id') or track.get('spotify_track_id') or track.get('id')
        if category != track_category:
            continue

        if spotify_track_id:
            dedupe_key = (spotify_track_id, _dedupe_owner(track))
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)

        filtered_tracks.append(track)

    total_in_category = sum(1 for track in tracks if classifier(track) == category)
    return filtered_tracks, total_in_category


# a track is "failing" after this many cycles (the page's WL_FAILING_ATTEMPTS)
FAILING_ATTEMPTS = 3


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            import json
            value = json.loads(value)
        except (TypeError, ValueError):
            return {}
    return value if isinstance(value, dict) else {}


def _first_name(value: Any) -> str:
    if isinstance(value, list) and value:
        first = value[0]
        if isinstance(first, dict):
            return str(first.get('name') or '')
        return str(first or '')
    return ''


def wishlist_track_names(track: dict[str, Any]) -> tuple[str, str, str, str]:
    """(track, artist, album, album artist) as the page shows them"""
    sd = _as_dict(track.get('spotify_data'))
    album = sd.get('album')
    album_name = album if isinstance(album, str) else (album or {}).get('name') if isinstance(album, dict) else ''
    album_artist = _first_name(album.get('artists')) if isinstance(album, dict) else ''
    artist = _first_name(sd.get('artists')) or str(track.get('artist_name') or '')
    return (str(sd.get('name') or track.get('name') or ''), artist, str(album_name or ''), album_artist)


def filter_wishlist_tracks(
    tracks: list[dict[str, Any]],
    *,
    q: str | None = None,
    failing: bool = False,
    artist: str | None = None,
) -> list[dict[str, Any]]:
    """search (track, artist or album name, any case), failing only, and one
    artist (the track's lead or its album's artist), in the stored order"""
    needle = (q or '').strip().casefold()
    who = (artist or '').strip().casefold()
    out = []
    for track in tracks:
        if failing:
            try:
                retries = int(track.get('retry_count') or 0)
            except (TypeError, ValueError):
                retries = 0
            if retries < FAILING_ATTEMPTS:
                continue
        if needle or who:
            name, lead, album, album_artist = wishlist_track_names(track)
            if who and who not in (lead.casefold(), album_artist.casefold()):
                continue
            if needle and not any(needle in v.casefold() for v in (name, lead, album, album_artist)):
                continue
        out.append(track)
    return out


def compact_wishlist_track(track: dict[str, Any]) -> dict[str, Any]:
    """a track with only what the page draws (#2690): its ids, retry state,
    the upgrade marks, and from the provider object the name, the artists'
    names, the album's name, artist and first two different covers. the
    stored provider objects (a whole album with its tracklist and markets
    on some rows) made 50 tracks 15 MB"""
    sd = _as_dict(track.get('spotify_data'))
    album = sd.get('album')
    slim_album: Any = album if isinstance(album, str) else None
    if isinstance(album, dict):
        covers: list[dict[str, str]] = []
        for img in album.get('images') or []:
            url = img.get('url') if isinstance(img, dict) else None
            if url and all(c['url'] != url for c in covers):
                covers.append({'url': url})
            if len(covers) == 2:
                break
        slim_album = {'name': album.get('name') or '', 'images': covers}
        lead = _first_name(album.get('artists'))
        if lead:
            slim_album['artists'] = [{'name': lead}]
    artists = sd.get('artists')
    names = ([{'name': a.get('name') if isinstance(a, dict) else str(a)} for a in artists[:3]]
             if isinstance(artists, list) else [])
    source = _as_dict(track.get('source_info'))
    slim_source = {k: source[k] for k in ('upgrade_check', 'original_quality', 'lib2_track_id') if k in source}
    out: dict[str, Any] = {
        'id': track.get('id'),
        'spotify_track_id': track.get('spotify_track_id'),
        'spotify_data': {'name': sd.get('name') or track.get('name') or '', 'artists': names,
                         **({'album': slim_album} if slim_album is not None else {})},
        'retry_count': track.get('retry_count'),
        'last_attempted': track.get('last_attempted'),
        'failure_reason': track.get('failure_reason'),
    }
    if slim_source:
        out['source_info'] = slim_source
    return out


def prepare_wishlist_tracks_for_display(
    raw_tracks: Iterable[dict[str, Any]],
    *,
    category: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    q: str | None = None,
    failing: bool = False,
    artist: str | None = None,
) -> dict[str, Any]:
    """Sanitize, dedupe, and optionally filter wishlist tracks for API output.
    ``total`` counts every match of the category and filters; ``offset`` /
    ``limit`` page through them in the stored order (#2690)"""
    sanitized_tracks, duplicates_found = sanitize_and_dedupe_wishlist_tracks(raw_tracks)

    result_tracks = sanitized_tracks
    total = len(sanitized_tracks)

    if category:
        result_tracks, total = filter_wishlist_tracks_by_category(sanitized_tracks, category)

    if q or failing or artist:
        result_tracks = filter_wishlist_tracks(result_tracks, q=q, failing=failing, artist=artist)
        total = len(result_tracks)

    if offset:
        result_tracks = result_tracks[max(0, int(offset)):]
    if limit is not None:
        result_tracks = result_tracks[:limit]

    return {
        'tracks': result_tracks,
        'total': total,
        'duplicates_found': duplicates_found,
        'category': category,
    }


__all__ = [
    "FAILING_ATTEMPTS",
    "compact_wishlist_track",
    "filter_wishlist_tracks",
    "wishlist_track_names",
    "sanitize_and_dedupe_wishlist_tracks",
    "filter_wishlist_tracks_by_category",
    "prepare_wishlist_tracks_for_display",
]
