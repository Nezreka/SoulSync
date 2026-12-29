"""the MetaSync catalog of published playlists (core/player/
playlist_catalog.py).

* publishing: POST /api/playlist-catalog/publish says whether one of
  the maker's own playlists is in the catalog. it needs the same
  "Share links" right as making a link, and a live link to publish.
* searching: GET /api/playlist-catalog/search asks the local MetaSync
  node what other servers have published. the catalog is other
  servers' say-so, so every entry is checked and tidied here before
  the page sees it, and anything malformed is dropped, never served.
  following an entry is the ordinary follow flow (api/playlist_follows.py)
  on its share link: nothing new is invented for it here.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone

from flask import Blueprint, g, jsonify, request

from core.permissions import requires
from core.player import follow_origin as O
from core.player import playlist_catalog as CAT
from core.player import playlist_follows as F
from core.player import share_links as SL
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.playlist_catalog")

bp = Blueprint("playlist_catalog", __name__)

get_database = None
config_manager = None


def configure(*, get_database, config_manager):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager


def create_blueprint():
    return bp


def _pid():
    pid = get_current_profile_id()
    return int(pid) if pid is not None else None


def _text(value, cap=500):
    return str(value)[:cap] if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def _count(value):
    # JSON can carry non-finite numbers (1e999 parses to inf): int() on
    # those raises OverflowError, and a non-finite count is meaningless
    if isinstance(value, float) and not math.isfinite(value):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _stamp(value):
    """seconds since 1970, or None. the catalog says its times as text
    (2026-12-28T19:00:00.000Z). a non-finite one would make jsonify emit
    invalid JSON, so it is dropped, never passed through"""
    if isinstance(value, str):
        try:
            when = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            value = (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError, OverflowError):
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value if 0 < value < 32503680000 else None


def _units(value):
    """a string's length the way the catalog counts it (an emoji is two)"""
    return len(value.encode("utf-16-le", "ignore")) // 2


def _clean_tags(raw, cap, most, lower=False):
    """one entry's tags made safe to show: a list of strings, trimmed,
    deduped in order, each within the cap and at most ``most`` of them.
    anything else in the field is dropped, never the entry. only the
    first 200 raw items are looked at: a hostile list is not scanned
    whole just to throw it away"""
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw[:200]:
        if not isinstance(item, str):
            continue
        tag = item.strip().lower() if lower else item.strip()
        if tag and _units(tag) <= cap and tag not in out:
            out.append(tag)
        if len(out) >= most:
            break
    return out


def _clean_track(raw):
    if not isinstance(raw, dict):
        return None
    return {"title": _text(raw.get("title"), 300), "artist": _text(raw.get("artist"), 300),
            "album": _text(raw.get("album"), 300), "duration_ms": _count(raw.get("duration_ms"))}


def _clean_entry(db, pid, raw):
    """one catalog entry made safe to show, or None when it isn't one"""
    if not isinstance(raw, dict):
        return None
    share_url = raw.get("share_url")
    if not isinstance(share_url, str):
        return None
    origin, token = O.parse_link(share_url)
    if not origin or not token or not O.outside(origin):
        return None
    mode = raw.get("mode") if raw.get("mode") in SL.MODES else "mirror"
    tracks = []
    for item in raw.get("tracks") if isinstance(raw.get("tracks"), list) else []:
        cleaned = _clean_track(item)
        if cleaned is not None:
            tracks.append(cleaned)
        if len(tracks) >= 5000:
            break
    return {"entry_key": _text(raw.get("entry_key"), 200),
            "publisher_fingerprint": _text(raw.get("publisher_fingerprint"), 200),
            "name": _text(raw.get("name"), 300) or "Untitled playlist",
            "description": _text(raw.get("description"), 2000),
            "owner_name": _text(raw.get("owner_name"), 200),
            "server_name": _text(raw.get("server_name"), 200),
            "mode": mode,
            "genres": _clean_tags(raw.get("genres"), 40, 3),
            "user_tags": _clean_tags(raw.get("user_tags"), 24, 8, lower=True),
            "track_count": _count(raw.get("track_count")) or len(tracks),
            "tracks": tracks, "share_url": f"{origin}/share/{token}",
            "published_at": _stamp(raw.get("published_at")),
            "updated_at": _stamp(raw.get("updated_at")),
            "already_followed": F.by_key(db, pid, O.link_key(origin, token)) is not None if pid else False,
            # a link of this server's own, somebody else's here too
            "from_here": SL.by_token(db, token) is not None}


