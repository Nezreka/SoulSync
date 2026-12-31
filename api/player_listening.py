"""the music side of a party (core/player/listening.py): listening together.

a listening party is a party: it's made, read, joined, steered and left on
the party routes (api/player.py). here is what only music has:

- ``POST /api/player/parties/<id>/songs``: songs into its queue (``where``:
  end, next, now), or up as suggestions, by what the host allows
- ``POST /api/player/parties/<id>/songs/<song_id>``: move, remove, accept,
  dismiss one
- ``DELETE /api/player/parties/<id>/guests/<guest_id>``: someone who came by
  the host's link (core/player/party_links.py) has to go

every song is checked for whoever is asking, going in and coming out: one a
profile may not play (another library, hidden as explicit) keeps its turn
and its length, and loses its name.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set

from flask import Blueprint, jsonify, request

from core.connect.device_access import device_playback
from core.permissions import self_only
from utils.logging_config import get_logger

logger = get_logger("player_listening")

bp = Blueprint("player_listening", __name__)

_NAMES = ("track_id", "title", "artist", "album", "album_id", "artwork")


def create_blueprint():
    return bp


def _db():
    from database.music_database import get_database
    return get_database()


def _playable(ids: Iterable[int]) -> Set[int]:
    """which of these the profile asking may play"""
    from core.library_scope import session_scope
    from core.player.playlists import playable_ids
    from core.player.sources.music import hides_explicit
    wanted = {int(i) for i in ids if i is not None}
    if not wanted:
        return set()
    try:
        with _db()._get_connection() as conn:
            return playable_ids(conn, wanted, scope=session_scope(), hide_explicit=hides_explicit())
    except Exception:  # noqa: BLE001 - can't tell: no
        logger.warning("which songs a profile may play couldn't be read", exc_info=True)
        return set()


def songs_of(raw: Any) -> List[Dict[str, Any]]:
    """the library songs named in a request, in order, without the ones this
    profile may not play"""
    from core.player.listening import MAX_SONGS
    from core.player.playlists import _facts
    ids = [int(t) for t in (raw if isinstance(raw, list) else [])[:MAX_SONGS]
           if not isinstance(t, bool) and str(t).isdigit()]
    ok = _playable(ids)
    with _db()._get_connection() as conn:
        facts = _facts(conn, ok)
    return [{"track_id": t, **facts[t],
             "artwork": f"/api/library/v2/artwork/album/{facts[t]['album_id']}?size=thumb"}
            for t in ids if t in ok and t in facts]


def room_player() -> Any:
    """what the player asking calls itself. one that doesn't say is any of them"""
    from core.player.listening import device_key
    return device_key(request.headers.get("X-Room-Player"))


def for_viewer(party: Dict[str, Any], who: Dict[int, Any]) -> Dict[str, Any]:
    """a party's music as the profile asking may see it: ``may_play`` on every
    song, and no name on one it may not"""
    music = party.get("music")
    if not music:
        return party
    # a jukebox plays on one device, not on every one the host has
    player = music.pop("player", None)
    if music.get("sound") == "host" and player and player != room_player():
        music["plays"] = False
    songs = [*music.get("songs", []), *music.get("suggestions", []), *([music["song"]] if music.get("song") else [])]
    try:
        on: Optional[int] = int(party["item_id"])
    except (TypeError, ValueError):
        on = None
    ok = _playable([*(s["track_id"] for s in songs), on])
    for s in songs:
        s["profile"] = who.get(s["added_by"], {"name": "Someone"})
        s["may_play"] = s["track_id"] in ok
        if not s["may_play"]:
            s.update(dict.fromkeys(_NAMES))
    if on not in ok:
        party["item_id"], party["meta"] = "", {}
    return party


def _answer(party: Dict[str, Any], status: int = 200):
    from api.player import _hydrate_party_profiles, _profiles_by_id
    added = party.pop("added", None)
    out = {"success": True, "party": _hydrate_party_profiles(party, _profiles_by_id())}
    if added:
        out["added"] = added
    return jsonify(out), status


def start_listening(profile_id: int, body: Dict[str, Any]):
    """the music half of ``POST /api/player/parties``: ``tracks`` (library
    ids), ``index`` and ``position`` where it starts, ``title``, ``adds``,
    ``control_mode``, ``invite``"""
    from api.player import _bad, _party_may_see, _profiles_by_id, _tell_party_guests, player_db
    from core.permissions import refusal
    from core.player import listening, parties
    if not _party_may_see(listening.KIND, ""):
        return refusal("music.access")
    raw = body.get("tracks") if isinstance(body.get("tracks"), list) else []
    songs = songs_of(raw)
    # where it starts moves up by the songs before it that didn't come along
    index = body.get("index") if isinstance(body.get("index"), int) else 0
    came = {str(s["track_id"]) for s in songs}
    before = sum(1 for t in raw[:max(0, index)] if str(t) in came)
    try:
        party = listening.start(player_db(), profile_id, {**body, "index": before}, songs)
    except parties.PartyError as e:
        return _bad(e)
    _tell_party_guests(party, profile_id, body.get("invite"), _profiles_by_id())
    return _answer(party, 201)


@bp.route("/api/player/parties/<party_id>/songs", methods=["POST"])
@device_playback
@self_only
def add_party_songs(party_id):
    from api.player import _bad, _is_player_admin, _profile, _signed_out, player_db
    from core.player import listening, parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    try:
        return _answer(listening.add(player_db(), party_id, pid, songs_of(body.get("tracks")),
                                     where=str(body.get("where") or "end"), is_admin=_is_player_admin()))
    except parties.PartyError as e:
        return _bad(e)


@bp.route("/api/player/parties/<party_id>/songs/<int:song_id>", methods=["POST"])
@device_playback
@self_only
def change_party_song(party_id, song_id):
    from api.player import _bad, _is_player_admin, _profile, _signed_out, player_db
    from core.player import listening, parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    before = body.get("before") if isinstance(body.get("before"), int) else None
    try:
        return _answer(listening.change_song(player_db(), party_id, pid, song_id, str(body.get("action") or ""),
                                             before=before, is_admin=_is_player_admin()))
    except parties.PartyError as e:
        return _bad(e)


@bp.route("/api/player/parties/<party_id>/guests/<int:guest>", methods=["DELETE"])
@device_playback
@self_only
def put_party_guest_out(party_id, guest):
    from api.player import _bad, _is_player_admin, _profile, _signed_out, player_db
    from core.player import parties, party_links
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        party = parties.get_party(player_db(), party_id, pid)
        if not party:
            raise parties.PartyError("That party is over")
        if not party["is_host"] and not _is_player_admin():
            raise parties.PartyError("Only the host can ask someone to leave")
        party_links.put_out(_db(), party_id, guest)
        return _answer(parties.get_party(player_db(), party_id, pid))
    except parties.PartyError as e:
        return _bad(e)
