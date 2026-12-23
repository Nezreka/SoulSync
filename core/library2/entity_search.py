"""What a Library-v2 Interactive Search looks for, and the download
pipeline's verdict on what it finds.

A track is searched exactly like an automatic download searches it: the same
query ladder (core/downloads/search_queries.py), asked of every source, with
the song as the hint release sources use to add its artist + album query.
Every hit is judged with the same ``evaluate_candidates`` the pipeline uses, so
the modal can show what the pipeline would take and keep the rest at hand.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.entity_search")


def _target_track(lib2_context: Mapping[str, Any]):
    from core.downloads.pinned_batch import track_object
    return track_object({
        "name": lib2_context.get("track_title") or "",
        "artists": lib2_context.get("track_artists") or [lib2_context.get("artist_name")],
        "album": lib2_context.get("album_name") or "",
        "duration_ms": lib2_context.get("duration_ms") or 0,
    })


def task_search_context(track_info: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """Build the same entity-search context from a download task or wishlist
    track dict when it isn't linked to a Library-v2 track, so ``/api/search``
    runs the same automatic query ladder and candidate judge."""
    title = str(track_info.get("name") or "").strip()
    if not title:
        return None
    raw_artists = track_info.get("artists")
    artists: List[str] = []
    if isinstance(raw_artists, list):
        for artist in raw_artists:
            name = artist.get("name") if isinstance(artist, dict) else artist
            text = str(name or "").strip()
            if text:
                artists.append(text)
    if not artists:
        fallback = str(track_info.get("artist") or track_info.get("artist_name") or "").strip()
        if fallback:
            artists = [fallback]
    album_raw = track_info.get("album")
    album = str(
        album_raw.get("name") if isinstance(album_raw, dict) else (album_raw or "")
    ).strip()
    try:
        duration_ms = int(track_info.get("duration_ms") or 0)
    except (TypeError, ValueError):
        duration_ms = 0
    return {
        "track_title": title,
        "artist_name": artists[0] if artists else "",
        "track_artists": artists,
        "album_name": album,
        "duration_ms": duration_ms,
        "quality_profile_id": track_info.get("quality_profile_id"),
    }


def entity_search_queries(lib2_context: Mapping[str, Any], matching_engine: Any) -> List[str]:
    """A track's automatic-download query ladder; ``artist release`` for a
    release."""
    if lib2_context.get("track_title"):
        from core.downloads.search_queries import automatic_search_queries, linked_artist_names
        track = _target_track(lib2_context)
        return automatic_search_queries(
            matching_engine, track, linked_artist_names(track.artists[0] if track.artists else None))
    query = " ".join(f"{lib2_context.get('artist_name') or ''} {lib2_context.get('album_name') or ''}".split())
    return [query] if query else []


def entity_track_hint(lib2_context: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The song for sources that search better with it (core/downloads/
    track_hint.py) -- without the catalogue context a download carries, whose
    hydration would write to the library during a search."""
    if not lib2_context.get("track_title"):
        return None
    return {"title": lib2_context["track_title"],
            "artist": (lib2_context.get("track_artists") or [lib2_context.get("artist_name")])[0],
            "album": lib2_context.get("album_name") or "", "deezer_id": None}


def entity_search_target(lib2_context: Mapping[str, Any]) -> Dict[str, Any]:
    """What the window says it is looking for: the song and everyone on it,
    and its length when known (the window shows each hit's against it)."""
    target = {"title": lib2_context.get("track_title"), "album": lib2_context.get("album_name"),
              "artists": list(lib2_context.get("track_artists") or [lib2_context.get("artist_name")])}
    try:
        duration_ms = int(lib2_context.get("duration_ms") or 0)
    except (TypeError, ValueError):
        duration_ms = 0
    if lib2_context.get("track_title") and duration_ms > 0:
        target["duration_ms"] = duration_ms
    return target


def same_artist(typed: Any, artist_name: Any, artists: Iterable[Any] = ()) -> bool:
    """Is ``typed`` the song's own artist? The window shows every credited
    artist joined ("Mazzy Star, Hope Sandoval"), so that, the first artist
    alone, and blank all count as unchanged (#2751)."""
    typed = str(typed or "").strip()
    if not typed:
        return True
    names = [str(a or "").strip() for a in artists if str(a or "").strip()]
    return typed in {str(artist_name or "").strip(), ", ".join(names)} or (
        len(names) == 1 and typed == names[0])