@bp.route("/api/playlist-catalog/publish", methods=["POST"])
@requires(SL.PERMISSION)
def publish():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"success": False, "error": "bad_request",
                        "message": "Say which playlist, and whether to publish it."}), 400
    try:
        playlist_id = int(body.get("playlist_id"))
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "bad_request",
                        "message": "Say which playlist, and whether to publish it."}), 400
    db = get_database()
    pid = int(g.profile_id)
    # the maker's own mirrored playlist, the same check making a link uses
    probe = {"profile_id": pid, "ref_id": playlist_id}
    if SL.playlist_row(db, probe) is None:
        return jsonify({"success": False, "error": "not_found",
                        "message": "There's no playlist there to publish."}), 404
    try:
        state = None
        if "user_tags" in body:
            # the maker's own tags: saved whether or not the playlist is
            # published, and a published one is pushed again with them
            state = CAT.save_user_tags(db, pid, playlist_id, body.get("user_tags"))
            if state["published"] and "published" not in body:
                CAT.sync_playlist(db, config_manager, pid, playlist_id)
                state = CAT.state_of(db, pid, playlist_id)
        if "published" in body or state is None:
            state = CAT.set_published(db, config_manager, pid, playlist_id, body.get("published") is True)
    except CAT.CatalogError as e:
        status = 409 if e.code in ("legacy_link", "no_live_link", "no_origin") else 400
        return jsonify({"success": False, "error": e.code, "message": e.words}), status
    return jsonify({"success": True, "catalog": state})


@bp.route("/api/playlist-catalog/search", methods=["GET"])
@requires("music.access")
def search():
    if not CAT.configured(config_manager):
        return jsonify({"success": True, "configured": False, "results": []})
    try:
        limit = min(100, max(1, int(request.args.get("limit", 25))))
        offset = max(0, int(request.args.get("offset", 0)))
    except ValueError:
        limit, offset = 25, 0
    genre = str(request.args.get("genre", "") or "").strip()[:40]
    tag = str(request.args.get("tag", "") or "").strip().lower()[:24]
    ok, answer = CAT.search_catalog(config_manager, request.args.get("q", ""), limit, offset,
                                    genre=genre, tag=tag)
    if not ok:
        return jsonify({"success": True, "configured": True, "results": [],
                        "error": str(answer.get("error") or "node_unreachable")})
    db, pid = get_database(), _pid()
    results = []
    total_tracks = 0
    examined = 0
    # the node answers for the whole pool: bound the work here. stop at
    # limit cleaned entries, give up after limit*3 raw ones, and cap the
    # tracks one page can carry. one poisoned entry is dropped, never fatal
    for raw in answer.get("results") if isinstance(answer.get("results"), list) else []:
        if len(results) >= limit or examined >= limit * 3:
            break
        examined += 1
        try:
            cleaned = _clean_entry(db, pid, raw)
        except Exception:  # noqa: BLE001 - an untrusted entry must not 500 the search
            logger.debug("catalog entry dropped while cleaning", exc_info=True)
            continue
        if cleaned is None:
            continue
        room = 20000 - total_tracks
        if room <= 0:
            break
        cleaned["tracks"] = cleaned["tracks"][:room]
        total_tracks += len(cleaned["tracks"])
        results.append(cleaned)
    return jsonify({"success": True, "configured": True, "results": results})
