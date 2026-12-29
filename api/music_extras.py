"""Phase 2 Music UX & Integrations API blueprint.

Exposes:
- CritiqueBrainz community album & artist reviews
- MusicBrainz Picard live Browser Integration handoff
- Album Liner Notes & Music Person Credits (MusicBrainz relationships)
- Road Trip playlist generation from Google Maps directions URLs
- Deterministic local typographic playlist cover templates
- Per-profile collapsible playlist folders
- Non-downloading Catalog Favorites & Pre-Release Wait countdowns
"""

from __future__ import annotations

import base64
from flask import Blueprint, jsonify, request

from core.integrations.picard import MAX_TRACKS_PER_CALL, open_in_picard
from core.library2 import credited_songs
from core.metadata import liner_notes
from core.metadata.critiquebrainz import fetch_reviews
from core.music_bookmarks import (
    add_catalog_favorite,
    add_release_wait,
    list_catalog_favorites,
    list_release_waits,
    remove_catalog_favorite,
    remove_release_wait,
)
from core.permissions import requires
from core.playlists.cover_templates import STYLES, generate_template_cover
from core.playlists.folders import (
    assign_playlist,
    create_folder,
    delete_folder,
    list_folders,
    update_folder,
)
from core.player.playlists import _facts as song_facts
from core.playlists.road_trip import build_road_trip_playlist
from core.profile_context import admin_only, get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.music_extras")

get_database = None
get_player_database = None

bp = Blueprint("music_extras", __name__)


def configure(**deps):
    g = globals()
    for name, value in deps.items():
        if name not in g:
            raise KeyError(f"music_extras.configure: unknown dep {name!r}")
        g[name] = value


def create_blueprint():
    return bp


def _player_db():
    if get_player_database is not None:
        return get_player_database()
    from database.player_database import get_player_database as _default_pdb
    return _default_pdb()


# ── who made it, what people wrote about it ─────────────────────────────────

def _playable(conn):
    """which songs the profile asking may play, bound to one connection"""
    from core.library_scope import session_scope
    from core.player.playlists import playable_ids
    from core.player.sources.music import hides_explicit
    scope, clean = session_scope(), hides_explicit()
    return lambda ids: playable_ids(conn, ids, scope=scope, hide_explicit=clean) if ids else set()


def _album_mbids(conn, album_id: int):
    row = conn.execute("SELECT musicbrainz_id, musicbrainz_release_group_id FROM lib2_albums WHERE id = ?",
                       (int(album_id),)).fetchone()
    return (liner_notes.mbid(row[0]), liner_notes.mbid(row[1])) if row else ("", "")


@bp.route("/api/player/music/albums/<int:album_id>/liner-notes", methods=["GET"])
@requires("music.access")
def get_album_liner_notes(album_id: int):
    """an album's credits, what its songs sample and who sampled them. a name
    or a song that's in the library comes with its id"""
    with get_database()._get_connection() as conn:
        release, group = _album_mbids(conn, album_id)
    notes = liner_notes.album_notes(release, group)        # may ask the network: no connection held
    related = [r for rows in notes["relations"].values() for r in rows]
    with get_database()._get_connection() as conn:
        owned = credited_songs.owned_recordings(
            conn, [{**r, "mbid": r["recording_mbid"]} for r in related], _playable(conn))
        facts = song_facts(conn, owned.values())
    for r in related:
        song = owned.get(r["recording_mbid"])
        if song in facts:
            r.update(track_id=song, album_id=facts[song]["album_id"])
    return jsonify(notes)


@bp.route("/api/player/music/credits/<mbid>", methods=["GET"])
@requires("music.access")
def get_person_credits(mbid: str):
    """what one person worked on: your songs and albums first, then the rest"""
    if not liner_notes.mbid(mbid):
        return jsonify({"error": "That's not a MusicBrainz id"}), 400
    who = liner_notes.person(mbid)
    if who is None:
        return jsonify({"error": "MusicBrainz didn't answer. Try again in a moment."}), 502
    with get_database()._get_connection() as conn:
        everything = [i for g in who["credits"] for i in g["items"]]
        playable = _playable(conn)
        songs = credited_songs.owned_recordings(
            conn, [i for i in everything if i["kind"] == "recording"], playable)
        albums = credited_songs.owned_albums(conn, everything, playable)
        facts = song_facts(conn, songs.values())
        artist = credited_songs.artist_ids(conn, [who["mbid"]]).get(who["mbid"])
    groups = []
    for g in who["credits"]:
        yours, records, rest, seen = [], [], [], set()
        for i in g["items"]:
            song, album = songs.get(i["mbid"]), albums.get(i["mbid"])
            key = ("song", song) if song else ("album", album) if album else (
                i["kind"], i["title"].casefold(), i["artist"].casefold())
            if key in seen:             # one song, a dozen recordings of it
                continue
            seen.add(key)
            if song in facts:
                yours.append({"track_id": song, **facts[song], "roles": i["roles"],
                              "artwork": f"/api/library/v2/artwork/album/{facts[song]['album_id']}?size=thumb"})
            elif album:
                records.append({"album_id": album, "title": i["title"], "artist": i["artist"],
                                "roles": i["roles"]})
            else:
                rest.append({k: i[k] for k in ("kind", "mbid", "title", "artist", "roles")})
        groups.append({"group": g["group"], "total": g["total"], "songs": yours, "albums": records, "more": rest})
    return jsonify({"mbid": who["mbid"], "name": who["name"], "about": who["about"], "country": who["country"],
                    "artist_id": artist, "groups": groups})


