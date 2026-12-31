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
  on its share link: nothing new is invented for it here. an empty search
  is the newest ones. a page of them carries the first few songs of each.
* one entry: GET /api/playlist-catalog/entries/<key> has all its songs, and
  which of them are in this library.
* reporting one: POST /api/playlist-catalog/report, by the id the catalog
  gave it (core/social/reports.py).
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone

from flask import Blueprint, g, jsonify, request

from core.connect.device_access import device_playback
from core.permissions import requires
from core.player import follow_origin as O
from core.player import playlist_catalog as CAT
from core.player import playlist_follows as F
from core.player import share_links as SL
from core.player import shared_covers as COVERS
from core.profile_context import get_current_profile_id
from core.social import reports, rules
from utils.logging_config import get_logger

logger = get_logger("api.playlist_catalog")

bp = Blueprint("playlist_catalog", __name__)

get_database = None
config_manager = None
get_player_database = None


def configure(*, get_database, config_manager, get_player_database=None):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager
    if get_player_database is None:
        from database.player_database import get_player_database as _gpd
        get_player_database = _gpd
    globals()["get_player_database"] = get_player_database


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


def _to_you(db, pid, origin, token):
    """what an entry is to this person: followed already, their own"""
    follow = F.by_key(db, pid, O.link_key(origin, token)) if pid else None
    own = SL.by_token(db, token)
    return {"already_followed": follow is not None,
            "follow": {k: follow[k] for k in ("id", "mode", "playlist_id")} if follow else None,
            # a link of this server's own, somebody else's here too
            "from_here": own is not None,
            # and your own playlist behind it
            "playlist_id": int(own["ref_id"]) if own and pid and int(own["profile_id"]) == pid else None,
            # its own server is asked for its picture only when somebody looks
            "cover": COVERS.remember(origin, token) if own is None else f"/api/shared/{token}/cover"}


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
    return {"key": O.link_key(origin, token),
            "catalog_id": _text(raw.get("id"), 128),
            "entry_key": _text(raw.get("entry_key"), 200),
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
            **_to_you(db, pid, origin, token)}


# ── what was found, kept a while ─────────────────────────────────────────

# the first page of the newest is what everybody opens to
_KEEP_SEARCH = 60.0
_MOST_SEARCHES = 40
_PEEK = 6
_MOST_SONGS_KEPT = 60_000
_searches: "OrderedDict[tuple, tuple]" = OrderedDict()
_entries: "OrderedDict[str, dict]" = OrderedDict()
_kept = threading.Lock()


def forget_searches():
    """something here went in or out of the catalog"""
    with _kept:
        _searches.clear()


def _asked(q, limit, offset, genre, tag):
    """the node's answer, or the one it gave a moment ago"""
    key = (str(_node_of(config_manager)), q, limit, offset, genre.lower(), tag)
    with _kept:
        hit = _searches.get(key)
        if hit and time.monotonic() - hit[0] < _KEEP_SEARCH:
            return True, hit[1]
    ok, answer = CAT.search_catalog(config_manager, q, limit, offset, genre=genre, tag=tag)
    if ok:
        with _kept:
            _searches[key] = (time.monotonic(), answer)
            _searches.move_to_end(key)
            while len(_searches) > _MOST_SEARCHES:
                _searches.popitem(last=False)
    return ok, answer


def _node_of(config):
    return config.get("metasync.node_url", "") if hasattr(config, "get") else ""


def _keep_entry(entry):
    """whole, for when it's opened. the songs of everything kept are counted:
    a few huge lists push the old ones out"""
    with _kept:
        _entries[entry["key"]] = entry
        _entries.move_to_end(entry["key"])
        songs = sum(len(e["tracks"]) for e in _entries.values())
        while songs > _MOST_SONGS_KEPT and len(_entries) > 1:
            _key, old = _entries.popitem(last=False)
            songs -= len(old["tracks"])


