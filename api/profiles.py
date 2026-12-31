"""
Profile management endpoints — list, create, update, delete profiles.
"""

from flask import request
from database.music_database import get_database
from .auth import require_api_key
from core.security.step_up import recent_auth
from .helpers import api_success, api_error


def _sweep_video_profile_data(profile_id: int) -> None:
    """Best-effort: clear the deleted profile's video-side rows (requests,
    issues, …) so they don't orphan. The video DB is a separate file the
    music delete can't reach; a failure here never blocks the deletion."""
    try:
        from api.video import get_video_db
        get_video_db().delete_profile_data(profile_id)
    except Exception:   # noqa: BLE001 - sweep is additive, never fatal
        import logging
        logging.getLogger("api_profiles").debug(
            "video profile sweep failed for %s", profile_id, exc_info=True)


def _sweep_games_profile_data(profile_id: int) -> None:
    """Best-effort: take the deleted profile off the consoles shared with it
    (games_library.db, a separate file)."""
    try:
        from api.games import get_games_library
        get_games_library().remote_hosts.forget_profile(profile_id)
    except Exception:   # noqa: BLE001 - sweep is additive, never fatal
        import logging
        logging.getLogger("api_profiles").debug(
            "games profile sweep failed for %s", profile_id, exc_info=True)


def _sweep_player_profile_data(profile_id: int) -> None:
    """Best-effort: clear the deleted profile's player rows (progress,
    favorite channels, home layout) from player.db, a separate file."""
    try:
        # reviews first: their replies and helpful taps from others go with them
        from core.player import reviews
        from database.player_database import get_player_database
        reviews.forget_profile(get_player_database(), profile_id)
    except Exception:   # noqa: BLE001 - the sweep below still runs
        import logging
        logging.getLogger("api_profiles").debug(
            "review sweep failed for %s", profile_id, exc_info=True)
    try:
        # its page on metasync goes too, and needs the row to do it
        from core.settings import config_manager
        from core.social import metasync_social
        from database.player_database import get_player_database
        metasync_social.profile_removed(get_player_database(), config_manager, profile_id)
    except Exception:   # noqa: BLE001 - the sweep below still runs
        import logging
        logging.getLogger("api_profiles").debug(
            "social profile sweep failed for %s", profile_id, exc_info=True)
    try:
        from database.player_database import get_player_database
        get_player_database().delete_profile_data(profile_id)
        from core.player import lineup, presence, settings
        lineup.forget_profile(get_player_database(), profile_id)
        settings.forget(profile_id)
        presence.forget_profile(profile_id)
        from core.playback import playing
        playing.forget(profile_id)
        from core.player import social
        social.forget_profile(get_player_database(), profile_id)
    except Exception:   # noqa: BLE001 - sweep is additive, never fatal
        import logging
        logging.getLogger("api_profiles").debug(
            "player profile sweep failed for %s", profile_id, exc_info=True)


def register_routes(bp):

    @bp.route("/profiles", methods=["GET"])
    @require_api_key
    def list_profiles():
        """List all profiles."""
        try:
            db = get_database()
            profiles = db.get_all_profiles()
            return api_success({"profiles": profiles})
        except Exception as e:
            return api_error("PROFILE_ERROR", str(e), 500)

    @bp.route("/profiles/<int:profile_id>", methods=["GET"])
    @require_api_key
    def get_profile(profile_id):
        """Get a single profile by ID."""
        try:
            db = get_database()
            profile = db.get_profile(profile_id)
            if not profile:
                return api_error("NOT_FOUND", f"Profile {profile_id} not found.", 404)
            return api_success({"profile": profile})
        except Exception as e:
            return api_error("PROFILE_ERROR", str(e), 500)

    @bp.route("/profiles", methods=["POST"])
    @require_api_key
    def create_profile():
        """Create a new profile.

        Body: {"name": "...", "avatar_color": "#hex", "avatar_url": "...", "is_admin": false}
        """
        body = request.get_json(silent=True) or {}
        name = body.get("name", "").strip()

        if not name:
            return api_error("BAD_REQUEST", "Missing 'name' in body.", 400)

        avatar_color = body.get("avatar_color", "#6366f1")
        avatar_url = body.get("avatar_url")
        is_admin = bool(body.get("is_admin", False))

        # Handle optional PIN
        pin_hash = None
        pin = body.get("pin")
        if pin:
            from werkzeug.security import generate_password_hash
            pin_hash = generate_password_hash(pin, method="pbkdf2:sha256")

        try:
            db = get_database()
            profile_id = db.create_profile(
                name=name,
                avatar_color=avatar_color,
                pin_hash=pin_hash,
                is_admin=is_admin,
                avatar_url=avatar_url,
            )
            if profile_id:
                profile = db.get_profile(profile_id)
                return api_success({"profile": profile}, status=201)
            return api_error("CONFLICT", "Profile name already exists.", 409)
        except Exception as e:
            return api_error("PROFILE_ERROR", str(e), 500)

    @bp.route("/profiles/<int:profile_id>", methods=["PUT"])
    @require_api_key
    def update_profile(profile_id):
        """Update a profile.

        Body: {"name": "...", "avatar_color": "#hex", "avatar_url": "...", "is_admin": false}
        """
        body = request.get_json(silent=True) or {}

        kwargs = {}
        if "name" in body:
            kwargs["name"] = body["name"].strip()
        if "avatar_color" in body:
            kwargs["avatar_color"] = body["avatar_color"]
        if "avatar_url" in body:
            kwargs["avatar_url"] = body["avatar_url"]
        if "theme" in body:
            tv = str(body["theme"] or "").strip().lower()
            if tv not in ("system", "dark", "light", "dim", "oled"):
                return api_error("BAD_REQUEST", "Invalid theme.", 400)
            kwargs["theme"] = tv
        if "is_admin" in body:
            kwargs["is_admin"] = int(bool(body["is_admin"]))
        if "pin" in body:
            pin = body["pin"]
            if pin:
                from werkzeug.security import generate_password_hash
                kwargs["pin_hash"] = generate_password_hash(pin, method="pbkdf2:sha256")
            else:
                kwargs["pin_hash"] = None  # Clear PIN

        if not kwargs:
            return api_error("BAD_REQUEST", "No valid fields to update.", 400)

        try:
            db = get_database()
            ok = db.update_profile(profile_id, **kwargs)
            if ok:
                profile = db.get_profile(profile_id)
                return api_success({"profile": profile})
            return api_error("NOT_FOUND", f"Profile {profile_id} not found.", 404)
        except Exception as e:
            return api_error("PROFILE_ERROR", str(e), 500)

    @bp.route("/profiles/<int:profile_id>", methods=["DELETE"])
    @require_api_key
    @recent_auth
    def delete_profile(profile_id):
        """Delete a profile and all its data. Cannot delete profile 1 (admin)."""
        if profile_id == 1:
            return api_error("FORBIDDEN", "Cannot delete the default admin profile.", 403)

        try:
            db = get_database()
            if (db.get_profile(profile_id) or {}).get("is_guest"):
                return api_error("CONFLICT", "The Guest profile can be turned off, not deleted.", 409)
            ok = db.delete_profile(profile_id)
            if ok:
                _sweep_video_profile_data(profile_id)
                _sweep_player_profile_data(profile_id)
                _sweep_games_profile_data(profile_id)
                return api_success({"message": f"Profile {profile_id} deleted."})
            return api_error("NOT_FOUND", f"Profile {profile_id} not found.", 404)
        except Exception as e:
            return api_error("PROFILE_ERROR", str(e), 500)
