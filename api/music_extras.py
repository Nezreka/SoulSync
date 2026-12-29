"""what the open music world adds to the player: who made an album and what they
made besides (musicbrainz), what people wrote about it (critiquebrainz), handing
it to picard, and playlists out of a setlist.fm show or a drive.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.integrations.picard import MAX_TRACKS_PER_CALL, open_in_picard
from core.library2 import credited_songs
from core.metadata import liner_notes
from core.metadata.critiquebrainz import fetch_reviews
from core.permissions import requires
from core.player.playlists import _facts as song_facts
from core.playlists import from_link
from core.profile_context import admin_only, get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.music_extras")

get_database = None
automation_engine = None

_LOOK_GONE = "That took too long ago. Paste the link again."

bp = Blueprint("music_extras", __name__)


def configure(**deps):
    g = globals()
    for name, value in deps.items():
        if name not in g:
            raise KeyError(f"music_extras.configure: unknown dep {name!r}")
        g[name] = value


def create_blueprint():
    return bp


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


# ── a playlist from a setlist or a drive ────────────────────────────────────

@bp.route("/api/player/music/playlists/from-link", methods=["POST"])
@requires("music.access")
def look_at_link():
    """start looking at a setlist.fm or google maps link (``url``). makes nothing"""
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(from_link.start(get_current_profile_id(), body.get("url"))), 202
    except from_link.LinkError as exc:
        return jsonify({"error": str(exc)}), 400


@bp.route("/api/player/music/playlists/from-link/<look_id>", methods=["GET"])
@requires("music.access")
def link_look(look_id: str):
    """how it's going, and what the playlist would be once it's there"""
    look = from_link.state(get_current_profile_id(), look_id)
    if look is None:
        return jsonify({"error": _LOOK_GONE}), 404
    return jsonify(look)


@bp.route("/api/player/music/playlists/from-link/<look_id>/make", methods=["POST"])
@requires("music.access")
def make_from_link(look_id: str):
    try:
        made = from_link.make(get_database(), get_current_profile_id(), look_id)
    except ValueError:
        logger.exception("a playlist from a link couldn't be made")
        return jsonify({"error": "Couldn't make the playlist. Try again."}), 500
    if made is None:
        return jsonify({"error": _LOOK_GONE}), 404
    if automation_engine:
        automation_engine.emit("mirrored_playlist_created", {
            "playlist_name": made["name"], "source": made["source"], "track_count": str(made["count"])})
    return jsonify({"playlist_id": made["playlist_id"], "name": made["name"]}), 201
