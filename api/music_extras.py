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

from core.integrations.picard import open_in_picard
from core.metadata.critiquebrainz import fetch_reviews
from core.metadata.liner_notes import fetch_album_liner_notes, fetch_person_credits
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


# ── CritiqueBrainz ───────────────────────────────────────────────────────────

@bp.route("/api/player/music/critiquebrainz", methods=["GET"])
@requires("music.access")
def get_critiquebrainz():
    mbid = (request.args.get("mbid") or "").strip()
    entity_type = (request.args.get("type") or "release_group").strip()
    language = (request.args.get("language") or "").strip()
    try:
        limit = int(request.args.get("limit") or 10)
    except ValueError:
        limit = 10
    return jsonify(fetch_reviews(mbid, entity_type=entity_type, language=language, limit=limit))


# ── MusicBrainz Picard handoff ───────────────────────────────────────────────

@bp.route("/api/player/music/picard/open", methods=["POST"])
@admin_only
def post_picard_open():
    body = request.get_json(silent=True) or {}
    result = open_in_picard(
        release_mbid=str(body.get("release_mbid") or ""),
        release_group_mbid=str(body.get("release_group_mbid") or ""),
        recording_mbids=body.get("recording_mbids") or (),
        host=str(body.get("host") or ""),
        port=int(body.get("port") or 0) if str(body.get("port") or "").isdigit() else 0,
    )
    return jsonify(result)


# ── Album Liner Notes & Music Person Credits ─────────────────────────────────

@bp.route("/api/player/music/albums/<int:album_id>/liner-notes", methods=["GET"])
@requires("music.access")
def get_album_liner_notes(album_id: int):
    rel_mbid = (request.args.get("release_mbid") or "").strip()
    rg_mbid = (request.args.get("release_group_mbid") or "").strip()
    if not rel_mbid and not rg_mbid and get_database is not None:
        try:
            db = get_database()
            with db._get_connection() as conn:
                row = conn.execute(
                    "SELECT musicbrainz_id, musicbrainz_release_group_id FROM lib2_albums WHERE id = ?",
                    (int(album_id),),
                ).fetchone()
                if row:
                    rel_mbid = str(row[0] or "")
                    rg_mbid = str(row[1] or "")
        except Exception as exc:  # noqa: BLE001
            logger.debug("Album MBID lookup for liner notes failed: %s", exc)
    return jsonify(fetch_album_liner_notes(release_mbid=rel_mbid, release_group_mbid=rg_mbid))


@bp.route("/api/player/music/credits/<mbid>", methods=["GET"])
@requires("music.access")
def get_person_credits(mbid: str):
    return jsonify(fetch_person_credits(mbid))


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
