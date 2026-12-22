"""the music a friend's server gets: the shared library's songs, albums and
artists, and nothing about the people who live here.

the library's own answers were written for the household. they carry what is
liked, wanted, watched and played, releases nobody has, where files are. so
nothing is taken out of them; what a player draws is copied over, field by
field, and only for songs with a file in the shared library that the share
(and the visitor) may hear. someone's own library is not the shared one.

a request's options are held the same way: the ones that page, sort and
search, never the ones that filter by what someone here wants or owns.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

_V2 = "/api/library/v2"
ARTWORK = f"{_V2}/artwork/<kind>/<int:eid>"
_SORTS = {"name", "title", "added", "recent", "year", "year_desc", "year_asc", "artist", "album"}
_ARGS = {"page", "limit", "sort", "search", "genre", "label", "letter", "size", "q", "artists", "albums", "songs"}

_ARTIST = ("id", "name", "image_url", "remote_image_url", "genres", "album_count", "track_count", "added_at")
_ARTIST_PAGE = _ARTIST + ("summary", "style", "mood", "label")
_ABOUT = ("bio", "bio_source", "tags")
_ALBUM = ("id", "title", "album_type", "year", "image_url", "remote_image_url", "added_at", "artist_id",
          "artist_name", "release_date")
_ALBUM_PAGE = _ALBUM + ("genres", "label")
_SONG = ("id", "title", "artist_name", "artist_id", "album_title", "album_id", "duration", "album_thumb_url", "year",
         "track_number", "disc_number")
_TRACK = ("id", "title", "track_number", "disc_number", "duration", "explicit", "file_status")
_FILE = ("format", "bitrate", "sample_rate", "bit_depth", "quality_tier")
_QUEUED = ("track_id", "track_title", "duration", "album_id", "album_title", "album_image_url", "artist_id",
           "artist_name", "file_state", "track_number", "disc_number")
_PAGES = ("page", "limit", "total_count", "total_pages", "has_prev", "has_next")
_RELEASES = ("albums", "eps", "singles", "appears_on")


def _pick(row: Mapping[str, Any], fields: Iterable[str]) -> Dict[str, Any]:
    return {k: row[k] for k in fields if k in row}


def _heard(conn, kind: str, ids: Iterable[Any]) -> set:
    """the ones with a file in the shared library this visitor may hear"""
    from core.profile_visibility import visible_ids
    return visible_ids(kind, [i for i in ids if i is not None], music_conn=conn, require_owned=True)


def _rows(conn, rows: Any, kind: str, fields, key: str = "id") -> List[Dict[str, Any]]:
    rows = [r for r in rows or [] if isinstance(r, dict)]
    ok = _heard(conn, kind, [r.get(key) for r in rows])
    return [_pick(r, fields) for r in rows if r.get(key) in ok]


def _albums(conn, rows: Any) -> List[Dict[str, Any]]:
    """releases with a song here, counted by the songs that are here: how many
    are missing is what someone here is still after"""
    present = {r.get("id"): r.get("tracks_present") for r in rows or [] if isinstance(r, dict)}
    out = _rows(conn, rows, "album", _ALBUM)
    for album in out:
        n = present.get(album["id"])
        if n is not None:
            album["track_count"] = album["tracks_present"] = n
    return out


def _paged(data: Mapping[str, Any]) -> Dict[str, Any]:
    pages = data.get("pagination")
    return {"pagination": _pick(pages, _PAGES)} if isinstance(pages, dict) else {}


def _artist_page(conn, data):
    artist = data.get("artist") or {}
    if artist.get("id") not in _heard(conn, "artist", [artist.get("id")]):
        return None
    about = artist.get("about")
    releases = {k: _albums(conn, [{**r, "id": _number(r.get("id"))} for r in artist.get(k) or []
                                  if isinstance(r, dict)]) for k in _RELEASES}
    return {"artist": {**_pick(artist, _ARTIST_PAGE), **releases,
                       "about": _pick(about, _ABOUT) if isinstance(about, dict) else None,
                       # the releases shown, never the ones someone here is waiting for
                       "album_count": len(releases["albums"]) + len(releases["eps"]),
                       "single_count": len(releases["singles"])}}


def _number(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None      # a release only a provider knows has no number here


def _album_page(conn, data):
    album = data.get("album") or {}
    if album.get("id") not in _heard(conn, "album", [album.get("id")]):
        return None
    raw = {t.get("id"): t for t in album.get("tracks") or [] if isinstance(t, dict)}
    tracks = _rows(conn, list(raw.values()), "track", _TRACK)
    for t in tracks:
        was = raw[t["id"]]
        t["is_missing"] = False
        t["file"] = _pick(was["file"], _FILE) if isinstance(was.get("file"), dict) else None
        t["artists"] = [_pick(a, ("id", "name")) if isinstance(a, dict) else str(a) for a in was.get("artists") or []]
    lead = album.get("primary_artist")
    return {"album": {**_pick(album, _ALBUM_PAGE), "tracks": tracks, "track_count": len(tracks),
                      "tracks_present": len(tracks),
                      "primary_artist": _pick(lead, ("id", "name")) if isinstance(lead, dict) else None}}


def _queue(conn, data):
    return {"files": _rows(conn, data.get("files"), "track", _QUEUED, key="track_id"), **_paged(data)}


SHAPES: Dict[str, Callable[[Any, Mapping[str, Any]], Optional[Dict[str, Any]]]] = {
    f"{_V2}/artists": lambda c, d: {"artists": _rows(c, d.get("artists"), "artist", _ARTIST), **_paged(d)},
    f"{_V2}/albums": lambda c, d: {"albums": _albums(c, d.get("albums")), **_paged(d)},
    f"{_V2}/recent-albums": lambda c, d: {"albums": _albums(c, d.get("albums"))},
    f"{_V2}/songs": lambda c, d: {"songs": _rows(c, d.get("songs"), "track", _SONG), **_paged(d),
                                  **_pick(d, ("total", "page", "limit"))},
    f"{_V2}/quick-search": lambda c, d: {"query": d.get("query"),
                                         "artists": _rows(c, d.get("artists"), "artist", _ARTIST),
                                         "albums": _albums(c, d.get("albums")),
                                         "songs": _rows(c, d.get("songs"), "track", _SONG)},
    f"{_V2}/artists/<int:artist_id>": _artist_page,
    f"{_V2}/artists/<int:artist_id>/play-queue": _queue,
    f"{_V2}/albums/<int:album_id>": _album_page,
}
LYRICS = "/api/player/lyrics/track/<int:track_id>"
ROUTES = frozenset({*SHAPES, ARTWORK, LYRICS})


def options(args) -> List[tuple]:
    """the request's options a friend may use"""
    return [(k, v) for k, v in args.items(multi=True) if k in _ARGS and (k != "sort" or v in _SORTS)]


def may_open(conn, rule: str, view_args: Mapping[str, Any]) -> bool:
    """artwork goes out as a file, so it is checked before instead of after"""
    if rule != ARTWORK:
        return True
    kind, eid = view_args.get("kind"), view_args.get("eid")
    return kind in ("artist", "album") and eid in _heard(conn, kind, [eid])


def shape(conn, rule: str, data: Any) -> Optional[Dict[str, Any]]:
    """the answer as a friend gets it, or None: not theirs to see"""
    if not isinstance(data, dict) or not data.get("success", True):
        return None
    out = SHAPES[rule](conn, data)
    return None if out is None else {"success": True, **out}


__all__ = ["ROUTES", "SHAPES", "ARTWORK", "options", "may_open", "shape"]