@bp.route("/api/player/music/critiquebrainz", methods=["GET"])
@requires("music.access")
def get_critiquebrainz():
    """reviews people wrote on critiquebrainz for an album or an artist, by
    library id (``album``, ``artist``)"""
    album = request.args.get("album", type=int)
    artist = request.args.get("artist", type=int)
    if album is None and artist is None:
        return jsonify({"error": "Which album or artist?"}), 400
    with get_database()._get_connection() as conn:
        if album is not None:
            release, about = _album_mbids(conn, album)
        else:
            release = ""
            row = conn.execute("SELECT musicbrainz_id FROM lib2_artists WHERE id = ?", (artist,)).fetchone()
            about = liner_notes.mbid(row[0]) if row else ""
    if release and not about:           # reviews are about the album, not one pressing of it
        about = liner_notes.album_notes(release)["release_group_mbid"]
    return jsonify(fetch_reviews(about, entity_type="release_group" if album is not None else "artist", limit=5))


@bp.route("/api/player/music/picard/open", methods=["POST"])
@admin_only
def post_picard_open():
    """hand an album (``album_id``) or songs (``track_ids``) to picard"""
    body = request.get_json(silent=True) or {}
    release = group = ""
    recordings = []
    with get_database()._get_connection() as conn:
        if str(body.get("album_id") or "").isdigit():
            release, group = _album_mbids(conn, int(body["album_id"]))
        ids = [int(t) for t in body.get("track_ids") or [] if str(t).isdigit()][:MAX_TRACKS_PER_CALL]
        if ids:
            held = dict(conn.execute(
                f"SELECT id, musicbrainz_id FROM lib2_tracks WHERE id IN ({','.join('?' * len(ids))})", ids))
            recordings = [m for m in (liner_notes.mbid(held.get(t)) for t in ids) if m]
    port = str(body.get("port") or "")
    return jsonify(open_in_picard(
        release_mbid=release or liner_notes.first_official_release(group), recording_mbids=recordings,
        port=int(port) if port.isdigit() else 0))


# ── Road Trip Playlist Generator ─────────────────────────────────────────────

@bp.route("/api/player/music/playlists/road-trip", methods=["POST"])
@requires("music.access")
def post_road_trip():
    body = request.get_json(silent=True) or {}
    url = str(body.get("url") or "").strip()
    if not url:
        return jsonify({"error": "Google Maps directions URL is required"}), 400
    try:
        payload = build_road_trip_playlist(url)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001
        logger.warning("Road Trip generation failed: %s", exc)
        return jsonify({"error": "Could not build a Road Trip playlist for that route"}), 502
    return jsonify(payload)


# ── Deterministic Local Typographic Cover Templates ──────────────────────────

@bp.route("/api/player/music/playlists/cover-template", methods=["POST"])
@requires("music.access")
def post_cover_template():
    body = request.get_json(silent=True) or {}
    title = str(body.get("title") or "").strip()
    if not title:
        return jsonify({"error": "title is required"}), 400
    subtitle = str(body.get("subtitle") or "").strip()
    style = str(body.get("style") or "editorial").strip().lower()
    if style not in STYLES:
        return jsonify({"error": f"Unknown style; choose one of {', '.join(STYLES)}"}), 400
    raw = generate_template_cover(title, subtitle=subtitle, style=style, size=512, output_format="WEBP")
    data_url = "data:image/webp;base64," + base64.b64encode(raw).decode("ascii")
    return jsonify({"style": style, "styles": list(STYLES), "data_url": data_url})


# ── Collapsible Playlist Folders ─────────────────────────────────────────────

@bp.route("/api/player/music/playlist-folders", methods=["GET"])
@requires("music.access")
def api_list_folders():
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"folders": []})
    return jsonify(list_folders(_player_db(), pid))


@bp.route("/api/player/music/playlist-folders", methods=["POST"])
@requires("music.access")
def api_create_folder():
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"error": "Pick a profile first"}), 400
    body = request.get_json(silent=True) or {}
    try:
        folder = create_folder(
            _player_db(),
            pid,
            str(body.get("name") or ""),
            parent_id=body.get("parent_id"),
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"folder": folder}), 201


