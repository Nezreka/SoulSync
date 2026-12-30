"""
Settings and API key management endpoints.
"""

from flask import request, current_app
from . import key_store
from .auth import SCOPE_ADMIN, VALID_SCOPES, require_api_key
from .helpers import api_success, api_error
from core.database_i18n import settings_text as _t
from core.profile_context import admin_only
from core.security.step_up import recent_auth

# Keys that must NEVER be exposed via the API
_SENSITIVE_KEYS = {
    "spotify.client_id",
    "spotify.client_secret",
    "tidal.client_id",
    "tidal.client_secret",
    "tidal_tokens",
    "tidal_download.session",
    "qobuz.session",
    "plex.token",
    "jellyfin.api_key",
    "navidrome.password",
    "soulseek.api_key",
    "listenbrainz.token",
    "acoustid.api_key",
    "acoustid.user_key",
    "lastfm.api_key",
    "genius.access_token",
    "pollinations.api_key",
    "fanart.api_key",
    "hydrabase.api_key",
    "metasync.pool_key",
    "metasync.local_api_key",
    "security.oidc_client_secret",
}


def _is_secret(full_key):
    """this route's own list (matched by prefix, as it always was), every
    secret the config keeps encrypted, and whatever its name calls one: the
    deezer arl, torrent/usenet passwords and the rest used to go out to any
    api key here because only the short list above was checked"""
    if any(full_key.startswith(s) for s in _SENSITIVE_KEYS):
        return True
    from core.settings_directory import is_secret
    return is_secret(full_key)


