"""the artist map: your whole library, your watchlist, a genre, and outward
from one artist. core/graph works them out, this hands them over.

a map is either there (``state: ready``) or being made (``building``, with
``done`` from 0 to 1): no request waits for one, the page asks again.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from contextlib import closing
from typing import Any, Callable, Dict, List, Optional, Tuple

from flask import Blueprint, Response, jsonify, request

from core.graph import genre_shelf, kept_map, music_map, scenes
from core.graph.who import (Who, deezer_picture, describe, look_up, mark_owned, picture_of, similar_to, watched_as,
                            watched_names)
from core.graph.workshop import Workshop
from core.library_scope import carrying_scope, current_library_scope
from core.permissions import requires
from core.profile_context import get_current_profile_id
from core.text.normalize import artist_name_key
from database.music_database import get_database
from utils.logging_config import get_logger

logger = get_logger("artist_graph")
bp = Blueprint("artist_graph", __name__)

PICTURES = 60           # asked for at once
_watchlists = Workshop("watchlist")
_genres = Workshop("genre", keep=24)


def create_blueprint() -> Blueprint:
    return bp


# ── what everybody here needs ───────────────────────────────────────────────

def _conn() -> Any:
    return closing(get_database()._get_connection())


def _chart() -> Any:
    from core.discovery import taste_map
    return taste_map.current()


def _picture(url: Any) -> Optional[str]:
    """an address a browser can load, from our own picture cache"""
    from core.metadata.artwork import normalize_image_url
    try:
        return normalize_image_url(url) or None
    except Exception as exc:  # noqa: BLE001 - a dot without a picture is still a dot
        logger.debug("picture address unusable: %s", exc)
        return None


def _hides() -> Tuple[Callable[[Who], bool], str]:
    """who this profile blocked or set aside, and a word that changes with it"""
    from core.discovery.blocked import BlockedArtists
    blocked = BlockedArtists.load(get_database(), get_current_profile_id())
    if blocked.is_empty:
        return (lambda who: False), ""

    def hides(who: Who) -> bool:
        item = {"name": who.name, "genres": who.tags, **{f"{source}_id": i for source, i in who.ids.items()}}
        return blocked.blocks_artist(item) or (bool(who.tags) and blocked.blocks_genre(item))
    return hides, blocked.fingerprint()


def _seen(conn: Any, artists: List[int]) -> Optional[set[int]]:
    """the ones of these library artists this profile may see. None: all of them"""
    from core.profile_visibility import current_rules, visible_ids
    return set(visible_ids("artist", artists, music_conn=conn)) if current_rules().is_music_restricted else None


def _packed(body: bytes, mark: str) -> Response:
    """already gzipped json. a browser that has it hears "still the same" """
    tag = f'"{mark}"'
    if request.headers.get("If-None-Match") == tag:
        answer = Response(status=304)
    elif "gzip" in request.accept_encodings:
        answer = Response(body, mimetype="application/json")
        answer.headers["Content-Encoding"] = "gzip"
    else:
        answer = Response(gzip.decompress(body), mimetype="application/json")
    answer.headers["ETag"] = tag
    answer.headers["Cache-Control"] = "private, no-cache"
    answer.headers["Vary"] = "Accept-Encoding, Cookie"
    return answer


def _as_json(found: Dict[str, Any]) -> Response:
    body = gzip.compress(json.dumps(found, separators=(",", ":")).encode(), 5, mtime=0)
    return _packed(body, hashlib.sha1(body).hexdigest()[:20])


def _not_yet(state: str, what: Any) -> Response:
    if state == "failed":
        return jsonify({"state": "failed", "error": str(what or "")})
    return jsonify({"state": "building", "done": float(what or 0)})


# ── the library ─────────────────────────────────────────────────────────────

@bp.route("/api/graph/map", methods=["GET"])
@requires("music.discover")
def get_music_map() -> Any:
    """every artist of your library, by the company they keep and by genre"""
    state, kept = kept_map.ask(get_database(), current_library_scope())
    if state != "ready":
        return _not_yet(state, kept.error if state == "failed" else kept.part)
    found = kept.found
    if not found["artists"]["id"]:
        return jsonify({"state": "empty"})
    with _conn() as conn:
        seen = _seen(conn, found["artists"]["id"])
    if seen is None:
        return _packed(kept.packed, f"{found['v']}-{found['built']}")
    mine = music_map.only(found, seen)
    if not mine["artists"]["id"]:
        return jsonify({"state": "empty"})
    return _as_json({"state": "ready", **{k: v for k, v in mine.items() if k != "signature"}})


@bp.route("/api/graph/map/new", methods=["GET"])
@requires("music.discover")
def get_missing_artists() -> Any:
    """who belongs on your map and isn't in your library, around the islands
    they belong to"""
    state, kept = kept_map.ask(get_database(), current_library_scope())
    if state != "ready":
        return _not_yet(state, kept.error if state == "failed" else kept.part)
    found, missing = kept.found, kept.missing
    if missing is None:
        return _not_yet("building", .5)
    hides, _mark = _hides()
    islands = missing["islands"]
    with _conn() as conn:
        seen = _seen(conn, found["artists"]["id"])
        if seen is not None:
            islands, found = music_map.only_missing(found, islands, seen), music_map.only(found, seen)
        watched = watched_names(conn, get_current_profile_id())
    islands = [[one for one in here if not hides(_as_who(one))] for here in islands]
    out = music_map.on_the_shore(found, islands, each=lambda n: min(60, 10 + round(n * .14)))
    for one in out["artists"]:
        one["pic"] = _picture(one.pop("image", None) or _by_deezer(one["ids"]))
        one["watched"] = one["key"] in watched
        one.pop("score", None)
    return _as_json({"state": "ready", "built": found["built"], **out})


def _as_who(one: Dict[str, Any]) -> Who:
    tags = one.get("tags") or ([one["genre"]] if one.get("genre") else [])
    return Who(one["name"], one["key"], dict(one["ids"]), list(tags))


def _by_deezer(ids: Dict[str, str]) -> Optional[str]:
    return deezer_picture(ids["deezer"]) if ids.get("deezer") else None


@bp.route("/api/graph/map/pictures", methods=["GET"])
@requires("music.discover")
def get_map_pictures() -> Any:
    """pictures for the artists on the screen: ``id`` for one of the library,
    ``name`` for anybody else, up to 60 of them"""
    ids = [int(i) for i in request.args.getlist("id") if i.isdigit()][:PICTURES]
    names = [n for n in request.args.getlist("name") if n.strip()][:PICTURES]
    out: Dict[str, Dict[str, Optional[str]]] = {"ids": {}, "names": {}}
    with _conn() as conn:
        if ids:
            seen = _seen(conn, ids)
            for artist, name, image in conn.execute(
                    f"SELECT id, name, image_url FROM lib2_artists WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall():
                if seen is None or artist in seen:
                    out["ids"][str(artist)] = _picture(image or picture_of(conn, str(name)))
        for name in names:
            out["names"][name] = _picture(picture_of(conn, name))
    return jsonify(out)


@bp.route("/api/graph/map/watched", methods=["GET"])
@requires("music.discover")
def get_watched_artists() -> Any:
    """which artists of the map are on your watchlist: it changes far more
    often than the map does"""
    found = kept_map.at_hand(current_library_scope())
    if not found:
        return jsonify({"ids": []})
    with _conn() as conn:
        watched = watched_names(conn, get_current_profile_id())
        ids = [i for i, name in zip(found["artists"]["id"], found["artists"]["name"], strict=True)
               if artist_name_key(name) in watched] if watched else []
        seen = _seen(conn, ids)
    return jsonify({"ids": [i for i in ids if seen is None or i in seen]})


@bp.route("/api/graph/map/artist", methods=["GET"])
@requires("music.discover")
def get_map_artist() -> Any:
    """the card of one artist: ``id`` for one of the library, else ``name``.
    ``watch`` is what the watchlist calls take for them"""
    artist, name = request.args.get("id", type=int), (request.args.get("name") or "").strip()
    if artist is None and not name:
        return jsonify({"error": "id or name needed"}), 400
    profile = get_current_profile_id()
    with _conn() as conn:
        who = look_up(conn, name or None, artist=artist, profile=profile, chart=_chart())
        if who is None:
            return jsonify({"error": "nobody here knows them"}), 404
        seen = _seen(conn, [who.artist]) if who.artist else None
        if seen is not None and who.artist not in seen:
            if artist is not None:
                return jsonify({"error": "nobody here knows them"}), 404
            who.artist = None
        songs = conn.execute("SELECT COUNT(*) FROM lib2_tracks t JOIN lib2_albums b ON b.id = t.album_id "
                             "WHERE b.primary_artist_id = ? AND EXISTS (SELECT 1 FROM lib2_track_files f "
                             "WHERE f.track_id = t.id)", (who.artist,)).fetchone()[0] if who.artist else 0
        watch = watched_as(conn, profile, who)
    return jsonify({
        "name": who.name, "id": who.artist, "ids": who.ids, "tags": who.tags[:6], "genre": who.genre,
        "known": who.known, "songs": songs, "watched": who.watched, "pic": _picture(who.image or _by_deezer(who.ids)),
        "watch": {"source": watch[0], "id": watch[1]} if watch else None})


@bp.route("/api/graph/map/like", methods=["GET"])
@requires("music.discover")
def get_similar_artists() -> Any:
    """who's like one artist: ``id`` for one of the library, else ``name``
    (and ``mbid``). in your library or not, the closest first"""
    artist = request.args.get("id", type=int)
    name = (request.args.get("name") or "").strip()
    if artist is None and not name:
        return jsonify({"error": "id or name needed"}), 400
    limit = max(1, min(request.args.get("limit", 24, type=int), 60))
    profile, chart = get_current_profile_id(), _chart()
    hides, _mark = _hides()
    with _conn() as conn:
        who = look_up(conn, name or None, artist=artist, profile=profile, chart=chart)
        if who is None:
            return jsonify({"artists": []})
        near = similar_to(conn, who, profiles=(1, profile), chart=chart, limit=limit + 12)
        near = [w for w in near if not hides(w)]
        describe(conn, near, chart)
        mark_owned(conn, near)
        near = [w for w in near if w.artist or not hides(w)]
        seen = _seen(conn, [w.artist for w in near if w.artist])
        if seen is not None:
            near = [w for w in near if w.artist is None or w.artist in seen]
        watched = watched_names(conn, profile)
    return jsonify({"artists": [
        {"name": w.name, "key": w.key, "id": w.artist, "ids": w.ids, "tags": w.tags[:5], "genre": w.genre,
         "known": w.known, "watched": w.key in watched, "pic": _picture(w.image or _by_deezer(w.ids))}
        for w in near[:limit]]})


# ── the smaller maps ────────────────────────────────────────────────────────

def _shown(found: Dict[str, Any]) -> Response:
    """a scene as the browser gets it: pictures it can load, and nobody from
    the library this profile may not see marked as one of the library's"""
    if found.get("state") != "ready":
        return jsonify(found)
    with _conn() as conn:
        seen = _seen(conn, [a["id"] for a in found["artists"] if a["id"]])
    artists = [{**a, "pic": _picture(a["pic"] or _by_deezer(a["ids"])),
                "id": a["id"] if seen is None or a["id"] in seen else None} for a in found["artists"]]
    return _as_json({**found, "artists": artists})


