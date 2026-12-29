"""MetaSync Social, the HTTP side (core/social/ does the work).

the contract the /player/social pages are built against:

* GET  /api/social/overview?profile_id=
* GET  /api/social/view/<handle>?profile_id=
* POST /api/social/profile/save | /rotate-code | /delete
* POST /api/social/friends/request | /respond | /remove
* GET  /api/social/search?q=&profile_id=
* POST /api/social/blend

household cards are made entirely locally (snapshots + telemetry over
the other profiles on this server), so the overview is useful with no
MetaSync node configured at all; the node-backed lists simply come
back empty then.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from flask import Blueprint, jsonify, request

from core.profile_context import get_current_profile_id
from core.social import metasync_social as MS
from core.social import snapshots, telemetry
from utils.logging_config import get_logger

logger = get_logger("api.social")

bp = Blueprint("social", __name__)

get_database = None
config_manager = None
get_player_database = None


def configure(*, get_database, config_manager, get_player_database=None):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager
    if get_player_database is not None:
        globals()["get_player_database"] = get_player_database
    else:
        from database.player_database import get_player_database as _gpd
        globals()["get_player_database"] = _gpd


def create_blueprint():
    return bp


# ── small helpers ────────────────────────────────────────────────────────

def _pid(raw: Any) -> Optional[int]:
    if raw is None:
        current = get_current_profile_id()
        return int(current) if current is not None else None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _body() -> Dict[str, Any]:
    return request.get_json(silent=True) or {}


def _text(value: Any, cap: int = 500) -> str:
    return str(value)[:cap] if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def _profile_name(music_db, profile_id: int) -> str:
    try:
        profile = music_db.get_profile(int(profile_id)) or {}
        return str(profile.get("name") or "")
    except Exception:  # noqa: BLE001
        return ""


def _profile_color(music_db, profile_id: int) -> str:
    try:
        profile = music_db.get_profile(int(profile_id)) or {}
        return str(profile.get("avatar_color") or "")
    except Exception:  # noqa: BLE001
        return ""


def _public_card(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"profile_id": str(raw.get("profile_id") or raw.get("id") or ""),
            "handle": _text(raw.get("handle"), 64),
            "display_name": _text(raw.get("display_name"), 64),
            "bio": _text(raw.get("bio"), 280),
            "avatar_data_url": _text(raw.get("avatar_data_url"), 32768),
            "avatar_color": _text(raw.get("avatar_color"), 32)}


def _presence_view(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or not raw.get("track_title"):
        return None
    return {"track_title": _text(raw.get("track_title"), 200),
            "artist_name": _text(raw.get("artist_name"), 200),
            "album_name": _text(raw.get("album_name"), 200),
            "paused": bool(raw.get("paused")),
            "updated_at": raw.get("updated_at")}


def _playlists_view(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for entry in raw or []:
        if isinstance(entry, dict) and entry.get("entry_key"):
            out.append({"entry_key": str(entry["entry_key"]),
                        "name": _text(entry.get("name"), 200)})
    return out


def _friend_card(raw: Dict[str, Any], *, source: str,
                 my_snapshot: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    profile = raw.get("profile") if isinstance(raw.get("profile"), dict) else raw
    card = _public_card(profile)
    card["source"] = source
    card["presence"] = _presence_view(raw.get("presence") or profile.get("presence"))
    snap = raw.get("stats_snapshot") or profile.get("stats_snapshot")
    card["stats_snapshot"] = snap if isinstance(snap, dict) else None
    card["playlists"] = _playlists_view(raw.get("playlists") or profile.get("playlists"))
    if my_snapshot is not None and card["stats_snapshot"]:
        card["taste_match"] = telemetry.taste_match(my_snapshot, card["stats_snapshot"])
    else:
        card["taste_match"] = None
    return card


def _pending_card(raw: Dict[str, Any]) -> Dict[str, Any]:
    profile = raw.get("profile") if isinstance(raw.get("profile"), dict) else raw
    return {"friendship_id": str(raw.get("friendship_id") or raw.get("id") or ""),
            "profile": _public_card(profile),
            "created_at": raw.get("created_at")}


def _my_snapshot(music_db, profile_id: int) -> Optional[Dict[str, Any]]:
    try:
        return snapshots.build_snapshot(music_db, profile_id)
    except Exception:  # noqa: BLE001 - a snapshot failure empties cards, never the page
        logger.debug("snapshot failed for %s", profile_id, exc_info=True)
        return None


def _local_presence(profile_id: int) -> Optional[Dict[str, Any]]:
    """a household profile's current track, from the player's own
    presence store (core/player/presence.py)"""
    try:
        from core.player import presence as player_presence

        for session in player_presence.everyone():
            if int(session.profile_id) == int(profile_id) and session.item_type == "track":
                meta = session.meta or {}
                return {"track_title": str(meta.get("title") or ""),
                        "artist_name": str(meta.get("subtitle") or ""),
                        "album_name": str(meta.get("parent_title") or ""),
                        "paused": not session.playing,
                        "updated_at": session.seen}
    except Exception:  # noqa: BLE001
        logger.debug("local presence failed for %s", profile_id, exc_info=True)
    return None


def _published_playlists(music_db, profile_id: int) -> List[Dict[str, Any]]:
    try:
        from core.player import playlist_catalog as CAT

        rows = CAT._rows(music_db, "WHERE profile_id = ? AND published = 1", (int(profile_id),))
        out = []
        with music_db._get_connection() as conn:
            for row in rows:
                name = conn.execute("SELECT name FROM mirrored_playlists WHERE id = ?",
                                    (int(row["playlist_id"]),)).fetchone()
                out.append({"entry_key": str(row["entry_key"]),
                            "name": str(name[0]) if name else ""})
        return out
    except Exception:  # noqa: BLE001
        return []


def _household_cards(player_db, music_db, viewer_id: int,
                     my_snapshot: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cards: List[Dict[str, Any]] = []
    for row in player_db.list_enabled_social_profiles():
        pid = int(row["profile_id"])
        if pid == int(viewer_id):
            continue
        snap = _my_snapshot(music_db, pid)
        card = _public_card({
            "profile_id": pid,
            "handle": row.get("handle") or "",
            "display_name": row.get("display_name") or _profile_name(music_db, pid),
            "bio": row.get("bio") or "",
            "avatar_data_url": row.get("avatar_data_url") or "",
            "avatar_color": row.get("avatar_color") or _profile_color(music_db, pid),
        })
        card["profile_id"] = pid
        card["source"] = "household"
        card["presence"] = _local_presence(pid)
        card["stats_snapshot"] = snap
        card["playlists"] = _published_playlists(music_db, pid) if row.get("show_playlists") else []
        card["taste_match"] = (telemetry.taste_match(my_snapshot, snap)
                               if my_snapshot and snap else None)
        cards.append(card)
    return cards


def _library_artist_keys(music_db) -> List[str]:
    try:
        conn = music_db._get_connection()
        try:
            rows = conn.execute("SELECT name, musicbrainz_id FROM lib2_artists").fetchall()
        finally:
            conn.close()
        return [telemetry.artist_key({"name": r[0], "mbid": r[1]}) for r in rows]
    except Exception:  # noqa: BLE001
        return []


def _played_artist_keys(snapshot: Optional[Dict[str, Any]]) -> List[str]:
    keys: List[str] = []
    for period in ("period_30d", "period_6m"):
        for entry in (snapshot or {}).get(period, {}).get("top_artists") or []:
            if isinstance(entry, dict):
                keys.append(telemetry.artist_key(entry))
    return keys


# ── overview & view ──────────────────────────────────────────────────────

@bp.route("/api/social/overview", methods=["GET"])
def overview():
    pid = _pid(request.args.get("profile_id"))
    if pid is None:
        return jsonify({"ok": False, "error": "profile_id is required"}), 400
    player_db, music_db = get_player_database(), get_database()
    row = player_db.get_social_profile(pid)
    my_snapshot = _my_snapshot(music_db, pid) if row and row.get("enabled") else None

    friends_list: List[Dict[str, Any]] = []
    incoming: List[Dict[str, Any]] = []
    outgoing: List[Dict[str, Any]] = []
    if row and row.get("enabled"):
        answer = MS.friends(player_db, config_manager, pid)
        if answer.get("ok") is not False and "error" not in answer:
            friends_list = [_friend_card(f, source="metasync", my_snapshot=my_snapshot)
                            for f in answer.get("friends") or [] if isinstance(f, dict)]
            incoming = [_pending_card(f) for f in answer.get("incoming") or [] if isinstance(f, dict)]
            outgoing = [_pending_card(f) for f in answer.get("outgoing") or [] if isinstance(f, dict)]

    baselines_telemetry = None
    if my_snapshot:
        base = MS.baselines(config_manager)
        if isinstance(base, dict) and base.get("genre_shares"):
            baselines_telemetry = {
                "genre_lift": telemetry.genre_lift(my_snapshot, base),
                "obscurity_percentile": telemetry.obscurity_percentile(my_snapshot, base),
            }
    return jsonify({
        "profile": MS.local_view(row),
        "household": _household_cards(player_db, music_db, pid, my_snapshot),
        "friends": friends_list,
        "incoming": incoming,
        "outgoing": outgoing,
        "baselines_telemetry": baselines_telemetry,
    })


@bp.route("/api/social/view/<handle>", methods=["GET"])
def view(handle: str):
    pid = _pid(request.args.get("profile_id"))
    if pid is None:
        return jsonify({"ok": False, "error": "profile_id is required"}), 400
    player_db, music_db = get_player_database(), get_database()
    my_snapshot = _my_snapshot(music_db, pid)
    handle = str(handle or "").lstrip("@").lower()

    # a housemate's handle answers locally, node or no node
    for row in player_db.list_enabled_social_profiles():
        if int(row["profile_id"]) != pid and str(row.get("handle") or "").lower() == handle:
            their_snapshot = _my_snapshot(music_db, int(row["profile_id"]))
            card = _friend_card({"profile_id": int(row["profile_id"]), "handle": row.get("handle"),
                                 "display_name": row.get("display_name") or _profile_name(music_db, int(row["profile_id"])),
                                 "bio": row.get("bio") or "",
                                 "avatar_data_url": row.get("avatar_data_url") or "",
                                 "avatar_color": _profile_color(music_db, int(row["profile_id"])),
                                 "stats_snapshot": their_snapshot,
                                 "presence": _local_presence(int(row["profile_id"])),
                                 "playlists": _published_playlists(music_db, int(row["profile_id"]))},
                                source="household", my_snapshot=my_snapshot)
            card["profile_id"] = int(row["profile_id"])  # household ids stay local ints
            return jsonify(_view_body(card, my_snapshot, music_db))

    viewer_row = player_db.get_social_profile(pid)
    answer = MS.get_by_handle(config_manager, handle, viewer_row)
    if answer.get("ok") is False or "error" in answer:
        return jsonify({"ok": False, "error": answer.get("error") or "not found"}), 404
    card = _friend_card(answer, source="metasync", my_snapshot=my_snapshot)
    return jsonify(_view_body(card, my_snapshot, music_db))


def _view_body(card: Dict[str, Any], my_snapshot: Optional[Dict[str, Any]], music_db) -> Dict[str, Any]:
    their_snapshot = card.get("stats_snapshot")
    breakdown = None
    rotation: List[Dict[str, Any]] = []
    if my_snapshot and their_snapshot:
        breakdown = telemetry.taste_breakdown(my_snapshot, their_snapshot)
        rotation = telemetry.in_their_rotation(their_snapshot, _library_artist_keys(music_db),
                                               _played_artist_keys(my_snapshot))
    return {"profile": card,
            "taste_match": card.get("taste_match"),
            "taste_breakdown": breakdown,
            "in_their_rotation": rotation,
            "playlists": card.get("playlists") or []}


# ── my profile ───────────────────────────────────────────────────────────

_SAVE_FIELDS = ("enabled", "handle", "display_name", "bio", "avatar_data_url", "avatar_color",
                "visibility", "show_now_playing", "show_top_plays", "show_playlists")


@bp.route("/api/social/profile/save", methods=["POST"])
def profile_save():
    body = _body()
    pid = _pid(body.get("profile_id"))
    if pid is None:
        return jsonify({"ok": False, "error": "profile_id is required"}), 400
    player_db, music_db = get_player_database(), get_database()
    row = MS.ensure_local_profile(player_db, config_manager, pid)
    fields = {k: body[k] for k in _SAVE_FIELDS if k in body}
    if "handle" in fields:
        fields["handle"] = str(fields["handle"] or "").lstrip("@").lower()
    if fields:
        row = player_db.update_social_profile(pid, **fields)
    if row.get("enabled"):
        result = MS.sync_profile(player_db, music_db, config_manager, pid)
        if not result.get("ok"):
            return jsonify({"ok": False, "profile": MS.local_view(player_db.get_social_profile(pid)),
                            "error": result.get("error") or "sync failed"})
        return jsonify({"ok": True, "profile": result.get("profile")})
    return jsonify({"ok": True, "profile": MS.local_view(row)})


@bp.route("/api/social/profile/rotate-code", methods=["POST"])
def profile_rotate_code():
    pid = _pid(_body().get("profile_id"))
    if pid is None:
        return jsonify({"ok": False, "error": "profile_id is required"}), 400
    result = MS.rotate_code(get_player_database(), config_manager, pid)
    return jsonify(result), (200 if result.get("ok") else 502)


@bp.route("/api/social/profile/delete", methods=["POST"])
def profile_delete():
    pid = _pid(_body().get("profile_id"))
    if pid is None:
        return jsonify({"ok": False, "error": "profile_id is required"}), 400
    return jsonify(MS.delete_profile(get_player_database(), config_manager, pid))


# ── friends ──────────────────────────────────────────────────────────────

@bp.route("/api/social/friends/request", methods=["POST"])
def friends_request():
    body = _body()
    pid = _pid(body.get("profile_id"))
    if pid is None:
        return jsonify({"ok": False, "error": "profile_id is required"}), 400
    result = MS.friend_request(get_player_database(), config_manager, pid,
                               target_handle=(str(body["target_handle"]).lstrip("@").lower()
                                            if body.get("target_handle") else None),
                               target_code=body.get("target_code") or None)
    return jsonify(result), (200 if result.get("ok") is not False else 502)


@bp.route("/api/social/friends/respond", methods=["POST"])
def friends_respond():
    body = _body()
    pid = _pid(body.get("profile_id"))
    if pid is None:
        return jsonify({"ok": False, "error": "profile_id is required"}), 400
    result = MS.friend_respond(get_player_database(), config_manager, pid,
                               str(body.get("friendship_id") or ""), str(body.get("action") or ""))
    return jsonify(result), (200 if result.get("ok") is not False else 502)


@bp.route("/api/social/friends/remove", methods=["POST"])
def friends_remove():
    body = _body()
    pid = _pid(body.get("profile_id"))
    if pid is None:
        return jsonify({"ok": False, "error": "profile_id is required"}), 400
    result = MS.friend_remove(get_player_database(), config_manager, pid,
                              str(body.get("friendship_id") or ""))
    return jsonify(result), (200 if result.get("ok") is not False else 502)


@bp.route("/api/social/search", methods=["GET"])
def search():
    pid = _pid(request.args.get("profile_id"))
    answer = MS.search(config_manager, request.args.get("q") or "")
    if answer.get("ok") is False or "error" in answer:
        return jsonify({"results": [], "error": answer.get("error")})
    raw = answer.get("results") or answer.get("profiles") or []
    if isinstance(answer, list):
        raw = answer
    return jsonify({"results": [_public_card(r) for r in raw if isinstance(r, dict)]})


# ── blend ────────────────────────────────────────────────────────────────

def _library_lookup(music_db):
    """snapshot track -> this library's track id: by recording MBID
    first, then by title + album-artist name"""
    conn = music_db._get_connection()

    def lookup(track: Dict[str, Any]) -> Optional[int]:
        try:
            mbid = str(track.get("recording_mbid") or "")
            if mbid:
                row = conn.execute("SELECT id FROM lib2_tracks WHERE musicbrainz_id = ? LIMIT 1",
                                   (mbid,)).fetchone()
                if row:
                    return int(row[0])
            row = conn.execute(
                """SELECT t.id FROM lib2_tracks t
                   JOIN lib2_albums al ON al.id = t.album_id
                   JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                   WHERE LOWER(t.title) = LOWER(?) AND LOWER(ar.name) = LOWER(?) LIMIT 1""",
                (str(track.get("title") or ""), str(track.get("artist") or ""))).fetchone()
            return int(row[0]) if row else None
        except Exception:  # noqa: BLE001
            return None

    return lookup


@bp.route("/api/social/blend", methods=["POST"])
def blend():
    body = _body()
    pid = _pid(body.get("profile_id"))
    handle = str(body.get("target_handle") or "").lstrip("@").lower()
    if pid is None or not handle:
        return jsonify({"ok": False, "error": "profile_id and target_handle are required"}), 400
    player_db, music_db = get_player_database(), get_database()
    my_snapshot = _my_snapshot(music_db, pid)
    if not my_snapshot:
        return jsonify({"ok": False, "error": "no listening snapshot to blend from"}), 400

    their_snapshot: Optional[Dict[str, Any]] = None
    for row in player_db.list_enabled_social_profiles():
        if int(row["profile_id"]) != pid and str(row.get("handle") or "").lower() == handle:
            their_snapshot = _my_snapshot(music_db, int(row["profile_id"]))
            break
    if their_snapshot is None:
        viewer_row = player_db.get_social_profile(pid)
        answer = MS.get_by_handle(config_manager, handle, viewer_row)
        if isinstance(answer, dict):
            snap = answer.get("stats_snapshot")
            their_snapshot = snap if isinstance(snap, dict) else None
    if not their_snapshot:
        return jsonify({"ok": False, "error": "that profile's snapshot isn't available"}), 404

    items = telemetry.build_blend(my_snapshot, their_snapshot, _library_lookup(music_db))
    if not items:
        return jsonify({"ok": False, "error": "nothing to blend yet"}), 400
    tracks = [{"track_name": item["title"], "artist_name": item["artist"],
               "album_name": item["album"], "duration_ms": item["duration_ms"],
               "source_track_id": (str(item["local_track_id"]) if item["owned"]
                                   else item.get("recording_mbid") or "")}
              for item in items]
    name = f"Blend with @{handle}"
    playlist_id = music_db.mirror_playlist(
        "social_blend", f"blend-{pid}-{handle}-{int(time.time())}", name, tracks, profile_id=pid)
    if playlist_id is None:
        return jsonify({"ok": False, "error": "the blend playlist couldn't be made"}), 500
    owned = sum(1 for item in items if item["owned"])
    return jsonify({"ok": True, "playlist_id": playlist_id, "name": name,
                    "track_count": len(items), "owned_count": owned,
                    "missing_count": len(items) - owned})


__all__ = ["bp", "configure", "create_blueprint"]
