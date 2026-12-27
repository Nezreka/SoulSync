"""
Wishlist endpoints — view, add, remove, and trigger processing.
"""

from flask import request
from core.api_validation import parse_strict_int
from core.permission_store import WISH_EXPLICIT, WISH_NOT_ALLOWED
from .auth import require_api_key
from .helpers import (
    api_success, api_error, build_pagination, member_key_request, parse_fields, parse_pagination, parse_profile_id,
)
from .serializers import serialize_wishlist_track


def register_routes(bp):

    @bp.route("/wishlist", methods=["GET"])
    @require_api_key
    def list_wishlist():
        """List wishlist tracks with optional category filter and standardized format."""
        category = request.args.get("category")  # "singles" or "albums"
        page, limit = parse_pagination(request)
        fields = parse_fields(request)
        profile_id = parse_profile_id(request)

        category_filter = category if category in ("singles", "albums") else None

        try:
            from database.music_database import get_database
            db = get_database()
            offset = (page - 1) * limit
            tracks = db.get_wishlist_tracks(
                profile_id=profile_id,
                category=category_filter,
                limit=limit,
                offset=offset,
            )
            total = db.get_wishlist_count(profile_id=profile_id, category=category_filter)

            return api_success(
                {"tracks": [serialize_wishlist_track(t, fields) for t in tracks]},
                pagination=build_pagination(page, limit, total),
            )
        except Exception as e:
            return api_error("WISHLIST_ERROR", str(e), 500)

    @bp.route("/wishlist", methods=["POST"])
    @require_api_key
    def add_to_wishlist():
        """Add a track to the wishlist.

        Body: {"track_data": {...}, "failure_reason": "...", "source_type": "...",
               "quality_profile_id": 7}

        ``quality_profile_id`` is the durable acquisition intent this item will
        be downloaded and imported against. Omitting it uses the app-wide
        default; sending an unknown id is a 400, never a silent fall back
        (P1-02/P2-04). For a track already on the wishlist an explicit id is
        authoritative and overwrites the stored one.

        ``201`` a new row was created. ``200`` an existing row was updated —
        both carry the stored ``track`` so the client can verify what landed,
        and ``created`` says which happened. ``409`` means nothing was written
        (R2-04).
        """
        body = request.get_json(silent=True) or {}
        track_data = body.get("track_data") or body.get("spotify_track_data")
        reason = body.get("failure_reason", "Added via API")
        source_type = body.get("source_type", "api")
        profile_id = parse_profile_id(request)

        if not track_data or not isinstance(track_data, dict):
            return api_error("BAD_REQUEST", "Missing 'track_data' in body.", 400)
        if member_key_request():
            # what only the server or an admin may say about a wish, as in the web's add
            from core.imports.upgrade_intent import sanitize_client_import_metadata
            track_data = sanitize_client_import_metadata(track_data)

        try:
            from database.music_database import get_database
            db = get_database()

            quality_profile_id = None
            if body.get("quality_profile_id") is not None:
                quality_profile_id = parse_strict_int(body.get("quality_profile_id"))
                if quality_profile_id is None or quality_profile_id <= 0:
                    return api_error(
                        "BAD_REQUEST",
                        "quality_profile_id must be a positive integer.",
                        400,
                    )
                if not db.quality_profile_exists(quality_profile_id):
                    return api_error("BAD_REQUEST", "Unknown quality_profile_id.", 400)

            outcome = db.add_to_wishlist_detailed(
                track_data,
                failure_reason=reason,
                source_type=source_type,
                profile_id=profile_id,
                quality_profile_id=quality_profile_id,
                # named for this track, so it may pin it (review 5 W2-WD-1)
                quality_profile_explicit=quality_profile_id is not None,
                # An API caller asking for a track IS explicit user intent, so it
                # bypasses the ignore-list gate and updates an existing row
                # authoritatively rather than being silently dropped.
                user_initiated=True,
            )
            if outcome["applied"]:
                # Read back by the key that was actually written: a second album
                # for the same track is stored as ``<id>::<album>``, so looking
                # the bare id up again returns the OTHER album's row (R2-09).
                stored = db.get_wishlist_track(
                    outcome.get("track_id") or track_data.get("id"), profile_id=profile_id
                )
                # An existing row that was authoritatively refreshed is a
                # success, not a conflict — the endpoint promises the explicit
                # profile overwrites the stored one, so it must report that it
                # did and let the client read the result back (R2-04).
                created = outcome["status"] == "created"
                return api_success(
                    {
                        "message": (
                            "Track added to wishlist." if created
                            else "Track already on the wishlist; entry updated."
                        ),
                        "created": created,
                        "track": serialize_wishlist_track(stored) if stored else None,
                    },
                    status=201 if created else 200,
                )
            if outcome.get("reason") in (WISH_NOT_ALLOWED, WISH_EXPLICIT):
                return api_error("NOT_ALLOWED", outcome["reason"], 403)
            if outcome["status"] == "rejected":
                return api_error("BAD_REQUEST", outcome.get("reason") or "Track rejected.", 400)
            return api_error(
                "CONFLICT",
                outcome.get("reason") or "Track may already be in wishlist.",
                409,
            )
        except Exception as e:
            return api_error("WISHLIST_ERROR", str(e), 500)

    @bp.route("/wishlist/<track_id>", methods=["DELETE"])
    @require_api_key
    def remove_from_wishlist(track_id):
        """Remove a track from the wishlist by its track ID."""
        profile_id = parse_profile_id(request)
        if member_key_request():
            # the wishlist page's own remove: a scan doesn't put the song
            # straight back
            from api.wishlist_routes import _build_wishlist_route_runtime
            from core.wishlist.routes import remove_track_from_wishlist
            payload, status = remove_track_from_wishlist(_build_wishlist_route_runtime(), track_id)
            if status == 200:
                return api_success({"message": "Track removed from wishlist."})
            return api_error("NOT_FOUND" if status == 404 else "WISHLIST_ERROR", payload.get("error"), status)
        try:
            from database.music_database import get_database
            db = get_database()
            # just this track's rows, not the whole wishlist per delete
            descriptors = db.get_wishlist_tracks(profile_id=profile_id, track_key=str(track_id))
            ok = db.remove_from_wishlist(track_id, profile_id=profile_id)
            if ok:
                from core.settings import config_manager
                from core.library2.monitor_sync import sync_wishlist_removal
                sync_wishlist_removal(
                    db, config_manager, descriptors, profile_id=profile_id,
                )
                return api_success({"message": "Track removed from wishlist."})
            return api_error("NOT_FOUND", "Track not found in wishlist.", 404)
        except Exception as e:
            return api_error("WISHLIST_ERROR", str(e), 500)

    @bp.route("/wishlist/process", methods=["POST"])
    @require_api_key
    def process_wishlist():
        """Trigger wishlist download processing.

        Goes through the same helper the app's own /api/wishlist/process
        uses. It used to import two names from web_server; the decomposition
        moved them and every call answered 501 (#1259, Wavio).
        """
        try:
            from api import wishlist_routes as internal
            from core.wishlist.routes import process_wishlist_api

            # {track_ids, profile_id}: download just those tracks of that
            # profile's wishlist now, grouped by album the way the manual
            # "download these" run is, instead of the timer's next cycle (#2429)
            body = request.get_json(silent=True) or {}
            track_ids = body.get("track_ids") if isinstance(body, dict) else None
            if track_ids:
                from api.helpers import acting_profile_id
                if callable(internal.is_wishlist_actually_processing) and internal.is_wishlist_actually_processing():
                    return api_error("CONFLICT", "Wishlist processing is already running.", 409)
                runtime = internal._build_wishlist_manual_runtime(
                    acting_profile_id(request, body.get("profile_id")))
                payload, status = internal._start_manual_wishlist_download_batch(
                    runtime, track_ids=track_ids, category=None,
                    force_download_all=False, lidarr_whole_album=None)
                if status != 200:
                    return api_error("WISHLIST_ERROR", (payload or {}).get("error", "Could not start."), status)
                return api_success({"message": "Download started.", **{k: v for k, v in (payload or {}).items() if k != "success"}})

            if internal._process_wishlist_automatically is None:
                return api_error("NOT_AVAILABLE", "Wishlist processing is not wired up yet.", 503)

            runtime = internal._build_wishlist_route_runtime()
            payload, status = process_wishlist_api(
                runtime,
                start_processing=lambda: internal._process_wishlist_automatically(),
            )
            if status == 409:
                return api_error("CONFLICT", "Wishlist processing is already running.", 409)
            if status != 200:
                return api_error("WISHLIST_ERROR", payload.get("error", "Could not start processing."), status)
            return api_success({"message": "Wishlist processing started."})
        except Exception as e:
            return api_error("WISHLIST_ERROR", str(e), 500)