def _told() -> Dict[int, str]:
    """the genre the big map gave each artist of the library, when it's there"""
    found = kept_map.at_hand(current_library_scope())
    if not found:
        return {}
    names = found["genres"]
    return {i: names[g] for i, g in zip(found["artists"]["id"], found["artists"]["genre"], strict=True) if g >= 0}


@bp.route("/api/graph/watchlist", methods=["GET"])
@requires("music.discover")
def get_watchlist_map() -> Any:
    """who you watch, with who's like them"""
    profile, chart, told = get_current_profile_id(), _chart(), _told()
    hides, blocks = _hides()
    with _conn() as conn:
        mark = f"{scenes.watchlist_mark(conn, profile)}:{blocks}:{len(told) > 0}"

    def make(tell: Callable[[float], None]) -> Dict[str, Any]:
        with _conn() as conn:
            return scenes.watchlist(conn, profile, chart=chart, hides=hides, told=told, tell=tell)

    scope = current_library_scope()
    state, found = _watchlists.ask((profile, kept_map.scope_name(scope)), mark, carrying_scope(make))
    return _shown(found) if state == "ready" else _not_yet(state, found)


@bp.route("/api/graph/explore", methods=["GET"])
@requires("music.discover")
def get_explorer_map() -> Any:
    """outward from one artist: who's like them, and who those lead on to"""
    name = (request.args.get("name") or "").strip()
    artist = request.args.get("id", type=int)
    if artist is None and not name:
        return jsonify({"state": "failed", "error": "name needed"}), 400
    profile, chart = get_current_profile_id(), _chart()
    hides, _mark = _hides()
    with _conn() as conn:
        center = look_up(conn, name or None, artist=artist, profile=profile, chart=chart)
        if center is None:
            center = _ask_a_service(name)
        if center is None:
            return jsonify({"state": "unknown", "name": name})
        found = scenes.explore(conn, center, profile=profile, chart=chart, hides=hides, told=_told())
    if found["state"] == "empty" and _ask_who_is_similar(center, profile):
        with _conn() as conn:
            found = scenes.explore(conn, center, profile=profile, chart=chart, hides=hides, told=_told())
    return _shown(found)


