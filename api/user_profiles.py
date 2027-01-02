"""Multi-user profile endpoints, lifted out of web_server.py.

Profile CRUD, avatars, per-profile page permissions, per-profile service
credentials and the login/launch-PIN flow. The login limiters and the page-id
whitelist are web_server's (defined with its auth routes) and injected here."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime

import requests
from flask import Blueprint, jsonify, request, session


from core.metadata import registry as metadata_registry
from core.metadata.status import invalidate_metadata_status_caches
from core.permissions import may_manage_profile, profiles_listed_for
from core.profile_context import admin_only, is_admin_request

from utils.logging_config import get_logger
from core.permissions import own_or_admin, public, requires, self_only
from core.security.step_up import recent_auth
from core.security_i18n import security_text as _t, localize_signin_error as _localize_signin_error

logger = get_logger("api.user_profiles")

bp = Blueprint("user_profiles", __name__)

# Injected by configure() at boot.
get_database = None
config_manager = None
get_current_profile_id = None
VALID_PAGE_IDS = None
_login_limiter = None
_launch_pin_limiter = None
_require_login_enabled = None



_get_metadata_fallback_source = None
clear_profile_tidal_client = None
_download_orchestrator = lambda: None   # noqa: E731 - rebindable boot global
_media_server_engine = lambda: None     # noqa: E731
_spotify_client = lambda: None          # noqa: E731 - rebound on reconnect
_listenbrainz_import_workers = lambda: None  # noqa: E731
_lastfm_import_workers = lambda: None  # noqa: E731


def configure(*, get_database, config_manager, get_current_profile_id, VALID_PAGE_IDS,
              _login_limiter, _launch_pin_limiter, _require_login_enabled,
              metadata_fallback_source, download_orchestrator_getter,
              media_server_engine_getter, spotify_client_getter, tidal_client_clearer,
              listenbrainz_import_workers_getter=lambda: None,
              lastfm_import_workers_getter=lambda: None):
    globals()['get_database'] = get_database
    globals()['config_manager'] = config_manager
    globals()['get_current_profile_id'] = get_current_profile_id
    globals()['VALID_PAGE_IDS'] = VALID_PAGE_IDS
    globals()['_login_limiter'] = _login_limiter
    globals()['_launch_pin_limiter'] = _launch_pin_limiter
    globals()['_require_login_enabled'] = _require_login_enabled
    globals()['_get_metadata_fallback_source'] = metadata_fallback_source
    globals()['_download_orchestrator'] = download_orchestrator_getter
    globals()['_media_server_engine'] = media_server_engine_getter
    globals()['_spotify_client'] = spotify_client_getter
    globals()['clear_profile_tidal_client'] = tidal_client_clearer
    globals()['_listenbrainz_import_workers'] = listenbrainz_import_workers_getter
    globals()['_lastfm_import_workers'] = lastfm_import_workers_getter


def create_blueprint():
    return bp


def _end_device():
    """a sign-out takes this browser off the profile's device list."""
    device_id, owner = session.get('device_id'), session.get('profile_id')
    if device_id and owner:
        try:
            get_database().revoke_profile_device(owner, device_id)
            # clear the in-process live cache as the admin revoke endpoint
            # does, so the sign-out is visible at once (#1837)
            from core.security.devices import forget
            forget(device_id)
        except Exception:  # noqa: BLE001
            logger.debug("device revoke on logout failed", exc_info=True)


def _audit(action, target_id=None, target_name=None, detail=None):
    from api.profile_admin import audit
    audit(action, target_id, target_name, detail)


_RATINGS = ('G', 'PG', 'PG-13', 'R')


def _admin_controls(data):
    """the admin-only access knobs on a profile, cleaned: request quota and
    the kids limits. returns (kwargs, error)."""
    out = {}
    if 'request_limit' in data:
        try:
            out['request_limit'] = max(0, min(1000, int(data['request_limit'] or 0)))
        except (TypeError, ValueError):
            return None, _t('errors.requestLimitNumber', 'request_limit must be a number')
    if 'request_limit_days' in data:
        try:
            out['request_limit_days'] = max(1, min(365, int(data['request_limit_days'] or 7)))
        except (TypeError, ValueError):
            return None, _t('errors.requestLimitDaysNumber', 'request_limit_days must be a number')
    if 'hide_explicit' in data:
        out['hide_explicit'] = 1 if data['hide_explicit'] else 0
    if 'max_rating' in data:
        rating = data['max_rating'] or None
        if rating is not None and rating not in _RATINGS:
            return None, _t('errors.maxRatingInvalid', 'max_rating must be one of {{ratings}}', ratings=', '.join(_RATINGS))
        out['max_rating'] = rating
    return out, None


# --- Per-Profile ListenBrainz Settings ---

def _get_lb_credentials_for_profile(profile_id=None):
    """Get LB token + base_url for profile, falling back to global config."""
    if profile_id is None:
        profile_id = get_current_profile_id()
    db = get_database()
    settings = db.get_profile_listenbrainz(profile_id)
    if settings and settings.get('token'):
        return settings['token'], settings.get('base_url', ''), settings.get('username', ''), 'profile'
    # Fallback to global config
    return (config_manager.get('listenbrainz.token', ''),
            config_manager.get('listenbrainz.base_url', ''),
            None, 'global')

def _validate_lb_token(token, base_url=''):
    """Validate a ListenBrainz token and return (success, username_or_error)"""
    try:
        custom_base = (base_url or '').rstrip('/')
        if custom_base:
            if not custom_base.endswith('/1'):
                custom_base += '/1'
            lb_api_base = custom_base
        else:
            lb_api_base = "https://api.listenbrainz.org/1"
        url = f"{lb_api_base}/validate-token"
        headers = {'Authorization': f'Token {token}'}
        response = requests.get(url, headers=headers, timeout=5)
        if response.status_code == 200:
            data = response.json()
            if data.get('valid'):
                return True, data.get('user_name', 'Unknown')
            return False, "Invalid ListenBrainz token."
        elif response.status_code == 401:
            return False, "Invalid ListenBrainz token (unauthorized)."
        else:
            return False, f"Could not connect to ListenBrainz (HTTP {response.status_code})"
    except Exception as e:
        return False, f"ListenBrainz connection error: {str(e)}"

# --- Per-Profile Service Credentials API ---

def _profile_spotify_connection(profile_id):
    """(connected, account_name) for a profile's OWN connected Spotify — not the
    global/admin fallback. A profile is connected only when its own token cache
    exists and authenticates."""
    if not profile_id or profile_id == 1:
        return (False, None)
    if not os.path.exists(f"config/.spotify_cache_profile_{profile_id}"):
        return (False, None)
    try:
        client = metadata_registry.get_spotify_client_for_profile(profile_id)
        if client and client.is_spotify_authenticated():
            info = client.get_user_info() or {}
            return (True, info.get('display_name') or info.get('id'))
    except Exception as e:
        logger.debug("profile %s spotify connection check failed: %s", profile_id, e)
    return (False, None)


def _profile_tidal_connection(profile_id):
    """(connected, account_name) for a profile's OWN Tidal. Connected = it has
    stored tokens; validity is checked (and refreshed) on actual use, so this
    stays a cheap no-network check for the modal."""
    if not profile_id or profile_id == 1:
        return (False, None)
    try:
        toks = get_database().get_profile_tidal(profile_id) or {}
        return (bool(toks.get('refresh_token') or toks.get('access_token')), None)
    except Exception as e:
        logger.debug("profile %s tidal connection check failed: %s", profile_id, e)
        return (False, None)


def _profile_listenbrainz_connection(profile_id):
    """(connected, username) for a profile's OWN ListenBrainz token."""
    if not profile_id or profile_id == 1:
        return (False, None)
    try:
        s = get_database().get_profile_listenbrainz(profile_id) or {}
        if s.get('token'):
            return (True, s.get('username'))
    except Exception as e:
        logger.debug("profile %s listenbrainz connection check failed: %s", profile_id, e)
    return (False, None)


def _disconnect_profile_spotify(pid):
    cache_path = f"config/.spotify_cache_profile_{pid}"
    try:
        if os.path.exists(cache_path):
            os.remove(cache_path)
    except Exception as e:
        logger.debug("could not remove profile spotify cache: %s", e)
    try:
        get_database().set_profile_spotify_tokens(pid, '', '')
    except Exception as e:
        logger.debug("could not clear profile spotify tokens: %s", e)
    metadata_registry.clear_cached_profile_spotify_client(pid)


def _disconnect_profile_tidal(pid):
    try:
        get_database().set_profile_tidal_tokens(pid, '', '')
    except Exception as e:
        logger.debug("could not clear profile tidal tokens: %s", e)
    clear_profile_tidal_client(pid)


def _listening_import_workers(service):
    return _lastfm_import_workers() if service == 'lastfm' else _listenbrainz_import_workers()


def _listening_import_connected(pid, previous_username, username, service='listenbrainz'):
    """their own listenbrainz or last.fm makes their listening history their
    own (#1293), start importing it now. never fails the save."""
    try:
        workers = _listening_import_workers(service)
        if workers is not None:
            workers.on_connected(pid, previous_username, username)
    except Exception as e:
        logger.warning("could not start %s listening import for profile %s: %s", service, pid, e)


def _listening_import_disconnected(pid, service='listenbrainz'):
    try:
        workers = _listening_import_workers(service)
        if workers is not None:
            workers.on_disconnected(pid)
    except Exception as e:
        logger.debug("could not stop %s listening import for profile %s: %s", service, pid, e)


def _profile_lastfm_connection(profile_id):
    """(connected, username) for a profile's OWN last.fm."""
    if not profile_id or profile_id == 1:
        return (False, None)
    try:
        name = (get_database().get_profile_lastfm(profile_id) or {}).get('username')
        return (bool(name), name or None)
    except Exception as e:
        logger.debug("profile %s last.fm connection check failed: %s", profile_id, e)
        return (False, None)


def _disconnect_profile_lastfm(pid):
    try:
        get_database().clear_profile_lastfm(pid)
    except Exception as e:
        logger.debug("could not clear profile last.fm: %s", e)
    _listening_import_disconnected(pid, 'lastfm')


def _disconnect_profile_listenbrainz(pid):
    try:
        get_database().clear_profile_listenbrainz(pid)
    except Exception as e:
        logger.debug("could not clear profile listenbrainz: %s", e)
    _listening_import_disconnected(pid)


_PROFILE_DISCONNECTORS = {
    'spotify': _disconnect_profile_spotify,
    'tidal': _disconnect_profile_tidal,
    'listenbrainz': _disconnect_profile_listenbrainz,
    'lastfm': _disconnect_profile_lastfm,
}


# ==================================================================================
# SERVICE CREDENTIAL SETS  (admin-created named "pills" per auth service; #profiles)
# ----------------------------------------------------------------------------------
# Admin manages the named credential sets; any profile only SELECTS among them
# (see /api/credentials/active + /select below). Payloads (the actual secrets)
# are NEVER returned to the browser — only id/service/label.
# ==================================================================================

@bp.route('/api/credentials', methods=['GET'])
@admin_only
def list_service_credentials_endpoint():
    """List all credential sets grouped by service (metadata only, no secrets)."""
    try:
        from core.credentials.store import SERVICE_CREDENTIAL_SCHEMA
        rows = get_database().list_service_credentials()
        grouped = {svc: [] for svc in SERVICE_CREDENTIAL_SCHEMA}
        for r in rows:
            grouped.setdefault(r['service'], []).append(
                {'id': r['id'], 'label': r['label'], 'updated_at': r['updated_at']}
            )
        return jsonify({'success': True, 'services': grouped})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/credentials', methods=['POST'])
@admin_only
def create_service_credential_endpoint():
    """Create a named credential set for a service. Body: {service, label, payload}."""
    try:
        from core.credentials.store import is_supported_service, validate_credential_payload
        data = request.json or {}
        service = (data.get('service') or '').strip()
        label = (data.get('label') or '').strip()
        payload = data.get('payload') or {}

        if not is_supported_service(service):
            return jsonify({'success': False, 'error': f'Unsupported service: {service}'}), 400
        if not label:
            return jsonify({'success': False, 'error': 'A name is required'}), 400
        ok, missing = validate_credential_payload(service, payload)
        if not ok:
            return jsonify({'success': False, 'error': f'Missing required fields: {", ".join(missing)}'}), 400

        cred_id = get_database().create_service_credential(service, label, payload)
        if cred_id is None:
            return jsonify({'success': False, 'error': f'A "{label}" set already exists for {service}'}), 409
        return jsonify({'success': True, 'id': cred_id})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/credentials/<int:credential_id>', methods=['PUT'])