def register_routes(bp):

    # ---- Settings ----

    @bp.route("/settings", methods=["GET"])
    @require_api_key
    def get_settings():
        """Get current settings (sensitive values redacted)."""
        try:
            cfg = current_app.soulsync["config_manager"]
            raw = dict(cfg.config_data) if hasattr(cfg, "config_data") else {}

            sanitized = _redact_sensitive(raw)
            return api_success({"settings": sanitized})
        except Exception as e:
            return api_error("SETTINGS_ERROR", str(e), 500)

    @bp.route("/settings", methods=["PATCH"])
    @require_api_key
    def update_settings():
        """Update settings (partial).

        Body: {"key": "value", ...}  — dot-notation keys accepted.
        """
        body = request.get_json(silent=True) or {}
        if not body:
            return api_error("BAD_REQUEST", _t('errors.emptyBody', "Empty body."), 400)

        # whether an ai may delete files is a person's to say, and a key is what
        # the ai holds
        if "mcp.allow_delete" in body or (isinstance(body.get("mcp"), dict) and "allow_delete" in body["mcp"]):
            return api_error("FORBIDDEN", _t('errors.mcpAllowDeleteOnlyPage', "Only the settings page can change mcp.allow_delete."), 403)

        try:
            cfg = current_app.soulsync["config_manager"]
            # the same sign-in rules the settings page passes (#1839): a key
            # has no oidc session, so it can never be the one that turns
            # oidc-only on, and it can't strand a member either
            security_in = {k[len("security."):]: v for k, v in body.items()
                           if isinstance(k, str) and k.startswith("security.")}
            if isinstance(body.get("security"), dict):
                security_in.update(body["security"])
            if security_in:
                from core.security.oidc_only import check_security_change
                from database.music_database import get_database
                refusal = check_security_change(cfg, security_in, get_database(),
                                                device_id=None, profile_id=None)
                if refusal:
                    return api_error("BAD_REQUEST", refusal["error"], 400)
            updated = []
            for key, value in body.items():
                # Block writing API keys through settings endpoint
                if key == "api_keys":
                    continue
                cfg.set(key, value)
                updated.append(key)

            return api_success({"message": _t('messages.updated', "Settings updated."), "updated_keys": updated})
        except Exception as e:
            return api_error("SETTINGS_ERROR", str(e), 500)

    # ---- API Key Management ----

    @bp.route("/api-keys", methods=["GET"])
    @require_api_key
    def list_api_keys():
        """List all API keys (prefix + label only, never the full key)."""
        try:
            cfg = current_app.soulsync["config_manager"]
            return api_success({"keys": key_store.list_keys(cfg)})
        except Exception as e:
            return api_error("SETTINGS_ERROR", str(e), 500)

    @bp.route("/api-keys", methods=["POST"])
    @require_api_key
    @recent_auth
    def create_api_key():
        """Generate a new API key.

        Body: {"label": "My Bot", "scope": "read"}
        ``scope`` is "admin" (the default) or "read".
        The raw key is returned ONCE in the response.
        """
        body = request.get_json(silent=True) or {}
        label = body.get("label", "")
        scope = body.get("scope", SCOPE_ADMIN)
        if scope not in VALID_SCOPES:
            return api_error("BAD_REQUEST",
                             _t('errors.scopeInvalid', "scope must be one of: {{scopes}}.",
                                scopes=', '.join(VALID_SCOPES)), 400)

        try:
            cfg = current_app.soulsync["config_manager"]
            raw_key, record = key_store.create_key(cfg, label, scope)
            return api_success(key_store.created_view(raw_key, record), status=201)
        except Exception as e:
            return api_error("SETTINGS_ERROR", str(e), 500)

    @bp.route("/api-keys/<key_id>", methods=["DELETE"])
    @require_api_key
    def revoke_api_key(key_id):
        """Revoke (delete) an API key by its ID."""
        try:
            cfg = current_app.soulsync["config_manager"]
            if not key_store.revoke_key(cfg, key_id):
                return api_error("NOT_FOUND", _t('errors.keyNotFound', "API key not found."), 404)
            return api_success({"message": _t('messages.keyRevoked', "API key revoked.")})
        except Exception as e:
            return api_error("SETTINGS_ERROR", str(e), 500)

    # ---- Bootstrap endpoint (no key yet, but the admin's) ----

    @bp.route("/api-keys/bootstrap", methods=["POST"])
    @admin_only
    def bootstrap_api_key():
        """Generate the first API key when none exist.

        No key is needed (there is none yet), but the caller must be the
        admin: /api/v1 skips the login gate, so without this anyone who could
        reach the server minted an admin key on an install with no keys.
        Body: {"label": "My First Key"}
        """
        if not _bootstrap_allowed():
            return api_error("FORBIDDEN",
                             _t('errors.bootstrapNeedsAdmin', "Sign in as an admin, or create the first key in Settings."), 403)
        try:
            cfg = current_app.soulsync["config_manager"]
            body = request.get_json(silent=True) or {}
            created = key_store.bootstrap_key(cfg, body.get("label", "Default"))
            if created is None:
                return api_error("FORBIDDEN",
                                 _t('errors.keysAlreadyExist', "API keys already exist. Use an authenticated request to create more."), 403)
            return api_success(key_store.created_view(*created), status=201)
        except Exception as e:
            return api_error("SETTINGS_ERROR", str(e), 500)


def _profile_count():
    from database.music_database import get_database
    return len(get_database().get_all_profiles() or [])


def _bootstrap_allowed():
    """only the admin mints the first key. with login or a launch pin on,
    is_admin_request needs a signed-in admin session. with neither, a request
    with no session reads as profile 1, which is only really the admin when
    the install has one profile: with several, the session must say admin."""
    from flask import session

    from core.profile_context import is_admin_request
    try:
        if not is_admin_request():
            return False
        if session.get("profile_id") is not None:
            return True
        return _profile_count() <= 1
    except Exception:  # noqa: BLE001 - can't tell who's asking, refuse
        return False


def _redact_sensitive(config, prefix=""):
    """Recursively redact sensitive values from a config dict."""
    if not isinstance(config, dict):
        return config

    result = {}
    for key, value in config.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if _is_secret(full_key):
            result[key] = "***REDACTED***"
        elif isinstance(value, dict):
            result[key] = _redact_sensitive(value, full_key)
        else:
            result[key] = value
    return result
