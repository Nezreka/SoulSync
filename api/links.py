"""Unified link resolver routes (Wave 3: paste any link, anywhere).

Provides:
- Public REST API v1 route: ``POST /api/v1/links/resolve`` (API-key auth).
- Web / Player / Android share-target routes:
  - ``POST /api/links/resolve`` (``@device_playback``)
  - ``POST /api/links/action`` (wishlist or download now for a resolved track/album)
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from flask import Blueprint, current_app, jsonify, request

from api.auth import require_api_key
from api.helpers import api_error, api_success, parse_profile_id
from core.connect.device_access import device_playback
from core.permissions import requires, requires_any
from core.search import link_resolver

logger = logging.getLogger(__name__)

bp = Blueprint("links", __name__)

VIEWER_SECTIONS = ("movies.access", "tv.access", "music.access")


def _music_db():
    from database.music_database import get_database

    return get_database()


def _search_deps():
    ctx = getattr(current_app, "soulsync", None) or {}
    builder = ctx.get("build_search_deps")
    if callable(builder):
        try:
            return builder()
        except Exception as exc:  # noqa: BLE001
            logger.debug("build_search_deps failed: %s", exc)
    try:
        import web_server

        if hasattr(web_server, "_build_search_deps"):
            return web_server._build_search_deps()
    except Exception as exc:  # noqa: BLE001
        logger.debug("web_server._build_search_deps unavailable: %s", exc)
    return None


def _wishlist_track_payload(item: Dict[str, Any], track: Dict[str, Any] | None = None) -> Dict[str, Any]:
    src = track or item
    title = str(src.get("title") or src.get("name") or item.get("title") or "").strip()
    artist = str(src.get("artist") or item.get("artist") or "Unknown Artist").strip()
    album = str(src.get("album") or (item.get("title") if item.get("kind") == "album" else "") or title).strip()
    tid = str(src.get("id") or f"link:{item.get('source', 'web')}:{title}:{artist}")
    payload: Dict[str, Any] = {
        "id": tid,
        "name": title,
        "artists": [{"name": artist}],
        "album": {
            "name": album,
            "images": [{"url": src.get("image_url") or item.get("image_url") or ""}]
            if (src.get("image_url") or item.get("image_url"))
            else [],
            "release_date": item.get("release_date") or "",
        },
        "duration_ms": int(src.get("duration_ms") or item.get("duration_ms") or 0),
        "external_urls": dict(item.get("external_urls") or {}),
    }
    isrc = src.get("isrc") or item.get("isrc")
    if isrc:
        payload["external_ids"] = {"isrc": isrc}
    return payload


def _enqueue_wishlist(db: Any, item: Dict[str, Any], *, profile_id: int | None, reason: str) -> Dict[str, Any]:
    kind = str(item.get("kind") or "track")
    tracks: List[Dict[str, Any]] = []
    if kind == "album" and isinstance(item.get("tracks"), list) and item["tracks"]:
        tracks = [t for t in item["tracks"] if isinstance(t, dict) and (t.get("title") or t.get("name"))]
    if not tracks:
        tracks = [item]

    added = 0
    updated = 0
    for tr in tracks[:200]:
        payload = _wishlist_track_payload(item, tr)
        outcome = db.add_to_wishlist_detailed(
            payload,
            failure_reason=reason,
            source_type="link_resolve",
            profile_id=profile_id,
            user_initiated=True,
        )
        if outcome.get("applied"):
            if outcome.get("status") == "created":
                added += 1
            else:
                updated += 1
    return {"added": added, "updated": updated, "total": len(tracks)}


# ── Web / Player / App routes ───────────────────────────────────────────────

@bp.route("/api/links/resolve", methods=["POST"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def resolve_link_web():
    """Resolve any pasted music URL to canonical metadata, library status, and actions."""
    body = request.get_json(silent=True) or {}
    raw = str(body.get("url") or body.get("query") or "").strip()
    if not raw:
        return jsonify({"success": False, "available": False, "error": "url is required."}), 400
    res = link_resolver.resolve_music_link(raw, deps=_search_deps(), db=_music_db())
    return jsonify({"success": True, **res})


@bp.route("/api/links/action", methods=["POST"])
@device_playback
@requires("music.access")
def link_action_web():
    """Run a quick action (wishlist or download) on a resolved link item (track or album bundle)."""
    body = request.get_json(silent=True) or {}
    action = str(body.get("action") or "").strip().lower()
    if action not in ("wishlist", "download"):
        return jsonify({"success": False, "error": "action must be 'wishlist' or 'download'."}), 400

    item = body.get("item")
    if not isinstance(item, dict) and body.get("url"):
        resolved = link_resolver.resolve_music_link(str(body["url"]), deps=_search_deps(), db=_music_db())
        if not resolved.get("available"):
            return jsonify({"success": False, "error": resolved.get("error") or "Could not resolve link."}), 404
        item = resolved
    if not isinstance(item, dict) or not item.get("title"):
        return jsonify({"success": False, "error": "item or url is required."}), 400

    profile_id = parse_profile_id(request)
    db = _music_db()
    reason = "Queued from pasted link" if action == "download" else "Added from pasted link"
    counts = _enqueue_wishlist(db, item, profile_id=profile_id, reason=reason)

    triggered_download = False
    if action == "download":
        try:
            ctx = getattr(current_app, "soulsync", None) or {}
            trigger = ctx.get("trigger_wishlist_process")
            if callable(trigger):
                trigger()
                triggered_download = True
        except Exception as exc:  # noqa: BLE001
            logger.debug("link download trigger skipped: %s", exc)

    return jsonify({
        "success": True,
        "action": action,
        "triggered_download": triggered_download,
        **counts,
    })


# ── Public REST API v1 routes ───────────────────────────────────────────────

def register_routes(v1_bp):
    @v1_bp.route("/links/resolve", methods=["POST"])
    @require_api_key
    def v1_resolve_link():
        """Resolve any music link (Spotify, Apple, Tidal, Qobuz, Deezer, YouTube,
        SoundCloud, Bandcamp, MusicBrainz, Discogs, song.link) to canonical metadata,
        ISRC/MBID, library ownership, and actions."""
        body = request.get_json(silent=True) or {}
        raw = str(body.get("url") or body.get("query") or "").strip()
        if not raw:
            return api_error("BAD_REQUEST", "Missing 'url' in request body.", 400)
        res = link_resolver.resolve_music_link(raw, deps=_search_deps(), db=_music_db())
        if not res.get("available"):
            return api_error("NOT_RESOLVED", res.get("error") or "Could not resolve link.", 404)
        return api_success(res)