@admin_only
def update_service_credential_endpoint(credential_id):
    """Update a credential set's label and/or payload. Only provided fields change."""
    try:
        from core.credentials.store import validate_credential_payload
        data = request.json or {}
        label = data.get('label')
        payload = data.get('payload')  # None = leave secrets untouched

        existing = get_database().get_service_credential(credential_id)
        if not existing:
            return jsonify({'success': False, 'error': 'Credential set not found'}), 404

        if label is not None and not str(label).strip():
            return jsonify({'success': False, 'error': _t('errors.nameEmpty', 'Name cannot be empty')}), 400
        if payload is not None:
            ok, missing = validate_credential_payload(existing['service'], payload)
            if not ok:
                return jsonify({'success': False, 'error': f'Missing required fields: {", ".join(missing)}'}), 400

        updated = get_database().update_service_credential(
            credential_id,
            label=str(label).strip() if label is not None else None,
            payload=payload,
        )
        if not updated:
            return jsonify({'success': False, 'error': 'Nothing to update or name already in use'}), 400
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/credentials/<int:credential_id>', methods=['DELETE'])
@admin_only
def delete_service_credential_endpoint(credential_id):
    """Delete a credential set. Any profile that had it selected falls back to
    the global/admin default automatically (selection is cleared in the DB)."""
    try:
        ok = get_database().delete_service_credential(credential_id)
        if not ok:
            return jsonify({'success': False, 'error': 'Credential set not found'}), 404
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# ==================================================================================
# QUICK-SWITCH: active metadata source / media server / download source
# ----------------------------------------------------------------------------------
# The read is open to any profile (so the sidebar modal renders). Setting is
# admin-only and writes the GLOBAL config (same as the Settings page) — the
# per-profile override for non-admins is a separate, later layer. `editable`
# tells the UI whether to allow changes for the current profile.
# ==================================================================================

# Selectable metadata sources (mirrors the Settings <select>).
def _qs_metadata_sources():
    """Metadata sources offered in Connections / quick-switch UI."""
    from core.metadata.registry import EXPERIMENTAL_SOURCES, is_source_enabled
    sources = ['spotify', 'spotify_free', 'itunes', 'deezer', 'discogs', 'musicbrainz']
    sources += [name for name in EXPERIMENTAL_SOURCES if is_source_enabled(name)]
    return sources
def _qs_media_servers():
    from core.media_server import specs
    return specs.names()


def _own_library_supported():
    """Per-profile own libraries need a server that can hold more than
    one music library (navidrome only from 0.58, #2031). Reads this
    module's config_manager so tests can inject one."""
    return _own_library_unsupported_reason() is None


def _own_library_unsupported_reason():
    """why own libraries are off on the active server, or None."""
    from core.library_scope import own_library_unsupported_reason
    return own_library_unsupported_reason(config_manager.get_active_media_server())


def _navidrome_shared_folder_id():
    """the music folder the shared library scans on navidrome, '' for all."""
    try:
        return str(get_database().get_preference('navidrome_music_folder_id') or '')
    except Exception:  # noqa: BLE001 - unreadable reads as none picked
        return ''


def _qs_download_chain(mode, hybrid_order):
    """The music download chain as settings saved it, each source with whether
    it's set up (None when that can't be told). one source is single-source
    mode, two or more is hybrid, same as the settings chain editor."""
    if mode == 'hybrid':
        order = [hybrid_order] if isinstance(hybrid_order, str) else (hybrid_order or [])
        ids = [s for s in order if isinstance(s, str) and s]
    else:
        ids = [mode] if mode else []
    try:
        orchestrator = _download_orchestrator()
        status = orchestrator.get_source_status() if orchestrator else {}
    except Exception:
        status = {}
    return [{'id': s, 'ready': status.get(s)} for s in ids]


def _qs_metadata_available(source):
    try:
        if source == 'spotify':
            return bool(_spotify_client() and _spotify_client().is_spotify_authenticated())
        if source == 'discogs':
            return bool(config_manager.get('discogs.token'))
        return True
    except Exception:
        return True


def _qs_server_available(server):
    try:
        if server == 'soulsync':
            return True
        if server == 'plex':
            return bool(config_manager.get('plex.base_url') or config_manager.get('plex.token'))
        return bool(config_manager.get(f'{server}.base_url'))
    except Exception:
        return True




@bp.route('/api/profiles', methods=['GET'])
@public
def list_profiles():
    """the profiles this viewer may see: everyone for an admin and for the
    household picker, only their own for a member in login mode (#2162)"""
    try:
        database = get_database()
        viewer_id = get_current_profile_id()
        viewer_is_admin = is_admin_request()
        profiles = profiles_listed_for(database.get_all_profiles(), viewer_id=viewer_id,
                                       viewer_is_admin=viewer_is_admin,
                                       login_mode=bool(_require_login_enabled()))
        return jsonify({'success': True, 'profiles': profiles,
                        # where an own-library folder goes on this install (#1199):
                        # a mount under /app in docker, anywhere otherwise
                        'own_library_root_hint': _own_library_root_hint(),
                        'own_library_supported': _own_library_supported(),
                        # what the profile settings say when it is not (#2031:
                        # a navidrome older than 0.58 has one library)
                        'own_library_unsupported_reason': _own_library_unsupported_reason(),
                        # supported != available: the server may be right and the
                        # feature still parked, and the UI must say which
                        'own_library_available': not _own_library_parked()})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles', methods=['POST'])
@admin_only
def create_profile():
    """Create a new profile (admin only)"""
    try:
        # Check that requester is admin
        database = get_database()
        # fails closed: a session holding a deleted profile read as None here
        # and the old `current and not admin` check waved it through
        if not is_admin_request():
            return jsonify({'success': False, 'error': _t('errors.adminOnly', 'Admin only')}), 403

        data = request.json or {}
        name = data.get('name', '').strip()
        if not name:
            return jsonify({'success': False, 'error': _t('errors.nameRequired', 'Name is required')}), 400
        if database.get_profile_by_name(name):
            return jsonify({'success': False, 'error': _t('errors.nameExists', 'Profile name already exists')}), 409

        avatar_color = data.get('avatar_color', '#6366f1')
        avatar_url = data.get('avatar_url') or None
        pin = data.get('pin')
        pin_hash = None
        if pin:
            from werkzeug.security import generate_password_hash
            pin_hash = generate_password_hash(pin, method='pbkdf2:sha256')

        # No-gaps: while login mode is on, a new member must be born with a way
        # to sign in. made by hand that's a password; under oidc-only (#1839)
        # there is none, so it goes through an invite instead.
        password = (data.get('password') or '').strip()
        from core.security import oidc_only
        from core.security.login_provisioning import create_refusal
        _refusal = create_refusal(_require_login_enabled(), has_password=bool(password),
                                  oidc_only=oidc_only.is_on(config_manager))
        if _refusal:
            return jsonify({'success': False, 'error': _localize_signin_error(_refusal)}), 400

        _controls, control_error = _admin_controls(data)
        if control_error:
            return jsonify({'success': False, 'error': control_error}), 400

        # Profile settings: home_page, allowed_pages, can_download, allowed_sides
        home_page = data.get('home_page') or None
        allowed_pages = data.get('allowed_pages')  # list or None
        can_download = data.get('can_download', True)
        # Side access — music | video | both, never nothing. Anything else
        # falls back to the shipped default (music-only for non-admins).
        allowed_sides = data.get('allowed_sides')
        if allowed_sides not in ('music', 'video', 'both'):
            allowed_sides = None

        # Validate page IDs
        if home_page and home_page not in VALID_PAGE_IDS:
            home_page = None
        if allowed_pages is not None:
            allowed_pages = [p for p in allowed_pages if p in VALID_PAGE_IDS]
            # Non-admin should never have 'settings' in allowed_pages
            if 'settings' in allowed_pages:
                allowed_pages.remove('settings')
            # If home_page not in allowed list, reset to first allowed or 'discover'
            if home_page and home_page not in allowed_pages:
                home_page = allowed_pages[0] if allowed_pages else None

        profile_id = database.create_profile(
            name, avatar_color, pin_hash, is_admin=False, avatar_url=avatar_url,
            home_page=home_page, allowed_pages=allowed_pages, can_download=bool(can_download),
            allowed_sides=allowed_sides
        )
        if profile_id is None:
            return jsonify({'success': False, 'error': _t('errors.nameExists', 'Profile name already exists')}), 409

        if password:
            database.set_profile_password(profile_id, password)
        controls, _err = _admin_controls(data)
        if controls:
            database.update_profile(profile_id, **controls)
        _audit('profile_created', profile_id, name)

        return jsonify({'success': True, 'profile_id': profile_id})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles/<int:profile_id>', methods=['PUT'])
@own_or_admin
def update_profile(profile_id):
    """Update a profile (admin or self)"""
    try:
        database = get_database()
        current_pid = get_current_profile_id()
        current = database.get_profile(current_pid)
        if not current:
            return jsonify({'success': False, 'error': _t('errors.currentProfileNotFound', 'Current profile not found')}), 404

        # Only admin or self can update; profile 1 only by itself
        if not may_manage_profile(current_pid, current['is_admin'], profile_id):
            return jsonify({'success': False, 'error': _t('errors.unauthorized', 'Unauthorized')}), 403

        data = request.json or {}
        kwargs = {}
        if 'name' in data:
            name = str(data['name'] or '').strip()
            if not name:
                return jsonify({'success': False, 'error': _t('errors.nameEmpty', 'Name cannot be empty')}), 400
            # names are login usernames, matched case-insensitively: "bob"
            # next to "Bob" made sign-in pick whichever row came first
            clash = database.get_profile_by_name(name)
            if clash and int(clash['id']) != int(profile_id):
                return jsonify({'success': False, 'error': _t('errors.nameExists', 'Profile name already exists')}), 409
            kwargs['name'] = name
        if 'avatar_color' in data:
            kwargs['avatar_color'] = data['avatar_color']
        if 'avatar_url' in data:
            kwargs['avatar_url'] = data['avatar_url'] or None
        if 'theme' in data:
            tv = str(data['theme'] or '').strip().lower()
            if tv not in (
                'system', 'dark', 'light', 'dim', 'oled',
                'nord', 'catppuccin', 'forest', 'high-contrast',
                'paper', 'brutalist', 'aero', 'retro',
                'synthwave', 'terminal', 'amber', 'gameboy',
            ):
                return jsonify({'success': False, 'error': _t('errors.invalidTheme', 'Invalid theme')}), 400
            kwargs['theme'] = tv
        if 'is_admin' in data and current['is_admin'] and data['is_admin'] \
                and not (database.get_profile(profile_id) or {}).get('is_admin'):
            # making someone an admin is the biggest change there is: confirm it's you
            from core.security import step_up
            refused = step_up.request_refusal()
            if refused is not None:
                return refused
        if 'is_admin' in data and current['is_admin']:
            # profile 1 is always the admin everywhere (pid == 1 checks), so
            # its flag can't be turned off; it would only make the row lie
            if int(profile_id) == 1 and not data['is_admin']:
                return jsonify({'success': False, 'error': _t('errors.mainAdminStaysAdmin', 'The main admin profile stays an admin')}), 400
            # Prevent demoting the last admin
            if not data['is_admin']:
                all_profiles = database.get_all_profiles()
                admin_count = sum(1 for p in all_profiles if p['is_admin'])
                target = database.get_profile(profile_id)
                if target and target['is_admin'] and admin_count <= 1:
                    return jsonify({'success': False, 'error': _t('errors.lastAdmin', 'Cannot remove the last admin')}), 400
            kwargs['is_admin'] = int(data['is_admin'])

        # Home page — any user can change their own, admin can change anyone's
        if 'home_page' in data:
            hp = data['home_page'] or None
            if hp and hp not in VALID_PAGE_IDS:
                hp = None
            # Non-admin self-edit: validate home_page is in their allowed pages
            if not current['is_admin'] and current_pid == profile_id:
                target = database.get_profile(profile_id)
                ap = target.get('allowed_pages') if target else None
                if ap is not None and hp and hp not in ap:
                    return jsonify({'success': False, 'error': _t('errors.pageNotPermitted', 'Page not permitted')}), 400
            kwargs['home_page'] = hp

        # Allowed pages & can_download — admin only
        if current['is_admin']:
            if 'allowed_pages' in data:
                ap = data['allowed_pages']
                if ap is not None:
                    ap = [p for p in ap if p in VALID_PAGE_IDS]
                    # Non-admin target should never have 'settings'
                    target = database.get_profile(profile_id)
                    if target and not target.get('is_admin'):
                        ap = [p for p in ap if p != 'settings']
                    # If current home_page not in new allowed list, reset it
                    current_hp = kwargs.get('home_page') or (target.get('home_page') if target else None)
                    if current_hp and current_hp not in ap:
                        kwargs['home_page'] = ap[0] if ap else None
                kwargs['allowed_pages'] = ap
            if 'can_download' in data:
                kwargs['can_download'] = int(bool(data['can_download']))
            if 'allowed_sides' in data:
                # music | video | both, never nothing — invalid values reset to
                # NULL (the shipped music-only default for non-admins). Stored
                # values on ADMIN profiles are inert: the read side always
                # resolves admins to 'both'.
                sides = data['allowed_sides']
                kwargs['allowed_sides'] = sides if sides in ('music', 'video', 'both') else None
            controls, control_error = _admin_controls(data)
            if control_error:
                return jsonify({'success': False, 'error': control_error}), 400
            kwargs.update(controls)
            if 'disabled' in data:
                # turn a profile off without deleting it. never the owner or
                # yourself: that would lock the install or you out
                if int(profile_id) == 1 or int(profile_id) == int(current_pid):
                    return jsonify({'success': False, 'error': _t('errors.cannotTurnOffProfile', "You can't turn this profile off")}), 400
                kwargs['disabled'] = 1 if data['disabled'] else 0

        # own library (#1199): admin only, never on the admin profile itself
        library_result = None
        if current['is_admin'] and ('library_mode' in data or 'library_root' in data):
            if int(profile_id) == 1:
                return jsonify({'success': False, 'error': _t('errors.adminProfileSharedLibrary', 'The admin profile is the shared library')}), 400
            mode = 'own' if data.get('library_mode') == 'own' else 'shared'
            root = str(data.get('library_root') or '').strip()
            if mode == 'own':
                existing_lib = database.get_profile_library(profile_id)
                is_already_own = (existing_lib.get('mode') == 'own' and
                                  str(existing_lib.get('root') or '').strip() == root)
                reason = _own_library_unsupported_reason()
                if reason and not is_already_own:
                    return jsonify({'success': False, 'error': _t('errors.keepOnSharedLibrary', '{{reason}} Keep this profile on the shared library.', reason=reason)}), 400
                if not root:
                    return jsonify({'success': False, 'error': _t('errors.ownLibraryNeedsFolder', 'An own library needs an output folder')}), 400
                if (not reason and not is_already_own
                        and config_manager.get_active_media_server() == 'navidrome'
                        and not _navidrome_shared_folder_id()):
                    # with no folder picked the shared scan reads every
                    # navidrome library, theirs included (#2031)
                    return jsonify({'success': False, 'error': _t('errors.pickSharedLibraryFolder', "Pick the shared library's music folder in Settings > Media server first, so the shared scan leaves their Navidrome library out")}), 400
                shared_root = str(config_manager.get('soulseek.transfer_path', '') or '').strip().rstrip('/\\')
                if shared_root and root.rstrip('/\\') == shared_root:
                    return jsonify({'success': False, 'error': _t('errors.sharedLibraryFolder', 'That is the shared library folder; pick a different one')}), 400
                problem = _own_library_root_problem(root)
                if problem:
                    return jsonify({'success': False, 'error': problem}), 400
                problem = _own_library_root_overlap(root, shared_root, database, profile_id)
                if problem:
                    return jsonify({'success': False, 'error': problem}), 400
            library_result = database.set_profile_library(profile_id, mode, root or None)
            from core.library_scope import library_config_changed
            library_config_changed()
            try:
                from core.imports.paths import reset_own_library_fallback_notifications
                reset_own_library_fallback_notifications()
            except Exception:  # noqa: S110 — resetting notification state is best-effort
                pass

        success = database.update_profile(profile_id, **kwargs) if kwargs else True
        if library_result is False:
            return jsonify({'success': False, 'error': _t('errors.failedSaveLibrarySetting', 'Failed to save the library setting')}), 500
        if success and kwargs.get('disabled'):
            # turning it off signs it out everywhere now, not at its next pick
            database.bump_profile_session_epoch(profile_id)
            from core.security.session_epoch import forget
            forget(profile_id)
        if success and 'disabled' in kwargs:
            _audit('profile_disabled' if kwargs['disabled'] else 'profile_enabled', profile_id,
                   (database.get_profile(profile_id) or {}).get('name'))
            kwargs.pop('disabled')
        if success and (kwargs or library_result is not None):
            changed = sorted(set(kwargs) | ({'library'} if library_result is not None else set()))
            if 'is_admin' in kwargs:
                _audit('admin_granted' if kwargs['is_admin'] else 'admin_revoked', profile_id,
                       (database.get_profile(profile_id) or {}).get('name'))
            if int(profile_id) != int(current_pid) or set(changed) - {'name', 'avatar_color', 'avatar_url', 'home_page'}:
                _audit('profile_updated', profile_id, (database.get_profile(profile_id) or {}).get('name'),
                       ', '.join(changed))
        return jsonify({'success': success})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles/<int:profile_id>', methods=['DELETE'])