def _ask_a_service(name: str) -> Optional[Who]:
    """somebody nobody here ever heard of: does a service know that name?"""
    from core.metadata.registry import get_itunes_client, get_spotify_client

    def spotify() -> Any:
        client = get_spotify_client()
        return client if client and client.is_spotify_authenticated() else None

    for source, get in (("spotify", spotify), ("itunes", get_itunes_client)):
        try:
            client = get()
            for found in (client.search_artists(name, limit=3) if client else None) or ():
                if artist_name_key(found.name) == artist_name_key(name):
                    who = Who(found.name, ids={source: str(found.id)}, tags=list(getattr(found, "genres", None) or ()),
                              image=getattr(found, "image_url", None))
                    who.filed = (str(found.id),)
                    return who
        except Exception as exc:  # noqa: BLE001 - the next one may know them
            logger.debug("%s couldn't look up an artist: %s", source, exc)
    return None


def _ask_who_is_similar(center: Who, profile: int) -> bool:
    """nothing here about who's like them: ask MusicMap once and keep it.
    kept for this map only: looking somebody up is not a preference, and the
    discovery pool reads only what's filed under artists you have or watch (#1284)"""
    from core.metadata.registry import get_spotify_client
    from core.watchlist_scanner import WatchlistScanner
    filed = center.ids.get("spotify") or center.ids.get("musicbrainz") or center.ids.get("itunes") or center.name
    try:
        client = get_spotify_client()
        near = WatchlistScanner(spotify_client=client)._fetch_similar_artists_from_musicmap(
            center.name, limit=20) if client else None
        for rank, one in enumerate(near or (), 1):
            get_database().add_or_update_similar_artist(
                source_artist_id=filed, similar_artist_name=one["name"], similarity_rank=rank, profile_id=profile,
                similar_artist_spotify_id=one.get("spotify_id"), similar_artist_itunes_id=one.get("itunes_id"),
                similar_artist_deezer_id=one.get("deezer_id"), similar_artist_musicbrainz_id=one.get("musicbrainz_id"),
                image_url=one.get("image_url"), genres=one.get("genres"), popularity=one.get("popularity", 0))
    except Exception as exc:  # noqa: BLE001 - then there's nothing to show
        logger.debug("nobody knows who's like that artist: %s", exc)
        return False
    center.filed = tuple(dict.fromkeys((*center.filed, str(filed))))
    return bool(near)