@bp.route("/api/player/music/playlist-folders/<int:folder_id>", methods=["PATCH"])
@requires("music.access")
def api_update_folder(folder_id: int):
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"error": "Pick a profile first"}), 400
    body = request.get_json(silent=True) or {}
    try:
        folder = update_folder(
            _player_db(),
            pid,
            folder_id,
            name=body["name"] if "name" in body else None,
            collapsed=bool(body["collapsed"]) if "collapsed" in body else None,
            sort_order=int(body["sort_order"]) if "sort_order" in body else None,
            parent_id=body["parent_id"] if "parent_id" in body else ...,
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if folder is None:
        return jsonify({"error": "Folder not found"}), 404
    return jsonify({"folder": folder})


@bp.route("/api/player/music/playlist-folders/<int:folder_id>", methods=["DELETE"])
@requires("music.access")
def api_delete_folder(folder_id: int):
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"error": "Pick a profile first"}), 400
    if not delete_folder(_player_db(), pid, folder_id):
        return jsonify({"error": "Folder not found"}), 404
    return jsonify({"ok": True})


@bp.route("/api/player/music/playlist-folders/assign", methods=["PUT"])
@requires("music.access")
def api_assign_folder_item():
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"error": "Pick a profile first"}), 400
    body = request.get_json(silent=True) or {}
    playlist_key = str(body.get("playlist_key") or "")
    folder_id = body.get("folder_id")
    try:
        ok = assign_playlist(
            _player_db(),
            pid,
            playlist_key,
            int(folder_id) if folder_id is not None else None,
            sort_order=int(body.get("sort_order") or 0),
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if not ok:
        return jsonify({"error": "Folder not found"}), 404
    return jsonify({"ok": True})


# ── Non-Downloading Catalog Favorites & Release Waits ────────────────────────

@bp.route("/api/player/music/catalog-favorites", methods=["GET"])
@requires("music.access")
def api_list_catalog_favorites():
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"favorites": []})
    kind = (request.args.get("kind") or "").strip().lower() or None
    return jsonify({"favorites": list_catalog_favorites(_player_db(), pid, kind=kind)})


@bp.route("/api/player/music/catalog-favorites", methods=["POST"])
@requires("music.access")
def api_add_catalog_favorite():
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"error": "Pick a profile first"}), 400
    body = request.get_json(silent=True) or {}
    try:
        row = add_catalog_favorite(
            _player_db(),
            pid,
            kind=str(body.get("kind") or ""),
            external_key=str(body.get("external_key") or ""),
            title=str(body.get("title") or ""),
            subtitle=str(body.get("subtitle") or ""),
            image_url=str(body.get("image_url") or ""),
            metadata=body.get("metadata") if isinstance(body.get("metadata"), dict) else None,
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"favorite": row}), 201


@bp.route("/api/player/music/catalog-favorites", methods=["DELETE"])
@requires("music.access")
def api_remove_catalog_favorite():
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"error": "Pick a profile first"}), 400
    body = request.get_json(silent=True) or {}
    kind = str(body.get("kind") or request.args.get("kind") or "")
    key = str(body.get("external_key") or request.args.get("external_key") or "")
    removed = remove_catalog_favorite(_player_db(), pid, kind=kind, external_key=key)
    return jsonify({"ok": removed})


@bp.route("/api/player/music/release-waits", methods=["GET"])
@requires("music.access")
def api_list_release_waits():
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"waits": []})
    return jsonify({"waits": list_release_waits(_player_db(), pid)})


@bp.route("/api/player/music/release-waits", methods=["POST"])
@requires("music.access")
def api_add_release_wait():
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"error": "Pick a profile first"}), 400
    body = request.get_json(silent=True) or {}
    try:
        row = add_release_wait(
            _player_db(),
            pid,
            release_group_mbid=str(body.get("release_group_mbid") or ""),
            title=str(body.get("title") or ""),
            artist=str(body.get("artist") or ""),
            release_date=str(body.get("release_date") or ""),
            image_url=str(body.get("image_url") or ""),
            auto_wishlist=bool(body.get("auto_wishlist", True)),
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"wait": row}), 201


@bp.route("/api/player/music/release-waits", methods=["DELETE"])
@requires("music.access")
def api_remove_release_wait():
    pid = get_current_profile_id()
    if pid is None:
        return jsonify({"error": "Pick a profile first"}), 400
    body = request.get_json(silent=True) or {}
    rg = str(body.get("release_group_mbid") or request.args.get("release_group_mbid") or "")
    return jsonify({"ok": remove_release_wait(_player_db(), pid, rg)})