@admin_only
@recent_auth
def delete_profile(profile_id):
    """Delete a profile (admin only, can't delete self)"""
    try:
        database = get_database()
        current_pid = get_current_profile_id()
        current = database.get_profile(current_pid)

        if not current or not current['is_admin']:
            return jsonify({'success': False, 'error': _t('errors.adminOnly', 'Admin only')}), 403
        if current_pid == profile_id:
            return jsonify({'success': False, 'error': _t('errors.cannotDeleteOwn', 'Cannot delete your own profile')}), 400

        target = database.get_profile(profile_id)
        if not target:
            return jsonify({'success': False, 'error': _t('errors.profileNotFound', 'Profile not found')}), 404
        if target.get('is_guest'):
            return jsonify({'success': False, 'error': 'guest_kept',
                            'message': _t('errors.guestNotDeleted', "The Guest profile can be turned off, not deleted.")}), 409

        success = database.delete_profile(profile_id)
        if success:
            from api.profiles import (
                _sweep_games_profile_data,
                _sweep_player_profile_data,
                _sweep_video_profile_data,
            )
            _sweep_video_profile_data(profile_id)
            _sweep_player_profile_data(profile_id)
            _sweep_games_profile_data(profile_id)
            try:
                from core import ui_features
                ui_features.clear(database, profile_id)
            except Exception as e:  # noqa: BLE001 - a leftover pref is harmless
                logger.debug("features clear for %s failed: %s", profile_id, e)
            # the last profile using a side going can turn it off (#2783)
            _sides_changed()
            # and their own sidebar weather (#2163)
            from api.sidebar_weather import forget_profile as _forget_weather
            _forget_weather(database, profile_id)
            _audit('profile_deleted', profile_id, target.get('name'))
            # its folder is no library any more (#1199)
            from core.library_scope import library_config_changed
            library_config_changed()
        return jsonify({'success': success})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

def check_profile_pick(database, profile, *, pin, password, ip, now,
                       is_new_sign_in: bool, always_ask_pin: bool = False):
    """the checks a profile pick goes through, shared by the picker below and
    a paired device picking its profile (api/devices.py), so both ask for the
    same password or pin and count wrong tries against the same limiters.

    ``is_new_sign_in``: the caller isn't already this profile (a password
    sign-in in login mode). ``always_ask_pin``: a pinned profile needs its
    pin even when it is the only profile (a device far away, not someone at
    this browser). returns (error response or None, pin_checked)."""
    profile_id = int(profile['id'])
    if profile.get('disabled') and not profile.get('is_admin'):
        return (jsonify({'success': False, 'error': _t('errors.profileDisabled', 'This profile is turned off'), 'disabled': True}), 403), False
    if profile.get('is_guest'):
        # no pin or password, ever: turning it on is the admin's yes
        return None, False
    if _require_login_enabled() and is_new_sign_in:
        # switching to another profile is a password sign-in, which
        # oidc-only closes (#1839)
        from core.security.oidc_only import refuse_unless_open
        closed = refuse_unless_open(config_manager)
        if closed:
            return closed, False
        _locked, _retry_after = _login_limiter.is_locked(ip, profile['name'], now)
        if _locked:
            return (jsonify({'success': False, 'error': _t('errors.tooManyAttemptsHyphen', 'Too many attempts - please wait and try again')}),
                    429, {'Retry-After': str(_retry_after)}), False
        if not password:
            return (jsonify({'success': False, 'error': _t('password.required', 'Password required'),
                             'password_required': True}), 401), False
        if not database.verify_profile_password(profile_id, password):
            _login_limiter.record_failure(ip, profile['name'], now)
            return (jsonify({'success': False, 'error': _t('password.invalid', 'Invalid password')}), 401), False
        _login_limiter.record_success(ip, profile['name'])
        return None, False
    # the pin guards switching, so it's only asked for when there is
    # someone to switch between. a pin that IS sent always gets
    # checked though: a right admin pin also opens the launch lock.
    if always_ask_pin:
        must_check = bool(profile['has_pin'])
    else:
        must_check = len(database.get_all_profiles()) > 1 and profile['has_pin']
    if must_check and not pin:
        return (jsonify({'success': False, 'error': _t('pin.required', 'PIN required'), 'pin_required': True}), 401), False
    if pin and profile['has_pin']:
        _pin_key = f"pin:{profile_id}"
        _locked, _retry_after = _launch_pin_limiter.is_locked(ip, _pin_key, now)
        if _locked:
            return (jsonify({'success': False, 'error': _t('errors.tooManyAttempts', 'Too many attempts — please wait and try again')}),
                    429, {'Retry-After': str(_retry_after)}), False
        if not database.verify_profile_pin(profile_id, pin):
            _launch_pin_limiter.record_failure(ip, _pin_key, now)
            return (jsonify({'success': False, 'error': _t('pin.invalid', 'Invalid PIN')}), 401), False
        _launch_pin_limiter.record_success(ip, _pin_key)
        return None, True
    return None, False


@bp.route('/api/profiles/select', methods=['POST'])
@public
def select_profile():
    """Select a profile (validates PIN if set)"""
    try:
        data = request.json or {}
        try:
            profile_id = int(data.get('profile_id', 0))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': _t('errors.invalidProfileId', 'Invalid profile_id')}), 400
        pin = data.get('pin', '')
        password = data.get('password', '')

        if not profile_id:
            return jsonify({'success': False, 'error': _t('errors.profileIdRequired', 'profile_id required')}), 400

        database = get_database()
        profile = database.get_profile(profile_id)
        if not profile:
            return jsonify({'success': False, 'error': _t('errors.profileNotFound', 'Profile not found')}), 404

        refused, pin_checked = check_profile_pick(
            database, profile, pin=pin, password=password,
            ip=request.remote_addr or 'unknown', now=time.time(),
            is_new_sign_in=session.get('profile_id') != profile_id)
        if refused is not None:
            return refused

        session['profile_id'] = profile_id
        # the epoch this sign-in counts under ("sign out everywhere" moves it)
        session['profile_epoch'] = profile.get('session_epoch', 0)
        if session.get('device_owner') != profile_id or not session.get('device_id'):
            from core.security.devices import start_device
            start_device(session, database.add_profile_device, profile_id, request.headers.get('User-Agent', ''),
                         request.remote_addr or '', revoke_row=database.revoke_profile_device)
            session['device_owner'] = profile_id
        # If the admin PIN was just validated, also mark launch PIN as
        # verified so the subsequent page reload doesn't ask again. only a pin
        # that was actually checked counts: this used to fire for ANY pin on a
        # single-profile install, where the check above is skipped. A
        # non-admin profile PIN must not unlock the admin launch lock.
        if pin_checked and profile_id == 1:
            session['launch_pin_verified'] = True
        return jsonify({'success': True, 'profile': profile})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles/current', methods=['GET'])