def _artists_here(db, entries):
    """how many of each one's artists are in the library: what makes a list
    of strangers' playlists yours to pick from. counted all at once"""
    from core.library2.importer import normalize_name
    named = [{normalize_name(t["artist"]) for t in e["tracks"] if t["artist"]} - {""} for e in entries]
    wanted = sorted(set().union(*named)) if named else []
    here = set()
    try:
        with db._get_connection() as conn:
            for i in range(0, len(wanted), 500):
                chunk = wanted[i:i + 500]
                marks = ",".join("?" * len(chunk))
                here.update(r[0] for r in conn.execute(
                    f"SELECT DISTINCT name_key FROM lib2_artists WHERE name_key IN ({marks})", chunk).fetchall())
    except Exception:  # noqa: BLE001 - a hint. the list is worth more
        logger.debug("a catalog page's artists couldn't be counted", exc_info=True)
        return
    for entry, names in zip(entries, named, strict=True):
        entry["artists"], entry["artists_here"] = len(names), len(names & here)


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
    if body.get("published") is True and not rules.accepted(get_player_database(), pid):
        return jsonify({"success": False, "error": "rules", "code": "rules", "message": rules.FIRST}), 409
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
    forget_searches()
    return jsonify({"success": True, "catalog": state})


@bp.route("/api/playlist-catalog/report", methods=["POST"])
@requires("music.access")
@device_playback
def report():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    pid, catalog_id = _pid(), _text(body.get("catalog_id"), 128).strip()
    if pid is None or not catalog_id:
        return jsonify({"success": False, "error": "bad_request", "message": "Say which playlist."}), 400
    try:
        said = reports.playlist(get_player_database(), config_manager, pid, catalog_id,
                                body.get("reason"), body.get("note"))
    except reports.Bad as e:
        return jsonify({"success": False, "error": "bad_request", "message": str(e)}), 400
    if said.get("ok"):
        return jsonify({"success": True, "ok": True})
    words = ("that playlist isn't in the catalog any more" if said.get("code") == "not_found"
             else str(said.get("error") or "MetaSync didn't answer"))
    return jsonify({"success": False, "error": str(said.get("code") or ""), "message": words}), 502


@bp.route("/api/playlist-catalog/search", methods=["GET"])
@requires("music.access")
@device_playback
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
    ok, answer = _asked(str(request.args.get("q", "") or "").strip()[:200], limit, offset, genre, tag)
    if not ok:
        return jsonify({"success": True, "configured": True, "results": [],
                        "error": str(answer.get("error") or "node_unreachable")})
    db, pid = get_database(), _pid()
    results = []
    examined = 0
    found = answer.get("results") if isinstance(answer.get("results"), list) else []
    # the node answers for the whole pool: bound the work here. stop at
    # limit cleaned entries, and give up after limit*3 raw ones. one poisoned
    # entry is dropped, never fatal
    for raw in found:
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
        results.append(cleaned)
    if results:
        _artists_here(db, results)
    for entry in results:
        _keep_entry(entry)
    return jsonify({"success": True, "configured": True,
                    "results": [{**e, "tracks": e["tracks"][:_PEEK]} for e in results],
                    # there may be a next page
                    "more": len(found) >= limit})


@bp.route("/api/playlist-catalog/entries/<key>", methods=["GET"])
@requires("music.access")
@device_playback
def entry_songs(key):
    """everything on one that was just found, and which of it is here"""
    with _kept:
        entry = _entries.get(str(key))
    if entry is None:
        return jsonify({"success": False, "error": "not_found",
                        "message": "Search for it again to see its songs."}), 404
    db, pid = get_database(), _pid()
    have = None
    try:
        from core.player.playlists import in_library
        have = in_library(db, [{"track_name": t["title"], "artist_name": t["artist"], "album_name": t["album"]}
                               for t in entry["tracks"]], playlist_id=0)
    except Exception:  # noqa: BLE001 - its songs can be read without knowing that
        logger.warning("a catalog playlist's songs couldn't be looked up here", exc_info=True)
    # kept for whoever found it, opened by somebody else
    yours = _to_you(db, pid, *O.parse_link(entry["share_url"]))
    return jsonify({"success": True, "have": have, "entry": {**entry, **yours}})
