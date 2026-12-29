"""Discovery Explore, CC0 Taste-Map, and CC0 Fresh-Releases API blueprint."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from flask import Blueprint, jsonify, request

from core.discovery import editorial_explore, fresh_releases_pack, taste_map
from core.permissions import requires
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.discovery_explore")

bp = Blueprint("discovery_explore", __name__)

_deps: Dict[str, Any] = {
    "get_database": None,
    "config_manager": None,
    "pack_cache_dir": None,
}


def configure(
    *,
    get_database: Callable[[], Any],
    config_manager: Any = None,
    pack_cache_dir: Optional[str | Path] = None,
) -> None:
    _deps["get_database"] = get_database
    _deps["config_manager"] = config_manager
    _deps["pack_cache_dir"] = Path(pack_cache_dir) if pack_cache_dir else None


def create_blueprint() -> Blueprint:
    return bp


def _db() -> Any:
    getter = _deps.get("get_database")
    if getter is None:
        from database.music_database import get_database
        return get_database()
    return getter()


def _pack_dir() -> Path:
    configured = _deps.get("pack_cache_dir")
    if configured is not None:
        return configured
    cfg = _deps.get("config_manager")
    if cfg is not None:
        custom = cfg.get("discovery.cc0_pack_dir")
        if custom:
            return Path(str(custom))
    data_dir = os.environ.get("SOULSYNC_DATA_DIR") or "data"
    return Path(data_dir) / taste_map.DEFAULT_PACK_CACHE_SUBDIR


def _profile_listening_entries(db: Any, profile_id: str) -> List[Dict[str, Any]]:
    """Best-effort extract artist play counts from the local DB."""
    entries: List[Dict[str, Any]] = []
    if db is None or not hasattr(db, "_get_connection"):
        return entries
    try:
        with db._get_connection() as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "lib2_artists" in tables:
                rows = conn.execute(
                    "SELECT name, musicbrainz_id FROM lib2_artists LIMIT 500"
                ).fetchall()
                for name, mbid in rows:
                    if name:
                        entries.append({"name": name, "mbid": mbid, "plays": 5, "recent_plays": 1})
            elif "artists" in tables:
                rows = conn.execute(
                    "SELECT name, musicbrainz_id FROM artists LIMIT 500"
                ).fetchall()
                for name, mbid in rows:
                    if name:
                        entries.append({"name": name, "mbid": mbid, "plays": 5, "recent_plays": 1})
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not extract listening entries for profile %s: %s", profile_id, exc)
    return entries


@bp.route("/api/discovery/explore", methods=["GET"])
@requires("music.access")
def get_editorial_explore():
    """Return the ranked multi-archetype Editorial Explore feed."""
    profile_id = str(get_current_profile_id() or "default")
    channel = (request.args.get("channel") or "").strip() or None
    archetype = (request.args.get("archetype") or "").strip() or None
    ring = (request.args.get("ring") or "").strip() or None
    record_shown = request.args.get("record", "1").lower() not in ("0", "false", "no")
    try:
        limit = int(request.args.get("limit", 18))
    except (TypeError, ValueError):
        limit = 18
    try:
        feed = editorial_explore.get_explore_feed(
            _db(),
            profile_id=profile_id,
            channel=channel,
            archetype=archetype,
            ring=ring,
            record_shown=record_shown,
            limit=limit,
        )
        feed["taste_map_available"] = (
            _pack_dir() / taste_map.TASTE_MAP_FILENAME
        ).exists()
        feed["fresh_releases_pack_available"] = (
            _pack_dir() / fresh_releases_pack.FRESH_RELEASES_FILENAME
        ).exists()
        return jsonify(feed)
    except Exception as exc:
        logger.error("Error building editorial explore feed: %s", exc)
        return jsonify({"error": "Failed to build editorial explore feed"}), 500


@bp.route("/api/discovery/explore/impression", methods=["POST"])
@requires("music.access")
def post_editorial_impression():
    """Record a card impression or dismissal for the 7-day cooldown."""
    profile_id = str(get_current_profile_id() or "default")
    payload = request.get_json(silent=True) or {}
    card_ids = payload.get("card_ids")
    if isinstance(payload.get("card_id"), str) and not card_ids:
        card_ids = [payload["card_id"]]
    if not isinstance(card_ids, list) or not card_ids:
        return jsonify({"error": "card_id or card_ids is required"}), 400
    dismissed = bool(payload.get("dismissed", False))
    try:
        recorded = editorial_explore.record_impressions(
            _db(),
            profile_id,
            [str(c) for c in card_ids[:50]],
            dismissed=dismissed,
        )
        return jsonify({"status": "ok", "recorded": recorded, "dismissed": dismissed})
    except Exception as exc:
        logger.error("Error recording editorial impression: %s", exc)
        return jsonify({"error": "Failed to record impression"}), 500


@bp.route("/api/discovery/taste-map/recommendations", methods=["GET"])
@requires("music.access")
def get_taste_map_recommendations():
    """Offline CC0 taste-map artist recommendations + genre lift."""
    profile_id = str(get_current_profile_id() or "default")
    try:
        limit = int(request.args.get("limit", 20))
    except (TypeError, ValueError):
        limit = 20
    idx = taste_map.get_cached_taste_map(_pack_dir())
    if idx is None:
        return jsonify({
            "available": False,
            "license": "CC0-1.0",
            "items": [],
            "genre_lift": [],
        })
    db = _db()
    entries = _profile_listening_entries(db, profile_id)
    recs = idx.recommend_artists(entries, limit=limit)
    genre_weights = editorial_explore._extract_profile_genre_weights(db)
    total_w = sum(genre_weights.values()) or 1.0
    shares = {g: w / total_w for g, w in genre_weights.items()}
    return jsonify({
        "available": True,
        "license": idx.license_name,
        "generated_at": idx.generated_at,
        "artist_count": len(idx.artists),
        "items": recs,
        "genre_lift": idx.genre_lift(shares, top_n=10),
    })


@bp.route("/api/discovery/fresh-releases-pack", methods=["GET"])
@requires("music.access")
def get_fresh_releases_pack():
    """Zero-quota local query against the daily CC0 fresh-releases snapshot."""
    pack = fresh_releases_pack.get_cached_fresh_releases_pack(_pack_dir())
    if pack is None:
        return jsonify({"available": False, "license": "CC0-1.0", "items": []})
    try:
        days_back = int(request.args.get("days_back", 90))
        days_ahead = int(request.args.get("days_ahead", 90))
        limit = int(request.args.get("limit", 100))
    except (TypeError, ValueError):
        days_back, days_ahead, limit = 90, 90, 100
    genres_raw = (request.args.get("genres") or "").strip()
    genres = [g.strip() for g in genres_raw.split(",") if g.strip()] if genres_raw else None
    artists_raw = (request.args.get("artists") or "").strip()
    artist_names = [a.strip() for a in artists_raw.split(",") if a.strip()] if artists_raw else None
    items = pack.query_releases(
        days_back=days_back,
        days_ahead=days_ahead,
        artist_names=artist_names,
        genres=genres,
        limit=limit,
    )
    return jsonify({
        "available": True,
        "license": pack.license_name,
        "generated_at": pack.generated_at,
        "count": len(items),
        "items": items,
    })