@public
def get_current_profile():
    """Get the currently selected profile from session"""
    try:
        # Login mode: when on and the session isn't authenticated, tell the
        # frontend to show the sign-in screen (this is checked before profile
        # selection, since there's no profile until you log in).
        if _require_login_enabled() and not session.get('login_authenticated', False):
            return jsonify({'success': False, 'login_required': True}), 200

        pid = session.get('profile_id')
        if not pid:
            if _require_login_enabled():
                for _k in ('profile_id', 'profile_epoch', 'device_id', 'device_owner', 'login_authenticated', 'launch_pin_verified'):
                    session.pop(_k, None)
                return jsonify({'success': False, 'login_required': True}), 200
            return jsonify({'success': False, 'error': _t('errors.noProfileSelected', 'No profile selected')}), 200

        database = get_database()
        profile = database.get_profile(pid)
        if not profile:
            for _k in ('profile_id', 'profile_epoch', 'device_id', 'device_owner', 'login_authenticated', 'launch_pin_verified'):
                session.pop(_k, None)
            if _require_login_enabled():
                return jsonify({'success': False, 'login_required': True}), 200
            return jsonify({'success': False, 'error': _t('errors.profileNotFound', 'Profile not found')}), 200

        if profile.get('disabled') and not profile.get('is_admin'):
            for _k in ('profile_id', 'profile_epoch', 'device_id', 'device_owner', 'login_authenticated', 'launch_pin_verified'):
                session.pop(_k, None)
            if _require_login_enabled():
                return jsonify({'success': False, 'login_required': True}), 200
            return jsonify({'success': False, 'error': _t('errors.profileDisabled', 'This profile is turned off'), 'disabled': True}), 403

        # Check if launch PIN is required
        require_pin = config_manager.get('security.require_pin_on_launch', False) if config_manager else False
        # #832: READ (don't pop) the verified flag — the server-side gate
        # (_enforce_launch_pin) relies on it persisting for the whole session,
        # so verified requests keep passing. Verification now lasts the session
        # (until logout / cookie expiry) instead of one page load — which is
        # both what an enforced gate requires and the correct security model.
        pin_verified = session.get('launch_pin_verified', False)

        return jsonify({
            'success': True,
            'profile': profile,
            'launch_pin_required': bool(require_pin) and not pin_verified,
            'login_mode': _require_login_enabled(),
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/current/theme', methods=['PUT'])
@self_only
def set_current_profile_theme():
    """Save the active profile's theme preference ('system'|'dark'|'light'|'dim'|'oled')."""
    try:
        pid = get_current_profile_id()
        if not pid:
            return jsonify({'success': False, 'error': _t('errors.noProfileSelected', 'No profile selected')}), 401
        data = request.get_json(silent=True) or {}
        theme = str(data.get('theme') or '').strip().lower()
        if theme not in (
            'system', 'dark', 'light', 'dim', 'oled',
            'nord', 'catppuccin', 'forest', 'high-contrast',
            'paper', 'brutalist', 'aero', 'retro',
            'synthwave', 'terminal', 'amber', 'gameboy',
        ):
            return jsonify({'success': False, 'error': _t('errors.invalidTheme', 'Invalid theme')}), 400
        database = get_database()
        ok = database.update_profile(int(pid), theme=theme)
        if not ok:
            return jsonify({'success': False, 'error': _t('errors.profileNotFound', 'Profile not found')}), 404
        return jsonify({'success': True, 'theme': theme})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def _forget_ended_profile() -> bool:
    """take a profile that was signed out elsewhere ("sign out everywhere", a
    new password) out of this session. the next request would end the whole
    session, and the pin just typed with it, and ask for it a second time.
    says whether there was one."""
    pid = session.get('profile_id')
    if pid is None:
        return False
    from core.security.devices import device_is_live
    from core.security.session_epoch import session_is_current
    database = get_database()
    if (session_is_current(pid, session.get('profile_epoch', 0),
                           lambda p: (database.get_profile(p) or {}).get('session_epoch', 0))
            and device_is_live(session.get('device_id'), database.get_profile_device)):
        return False
    for _k in ('profile_id', 'profile_epoch', 'device_id', 'device_owner', 'login_authenticated'):
        session.pop(_k, None)
    return True


@bp.route('/api/profiles/verify-launch-pin', methods=['POST'])
@public
def verify_launch_pin():
    """Verify PIN for launch lock screen"""
    try:
        # Brute-force guard: only a flood of WRONG PINs from one IP trips this; a
        # correct entry clears it instantly, so normal use is never affected.
        _ip = request.remote_addr or 'unknown'
        _now = time.time()
        _locked, _retry_after = _launch_pin_limiter.is_locked(_ip, "pin:1", _now)
        if _locked:
            return (jsonify({'success': False, 'error': _t('errors.tooManyAttempts', 'Too many attempts — please wait and try again')}),
                    429, {'Retry-After': str(_retry_after)})

        data = request.json or {}
        pin = data.get('pin', '')
        if not pin:
            return jsonify({'success': False, 'error': _t('pin.required', 'PIN required')}), 401

        database = get_database()
        # Validate against admin profile (ID 1)
        if not database.verify_profile_pin(1, pin):
            _launch_pin_limiter.record_failure(_ip, "pin:1", _now)
            return jsonify({'success': False, 'error': _t('pin.invalid', 'Invalid PIN')}), 401

        _launch_pin_limiter.record_success(_ip, "pin:1")
        ended = _forget_ended_profile()
        session['launch_pin_verified'] = True
        # profile_required: the page picks a profile again before it starts
        return jsonify({'success': True, 'profile_required': ended})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/<int:profile_id>/set-recovery', methods=['POST'])
@own_or_admin
@recent_auth
def set_profile_recovery_endpoint(profile_id):
    """Set or clear a profile's recovery question + answer (admin, or self)."""
    try:
        database = get_database()
        current_pid = get_current_profile_id()
        current = database.get_profile(current_pid)
        if not current or not may_manage_profile(current_pid, current['is_admin'], profile_id):
            return jsonify({'success': False, 'error': _t('errors.unauthorized', 'Unauthorized')}), 403
        data = request.json or {}
        ok = database.set_profile_recovery(profile_id, data.get('question', ''), data.get('answer', ''))
        return jsonify({'success': bool(ok), 'has_recovery': database.profile_has_recovery(profile_id)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/reset-pin-via-credential', methods=['POST'])
@public
def reset_pin_via_credential():
    """Reset admin PIN by verifying a known API credential"""
    try:
        # this clears a pin and can open the launch lock, so it gets the same
        # brute-force budget as typing the pin itself
        _ip = request.remote_addr or 'unknown'
        _now = time.time()
        _locked, _retry_after = _launch_pin_limiter.is_locked(_ip, "credential-reset", _now)
        if _locked:
            return (jsonify({'success': False, 'error': _t('errors.tooManyAttempts', 'Too many attempts — please wait and try again')}),
                    429, {'Retry-After': str(_retry_after)})

        data = request.json or {}
        credential = (data.get('credential') or '').strip()
        if not credential or len(credential) < 4:
            return jsonify({'success': False, 'error': _t('pin.enterCredential', 'Enter a valid credential')}), 400

        # Check credential against all stored API secrets/tokens
        checks = [
            ('Spotify Client Secret',  config_manager.get('spotify.client_secret', '')),
            ('Tidal Client Secret',    config_manager.get('tidal.client_secret', '')),
            ('Plex Token',             config_manager.get('plex.token', '')),
            ('Jellyfin API Key',       config_manager.get('jellyfin.api_key', '')),
            ('Navidrome Password',     config_manager.get('navidrome.password', '')),
            ('ListenBrainz Token',     config_manager.get('listenbrainz.token', '')),
            ('AcoustID API Key',       config_manager.get('acoustid.api_key', '')),
            ('AcoustID User Key',      config_manager.get('acoustid.user_key', '')),
            ('Last.fm API Secret',     config_manager.get('lastfm.api_secret', '')),
            ('Genius Access Token',    config_manager.get('genius.access_token', '')),
        ]

        import hmac
        matched = False
        for _name, stored in checks:
            if stored and hmac.compare_digest(credential.encode('utf-8'), str(stored).encode('utf-8')):
                matched = True
                break

        if not matched:
            _launch_pin_limiter.record_failure(_ip, "credential-reset", _now)
            return jsonify({'success': False, 'error': _t('pin.credentialMismatch', 'Credential does not match any configured service')}), 401
        _launch_pin_limiter.record_success(_ip, "credential-reset")

        # Credential verified — clear the pin. a member's forgotten pin is the
        # admin's to reset from Manage Profiles; a service credential only
        # proves you run the install, so it's only good for the admin's own.
        database = get_database()
        try:
            target_profile = int(data.get('profile_id', 1))
        except (TypeError, ValueError):
            target_profile = 1
        if target_profile != 1:
            return jsonify({'success': False, 'error': _t('pin.askAdminReset', 'Ask an admin to reset this PIN')}), 403
        database.update_profile(target_profile, pin_hash=None)
        # If clearing admin PIN, also disable launch lock
        if target_profile == 1:
            config_manager.set('security.require_pin_on_launch', False)
        if target_profile == 1:
            session['launch_pin_verified'] = True

        return jsonify({'success': True, 'message': _t('pin.cleared', 'PIN cleared. You can set a new PIN in Settings.')})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles/logout', methods=['POST'])
@public
def logout_profile():
    """Clear session — back to profile picker. drops the login and launch-pin
    flags too: popping only the profile left an authenticated session with no
    profile, which resolved to the admin."""
    _end_device()
    session.pop('profile_id', None)
    session.pop('profile_epoch', None)
    session.pop('device_id', None)
    session.pop('device_owner', None)
    session.pop('login_authenticated', None)
    session.pop('launch_pin_verified', None)
    return jsonify({'success': True})

@bp.route('/api/profiles/<int:profile_id>/set-pin', methods=['POST'])
@own_or_admin
@recent_auth
def set_profile_pin(profile_id):
    """Set or change PIN for a profile (admin or self)"""
    try:
        database = get_database()
        current_pid = get_current_profile_id()
        current = database.get_profile(current_pid)

        if not current or not may_manage_profile(current_pid, current['is_admin'], profile_id):
            return jsonify({'success': False, 'error': _t('errors.unauthorized', 'Unauthorized')}), 403
        from core.guest import is_guest as _is_guest
        if _is_guest(profile_id, database):
            return jsonify({'success': False, 'error': 'guest_no_pin',
                            'message': _t('pin.guestNoPin', "The Guest profile never has a PIN.")}), 409

        data = request.json or {}
        pin = data.get('pin', '')

        if pin:
            from werkzeug.security import generate_password_hash
            pin_hash = generate_password_hash(pin, method='pbkdf2:sha256')
        else:
            pin_hash = None  # Remove PIN

        from core.security import step_up
        had_proof = step_up.needs_proof(database, current)
        success = database.update_profile(profile_id, pin_hash=pin_hash)
        if success and pin_hash and int(profile_id) == int(current_pid) and not had_proof:
            # the first pin on your own profile: you just made the proof, so it
            # counts as one (the setup wizard turns on sign-in right after)
            step_up.mark(session, int(profile_id))
        if success and int(profile_id) != int(current_pid):
            _audit('pin_reset' if pin_hash else 'pin_removed', profile_id,
                   (database.get_profile(profile_id) or {}).get('name'))
        # the launch lock checks the admin's pin, and a profile with no pin
        # accepts any pin. clearing it with the lock still on left a lock
        # that anything opened, so the lock goes with it.
        if success and pin_hash is None and int(profile_id) == 1:
            config_manager.set('security.require_pin_on_launch', False)
        return jsonify({'success': success})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/<int:profile_id>/set-password', methods=['POST'])
@own_or_admin
@recent_auth
def set_profile_password_endpoint(profile_id):
    """Set or clear a profile's LOGIN password (admin, or the profile itself).
    Distinct from the quick-switch PIN."""
    try:
        database = get_database()
        current_pid = get_current_profile_id()
        current = database.get_profile(current_pid)
        if not current or not may_manage_profile(current_pid, current['is_admin'], profile_id):
            return jsonify({'success': False, 'error': _t('errors.unauthorized', 'Unauthorized')}), 403
        from core.guest import is_guest as _is_guest
        if _is_guest(profile_id, database):
            return jsonify({'success': False, 'error': 'guest_no_password',
                            'message': _t('password.guestNoPassword', "The Guest profile never has a password.")}), 409
        data = request.json or {}
        password = data.get('password', '')
        # No-gaps: clearing a password while login mode is on would lock that
        # profile out unless it has another way in (a plex or oidc link whose
        # sign-in is on). the admin's never comes off: it's the way back in
        # when the oidc-only override is set (#1839).
        from core.security import oidc_only
        from core.security.login_provisioning import SignInWays, removing_password_strands
        if not (password or '').strip() and removing_password_strands(
                _require_login_enabled(), profile_id=profile_id,
                methods=database.profile_sign_in_methods(profile_id),
                ways=SignInWays.from_config(config_manager, oidc_only=oidc_only.is_on(config_manager))):
            return jsonify({'success': False,
                            'error': _t('password.cannotRemoveLoginMode', "Can't remove this password while login mode is on — that profile couldn't sign in.")}), 400
        from core.security import step_up
        had_proof = step_up.needs_proof(database, current)
        ok = database.set_profile_password(profile_id, password)
        if ok and password and int(profile_id) == int(current_pid) and not had_proof:
            # the first password on your own profile counts as proof (see set-pin)
            step_up.mark(session, int(profile_id))
        if ok:
            # a new password signs out every other browser on that profile;
            # the one that changed it (if it's the profile's own) stays in
            epoch = database.bump_profile_session_epoch(
                profile_id,
                keep_device_id=session.get('device_id') if int(profile_id) == int(current_pid) else None)
            from core.security.session_epoch import forget
            forget(profile_id)
            if int(profile_id) == int(current_pid) and epoch is not None:
                session['profile_epoch'] = epoch
            if int(profile_id) != int(current_pid):
                _audit('password_set', profile_id, (database.get_profile(profile_id) or {}).get('name'))
        has = database.profile_password_state(profile_id)
        if ok and bool(password) and has is not True:
            # the write said yes and the row says otherwise (or couldn't be
            # read): say so here, not one step later as "set a password
            # first" (#2607)
            return jsonify({'success': False, 'has_password': bool(has),
                            'error': _t('password.didNotSave', "The password didn't save. Try again in a moment.")}), 503
        return jsonify({'success': bool(ok), 'has_password': bool(has)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles/me/listenbrainz', methods=['GET'])
@self_only
def get_profile_listenbrainz():
    """Get current profile's ListenBrainz connection status"""
    try:
        profile_id = get_current_profile_id()
        token, base_url, username, source = _get_lb_credentials_for_profile(profile_id)
        connected = bool(token)
        return jsonify({
            'success': True,
            'connected': connected,
            'username': username if connected else None,
            'base_url': base_url or '',
            'source': source
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles/me/listenbrainz', methods=['POST'])
@requires("account.connect")
def save_profile_listenbrainz():
    """Save ListenBrainz credentials for current profile"""
    try:
        data = request.json or {}
        token = data.get('token', '').strip()
        base_url = data.get('base_url', '').strip()

        if not token:
            return jsonify({'success': False, 'error': 'Token is required'}), 400

        # Validate token first
        valid, result = _validate_lb_token(token, base_url)
        if not valid:
            return jsonify({'success': False, 'error': result}), 400

        username = result
        profile_id = get_current_profile_id()
        db = get_database()
        previous_username = (db.get_profile_listenbrainz(profile_id) or {}).get('username') or ''
        success = db.set_profile_listenbrainz(profile_id, token, base_url, username)

        if success:
            _listening_import_connected(profile_id, previous_username, username)
            return jsonify({'success': True, 'username': username})
        return jsonify({'success': False, 'error': 'Failed to save credentials'}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles/me/listenbrainz', methods=['DELETE'])
@self_only
def delete_profile_listenbrainz():
    """Clear ListenBrainz credentials for current profile"""
    try:
        profile_id = get_current_profile_id()
        db = get_database()
        db.clear_profile_listenbrainz(profile_id)
        _listening_import_disconnected(profile_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

# --- Per-Profile Last.fm (#1293) ---
# just a username. scrobbles are public, the app's api key reads them, so
# there's no login and nothing secret to store.

def _check_lastfm_user(username):
    """(ok, canonical name or error). reads one page of their scrobbles, which
    proves the name exists AND that their listening isn't hidden."""
    api_key = config_manager.get('lastfm.api_key', '')
    if not api_key:
        return False, "Last.fm isn't set up on this server yet, ask the admin to add an API key in Settings."
    from core.lastfm_client import LASTFM_IMPORT_REJECTED_MESSAGE, LastFMClient, LastFMKeyRejected
    try:
        data = LastFMClient(api_key=api_key).get_user_recent_tracks(username, limit=1)
    except LastFMKeyRejected:
        # pro only from 1 december 2026. nothing here can stand in for a
        # last.fm import, so say so plainly and point at listenbrainz
        return False, LASTFM_IMPORT_REJECTED_MESSAGE
    except Exception as e:
        return False, f"Couldn't reach Last.fm: {e}"
    recent = (data or {}).get('recenttracks')
    if not isinstance(recent, dict):
        return False, "Couldn't read that Last.fm user's scrobbles. Check the name, and that recent listening isn't hidden."
    return True, (recent.get('@attr') or {}).get('user') or username


@bp.route('/api/profiles/me/lastfm', methods=['GET'])
@self_only
def get_profile_lastfm():
    try:
        connected, username = _profile_lastfm_connection(get_current_profile_id())
        return jsonify({'success': True, 'connected': connected, 'username': username})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/lastfm', methods=['POST'])
@requires("account.connect")
def save_profile_lastfm():
    try:
        data = request.json or {}
        username = str(data.get('username') or data.get('token') or '').strip()
        if not username:
            return jsonify({'success': False, 'error': 'Last.fm username is required'}), 400
        profile_id = get_current_profile_id()
        if not profile_id or profile_id == 1:
            return jsonify({'success': False, 'error': 'The admin account is managed in Settings'}), 400
        ok, result = _check_lastfm_user(username)
        if not ok:
            return jsonify({'success': False, 'error': result}), 400
        db = get_database()
        previous = (db.get_profile_lastfm(profile_id) or {}).get('username') or ''
        if not db.set_profile_lastfm(profile_id, result):
            return jsonify({'success': False, 'error': 'Failed to save'}), 500
        _listening_import_connected(profile_id, previous, result, 'lastfm')
        return jsonify({'success': True, 'username': result})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/lastfm', methods=['DELETE'])
@self_only
def delete_profile_lastfm():
    try:
        profile_id = get_current_profile_id()
        if profile_id and profile_id != 1:
            _disconnect_profile_lastfm(profile_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# --- Per-profile scrobbling (Phonk_Ben_67) ---
# a profile's own plays to its own accounts. listenbrainz reuses the token the
# profile saved for its history; last.fm needs signing in, since writing
# scrobbles takes a session where reading them only took a username. the
# admin's scrobbling stays in Settings.

_LASTFM_SCROBBLE_STATE_SECONDS = 15 * 60
_lastfm_scrobble_states = {}  # state -> (profile id, expires at)
_lastfm_scrobble_states_lock = threading.Lock()


def _scrobbling_payload(pid):
    db = get_database()
    out = db.get_profile_scrobbling(pid)
    out['lastfm']['available'] = bool(config_manager.get('lastfm.api_key', '')
                                      and config_manager.get('lastfm.api_secret', ''))
    out['listenbrainz']['available'] = bool((db.get_profile_listenbrainz(pid) or {}).get('token'))
    return out


@bp.route('/api/profiles/me/scrobbling', methods=['GET'])
@self_only
def get_my_scrobbling():
    try:
        pid = get_current_profile_id()
        if not pid or pid == 1:
            return jsonify({'success': True, 'managed_in_settings': True})
        return jsonify({'success': True, **_scrobbling_payload(pid)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def _listening_privacy_payload(pid):
    from core.listening_scope import listening_owners
    from core.personalized.listening_privacy import get_privacy
    db = get_database()
    out = get_privacy(db, pid)
    # asking only makes sense when there is someone to blend with
    try:
        conn = db._get_connection()
        try:
            others = conn.execute("SELECT COUNT(*) FROM profiles WHERE id != ?", (int(pid),)).fetchone()[0]
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - can't tell: don't ask
        others = 0
    out['own_pile'] = int(pid) in listening_owners(db)
    out['ask'] = bool(others) and not out['asked']
    return out


@bp.route('/api/profiles/me/listening-privacy', methods=['GET'])
@self_only
def get_my_listening_privacy():
    """share listening (blends) and the private session, for the caller only"""
    try:
        pid = get_current_profile_id()
        if not pid:
            return jsonify({'success': False, 'error': 'No profile'}), 400
        return jsonify({'success': True, **_listening_privacy_payload(pid)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/listening-privacy', methods=['POST'])
@self_only
def set_my_listening_privacy():
    """{share_listening: bool} / {share_plays: bool} / {private_session: bool} / {asked: true}.
    only the caller's own profile: nobody, an admin included, can say yes
    for someone else"""
    try:
        from core.personalized import listening_privacy as privacy
        pid = get_current_profile_id()
        if not pid:
            return jsonify({'success': False, 'error': 'No profile'}), 400
        body = request.get_json(silent=True) or {}
        db = get_database()
        if 'share_listening' in body:
            privacy.set_share_listening(db, pid, bool(body['share_listening']))
            # blends on everyone's shelf change with one person's answer
            try:
                from api.discover_routes import invalidate_discover_shelf_cache
                from core.player.discovery import forget_for_you
                invalidate_discover_shelf_cache('get_for_you_mixes')
                forget_for_you()
            except Exception as e:  # noqa: BLE001 - the cache runs out on its own
                logger.debug(f"for-you cache drop failed: {e}")
        elif body.get('asked'):
            privacy.mark_asked(db, pid)
        if 'share_plays' in body:
            privacy.set_share_plays(db, pid, bool(body['share_plays']))
        if 'private_session' in body:
            privacy.set_private_session(db, pid, bool(body['private_session']))
        return jsonify({'success': True, **_listening_privacy_payload(pid)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/listenbrainz/scrobble', methods=['POST'])
@self_only
def set_my_listenbrainz_scrobble():
    """turn scrobbling this profile's plays to its own listenbrainz on or off."""
    try:
        pid = get_current_profile_id()
        if not pid or pid == 1:
            return jsonify({'success': False, 'error': 'The admin account is managed in Settings'}), 400
        enabled = bool((request.json or {}).get('enabled'))
        if not get_database().set_profile_listenbrainz_scrobble(pid, enabled) and enabled:
            return jsonify({'success': False, 'error': 'Connect your ListenBrainz account first'}), 400
        return jsonify({'success': True, **_scrobbling_payload(pid)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/lastfm/scrobble/auth-url', methods=['GET'])
@requires("account.connect")
def my_lastfm_scrobble_auth_url():
    """where to send the browser to sign this profile into last.fm. the
    callback only accepts the state handed out here, for this profile."""
    try:
        pid = get_current_profile_id()
        if not pid or pid == 1:
            return jsonify({'success': False, 'error': 'The admin account is managed in Settings'}), 400
        api_key = config_manager.get('lastfm.api_key', '')
        if not api_key or not config_manager.get('lastfm.api_secret', ''):
            return jsonify({'success': False, 'error':
                            "Last.fm isn't set up on this server yet, ask the admin to add an API key and secret in Settings."}), 400
        import secrets
        from urllib.parse import quote
        state = secrets.token_urlsafe(24)
        now = time.time()
        with _lastfm_scrobble_states_lock:
            for key in [k for k, (_p, exp) in _lastfm_scrobble_states.items() if exp < now]:
                _lastfm_scrobble_states.pop(key, None)
            _lastfm_scrobble_states[state] = (int(pid), now + _LASTFM_SCROBBLE_STATE_SECONDS)
        callback = request.host_url.rstrip('/') + '/api/profiles/me/lastfm/scrobble/callback?state=' + state
        return jsonify({'success': True,
                        'url': f"https://www.last.fm/api/auth/?api_key={api_key}&cb={quote(callback, safe='')}"})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def _callback_page(title, body, ok):
    from html import escape
    color = '#1db954' if ok else '#e05252'
    return (f'<html><body style="background:#121212;color:#fff;font-family:sans-serif;'
            f'text-align:center;padding-top:100px;"><h2 style="color:{color}">{escape(title)}</h2>'
            f'<p>{escape(body)}</p>' + ('<script>setTimeout(()=>window.close(),3000);</script>' if ok else '')
            + '</body></html>')


@bp.route('/api/profiles/me/lastfm/scrobble/callback', methods=['GET'])
@requires("account.connect")
def my_lastfm_scrobble_callback():
    """last.fm sends the browser back here with a token. it becomes the
    profile's scrobbling session, only for the profile that asked."""
    try:
        state = request.args.get('state', '')
        with _lastfm_scrobble_states_lock:
            pending = _lastfm_scrobble_states.pop(state, None)
        pid = get_current_profile_id()
        if not pending or pending[1] < time.time() or pending[0] != pid:
            return _callback_page("Last.fm sign-in expired",
                                  "Start it again from My Accounts in SoulSync.", False), 400
        token = request.args.get('token')
        if not token:
            return _callback_page("Last.fm didn't sign you in", "No token came back from Last.fm.", False), 400
        from core.lastfm_client import LastFMClient
        session_data = LastFMClient(api_key=config_manager.get('lastfm.api_key', ''),
                                    api_secret=config_manager.get('lastfm.api_secret', '')).get_session(token)
        if not session_data:
            return _callback_page("Last.fm didn't sign you in",
                                  "Last.fm refused the sign-in. Try again from My Accounts.", False), 400
        if not get_database().set_profile_lastfm_session(pid, session_data['key'], session_data['name']):
            return _callback_page("Couldn't save the sign-in", "Try again from My Accounts.", False), 500
        who = session_data['name'] or 'your account'
        return _callback_page("Scrobbling to Last.fm",
                              f"Your plays now scrobble to {who}. You can close this window.", True)
    except Exception as e:
        return _callback_page("Something went wrong", str(e), False), 500


@bp.route('/api/profiles/me/lastfm/scrobble', methods=['DELETE'])
@self_only
def stop_my_lastfm_scrobble():
    try:
        pid = get_current_profile_id()
        if pid and pid != 1:
            get_database().set_profile_lastfm_session(pid, None)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/listenbrainz/test', methods=['POST'])
@requires("account.connect")
def test_profile_listenbrainz():
    """Test a ListenBrainz token without saving"""
    try:
        data = request.json or {}
        token = data.get('token', '').strip()
        base_url = data.get('base_url', '').strip()

        if not token:
            return jsonify({'success': False, 'error': 'Token is required'}), 400

        valid, result = _validate_lb_token(token, base_url)
        if valid:
            return jsonify({'success': True, 'username': result})
        return jsonify({'success': False, 'error': result})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

def _media_listening_sources(pid):
    """the media server whose plays are this profile's own (a linked plex or
    jellyfin user), so the listening card says where its listening comes from."""
    try:
        from core.listening_scope import media_account_owners
        server = config_manager.get_active_media_server()
        if server in ('plex', 'jellyfin') and int(pid) in media_account_owners(get_database(), server).values():
            return [server]
    except Exception as e:  # noqa: BLE001 - the card just names fewer sources
        logger.debug("media listening source lookup failed: %s", e)
    return []


@bp.route('/api/profiles/me/connections', methods=['GET'])
@self_only
def get_my_connections():
    """Per-profile playlist-service connection status for the My Accounts modal.
    Readable by any profile; reports only this profile's own connections."""
    try:
        pid = get_current_profile_id()
        sp_connected, sp_account = _profile_spotify_connection(pid)
        td_connected, td_account = _profile_tidal_connection(pid)
        lb_connected, lb_account = _profile_listenbrainz_connection(pid)
        fm_connected, fm_account = _profile_lastfm_connection(pid)
        return jsonify({
            'success': True,
            'is_admin': is_admin_request(),
            # whose listening this profile's stats read (#1293), for the card
            # at the top of My Account
            'listening': {
                'scope': get_database().listening_history_scope(pid),
                'sources': [s for s, on in (('listenbrainz', lb_connected), ('lastfm', fm_connected)) if on]
                + _media_listening_sources(pid),
            },
            'connections': {
                'spotify': {'connected': sp_connected, 'account': sp_account},
                'tidal': {'connected': td_connected, 'account': td_account},
                'listenbrainz': {'connected': lb_connected, 'account': lb_account},
                'lastfm': {'connected': fm_connected, 'account': fm_account},
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/connections/<service>/disconnect', methods=['POST'])
@self_only
def disconnect_my_connection(service):
    """Disconnect the current profile's OWN account for a service (clears its
    per-profile tokens + cached client). The global/admin auth is untouched."""
    try:
        pid = get_current_profile_id()
        fn = _PROFILE_DISCONNECTORS.get(service)
        if not fn:
            return jsonify({'success': False, 'error': f'Unsupported service: {service}'}), 400
        if pid == 1:
            return jsonify({'success': False, 'error': 'The admin account is managed in Settings'}), 400
        fn(pid)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/spotify', methods=['GET'])
@self_only
def get_profile_spotify_creds():
    """Get current profile's Spotify credentials (if set)"""
    try:
        profile_id = get_current_profile_id()
        db = get_database()
        creds = db.get_profile_spotify(profile_id)
        return jsonify({
            'success': True,
            'has_credentials': bool(creds),
            'client_id': creds.get('client_id', '') if creds else '',
            'redirect_uri': creds.get('redirect_uri', '') if creds else '',
            # Never return client_secret or tokens to frontend
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles/me/spotify', methods=['POST'])
@requires("account.connect")
def save_profile_spotify_creds():
    """Save Spotify API credentials for current profile"""
    try:
        data = request.json or {}
        client_id = data.get('client_id', '').strip()
        client_secret = data.get('client_secret', '').strip()
        redirect_uri = data.get('redirect_uri', '').strip()

        if not client_id or not client_secret:
            return jsonify({'success': False, 'error': 'Client ID and Secret are required'}), 400

        profile_id = get_current_profile_id()
        db = get_database()
        success = db.set_profile_spotify(profile_id, client_id, client_secret, redirect_uri)

        if success:
            metadata_registry.clear_cached_profile_spotify_client(profile_id)
            return jsonify({'success': True})
        return jsonify({'success': False, 'error': 'Failed to save credentials'}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles/me/spotify', methods=['DELETE'])
@self_only
def delete_profile_spotify_creds():
    """Clear Spotify credentials for current profile (revert to global)"""
    try:
        profile_id = get_current_profile_id()
        db = get_database()
        with db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE profiles
                SET spotify_client_id = NULL, spotify_client_secret = NULL,
                    spotify_redirect_uri = NULL, spotify_access_token = NULL,
                    spotify_refresh_token = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (profile_id,))
            conn.commit()
        metadata_registry.clear_cached_profile_spotify_client(profile_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

# --- what this profile chose to see (#1909) ---

FEATURES_LOCKED_MESSAGE = "An admin set what this profile shows. Ask them if you want something changed."


def _features_off_from(data):
    """the off list a features save asks for: {off}, {preset} or {purposes}.
    (off, None), (None, None) when it names none, or (None, error)."""
    from core import ui_features
    if 'preset' in data:
        preset = data.get('preset')
        if preset not in ui_features.PRESETS:
            return None, 'Unknown preset'
        return ui_features.PRESETS[preset], None
    if 'purposes' in data:
        return ui_features.off_from_purposes(data.get('purposes') or []), None
    if isinstance(data.get('off'), list):
        return data['off'], None
    return None, None


def _sides_changed():
    """hiding or showing a part can turn a whole side off or on for the
    server (#2783): its workers stop or start now, not on the next reconcile"""
    try:
        from core import sides
        sides.changed()
    except Exception as e:  # noqa: BLE001 - the reconcile catches it within a minute
        logger.debug("sides not nudged: %s", e)


def _my_features(db, profile_id):
    """what this profile sees: its own choice, and what's off for everyone"""
    from core import sides, ui_features
    from core import ui_features_i18n
    body = {'success': True, **ui_features.profile_payload(db, profile_id)}
    # the sides off for the whole server (#2783): their sections leave the
    # player's nav for everyone, and the menu here (#2973)
    off = sides.off_sides()
    body['sides_off'] = off
    # (a profile that has only that side keeps its menu: the page says why)
    body['hidden_pages'] = ui_features.hidden_pages(
        body['off'] + [side for side in off if side in body['offered']])
    if 'music' in off:   # (#3051)
        body['hidden_pages'] += [p for p in ui_features.MUSIC_PAGES if p not in body['hidden_pages']]
    # the audio menu goes with music, unless podcasts or audiobooks are in it
    body['audio_menu'] = ui_features.audio_menu([*body['off'], *off], body['offered'])
    # install-wide, so only an admin sees or changes it
    if is_admin_request():
        body['background'] = ui_features.background_state(db, profile_id)
        body['music_only'] = ui_features.music_only_state(db, profile_id)
    else:
        # their own switch for it would do nothing
        gone = {*off, *(f['id'] for f in ui_features.FEATURES if f['group'] in off)}
        body['offered'] = [f for f in body['offered'] if f not in gone]
    return ui_features_i18n.localize_payload(body)


@bp.route('/api/profiles/me/features', methods=['GET'])
@self_only
def get_profile_features():
    """the hideable parts of soulsync, the presets, and what's off for me"""
    try:
        return jsonify(_my_features(get_database(), get_current_profile_id()))
    except Exception as e:
        logger.error("features read failed: %s", e)
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/features', methods=['POST'])
@self_only
def save_profile_features():
    """save what's off. takes {off: [...]}, {preset: 'simple'|'full'},
    {purposes: [...]} (the setup answer) or {reset: true}. a profile an
    admin locked can't change its own (#2157)."""
    from core import ui_features
    try:
        data = request.json or {}
        profile_id = get_current_profile_id()
        if profile_id is None:
            return jsonify({'success': False, 'error': 'Pick a profile first.'}), 400
        db = get_database()
        if ui_features.is_locked(db, profile_id):
            return jsonify({'success': False, 'error': FEATURES_LOCKED_MESSAGE, 'locked': True}), 403
        if data.get('reset') is True:
            # only their own pick goes; what an admin set for them stays
            ui_features.reset_own(db, profile_id)
        else:
            off, error = _features_off_from(data)
            if error or off is None:
                return jsonify({'success': False, 'error': error or 'Send off, preset, purposes or reset'}), 400
            ui_features.save_off(db, profile_id, off)
        _sides_changed()
        # hiding a part can make it hidden for everyone, the pause line in
        # the picker follows straight away
        return jsonify(_my_features(db, profile_id))
    except Exception as e:
        logger.error("features save failed: %s", e)
        return jsonify({'success': False, 'error': str(e)}), 500


def _features_target(profile_id):
    """(db, profile, None) when the caller may set this profile's features,
    or (None, None, response)."""
    if not is_admin_request():
        return None, None, (jsonify({'success': False, 'error': _t('errors.adminOnly', 'Admin only')}), 403)
    db = get_database()
    if not may_manage_profile(get_current_profile_id(), True, profile_id):
        return None, None, (jsonify({'success': False, 'error': _t('errors.unauthorized', 'Unauthorized')}), 403)
    target = db.get_profile(profile_id)
    if not target:
        return None, None, (jsonify({'success': False, 'error': _t('errors.profileNotFound', 'Profile not found')}), 404)
    return db, target, None


@bp.route('/api/profiles/<int:profile_id>/features', methods=['GET'])
@admin_only
def get_other_profile_features(profile_id):
    """what an admin sees when setting someone's features (#2157)"""
    from core import ui_features
    from core import ui_features_i18n
    db, _target, refused = _features_target(profile_id)
    if refused:
        return refused
    try:
        return jsonify(ui_features_i18n.localize_payload({'success': True, **ui_features.admin_payload(db, profile_id)}))
    except Exception as e:
        logger.error("features read for %s failed: %s", profile_id, e)
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/<int:profile_id>/features', methods=['POST'])
@admin_only
def set_other_profile_features(profile_id):
    """an admin sets what a profile shows and whether it's locked (#2157).
    takes {off} or {preset}, {locked}, or {reset: true} (back to the default
    for new profiles). works on a locked profile, that's the point. the set
    and the lock both drop the member's old pick (#2164), so what the admin
    set is what they see."""
    from core import ui_features
    from core import ui_features_i18n
    db, target, refused = _features_target(profile_id)
    if refused:
        return refused
    try:
        data = request.json or {}
        off, error = _features_off_from(data)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        has_lock = 'locked' in data
        if has_lock and not ui_features.admin_sets(target):
            return jsonify({'success': False, 'error': "Admins can always change their own, there's nothing to lock."}), 400
        if data.get('reset') is not True and off is None and not has_lock:
            return jsonify({'success': False, 'error': 'Send off, preset, locked or reset'}), 400
        if data.get('reset') is True:
            ui_features.reset(db, profile_id)
        if off is not None:
            ui_features.save_admin_off(db, profile_id, off)
        if has_lock:
            ui_features.admin_lock(db, profile_id, bool(data.get('locked')))
        _sides_changed()
        _audit('features_changed', profile_id, target.get('name'))
        return jsonify(ui_features_i18n.localize_payload({'success': True, **ui_features.admin_payload(db, profile_id)}))
    except Exception as e:
        logger.error("features save for %s failed: %s", profile_id, e)
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/feature-defaults', methods=['GET'])
@admin_only
def get_feature_defaults():
    """what a new profile starts with (#2157). admin only."""
    from core import ui_features
    from core import ui_features_i18n
    if not is_admin_request():
        return jsonify({'success': False, 'error': _t('errors.adminOnly', 'Admin only')}), 403
    try:
        return jsonify(ui_features_i18n.localize_payload({'success': True, **ui_features.default_payload(get_database())}))
    except Exception as e:
        logger.error("feature defaults read failed: %s", e)
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/feature-defaults', methods=['POST'])
@admin_only
def set_feature_defaults():
    """{off} or {preset}, plus {locked}. every profile that never chose its
    own follows this, new ones included."""
    from core import ui_features
    from core import ui_features_i18n
    if not is_admin_request():
        return jsonify({'success': False, 'error': _t('errors.adminOnly', 'Admin only')}), 403
    try:
        data = request.json or {}
        db = get_database()
        off, error = _features_off_from(data)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        now = ui_features.load_default(db)
        ui_features.save_default(db, now['off'] if off is None else off,
                                 bool(data['locked']) if 'locked' in data else now['locked'])
        _sides_changed()
        _audit('feature_defaults_changed')
        return jsonify(ui_features_i18n.localize_payload({'success': True, **ui_features.default_payload(db)}))
    except Exception as e:
        logger.error("feature defaults save failed: %s", e)
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/features/background', methods=['POST'])
@admin_only
def set_feature_background():
    """pause a part's background jobs (#1909). admin only, install-wide. it
    only bites while every profile has the part hidden. {music_only: true}
    turns every side but music off, whoever uses it (#2973), and
    {side: 'games', on: false} just that one (#3051)."""
    from core import sides, ui_features
    if not is_admin_request():
        return jsonify({'success': False, 'error': _t('errors.adminOnly', 'Admin only')}), 403
    data = request.json or {}
    feature = data.get('feature')
    music_only = data.get('music_only')
    side, side_on = data.get('side'), data.get('on')
    if side is not None:
        if side not in sides.SIDES or not isinstance(side_on, bool):
            return jsonify({'success': False, 'error': "Send a side that can be turned off, and on: true or false"}), 400
        turns_on = side_on
    elif not isinstance(music_only, bool) and feature not in ui_features.BACKGROUND_FEATURES:
        return jsonify({'success': False, 'error': 'That part has no background pause'}), 400
    else:
        turns_on = not (music_only if isinstance(music_only, bool) else data.get('paused'))
    if turns_on and sides.music_only_env():
        return jsonify({'success': False, 'fixed': True,
                        'error': f'{sides.MUSIC_ONLY_ENV} is set on this server, so it runs music only. '
                                 'Take it out and restart to change this here.'}), 409
    # free up space or a restore is swapping this side's files (#2783): a
    # turn-on now would start its workers on a database that's going
    if turns_on and sides.maintenance_running():
        return jsonify({'success': False, 'busy': True,
                        'error': 'Free up space or a restore is running. Try again when it finishes.'}), 409
    try:
        db = get_database()
        if side is not None:
            ui_features.set_side(db, side, side_on, asking=get_current_profile_id())
            _audit('side_turned_on' if side_on else 'side_turned_off', None, sides.LABELS[side])
        elif isinstance(music_only, bool):
            ui_features.set_music_only(db, music_only)
        else:
            ui_features.set_paused(db, feature, bool(data.get('paused')))
        # the answers below are asked for right away, not up to 15 s old
        sides.forget()
        return jsonify({'success': True, 'background': ui_features.background_state(db, get_current_profile_id()),
                        'music_only': ui_features.music_only_state(db, get_current_profile_id())})
    except ui_features.LastSideError as e:
        return jsonify({'success': False, 'last': True, 'error': str(e)}), 409
    except Exception as e:
        logger.error("background pause save failed: %s", e)
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/server-library', methods=['GET'])
@self_only
def get_profile_server_library():
    """Get current profile's media server library selection"""
    try:
        profile_id = get_current_profile_id()
        db = get_database()
        libs = db.get_profile_server_library(profile_id)
        return jsonify({'success': True, **libs})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/profiles/me/server-library', methods=['POST'])
@self_only
def save_profile_server_library():
    """Save media server library/user selection for current profile"""
    try:
        data = request.json or {}
        server_type = data.get('server_type', '')
        library_id = data.get('library_id')
        user_id = data.get('user_id')

        from core.media_server import specs
        if server_type not in specs.names_where(per_user_accounts=True):
            return jsonify({'success': False, 'error': 'Invalid server type'}), 400

        profile_id = get_current_profile_id()
        db = get_database()
        if server_type == 'navidrome' and library_id:
            # an own library on navidrome (#2031): one of the libraries their
            # own login can see, and never the shared one
            library_id = str(library_id)
            listing = _navidrome_folders_for_profile(profile_id)
            if listing.get('error'):
                return jsonify({'success': False, 'error': listing['error']}), 400
            if library_id not in {f['id'] for f in listing['folders']}:
                return jsonify({'success': False, 'error': 'Your Navidrome login has no such library'}), 400
            if library_id == _navidrome_shared_folder_id():
                return jsonify({'success': False, 'error': 'That is the shared library; pick your own'}), 400
        if server_type == 'jellyfin' and user_id:
            # who you are on jellyfin decides whose history and requests are
            # yours, so it has to be a real user there and nobody else's yet
            # (the navidrome login proves itself with the password)
            user_id = str(user_id).strip()
            problem = _jellyfin_user_problem(user_id, profile_id, db)
            if problem:
                return jsonify({'success': False, 'error': problem[0]}), problem[1]
        success = db.set_profile_server_library(profile_id, server_type, library_id, user_id)

        if success:
            return jsonify({'success': True})
        return jsonify({'success': False, 'error': 'Failed to save library selection'}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def _norm_server_user_id(value) -> str:
    """jellyfin ids arrive with and without dashes, in either case"""
    return str(value or '').replace('-', '').strip().lower()


def _jellyfin_user_problem(user_id, profile_id, db):
    """None when this profile may be this jellyfin user, else (message, status).
    the user has to be one the server lists, and not one another profile
    already is."""
    wanted = _norm_server_user_id(user_id)
    if not wanted:
        return ('Pick a Jellyfin user', 400)
    try:
        engine = _media_server_engine()
        client = engine.client('jellyfin') if engine is not None else None
        users = client.get_available_users() if client is not None else None
    except Exception as e:  # noqa: BLE001 - unreadable is not a yes
        logger.debug("jellyfin users for profile link: %s", e)
        users = None
    if users is None:
        return ("Couldn't check that user with Jellyfin. Try again in a moment.", 503)
    if wanted not in {_norm_server_user_id(u.get('id')) for u in users if isinstance(u, dict)}:
        return ('Jellyfin has no such user', 400)
    try:
        with db._get_connection() as conn:
            rows = conn.execute(
                "SELECT id, jellyfin_user_id FROM profiles WHERE id != ? "
                "AND jellyfin_user_id IS NOT NULL AND jellyfin_user_id != ''",
                (int(profile_id),)).fetchall()
    except Exception as e:  # noqa: BLE001
        logger.debug("jellyfin user claim check: %s", e)
        return ("Couldn't check that user. Try again in a moment.", 503)
    if any(_norm_server_user_id(r[1]) == wanted for r in rows):
        return ('Another profile is already that Jellyfin user', 409)
    return None


def _is_docker() -> bool:
    return os.path.exists('/.dockerenv')


def _own_library_parked() -> bool:
    """Whether own libraries are switched off in this build (SCOPE_PARKED)."""
    try:
        from core.library_scope import SCOPE_PARKED
        return bool(SCOPE_PARKED)
    except Exception:  # noqa: BLE001 - unreadable means treat it as off
        return True


def _own_library_root_hint(name: str = '<name>') -> str:
    """the folder an own library is prefilled with. in docker that is a mount
    the compose file has to provide (same rule as /app/Transfer). outside
    docker the same shape is prefilled and the admin corrects it to a real
    folder; the save-time check refuses one that is not there."""
    return f"/app/libraries/{name}"


def _same_or_inside(a: str, b: str) -> bool:
    """a is b or lies under b, after both are resolved"""
    try:
        from core.imports.paths import config_root_path
        ra = os.path.realpath(config_root_path(a))
        rb = os.path.realpath(config_root_path(b))
    except Exception:  # noqa: BLE001
        ra, rb = os.path.realpath(a), os.path.realpath(b)
    return ra == rb or ra.startswith(rb.rstrip(os.sep) + os.sep)


def _own_library_root_overlap(root: str, shared_root: str, database, profile_id):
    """None when the folder is nobody else's, else why not. a folder inside
    the shared one (or holding it) is scanned into both libraries, and two
    profiles on one folder write the same files and race each other's scan."""
    if shared_root and (_same_or_inside(root, shared_root) or _same_or_inside(shared_root, root)):
        return 'That folder overlaps the shared library folder; pick one outside it'
    try:
        others = database.get_own_library_profiles()
    except Exception:  # noqa: BLE001
        others = []
    for other in others:
        if int(other.get('id', 0)) == int(profile_id) or not other.get('root'):
            continue
        if _same_or_inside(root, other['root']) or _same_or_inside(other['root'], root):
            return f"That folder is {other.get('name', 'another profile')}'s library; pick a different one"
    return None


def _own_library_root_problem(root: str):
    """None when the folder is usable, else the message to show. the folder
    has to exist and be writable HERE, inside the container when there is
    one: a path that only exists on the host is the usual mistake."""
    try:
        from core.imports.paths import config_root_path
        resolved = config_root_path(root)
    except Exception:  # noqa: BLE001
        resolved = root
    if not os.path.isdir(resolved):
        if _is_docker():
            return (f"{root} does not exist inside the container. Mount it in docker-compose.yml "
                    f"(e.g. - /path/on/host:{root}) and restart, then save again.")
        return f"{root} does not exist. Create the folder first."
    if not os.access(resolved, os.W_OK):
        return f"{root} is not writable by the app."
    return None


@bp.route('/api/profiles/me/navidrome-login', methods=['POST'])
@requires("account.connect")
def save_profile_navidrome_login():
    """save the current profile's own navidrome login. the login is checked
    with one ping as that user first, so a wrong password is refused here
    and not found out by a failing sync. a profile with a login of its own
    gets its playlists written as that user (#1265)."""
    try:
        data = request.json or {}
        username = str(data.get('username') or '').strip()
        password = str(data.get('password') or '')
        if not username or not password:
            return jsonify({'success': False, 'error': 'Username and password are required'}), 400
        engine = _media_server_engine()
        client = engine.client('navidrome') if engine is not None else None
        if client is None:
            return jsonify({'success': False, 'error': 'Navidrome is not connected'}), 503
        ok, error = client.verify_user_login(username, password)
        if not ok:
            return jsonify({'success': False, 'error': f'Navidrome refused this login: {error}'}), 400
        if not get_database().set_profile_navidrome_login(get_current_profile_id(), username, password):
            return jsonify({'success': False, 'error': 'Failed to save login'}), 500
        return jsonify({'success': True, 'username': username})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def _navidrome_folders_for_profile(profile_id):
    """the navidrome libraries (music folders) the profile's own login can
    see: getMusicFolders is scoped to the asking user's libraries since
    navidrome 0.58 (#2031). {'folders': [{id, name}]} or {'error': ...}."""
    engine = _media_server_engine()
    client = engine.client('navidrome') if engine is not None else None
    if client is None or not client.ensure_connection():
        return {'folders': [], 'error': 'Navidrome is not connected'}
    login = get_database().get_profile_navidrome_login(profile_id)
    if not login:
        return {'folders': [], 'error': 'Sign in with your own Navidrome user first'}
    folders = client.as_user(*login).get_music_folders()
    return {'folders': [{'id': str(f.get('key') or ''), 'name': f.get('title') or ''}
                        for f in folders if f.get('key')]}


@bp.route('/api/profiles/me/navidrome-libraries', methods=['GET'])
@self_only
def list_profile_navidrome_libraries():
    """the own library pick on navidrome (#2031): whether this profile has
    an own library, whether this navidrome can do it (0.58+), and the
    libraries its own login sees, the shared one marked."""
    try:
        profile_id = get_current_profile_id()
        db = get_database()
        own = (db.get_profile_library(profile_id) or {}).get('mode') == 'own' if profile_id else False
        reason = _own_library_unsupported_reason()
        selected = (db.get_profile_server_library(profile_id) or {}).get('navidrome_library_id') or ''
        out = {'success': True, 'own_library': bool(own), 'supported': reason is None,
               'message': reason, 'selected': str(selected), 'folders': []}
        if not own or reason:
            return jsonify(out)
        listing = _navidrome_folders_for_profile(profile_id)
        shared = _navidrome_shared_folder_id()
        out['folders'] = [dict(f, shared=(f['id'] == shared)) for f in listing['folders']]
        if listing.get('error'):
            out['message'] = listing['error']
        return jsonify(out)
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/navidrome-login', methods=['DELETE'])
@self_only
def clear_profile_navidrome_login():
    """back to the app account for this profile."""
    try:
        get_database().set_profile_navidrome_login(get_current_profile_id(), None, None)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def _home_user_link_closed():
    """linking a plex home user takes no proof that you are that user (the
    admin token switches to them), which fits one household on the profile
    picker. login mode is for people who are not one household: there a
    member could link anyone in the admin's plex home without a pin and act
    as them on the server. so in login mode it is for admins only, and
    members use connect with plex, which proves the account on plex's page."""
    if not _require_login_enabled():
        return False
    pid = get_current_profile_id()
    if pid is None:
        return True
    if int(pid) == 1:
        return False
    return not bool((get_database().get_profile(pid) or {}).get('is_admin'))


@bp.route('/api/profiles/me/plex-home-users', methods=['GET'])
@self_only
def list_plex_home_users():
    """the plex home users a profile can link itself to. names and ids only,
    and only the flag saying whether one needs a pin. a member in login mode
    gets none (an empty list, not a 4xx, so my account just leaves the
    picker out)."""
    if _home_user_link_closed():
        return jsonify({'success': True, 'users': []})
    try:
        engine = _media_server_engine()
        client = engine.client('plex') if engine is not None else None
        if client is None or not hasattr(client, 'list_home_users'):
            return jsonify({'success': False, 'error': 'Plex is not connected', 'users': []}), 503
        return jsonify({'success': True, 'users': client.list_home_users()})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e), 'users': []}), 500


@bp.route('/api/profiles/me/plex-home-user', methods=['POST'])
@requires("account.connect")
def link_plex_home_user():
    """link the current profile to a plex home user (#1265). the admin token
    switches to that user once (with their profile pin when they have one,
    which is used for that call and not kept) and the user's own server
    access token is stored; the profile's playlists are then theirs."""
    if _home_user_link_closed():
        return jsonify({'success': False,
                        'error': 'Use Connect with Plex to link your own Plex account'}), 403
    try:
        data = request.json or {}
        user_id = str(data.get('user_id') or '').strip()
        pin = str(data.get('pin') or '').strip() or None
        if not user_id:
            return jsonify({'success': False, 'error': 'Pick a Plex user'}), 400
        # one plex user is one profile: their history and requests follow it
        with get_database()._get_connection() as conn:
            taken = conn.execute(
                "SELECT 1 FROM profiles WHERE id != ? AND plex_home_user_id = ? LIMIT 1",
                (int(get_current_profile_id() or 0), user_id)).fetchone()
        if taken:
            return jsonify({'success': False, 'error': 'Another profile is already that Plex user'}), 409
        engine = _media_server_engine()
        client = engine.client('plex') if engine is not None else None
        if client is None or not hasattr(client, 'mint_home_user_server_token'):
            return jsonify({'success': False, 'error': 'Plex is not connected'}), 503
        token, title, error = client.mint_home_user_server_token(user_id, pin)
        if not token:
            return jsonify({'success': False, 'error': error or 'Could not link that Plex user'}), 400
        if not get_database().set_profile_plex_home_user(get_current_profile_id(), user_id, title, token):
            return jsonify({'success': False, 'error': 'Failed to save the link'}), 500
        return jsonify({'success': True, 'title': title})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/plex-connect/start', methods=['POST'])
@requires("account.connect")
@recent_auth
def plex_connect_start():
    """connect with plex from my account: anyone, home user or a friend the
    server is shared with, proves their plex account on plex's own page.
    the pin lives in this session only, apart from login's"""
    from api.login import plex_start_limiter
    ip = request.remote_addr or 'unknown'
    now = time.time()
    locked, retry_after = plex_start_limiter.is_locked(ip, '<plex>', now)
    if locked:
        return (jsonify({'success': False, 'error': _t('errors.tooManyAttempts', 'Too many attempts — please wait and try again')}),
                429, {'Retry-After': str(retry_after)})
    plex_start_limiter.record_failure(ip, '<plex>', now)  # every start counts
    try:
        from core.security import plex_signin
        cid = plex_signin.client_identifier(config_manager)
        pin = plex_signin.start_pin(cid)
        session['plex_connect_pin'] = pin['id']
        session['plex_connect_profile'] = get_current_profile_id()
        session.pop('plex_connect_checked_at', None)
        return jsonify({'success': True, 'url': pin['url']})
    except Exception as e:
        logger.error(f"Plex connect could not start: {e}")
        return jsonify({'success': False, 'error': "Couldn't reach Plex. Try again in a moment."}), 502


@bp.route('/api/profiles/me/plex-connect/check', methods=['POST'])
@requires("account.connect")
def plex_connect_check():
    """poll the pin. once approved: who they are on plex links to this
    profile, for playlists, plex sign-in and their own listening history"""
    pid = get_current_profile_id()
    pin_id = session.get('plex_connect_pin')
    if not pin_id or session.get('plex_connect_profile') != pid:
        # a pin started under another profile in this browser isn't this one's
        return jsonify({'success': False, 'error': 'Start connecting with Plex first'}), 400
    import api.login as login_api
    now = time.time()
    if now - float(session.get('plex_connect_checked_at') or 0) < login_api._PLEX_CHECK_MIN_INTERVAL:
        return jsonify({'success': True, 'pending': True})
    session['plex_connect_checked_at'] = now
    try:
        import requests as _requests
        from core.security import plex_signin
        cid = plex_signin.client_identifier(config_manager)
        try:
            account_token = plex_signin.check_pin(cid, pin_id)
        except _requests.HTTPError as e:
            if getattr(e.response, 'status_code', None) == 404:
                session.pop('plex_connect_pin', None)
                return jsonify({'success': False, 'error': 'That Plex link expired. Try again.'}), 410
            logger.warning(f"Plex connect check failed, will retry: {e}")
            return jsonify({'success': True, 'pending': True})
        except _requests.RequestException as e:
            logger.warning(f"Plex connect check failed, will retry: {e}")
            return jsonify({'success': True, 'pending': True})
        if not account_token:
            return jsonify({'success': True, 'pending': True})
        session.pop('plex_connect_pin', None)
        session.pop('plex_connect_profile', None)
        engine = _media_server_engine()
        client = engine.client('plex') if engine is not None else None
        machine = plex_signin.server_machine_id(client)
        if not machine:
            return jsonify({'success': False, 'error': "SoulSync isn't connected to a Plex server"}), 503
        account = plex_signin.resolve_account(account_token, machine)
        result = plex_signin.connect_profile(get_database(), pid, account)
        if result.error:
            return jsonify({'success': False, 'error': result.error}), 403
        return jsonify({'success': True, 'pending': False, 'title': account.username})
    except Exception as e:
        logger.error(f"Plex connect failed: {e}")
        return jsonify({'success': False, 'error': 'Connecting with Plex failed. Try again.'}), 502


@bp.route('/api/profiles/me/oidc', methods=['GET'])
@self_only
def my_oidc_status():
    """my account's oidc card: whether sign in with oidc is on, whether this
    profile is connected, and (once) how the last connect went"""
    from core.security import oidc_signin
    settings = oidc_signin.read_settings(config_manager)
    methods = get_database().profile_sign_in_methods(get_current_profile_id())
    return jsonify({'success': True, 'enabled': settings is not None,
                    'label': settings.button_label if settings else oidc_signin.DEFAULT_BUTTON_LABEL,
                    'icon': settings.icon_url if settings else '',
                    'connected': methods['oidc'],
                    'last': session.pop('oidc_connect_result', None)})


@bp.route('/api/profiles/me/oidc-connect/start', methods=['GET'])
@requires("account.connect")
@recent_auth
def oidc_connect_start():
    """connect with oidc from my account: the signed-in profile proves its
    account at the provider, and oidc sign-in lands on it from then on. this
    is the only way an admin profile gets oidc: claims never grant admin"""
    from api.login import oidc_begin
    return oidc_begin('connect', profile_id=get_current_profile_id())


@bp.route('/api/profiles/me/oidc', methods=['DELETE'])
@self_only
def oidc_disconnect():
    """stop oidc signing in as this profile. refused when it's the profile's
    only way in: a profile made by oidc sign-in has no password, and dropping
    the link would lock its owner out for good"""
    try:
        pid = get_current_profile_id()
        methods = get_database().profile_sign_in_methods(pid)
        from core.security import oidc_only
        from core.security.login_provisioning import SignInWays, removing_oidc_strands
        _only = oidc_only.is_on(config_manager)
        if removing_oidc_strands(bool(_require_login_enabled and _require_login_enabled()),
                                 methods=methods,
                                 ways=SignInWays.from_config(config_manager, oidc_only=_only)):
            if _only:
                return jsonify({'success': False,
                                'error': "Sign-in is OIDC only, so this connection is the only "
                                         "way this profile can sign in."}), 400
            return jsonify({'success': False,
                            'error': "This is the only way this profile can sign in. "
                                     "Ask your admin to set a password first."}), 400
        if not get_database().set_profile_oidc_identity(pid, None):
            return jsonify({'success': False, 'error': 'Failed to remove the connection'}), 500
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/plex-home-user', methods=['DELETE'])
@self_only
def unlink_plex_home_user():
    """back to the app account for this profile."""
    try:
        pid = get_current_profile_id()
        get_database().set_profile_plex_home_user(pid, None, None, None)
        # its video watch state came from that account; it goes with it (#1941)
        try:
            from api.video import get_video_db
            get_video_db().clear_profile_watch_state(pid)
        except Exception:   # noqa: BLE001 - never blocks the unlink
            logger.debug("clearing video watch state for profile %s failed", pid, exc_info=True)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# --- import plex users (#2319) ---

def _plex_import_source():
    """(plexapi account, this server's machine id) from the admin's plex
    connection. raises RuntimeError with words when plex isn't there"""
    from core.security import plex_signin
    engine = _media_server_engine()
    client = engine.client('plex') if engine is not None else None
    if client is None or not hasattr(client, '_account'):
        raise RuntimeError('Plex is not connected')
    account = client._account()
    return account, plex_signin.server_machine_id(client)


def _plex_import_users():
    from core.security import plex_import
    account, machine = _plex_import_source()
    return plex_import.server_users(account, machine), machine


def _plex_signin_on():
    from core.security.oidc_only import is_on
    return bool(config_manager.get('security.plex_signin', False) and not is_on(config_manager))


@bp.route('/api/profiles/plex-import', methods=['GET'])
@admin_only
def plex_import_list():
    """everyone the plex server is shared with, and the soulsync profile
    that is (or may be) them"""
    from core.permission_store import signup_template_id
    from core.security import plex_import
    try:
        users, _machine = _plex_import_users()
    except Exception as e:  # noqa: BLE001 - said in the dialog
        logger.warning("plex import: listing failed: %s", e)
        msg = str(e) if isinstance(e, RuntimeError) else "Couldn't read your Plex users from plex.tv"
        return jsonify({'success': False, 'error': 'plex_unavailable', 'message': msg}), 503
    db = get_database()
    return jsonify({'success': True, 'users': plex_import.listing(db, users),
                    'signin_enabled': _plex_signin_on(),
                    'signup_template_id': signup_template_id(db)})


@bp.route('/api/profiles/plex-import', methods=['POST'])
@admin_only
def plex_import_run():
    """{users: [{id, profile_id?}], template_id?}: a profile per plex user,
    linked to their plex account, or the link put on a profile that's
    already them. the users are read from plex again here, never taken
    from the request"""
    from api.profile_admin import store_avatar
    from core.permission_store import signup_template_id
    from core.security import plex_import
    data = request.get_json(silent=True) or {}
    picks = data.get('users')
    if not isinstance(picks, list) or not picks or not all(isinstance(p, dict) for p in picks):
        return jsonify({'success': False, 'error': 'invalid', 'message': 'Pick someone to import'}), 400
    if len(picks) > 500:
        return jsonify({'success': False, 'error': 'invalid', 'message': 'Up to 500 at a time'}), 400
    db = get_database()
    template_id = data.get('template_id')
    if template_id in (None, ''):
        template_id = signup_template_id(db)
    else:
        try:
            template_id = int(template_id)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'invalid', 'message': 'Pick a template'}), 400
        if not db.get_permission_template(template_id):
            return jsonify({'success': False, 'error': 'no_template', 'message': 'That template is gone'}), 404
    try:
        users, machine = _plex_import_users()
    except Exception as e:  # noqa: BLE001
        logger.warning("plex import: listing failed: %s", e)
        msg = str(e) if isinstance(e, RuntimeError) else "Couldn't read your Plex users from plex.tv"
        return jsonify({'success': False, 'error': 'plex_unavailable', 'message': msg}), 503
    results = plex_import.import_users(db, users, picks, template_id=template_id, machine_id=machine,
                                       save_avatar=store_avatar)
    for r in results:
        if r.status == 'created':
            _audit('plex_imported', r.profile_id, (db.get_profile(r.profile_id) or {}).get('name'))
        elif r.status == 'linked':
            _audit('plex_linked', r.profile_id, (db.get_profile(r.profile_id) or {}).get('name'))
    return jsonify({'success': True, 'results': [r.as_dict() for r in results],
                    'signin_enabled': _plex_signin_on()})


@bp.route('/api/profiles/me/services', methods=['GET'])
@self_only
def get_my_service_selections():
    """For the current profile: the available credential sets per service (id +
    label, never secrets) and which one this profile has selected. Drives the
    quick-switch modal's pills. Any profile may read this — it exposes no
    secrets, only the admin-created set names. Stale-safe: a selection whose set
    was deleted reports as None (fall back to the global/admin default)."""
    try:
        from core.credentials.store import SERVICE_CREDENTIAL_SCHEMA
        db = get_database()
        profile_id = get_current_profile_id()
        out = {}
        for service in SERVICE_CREDENTIAL_SCHEMA:
            options = db.list_service_credentials(service)
            selected = db.get_profile_service_credential_id(profile_id, service)
            if selected not in {o['id'] for o in options}:
                selected = None
            out[service] = {
                'options': [{'id': o['id'], 'label': o['label']} for o in options],
                'selected_id': selected,
            }
        return jsonify({'success': True, 'services': out})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/services/select', methods=['POST'])
@self_only
def select_my_service_credential():
    """Set which admin-created credential set is active for the current profile
    on a service. ``credential_id=null`` clears it (fall back to the global/admin
    default). The caller can only pick an EXISTING set for that service — never
    create one — so a non-admin can switch their account but not configure new
    credentials. Not admin-gated by design: it only writes a per-profile pointer
    and exposes no secrets."""
    try:
        from core.credentials.store import is_supported_service
        data = request.json or {}
        service = (data.get('service') or '').strip()
        credential_id = data.get('credential_id')

        if not is_supported_service(service):
            return jsonify({'success': False, 'error': f'Unsupported service: {service}'}), 400

        db = get_database()
        if credential_id is not None:
            cred = db.get_service_credential(credential_id)
            if not cred or cred['service'] != service:
                return jsonify({'success': False, 'error': 'No such credential set for this service'}), 400

        ok = db.set_profile_service_credential(get_current_profile_id(), service, credential_id)
        if ok:
            return jsonify({'success': True})
        return jsonify({'success': False, 'error': 'Failed to save selection'}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/me/active-sources', methods=['GET'])
@self_only
def get_active_sources():
    """Current active metadata source / media server / download source + the
    available options, for the quick-switch modal. Readable by any profile;
    reflects the global config (per-profile override is a later layer)."""
    try:
        mode = config_manager.get('download_source.mode', 'soulseek') or 'soulseek'
        hybrid_order = config_manager.get('download_source.hybrid_order', []) or []
        # "Spotify (no auth)" is a COMPOSITE the Settings page uses: it stores
        # fallback_source='spotify' + metadata.spotify_free=true, NOT a literal
        # 'spotify_free' fallback value. Mirror that mapping so the modal agrees
        # with the Settings dropdown (settings.js _metaSel / save logic).
        _fb = config_manager.get('metadata.fallback_source', 'deezer') or 'deezer'
        _free = config_manager.get('metadata.spotify_free', False)
        meta_active = 'spotify_free' if (_fb == 'spotify' and _free) else _fb
        meta_effective = 'spotify_free' if meta_active == 'spotify_free' else _get_metadata_fallback_source()
        return jsonify({
            'success': True,
            'editable': is_admin_request(),  # admins write the global default, same gate as the POST
            'metadata': {
                # `active` = the configured choice (what the user picked / edits).
                # `effective` = what's actually used after auth/availability
                # fallback (e.g. configured 'spotify' but not authenticated →
                # the app falls back). Surfacing both stops the modal disagreeing
                # with the sidebar/Settings status.
                'active': meta_active,
                'effective': meta_effective,
                'options': [{'id': s, 'available': _qs_metadata_available(s)} for s in _qs_metadata_sources()],
            },
            'server': {
                'active': config_manager.get_active_media_server(),
                'options': [{'id': s, 'available': _qs_server_available(s)} for s in _qs_media_servers()],
            },
            # read-only here (#1301): the chain is edited in settings, where one
            # source is single mode and two or more is hybrid
            'download': {
                'mode': mode,
                'hybrid_order': hybrid_order,
                'chain': _qs_download_chain(mode, hybrid_order),
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/profiles/active-sources', methods=['POST'])
@admin_only
def set_active_sources():
    """Set the GLOBAL active metadata source. Admin-only; reuses the same setter
    the Settings save performs so the change takes effect immediately.

    the media server and the download chain used to be switchable here too, one
    click with no questions (#1301). switching servers means a fresh library
    scan, and the download chain has its own editor in settings that this one
    kept drifting from. both are changed in settings now; asking here says so.
    """
    try:
        data = request.json or {}
        changed = []

        if 'media_server' in data:
            return jsonify({'success': False,
                            'error': 'Change the media server in Settings, under Connections'}), 400
        if 'download_mode' in data or 'hybrid_order' in data:
            return jsonify({'success': False,
                            'error': 'Change download sources in Settings, under Downloads'}), 400

        if 'metadata_source' in data:
            src = data['metadata_source']
            if src not in _qs_metadata_sources():
                return jsonify({'success': False, 'error': 'Unknown metadata source'}), 400
            from core.metadata.registry import apply_primary_metadata_source
            _primary_err = apply_primary_metadata_source(
                src,
                config_manager.set,
            )
            if _primary_err:
                return jsonify({'success': False, 'error': _primary_err}), 400
            invalidate_metadata_status_caches()
            changed.append('metadata')

        return jsonify({'success': True, 'changed': sorted(set(changed))})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


