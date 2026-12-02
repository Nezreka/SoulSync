"""one music queue per profile, across the web player and music apps.

music apps (subsonic) already keep a queue per profile and device
(core/subsonic/store.py). the web player now writes to the same place, under
a stable id per browser, so:

- ``PUT /api/player/queue``: this browser's queue of songs (library track
  ids), the song playing and where in it
- ``GET /api/player/queue/elsewhere``: the newest queue another device of
  this profile left in the last three days (a phone app, a car, another
  browser), to continue here: its songs in order, the one it was on, where

only songs this profile may play come back (own library, hidden explicit).
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request

from core.connect.device_access import device_playback
from core.permissions import self_only
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("player_queue")

bp = Blueprint("player_queue", __name__)

ELSEWHERE_FOR = timedelta(days=3)
MAX_SONGS = 1000


def create_blueprint():
    return bp


def _db():
    from database.music_database import get_database
    return get_database()


def browser_device_id(key: str) -> int:
    """a browser's own queue slot: a negative id (device ids are positive), the
    same for the same key"""
    digest = hashlib.sha1(str(key or "").encode("utf-8")).hexdigest()
    return -(int(digest[:8], 16) % 2_000_000_000) - 1


def _device_id():
    """the paired device's own id, else this browser's"""
    from flask import g
    device = getattr(g, "device", None) or {}
    if device.get("id"):
        return int(device["id"])
    key = str((request.get_json(silent=True) or {}).get("device_key") or request.args.get("device_key") or "")
    if len(key) < 8:
        return None
    return browser_device_id(key)


@bp.route("/api/player/queue", methods=["PUT"])
@device_playback
@self_only
def save_queue():
    from core.subsonic import library as L
    from core.subsonic import store as S
    body = request.get_json(silent=True) or {}
    dev = _device_id()
    if dev is None:
        return jsonify({"success": False, "error": "device_key is required"}), 400
    try:
        ids = [int(t) for t in (body.get("track_ids") or [])][:MAX_SONGS]
        current = int(body["current_id"]) if body.get("current_id") not in (None, "") else None
        position_ms = max(0, int(body.get("position_ms") or 0))
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "track ids are numbers"}), 400
    name = " ".join(str(body.get("device_name") or "Web player").split())[:80]
    S.save_queue(_db(), get_current_profile_id(), dev, [L.sid(L.TRACK, t) for t in ids],
                 L.sid(L.TRACK, current) if current else None, position_ms, changed_by=name)
    return jsonify({"success": True})


@bp.route("/api/player/queue/elsewhere", methods=["GET"])
@device_playback
@self_only
def queue_elsewhere():
    from core.connect.may_play import may_play_track
    from core.library_scope import session_scope
    from core.player.sources.music import hides_explicit
    from core.subsonic import library as L
    db = _db()
    pid = get_current_profile_id()
    mine = _device_id()
    since = (datetime.now(timezone.utc) - ELSEWHERE_FOR).strftime("%Y-%m-%d %H:%M:%S")
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT device_id, track_ids, current_id, position_ms, changed_at, changed_by "
            "FROM subsonic_play_queues WHERE profile_id = ? AND device_id != ? AND changed_at >= ? "
            "ORDER BY changed_at DESC LIMIT 1", (int(pid), int(mine or 0), since)).fetchone()
        if row is None:
            return jsonify({"success": True, "queue": None})
        import json as _json
        try:
            raw = _json.loads(row[1] or "[]")
        except ValueError:
            raw = []
        ids = []
        for r in raw:
            try:
                ids.append(L.parse_id(r, L.TRACK)[1])
            except Exception:  # noqa: BLE001 - not a song (a stray id): skip it
                continue
        scope, clean = session_scope(), hides_explicit()
        ids = [t for t in ids if may_play_track(conn, t, scope=scope, hide_explicit=clean)]
        if not ids:
            return jsonify({"success": True, "queue": None})
        marks = ",".join("?" * len(ids))
        found = {int(r[0]): r for r in conn.execute(
            "SELECT t.id, t.title, COALESCE(NULLIF(t.track_artist, ''), ar.name), t.album_id, al.title, t.duration "
            f"FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
            f"JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE t.id IN ({marks})", ids).fetchall()}
    rows = [{"track_id": t, "track_title": found[t][1], "artist_name": found[t][2], "album_id": found[t][3],
             "album_title": found[t][4], "duration": found[t][5]} for t in ids if t in found]
    current = None
    try:
        current = L.parse_id(row[2], L.TRACK)[1] if row[2] else None
    except Exception:  # noqa: BLE001
        current = None
    index = next((i for i, r in enumerate(rows) if r["track_id"] == current), 0)
    return jsonify({"success": True, "queue": {
        "device": row[5] or "another device", "changed_at": row[4], "rows": rows, "index": index,
        "position_ms": int(row[3] or 0) if rows and rows[index]["track_id"] == current else 0,
    }})