@bp.route("/api/graph/genres", methods=["GET"])
@requires("music.discover")
def get_genres() -> Any:
    """the genres there's a map of, the biggest first"""
    state, index = genre_shelf.ask(get_database())
    if state != "ready":
        return _not_yet(state, index)
    hidden = _blocked_genres()
    return jsonify({"state": "ready", "genres": [
        {"name": g["name"], "count": g["count"]} for g in index["genres"] if not hidden(g["name"])]})


def _blocked_genres() -> Callable[[str], bool]:
    from core.discovery.genre_blocks import blocked_terms, matches, normalize
    terms = blocked_terms(get_database(), get_current_profile_id())
    return lambda name: any(matches(term, normalize(name)) for term in terms)


@bp.route("/api/graph/genre", methods=["GET"])
@requires("music.discover")
def get_genre_map() -> Any:
    """everybody who plays one genre (``name``), in your library or not.
    ``most``: how many at once, the best known and yours first"""
    name = (request.args.get("name") or "").strip()
    most = max(100, min(request.args.get("most", scenes.AT_ONCE, type=int), scenes.EVERYBODY))
    state, index = genre_shelf.ask(get_database())
    if state != "ready":
        return _not_yet(state, index)
    profile, chart = get_current_profile_id(), _chart()
    hides, blocks = _hides()
    with _conn() as conn:
        mark = f"{index['built']}:{scenes.watchlist_mark(conn, profile).split(':')[0]}:{blocks}"

    def make(tell: Callable[[float], None]) -> Dict[str, Any]:
        rows = genre_shelf.people_of(index, name)
        if rows is None:
            return {"state": "unknown", "name": name}
        with _conn() as conn:
            return scenes.genre(conn, name, scenes.genre_people(rows), profile=profile, chart=chart, hides=hides,
                                most=most, tell=tell)

    key = (profile, kept_map.scope_name(current_library_scope()), name, most)
    state, found = _genres.ask(key, mark, carrying_scope(make))
    return _shown(found) if state == "ready" else _not_yet(state, found)