def edit_fields(lib2_context: Mapping[str, Any]) -> Dict[str, str]:
    """The title and artist the window's Edit search starts from: the row's
    own, every credited artist joined. A retype is only what differs."""
    names = [str(a or "").strip() for a in (lib2_context.get("track_artists")
                                             or [lib2_context.get("artist_name")])]
    return {"name": str(lib2_context.get("track_title") or ""),
            "artist": ", ".join(n for n in names if n)}


def typed_search_context(lib2_context: Mapping[str, Any], name: Any = None,
                         artist: Any = None) -> Mapping[str, Any]:
    """A track search with the title/artist someone typed over the song's own
    (#2751; the wishlist's ``apply_search_override`` rules): a new title is a
    different song, so its length goes; a new artist drops the album. Blank or
    unchanged leaves the context as it is."""
    name = str(name or "").strip()
    artist = str(artist or "").strip()
    new_name = bool(name) and name != (lib2_context.get("track_title") or "")
    new_artist = not same_artist(artist, lib2_context.get("artist_name"),
                                 lib2_context.get("track_artists") or ())
    if not new_name and not new_artist:
        return lib2_context
    out = dict(lib2_context)
    if new_name:
        out["track_title"] = name
        out["duration_ms"] = 0
    if new_artist:
        out["artist_name"] = artist
        out["track_artists"] = [artist]
        out["album_name"] = ""
    return out


def _album_credits(db, lib2_context: Mapping[str, Any]) -> List[str]:
    from core.library2.grab_context import album_grab_tracks
    names = [str(lib2_context.get("artist_name") or "")]
    for track in album_grab_tracks(db, lib2_context):
        names.extend(track["track_artists"])
    return [name for name in dict.fromkeys(names) if name]


def _refuse_blocked(db, row, decision):
    """A file the download worker would skip is a rejection whatever the
    judge said: one you blacklisted, or one that failed import before (the
    candidate inspector's rule, core/downloads/candidate_pool.py). The window
    refuses to override the first (#2751). The second can be tried again by
    hand, which takes its block off."""
    if not decision.accepted:
        return decision
    from core.downloads.candidate_pool import _safe_blacklisted, _safe_failed_blocked
    from core.downloads.decisions import reject
    username = getattr(row, "username", "") or ""
    filename = getattr(row, "filename", "") or ""
    if db is not None and _safe_blacklisted(db.is_blacklisted, username, filename):
        return reject("blacklisted", "you blacklisted this file", decision.score)

    def failed_before(candidate):
        from core.downloads.failed_blocklist import is_candidate_blocked
        return is_candidate_blocked(db, candidate, getattr(candidate, "source", "") or "")

    if db is not None and _safe_failed_blocked(failed_before, row):
        return reject("quarantined", "this file failed import before", decision.score)
    return decision


def judge_results(db, lib2_context: Mapping[str, Any], tracks: Iterable[Any],
                  albums: Iterable[Any], query: str) -> Dict[int, dict]:
    """``{id(result): decision}`` for one source's hits.

    A track search runs the pipeline's own judge against the library track
    with every credited artist, so a release filed under the second artist
    ("Topic x A7S") is still that song. A release search only checks the
    artist: there is no single track to hold a folder to.
    """
    from core.downloads import decisions, validation

    tracks, albums = list(tracks or []), list(albums or [])
    if lib2_context.get("track_id") is not None or lib2_context.get("track_title"):
        if not tracks:
            return {}
        return {id(row): _refuse_blocked(db, row, decision).to_dict()
                for row, decision in validation.evaluate_candidates(
                    tracks, _target_track(lib2_context), query, lib2_context.get("quality_profile_id"))}

    from core.imports.compilation import is_various_artists_name
    if validation.matching_engine is None or is_various_artists_name(lib2_context.get("artist_name")):
        return {}
    credits = _album_credits(db, lib2_context)
    verdicts = {}
    for row in tracks + albums:
        artist = str(getattr(row, "artist", None) or "").strip()
        if not artist or validation._release_artist_matches(credits, artist):
            verdicts[id(row)] = decisions.accept().to_dict()
        else:
            verdicts[id(row)] = decisions.reject(
                "artist_mismatch", f"{artist} vs {', '.join(credits)}").to_dict()
    return verdicts


__all__ = [
    "edit_fields", "entity_search_queries", "entity_search_target", "entity_track_hint",
    "judge_results", "same_artist", "task_search_context", "typed_search_context",
]