# ── hear them first ─────────────────────────────────────────────────────────

@bp.route("/api/graph/map/preview", methods=["GET"])
@requires("music.discover")
def get_artist_preview() -> Any:
    """thirty seconds of somebody's best known song, from Deezer: by their
    ``deezer`` id, or by ``name`` when there's none"""
    from api.source_playlists import _get_deezer_client
    artist, name = (request.args.get("deezer") or "").strip(), (request.args.get("name") or "").strip()
    if not artist.isdigit() and not name:
        return jsonify({"success": False, "reason": "nobody_named"}), 400
    client = _get_deezer_client()
    if not client:
        return jsonify({"success": False, "reason": "deezer_unavailable"}), 503
    try:
        if not artist.isdigit():
            found = next((a for a in client.search_artists(name, limit=5) or ()
                          if artist_name_key(a.name) == artist_name_key(name)), None)
            if found is None:
                return jsonify({"success": False, "reason": "no_preview"})
            artist = str(found.id)
        for track in client.get_artist_top_tracks(artist, limit=5) or ():
            if track.get("preview_url"):
                by = (track.get("artists") or [{}])[0]
                return jsonify({"success": True, "track": track.get("name"), "preview_url": track["preview_url"],
                                "artist": by.get("name") if isinstance(by, dict) else by})
    except Exception as exc:  # noqa: BLE001 - said to whoever pressed play
        logger.warning("artist preview failed: %s", exc)
        return jsonify({"success": False, "reason": "deezer_unavailable"}), 502
    return jsonify({"success": False, "reason": "no_preview"})
