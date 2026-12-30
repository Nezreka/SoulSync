"""Login/session endpoints - lifted from web_server.py.

username/password login for the opt-in login mode, logout, and the
recovery-question reset flow. named api/login.py because api/auth.py is
TAKEN - that one is the public REST API's key authentication, and the
first attempt at this lift overwrote it (caught by the routemap diff:
every /api/v1 route vanished).

the shared brute-force limiter lives here with its routes; web_server
imports it back to inject into api/user_profiles (its admin endpoints
clear lockouts). bodies byte-identical; only the decorator changed and
the limiter dropped its underscore on the way over.
"""

import threading
import time

from flask import Blueprint, g, jsonify, redirect, request, session

from core.security.rate_limit import TargetedLimiter
from utils.logging_config import get_logger
from core.permissions import public
from core.security_i18n import security_text as _t, localize_signin_error as _localize_signin_error

logger = get_logger("api.login")

# Brute-force limiter for /api/auth/login and the recovery reset (lenient;
# only a flood of wrong answers trips it). keyed by (ip, username): a success
# clears only the account that succeeded, so signing in as yourself no longer
# resets your guesses at someone else's.
login_limiter = TargetedLimiter(max_attempts=10, window_seconds=300)
# every plex sign-in start is an outbound call to plex.tv that makes a pin
# under this install's client id. counted per ip on EVERY start, not just
# failures, so nobody can make the server spray pins (plex.tv would throttle
# the client id for everyone)
plex_start_limiter = TargetedLimiter(max_attempts=8, window_seconds=300)
# a browser polls /check about every 1.5s; faster than this is answered
# "pending" without asking plex.tv
_PLEX_CHECK_MIN_INTERVAL = 1.0
# every oidc start may fetch the provider's discovery document and sends the
# browser to the provider. counted per ip on every start, like plex's
oidc_start_limiter = TargetedLimiter(max_attempts=8, window_seconds=300)

# injected by configure()
get_database = None
config_manager = None
get_plex_client = None


def configure(*, get_database_, config_manager_=None, get_plex_client_=None):
    global get_database, config_manager, get_plex_client
    get_database = get_database_
    config_manager = config_manager_
    get_plex_client = get_plex_client_


def _complete_sign_in(database, profile_id):
    """the session a successful sign-in gets, password or plex alike"""
    session['login_authenticated'] = True
    session['profile_id'] = profile_id
    # the epoch this sign-in counts under ("sign out everywhere" moves it)
    session['profile_epoch'] = (database.get_profile(profile_id) or {}).get('session_epoch', 0)
    from core.security.devices import start_device
    start_device(session, database.add_profile_device, profile_id,
                 request.headers.get('User-Agent', ''), request.remote_addr or '',
                 revoke_row=database.revoke_profile_device)
    session['device_owner'] = profile_id
    # A fresh login also clears any stale launch-PIN flag.
    session.pop('launch_pin_verified', None)
    # a step-up proof was for whoever was here before, and a sign-in this way
    # isn't a proxy session (the proxy hook marks its own after this)
    from core.security import step_up
    step_up.forget(session)
    session.pop('proxy_user', None)


bp = Blueprint('login', __name__)


@bp.route('/api/auth/login', methods=['POST'])
@public
def auth_login():
    """Username/password login (opt-in login mode). Username = profile name.
    Brute-force limited per IP; a profile with no password set can't log in."""
    closed = _closed_by_oidc_only()
    if closed:
        return closed
    try:
        _ip = request.remote_addr or 'unknown'
        _now = time.time()
        data = request.json or {}
        username = (data.get('username') or '').strip()
        password = data.get('password') or ''
        _locked, _retry_after = login_limiter.is_locked(_ip, username, _now)
        if _locked:
            return (jsonify({'success': False, 'error': _t('errors.tooManyAttempts', 'Too many attempts — please wait and try again')}),
                    429, {'Retry-After': str(_retry_after)})
        if not username or not password:
            return jsonify({'success': False, 'error': _t('signIn.usernamePasswordRequired', 'Username and password required')}), 400

        database = get_database()
        profile = database.get_profile_by_name(username)
        # Same generic error + a recorded failure whether the name or password is
        # wrong — don't leak which names exist. a turned-off profile reads the same.
        if profile and not profile.get('is_admin') and (database.get_profile(profile['id']) or {}).get('disabled'):
            profile = None
        if not profile or not database.verify_profile_password(profile['id'], password):
            login_limiter.record_failure(_ip, username, _now)
            return jsonify({'success': False, 'error': _t('signIn.invalidCredentials', 'Invalid username or password')}), 401

        login_limiter.record_success(_ip, username)
        _complete_sign_in(database, profile['id'])
        return jsonify({'success': True, 'profile': {
            'id': profile['id'], 'name': profile['name'], 'is_admin': profile['is_admin'],
        }})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def _guest_open(database):
    """the Guest's id when it's on, else None (core/guest.py)"""
    from core.guest import guest_profile_id
    pid = guest_profile_id(database)
    if pid is None:
        return None
    prof = database.get_profile(pid) or {}
    return None if prof.get('disabled') else pid


@bp.route('/api/auth/guest/available', methods=['GET'])
@public
def guest_signin_available():
    """whether the sign-in screen offers "continue as guest" """
    if _closed_by_oidc_only():
        return jsonify({'success': True, 'enabled': False})
    try:
        return jsonify({'success': True, 'enabled': _guest_open(get_database()) is not None})
    except Exception:  # noqa: BLE001 - can't tell: don't offer it
        return jsonify({'success': True, 'enabled': False})


@bp.route('/api/auth/guest', methods=['POST'])
@public
def guest_signin():
    """sign this browser in as the Guest, when the admin turned it on"""
    closed = _closed_by_oidc_only()
    if closed:
        return closed
    database = get_database()
    pid = _guest_open(database)
    if pid is None:
        return jsonify({'success': False, 'error': 'guest_off',
                        'message': _t('signIn.guestTurnedOff', 'Guest is turned off on this server.')}), 403
    _complete_sign_in(database, pid)
    prof = database.get_profile(pid) or {}
    return jsonify({'success': True, 'profile': {'id': pid, 'name': prof.get('name'), 'is_admin': False}})


def _closed_by_oidc_only():
    """a 403 for the sign-ins oidc-only closes (#1839), or None"""
    from core.security.oidc_only import refuse_unless_open
    closed = refuse_unless_open(config_manager)
    if closed is not None:
        response, status = closed if isinstance(closed, tuple) else (closed, closed.status_code)
        data = response.get_json(silent=True)
        if isinstance(data, dict) and isinstance(data.get('error'), str):
            data['error'] = _localize_signin_error(data['error'])
            return jsonify(data), status
    return closed


def _plex_signin_enabled():
    from core.security.oidc_only import is_on
    return bool(config_manager and config_manager.get('security.plex_signin', False)
                and not is_on(config_manager))


@bp.route('/api/auth/plex/available', methods=['GET'])
@public
def plex_signin_available():
    """whether the login screen offers sign in with plex"""
    return jsonify({'success': True, 'enabled': _plex_signin_enabled()})


@bp.route('/api/auth/plex/start', methods=['POST'])
@public
def plex_signin_start():
    """a plex pin for this browser, and plex's page to approve it. the pin
    is remembered in this session only, so nobody else can claim it"""
    closed = _closed_by_oidc_only()
    if closed:
        return closed
    if not _plex_signin_enabled():
        return jsonify({'success': False, 'error': _t('signIn.plexOff', 'Plex sign-in is turned off')}), 403
    _ip = request.remote_addr or 'unknown'
    _now = time.time()
    _locked, _retry_after = plex_start_limiter.is_locked(_ip, '<plex>', _now)
    if _locked:
        return (jsonify({'success': False, 'error': _t('errors.tooManyAttempts', 'Too many attempts — please wait and try again')}),
                429, {'Retry-After': str(_retry_after)})
    plex_start_limiter.record_failure(_ip, '<plex>', _now)  # every start counts
    try:
        from core.security import plex_signin
        cid = plex_signin.client_identifier(config_manager)
        pin = plex_signin.start_pin(cid)
        session['plex_signin_pin'] = pin['id']
        session.pop('plex_signin_checked_at', None)
        return jsonify({'success': True, 'url': pin['url']})
    except Exception as e:
        logger.error(f"Plex sign-in could not start: {e}")
        return jsonify({'success': False, 'error': _t('signIn.plexUnreachable', "Couldn't reach Plex. Try again in a moment.")}), 502


@bp.route('/api/auth/plex/check', methods=['POST'])
@public
def plex_signin_check():
    """poll the session's pin. pending until the user approves it on plex,
    then signed in (or told why not)"""
    closed = _closed_by_oidc_only()
    if closed:
        return closed
    if not _plex_signin_enabled():
        return jsonify({'success': False, 'error': _t('signIn.plexOff', 'Plex sign-in is turned off')}), 403
    pin_id = session.get('plex_signin_pin')
    if not pin_id:
        return jsonify({'success': False, 'error': _t('signIn.plexStartFirst', 'Start Plex sign-in first')}), 400
    _now = time.time()
    if _now - float(session.get('plex_signin_checked_at') or 0) < _PLEX_CHECK_MIN_INTERVAL:
        return jsonify({'success': True, 'pending': True})
    session['plex_signin_checked_at'] = _now
    try:
        import requests as _requests
        from core.security import plex_signin
        cid = plex_signin.client_identifier(config_manager)
        try:
            account_token = plex_signin.check_pin(cid, pin_id)
        except _requests.HTTPError as e:
            if getattr(e.response, 'status_code', None) == 404:
                # plex pins expire: start over
                session.pop('plex_signin_pin', None)
                return jsonify({'success': False, 'error': _t('signIn.plexExpired', 'Plex sign-in expired. Try again.')}), 410
            logger.warning(f"Plex sign-in check failed, will retry: {e}")
            return jsonify({'success': True, 'pending': True})
        except _requests.RequestException as e:
            # a blip talking to plex.tv: keep waiting, the next poll retries
            logger.warning(f"Plex sign-in check failed, will retry: {e}")
            return jsonify({'success': True, 'pending': True})
        if not account_token:
            return jsonify({'success': True, 'pending': True})
        session.pop('plex_signin_pin', None)
        # #2612: a plex home holds several people. offer them, the way plex
        # web does; the pick signs in as that person (/api/auth/plex/home)
        from core.security import plex_home
        users = plex_home.home_users(account_token)
        if len(users) > 1:
            session['plex_home_key'] = plex_home.hold(account_token, users)
            return jsonify({'success': True, 'pending': False, 'choose': True,
                            'users': plex_home.public_users(users)})
        return _finish_plex_sign_in(account_token)
    except Exception as e:
        logger.error(f"Plex sign-in failed: {e}")
        return jsonify({'success': False, 'error': _t('signIn.plexFailed', "Plex sign-in failed. Try again.")}), 502


def _finish_plex_sign_in(account_token):
    """sign in as the plex account this token is: this server's access and
    ownership read from the token itself, then the profile it maps to"""
    from core.security import plex_signin
    from core.security.signup_defaults import signup_access
    plex = get_plex_client() if get_plex_client else None
    machine = plex_signin.server_machine_id(plex)
    if not machine:
        return jsonify({'success': False, 'error': _t('signIn.plexNotConnected', "SoulSync isn't connected to a Plex server")}), 503
    account = plex_signin.resolve_account(account_token, machine)
    database = get_database()
    # new people start as the sign-up template (#2166); the old sign-up
    # settings move there the first time
    from core.permission_store import move_signup_settings
    move_signup_settings(database, config_manager.get)
    result = plex_signin.sign_in(
        database, account,
        allow_create=bool(config_manager.get('security.plex_signin_auto_create', True)),
        default_can_download=bool(config_manager.get('security.plex_signin_default_can_download', False)),
        access=signup_access(config_manager.get),
    )
    if result.error:
        return jsonify({'success': False, 'error': _localize_signin_error(result.error)}), 403
    _complete_sign_in(database, result.profile_id)
    profile = database.get_profile(result.profile_id) or {}
    return jsonify({'success': True, 'pending': False, 'created': result.created, 'profile': {
        'id': result.profile_id, 'name': profile.get('name'), 'is_admin': bool(profile.get('is_admin')),
    }})


@bp.route('/api/auth/plex/home', methods=['POST'])
@public
def plex_signin_home_user():
    """sign in as the plex home user picked after plex approved (#2612).

    plex.tv switches the approved account to that user, checking their pin
    itself. who they are comes from the switched token: a managed user is
    never the server's owner, so never the admin, whoever runs the home."""
    closed = _closed_by_oidc_only()
    if closed:
        return closed
    if not _plex_signin_enabled():
        return jsonify({'success': False, 'error': _t('signIn.plexOff', 'Plex sign-in is turned off')}), 403
    from core.security import plex_home
    key = session.get('plex_home_key')
    pending = plex_home.held(key)
    if pending is None:
        session.pop('plex_home_key', None)
        return jsonify({'success': False, 'expired': True,
                        'error': _t('signIn.plexExpired', 'Plex sign-in expired. Try again.')}), 410
    body = request.get_json(silent=True) or {}
    user_id = str(body.get('user_id') or '')
    user = next((u for u in pending.users if u['id'] == user_id), None)
    if user is None:
        return jsonify({'success': False, 'error': _t('signIn.plexPickUser', 'Pick someone from the list')}), 400
    pin = str(body.get('pin') or '').strip()
    if user['protected'] and not pin:
        return jsonify({'success': False, 'error': _t('signIn.enterPin', "Enter {{name}}'s PIN", name=user['title'])}), 400
    try:
        with pending.lock:
            token = plex_home.switch_home_user(pending.account_token, user_id, pin)
    except plex_home.WrongPin:
        used_up = plex_home.wrong_pin(key)
        if used_up:
            session.pop('plex_home_key', None)
            return jsonify({'success': False, 'expired': True,
                            'error': _t('signIn.plexTooManyPins', 'Too many wrong PINs. Start Plex sign-in again.')}), 403
        return jsonify({'success': False, 'error': _t('signIn.plexWrongPin', "That PIN isn't right")}), 403
    except Exception as e:
        logger.error(f"Plex sign-in: switching home user failed: {e}")
        return jsonify({'success': False, 'error': _t('signIn.plexUnreachableShort', "Couldn't reach Plex. Try again.")}), 502
    plex_home.drop(key)
    session.pop('plex_home_key', None)
    try:
        return _finish_plex_sign_in(token)
    except Exception as e:
        logger.error(f"Plex sign-in failed: {e}")
        return jsonify({'success': False, 'error': _t('signIn.plexFailed', "Plex sign-in failed. Try again.")}), 502


# -- sign in with oidc --
#
# a redirect flow, not a popup: /start sends the browser to the provider,
# the provider sends it back to /callback, and /callback lands it on the app.
# both are page navigations, so an outcome the login screen should show is
# left in the session and handed over once by /available.

OIDC_CALLBACK_PATH = '/api/auth/oidc/callback'


def _app_root():
    """where a finished flow sends the browser: the app's own root, which
    is not / when soulsync is served under a subpath"""
    return (request.script_root or '') + '/'


def oidc_redirect_uri(settings):
    """the callback address the provider must have registered. the admin can
    pin it, for proxies that don't pass the public host through"""
    from core.security.oidc_signin import callback_uri
    return callback_uri(getattr(settings, 'redirect_uri', '') or '', request.url_root,
                        request.headers.get('X-Forwarded-Proto', ''), OIDC_CALLBACK_PATH)


def _oidc_done(error=None, mode='signin'):
    """land the browser back on the app. a sign-in's outcome waits for the
    login screen (/available); a connect's for my account, which the shell
    reopens when it sees ?oidc=connect"""
    if mode == 'connect':
        session['oidc_connect_result'] = {'connected': error is None, 'error': error}
        return redirect(_app_root() + '?oidc=connect')
    if error:
        session['oidc_error'] = error
    return redirect(_app_root())


# an invite accepted while sign-in is oidc only (#1839) waits here for the
# browser to come back from the provider: the name and pin it chose and the
# invite it came from. kept in the process, never in the cookie (which is
# signed, not encrypted), keyed by the flow's state, and dropped once the
# flow is too old to finish. soulsync runs one worker, so the process is
# enough; a restart in between means opening the link again
_pending_invites = {}
_pending_lock = threading.Lock()


def _keep_pending_invite(state, pending):
    from core.security.oidc_signin import FLOW_MAX_AGE
    now = time.time()
    with _pending_lock:
        for key in [k for k, (at, _) in _pending_invites.items() if now - at > FLOW_MAX_AGE]:
            _pending_invites.pop(key, None)
        _pending_invites[state] = (now, dict(pending))


def _take_pending_invite(state):
    from core.security.oidc_signin import FLOW_MAX_AGE
    with _pending_lock:
        hit = _pending_invites.pop(state or '', None)
    if not hit or time.time() - hit[0] > FLOW_MAX_AGE:
        return None
    return hit[1]


def oidc_start_url(mode='signin', profile_id=None, pending=None):
    """(the provider's address for this browser, None) or (None, why not).
    the flow is kept in the session; an invite's details (`pending`) are
    kept server-side for the callback"""
    from core.security import oidc_signin
    settings = oidc_signin.read_settings(config_manager)
    if settings is None:
        return None, _t('signIn.oidcOff', 'OIDC sign-in is turned off')
    _ip = request.remote_addr or 'unknown'
    _now = time.time()
    _locked, _retry_after = oidc_start_limiter.is_locked(_ip, '<oidc>', _now)
    if _locked:
        return None, _t('errors.tooManyAttempts', 'Too many attempts — please wait and try again')
    oidc_start_limiter.record_failure(_ip, '<oidc>', _now)  # every start counts
    try:
        doc = oidc_signin.discover(settings.issuer)
        url, flow = oidc_signin.start(settings, doc, oidc_redirect_uri(settings),
                                      mode=mode, profile_id=profile_id)
    except oidc_signin.OidcError as e:
        return None, _localize_signin_error(str(e))
    session['oidc_flow'] = flow.to_session()
    if pending is not None:
        _keep_pending_invite(flow.state, pending)
    return url, None


def oidc_begin(mode='signin', profile_id=None):
    """send this browser to the provider. shared by sign-in and by connect
    from my account, which differ only in what the callback does"""
    from core.security import oidc_signin
    if oidc_signin.read_settings(config_manager) is None:
        return jsonify({'success': False, 'error': _t('signIn.oidcOff', 'OIDC sign-in is turned off')}), 403
    url, error = oidc_start_url(mode, profile_id)
    if error:
        return _oidc_done(error, mode)
    return redirect(url)


def _invite_back(token, error):
    """an invite round trip that didn't work: back to the invite page, which
    shows why once. nothing was spent"""
    session['oidc_invite_error'] = error
    return redirect(_app_root() + 'invite/' + token)


class _PinnedOnly:
    """oidc is off but the admin is filling the form in: the override still counts"""

    def __init__(self, cfg):
        self.redirect_uri = ((cfg.get('security.oidc_redirect_uri', '') if cfg else '') or '').strip()


@bp.route('/api/auth/oidc/available', methods=['GET'])
@public
def oidc_signin_available():
    """whether the login screen offers sign in with oidc, the button's label,
    and (once) why the last attempt in this browser didn't work"""
    from core.security import oidc_signin
    settings = oidc_signin.read_settings(config_manager)
    from core.security.oidc_only import is_on
    return jsonify({'success': True, 'enabled': settings is not None,
                    'label': settings.button_label if settings else oidc_signin.DEFAULT_BUTTON_LABEL,
                    # the login screen shows nothing else while it's on (#1839)
                    'oidc_only': is_on(config_manager),
                    # what this server will send the provider, so the settings
                    # page shows the uri to register instead of guessing it
                    'callback_url': oidc_redirect_uri(settings or _PinnedOnly(config_manager)),
                    'error': session.pop('oidc_error', None)})


@bp.route('/api/auth/oidc/start', methods=['GET'])
@public
def oidc_signin_start():
    """send this browser to the provider to sign in"""
    return oidc_begin('signin')


@bp.route(OIDC_CALLBACK_PATH, methods=['GET'])
@public
def oidc_signin_callback():
    """the provider sends the browser back here with a one-time code. only
    the browser that started the flow can finish it (state and nonce live in
    its session), and only once"""
    from core.security import oidc_signin
    from core.security.signup_defaults import signup_access
    flow = oidc_signin.Flow.from_session(session.pop('oidc_flow', None))
    mode = flow.mode if flow else 'signin'
    pending = _take_pending_invite(flow.state) if flow and mode == 'invite' else None
    if mode == 'invite':
        if not pending:
            return _oidc_done(_t('signIn.inviteExpired', 'Sign-in expired. Open the invite link again.'))
        return _finish_invite(flow, pending)
    if mode == oidc_signin.REAUTH:
        return _finish_reauth(flow)
    settings, account, tokens, claims, error = _provider_account(flow)
    if error:
        return _oidc_done(error, mode)

    database = get_database()
    if mode == 'connect':
        # connect from my account: still the profile that started it, or nothing
        if not flow.profile_id or session.get('profile_id') != flow.profile_id:
            return _oidc_done(_t('signIn.expired', 'Sign-in expired. Try again.'), mode)
        result = oidc_signin.connect_profile(database, flow.profile_id, account)
        return _oidc_done(_localize_signin_error(result.error), mode)

    from core.permission_store import move_signup_settings
    move_signup_settings(database, config_manager.get)
    result = oidc_signin.sign_in(
        database, account, settings,
        allow_create=bool(config_manager.get('security.oidc_signin_auto_create', True)),
        default_can_download=bool(config_manager.get('security.oidc_signin_default_can_download', False)),
        access=signup_access(config_manager.get),
    )
    if result.error:
        return _oidc_done(_localize_signin_error(result.error))
    return _keep_oidc_sign_in(database, result.profile_id, account, tokens, claims,
                              _t('signIn.failed', 'Sign-in failed. Try again.'))


def _keep_oidc_sign_in(database, profile_id, account, tokens, claims, failed):
    """sign this browser in as the profile, on the provider's clock"""
    _complete_sign_in(database, profile_id)
    # the session lasts as long as the provider says (#1838). one whose
    # clock can't be recorded would never end, so it isn't kept
    from core.security import oidc_session
    if not oidc_session.record_sign_in(database, session.get('device_id'), account.identity, tokens, claims):
        logger.warning("OIDC sign-in for profile %s not kept: its session clock couldn't be saved",
                       profile_id)
        if session.get('device_id'):
            oidc_session.end_device(database, session['device_id'])
        for _k in ('login_authenticated', 'profile_id', 'profile_epoch', 'device_id', 'device_owner'):
            session.pop(_k, None)
        return _oidc_done(failed)
    return _oidc_done()


def _provider_account(flow):
    """(settings, account, tokens, claims, None) for the code the provider
    sent back, or (.., why) when it can't be used"""
    from core.security import oidc_signin
    if request.args.get('error'):
        # the provider's description is its own text; only its code is logged
        logger.info("OIDC sign-in: provider returned %s", request.args.get('error'))
        cancelled = request.args.get('error') == 'access_denied'
        return None, None, None, None, (_t('signIn.cancelled', 'Sign-in was cancelled.') if cancelled
                                        else _t('signIn.providerRefused', 'The sign-in provider refused the sign-in.'))
    try:
        oidc_signin.check_callback(flow, request.args.get('state', ''))
        settings = oidc_signin.read_settings(config_manager)
        if settings is None:
            return None, None, None, None, _t('signIn.oidcOff', 'OIDC sign-in is turned off')
        code = request.args.get('code', '')
        if not code:
            return None, None, None, None, _t('signIn.providerRefused', 'The sign-in provider refused the sign-in.')
        doc = oidc_signin.discover(settings.issuer)
        tokens = oidc_signin.exchange_code(settings, doc, code, flow)
        claims = oidc_signin.id_token_claims(tokens['id_token'], settings, doc, flow.nonce)
        extra = oidc_signin.userinfo(doc, tokens.get('access_token', '')) \
            if oidc_signin.needs_userinfo(claims, settings) else None
        account = oidc_signin.account_from_claims(claims, doc, settings, extra)
    except oidc_signin.OidcError as e:
        return None, None, None, None, _localize_signin_error(str(e))
    except Exception as e:
        logger.error(f"OIDC sign-in failed: {e}")
        return None, None, None, None, _t('signIn.failed', 'Sign-in failed. Try again.')
    return settings, account, tokens, claims, None


def _finish_invite(flow, pending):
    """back from the provider with an invite (#1839): the account that signed
    in gets the invite's profile, linked to it, and this browser signs in as
    it. anything that stops it sends the browser back to the invite page with
    the invite still unspent"""
    from api import profile_admin
    from core.security import oidc_signin
    token = str(pending.get('token') or '')
    settings, account, tokens, claims, error = _provider_account(flow)
    if error:
        return _invite_back(token, error)
    database = get_database()
    inv = profile_admin.reopen_invite(token)
    if not inv:
        return _invite_back(token, _t('signIn.inviteInvalid', "This invite link isn't valid any more"))

    def _create():
        return profile_admin.create_from_invite(
            database, inv, name=pending.get('name'), color=pending.get('color') or '#6366f1',
            pin_hash=pending.get('pin_hash'))

    result = oidc_signin.sign_up_by_invite(database, account, settings, _create)
    if result.error:
        if result.error == 'That name is taken':
            return _invite_back(token, _t('signIn.inviteNameTaken', 'Someone took that name while you were away. Pick another.'))
        return _invite_back(token, _localize_signin_error(result.error))
    return _keep_oidc_sign_in(database, result.profile_id, account, tokens, claims,
                              _t('signIn.inviteSignInFailed', 'Your profile was made, but signing in failed. Sign in again.'))


@bp.route('/api/auth/logout', methods=['POST'])
@public
def auth_logout():
    """Log out — clears the authenticated session."""
    try:
        # where the browser goes next, read before the session is emptied
        logout_url = _logout_url()
        if session.get('device_id') and session.get('profile_id'):
            get_database().revoke_profile_device(session['profile_id'], session['device_id'])
            # drop the in-process live cache too (the admin revoke endpoint
            # does the same), so the revocation is visible at once — a
            # replayed cookie or a still-open socket must not ride the
            # cache's few-second TTL past the logout (#1837)
            from core.security.devices import forget
            forget(session['device_id'])
        session.pop('login_authenticated', None)
        session.pop('profile_id', None)
        session.pop('profile_epoch', None)
        session.pop('device_id', None)
        session.pop('device_owner', None)
        session.pop('launch_pin_verified', None)
        session.pop('proxy_user', None)
        from core.security import step_up
        step_up.forget(session)
        out = {'success': True}
        if logout_url:
            out['logout_url'] = logout_url
        return jsonify(out)
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def _app_root_url(settings=None):
    """this app's root as an absolute url, for the provider to send the
    browser back to after signing out. from the pinned callback when there is
    one (proxies that hide the public host), else like the callback is built"""
    from core.security.oidc_signin import callback_uri
    pinned = (getattr(settings, 'redirect_uri', '') or '').strip()
    if pinned.endswith(OIDC_CALLBACK_PATH):
        return pinned[:-len(OIDC_CALLBACK_PATH)] + '/'
    return callback_uri('', request.url_root, request.headers.get('X-Forwarded-Proto', ''), '/')


def _logout_url():
    """where signing out sends the browser after soulsync: the auth proxy's
    sign-out page for a session the proxy signed in (else the proxy signs it
    straight back in), or the oidc provider's end_session_endpoint for a
    session that signed in with oidc. None for neither"""
    from core.security import proxy_signin
    if session.get('proxy_user') and config_manager:
        url = proxy_signin.logout_url(config_manager.get)
        if url:
            return url
    device_id = session.get('device_id')
    if not device_id:
        return None
    try:
        from core.security import oidc_signin
        settings = oidc_signin.read_settings(config_manager)
        if settings is None or not settings.logout_at_provider:
            return None
        database = get_database()
        row = database.get_profile_device_oidc(device_id)
        if not row or not row.get('identity') or row.get('revoked'):
            return None
        id_token = database.get_profile_device_id_token(device_id)
        if not id_token:
            return None
        doc = oidc_signin.discover(settings.issuer)
        return oidc_signin.end_session_url(settings, doc, id_token, _app_root_url(settings))
    except Exception as e:  # noqa: BLE001 - sign out here anyway
        logger.info("OIDC sign-out at the provider skipped: %s", e)
        return None


# -- step-up (core/security/step_up.py) --

# wrong passwords and pins at the step-up prompt count against the same
# per-ip limits as sign-in, under their own name per profile
reauth_limiter = TargetedLimiter(max_attempts=10, window_seconds=300)


def _session_profile():
    from core.profile_context import get_current_profile_id
    pid = get_current_profile_id()
    if pid is None:
        return None
    return get_database().get_profile(int(pid))


@bp.route('/api/auth/reauth', methods=['GET'])
@public
def reauth_status():
    """does this session need to confirm it's you, how, and for how long the
    last confirm still counts"""
    from core.security import step_up
    profile = _session_profile()
    minutes = step_up.window_minutes(config_manager.get if config_manager else None)
    if not profile:
        return jsonify({'success': True, 'signed_in': False, 'needed': False, 'fresh': False,
                        'methods': [], 'minutes': minutes})
    database = get_database()
    needed = step_up.needs_proof(database, profile)
    fresh = step_up.is_fresh(session, profile['id'], minutes=minutes)
    return jsonify({'success': True, 'signed_in': True, 'needed': needed,
                    'fresh': (not needed) or fresh,
                    'methods': step_up.methods_for(database, profile, config_manager) if needed else [],
                    'minutes': minutes,
                    'expires_in': step_up.expires_in(session, profile['id'], minutes=minutes)})


@bp.route('/api/auth/reauth', methods=['POST'])
@public
def reauth_confirm():
    """{password} or {pin}: confirm it's you for the next few minutes"""
    from core.security import step_up
    profile = _session_profile()
    if not profile:
        return jsonify({'success': False, 'error': _t('signIn.signInFirst', 'Sign in first.')}), 401
    if getattr(g, 'profile_key', None) is not None or getattr(g, 'device_auth', False):
        return jsonify({'success': False, 'error': _t('signIn.signInFirst', 'Sign in first.')}), 401
    pid = int(profile['id'])
    database = get_database()
    methods = step_up.methods_for(database, profile, config_manager)
    data = request.get_json(silent=True) or {}
    password = data.get('password') or ''
    pin = data.get('pin') or ''
    _ip = request.remote_addr or 'unknown'
    _who = f'<reauth:{pid}>'
    _now = time.time()
    _locked, _retry_after = reauth_limiter.is_locked(_ip, _who, _now)
    if _locked:
        return (jsonify({'success': False, 'error': _t('errors.tooManyAttempts', 'Too many attempts — please wait and try again')}),
                429, {'Retry-After': str(_retry_after)})
    ok = False
    if password and step_up.PASSWORD in methods:
        ok = database.verify_profile_password(pid, str(password))
    elif pin and step_up.PIN in methods:
        # verify_profile_pin says yes to a profile with no pin, so the method
        # list (has_pin) has to be what let this through
        ok = bool(profile.get('has_pin')) and database.verify_profile_pin(pid, str(pin))
    else:
        choices = ', '.join(methods) or _t('signIn.nothingHere', 'nothing here')
        return jsonify({'success': False,
                        'error': _t('signIn.useOneOf', 'Use one of: {{methods}}', methods=choices),
                        'methods': methods}), 400
    if not ok:
        reauth_limiter.record_failure(_ip, _who, _now)
        return jsonify({'success': False, 'error': _t('signIn.wrongCredential', 'That isn\'t right.')}), 401
    reauth_limiter.record_success(_ip, _who)
    step_up.mark(session, pid)
    minutes = step_up.window_minutes(config_manager.get if config_manager else None)
    return jsonify({'success': True, 'minutes': minutes})


@bp.route('/api/auth/oidc/reauth/start', methods=['GET'])
@public
def oidc_reauth_start():
    """confirm it's you with a fresh sign-in at the provider. opened in a
    small window; the callback shows a done page there"""
    from core.security import oidc_signin, step_up
    profile = _session_profile()
    if not profile:
        return _reauth_page(_t('signIn.signInFirst', 'Sign in first.'))
    if step_up.OIDC not in step_up.methods_for(get_database(), profile, config_manager):
        return _reauth_page(_t('signIn.cantConfirmOidc', "This profile can't confirm with OIDC."))
    url, error = oidc_start_url(oidc_signin.REAUTH, int(profile['id']))
    if error:
        return _reauth_page(error)
    return redirect(url)


def _reauth_page(error=None):
    """the small window's last page. the window that opened it watches
    /api/auth/reauth and closes this itself"""
    from markupsafe import escape
    words = escape(error) if error else _t('signIn.doneCloseWindow', "Done. You can close this window.")
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>SoulSync</title><body style='font-family:system-ui;padding:24px'>"
            f"<p>{words}</p>", 200 if not error else 400)


def _finish_reauth(flow):
    """back from a step-up sign-in at the provider: the same account as the
    profile's link, the same profile that asked, and a real sign-in just now"""
    from core.security import oidc_signin, step_up
    settings, account, tokens, claims, error = _provider_account(flow)
    if error:
        return _reauth_page(error)
    pid = session.get('profile_id')
    if not flow.profile_id or pid is None or int(pid) != int(flow.profile_id):
        return _reauth_page(_t('signIn.expired', 'Sign-in expired. Try again.'))
    try:
        oidc_signin.check_reauth(claims, flow)
    except oidc_signin.OidcError as e:
        return _reauth_page(_localize_signin_error(str(e)))
    if not oidc_signin.allowed_in(account, settings):
        # out of the required group since signing in: no confirm
        return _reauth_page(_t('signIn.accountNotAllowedAnyMore', "Your account isn't allowed to use SoulSync any more."))
    linked = get_database().get_profile_by_oidc_identity(account.identity)
    if not linked or int(linked['id']) != int(flow.profile_id):
        return _reauth_page(_t('signIn.otherLinkedAccount', "That isn't the account linked to your profile."))
    step_up.mark(session, int(flow.profile_id))
    return _reauth_page()


# -- sign in through an auth proxy (core/security/proxy_signin.py) --

@bp.route('/api/auth/proxy', methods=['GET'])
@public
def proxy_status():
    """what the auth proxy says about this browser: its username (only when
    it comes from a trusted proxy), and whether it's linked to a profile"""
    from core.security import proxy_signin
    from core.security.auth_proxy import request_proxy_user
    user = proxy_signin.clean_user(request_proxy_user(request, config_manager.get if config_manager else None))
    if not user:
        return jsonify({'success': True, 'active': False})
    try:
        linked = proxy_signin.linked_profile(get_database(), user)
    except Exception:  # noqa: BLE001
        linked = None
    pid = session.get('profile_id')
    profile = _session_profile() if pid else None
    can_link = bool(profile and not linked and not profile.get('is_guest')
                    and (profile.get('has_password') or profile.get('has_pin'))
                    and not get_database().get_profile_proxy_user(int(profile['id'])))
    proof = None
    if profile:
        proof = 'password' if profile.get('has_password') else ('pin' if profile.get('has_pin') else None)
    return jsonify({'success': True, 'active': True, 'user': user, 'linked': linked is not None,
                    'linked_to_you': bool(linked and pid and int(linked['id']) == int(pid)),
                    'can_link': can_link, 'proof': proof})


@bp.route('/api/auth/proxy/link', methods=['POST'])
@public
def proxy_link():
    """{password} or {pin}: link the proxy's username to the profile this
    browser is signed in as, after proving it's yours. from then on the
    proxy signs you straight in"""
    from core.security import proxy_signin
    from core.security.auth_proxy import request_proxy_user
    user = proxy_signin.clean_user(request_proxy_user(request, config_manager.get if config_manager else None))
    if not user:
        return jsonify({'success': False, 'error': _t('signIn.proxyNoUser', "Your auth proxy didn't say who you are.")}), 400
    from core.security.oidc_only import is_on as _oidc_only_on
    if _oidc_only_on(config_manager):
        return jsonify({'success': False, 'error': _t('signIn.oidcOnly', 'Sign-in is OIDC only on this server.')}), 403
    profile = _session_profile()
    if not profile or getattr(g, 'profile_key', None) is not None or getattr(g, 'device_auth', False):
        return jsonify({'success': False, 'error': _t('signIn.signInFirst', 'Sign in first.')}), 401
    pid = int(profile['id'])
    if profile.get('is_guest'):
        return jsonify({'success': False, 'error': _t('signIn.guestCantLink', "The Guest profile can't be linked.")}), 400
    database = get_database()
    current = database.get_profile_proxy_user(pid)
    if current and current != user:
        return jsonify({'success': False, 'error': _t('signIn.proxyLinkedAnother', 'This profile is linked to another proxy username. Ask your admin.')}), 409
    data = request.get_json(silent=True) or {}
    password = data.get('password') or ''
    pin = data.get('pin') or ''
    _ip = request.remote_addr or 'unknown'
    _who = f'<proxy-link:{pid}>'
    _now = time.time()
    _locked, _retry_after = reauth_limiter.is_locked(_ip, _who, _now)
    if _locked:
        return (jsonify({'success': False, 'error': _t('errors.tooManyAttempts', 'Too many attempts — please wait and try again')}),
                429, {'Retry-After': str(_retry_after)})
    if profile.get('has_password'):
        ok = bool(password) and database.verify_profile_password(pid, str(password))
    elif profile.get('has_pin'):
        ok = bool(pin) and database.verify_profile_pin(pid, str(pin))
    else:
        # nothing to prove it with: only an admin can link this one
        return jsonify({'success': False, 'error': _t('signIn.linkNeedsProof', 'Set a password or PIN first, or ask your admin to link it.')}), 400
    if not ok:
        reauth_limiter.record_failure(_ip, _who, _now)
        return jsonify({'success': False, 'error': _t('signIn.wrongCredential', 'That isn\'t right.')}), 401
    reauth_limiter.record_success(_ip, _who)
    result = proxy_signin.link(database, pid, user)
    if not result.ok:
        return jsonify({'success': False, 'error': _localize_signin_error(result.error)}), result.status
    session['proxy_user'] = user
    return jsonify({'success': True})


@bp.route('/api/auth/recovery-question', methods=['GET'])
@public
def auth_recovery_question():
    """Return the recovery security-question for a username (forgot-password flow).
    Generic when the user/question is absent — don't confirm which names exist."""
    closed = _closed_by_oidc_only()
    if closed:
        return closed
    try:
        username = (request.args.get('username') or '').strip()
        database = get_database()
        profile = database.get_profile_by_name(username) if username else None
        question = database.get_profile_recovery_question(profile['id']) if profile else None
        if not question:
            return jsonify({'success': False, 'error': _t('recovery.questionUnavailable', 'No recovery question available')}), 404
        return jsonify({'success': True, 'question': question})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/auth/recovery-reset', methods=['POST'])
@public
def auth_recovery_reset():
    """Reset a login password by answering the recovery question. Brute-force
    limited; a correct answer sets the new password and authenticates the session."""
    closed = _closed_by_oidc_only()
    if closed:
        return closed
    try:
        _ip = request.remote_addr or 'unknown'
        _now = time.time()
        data = request.json or {}
        username = (data.get('username') or '').strip()
        _locked, _retry_after = login_limiter.is_locked(_ip, username, _now)
        if _locked:
            return (jsonify({'success': False, 'error': _t('errors.tooManyAttempts', 'Too many attempts — please wait and try again')}),
                    429, {'Retry-After': str(_retry_after)})
        answer = data.get('answer') or ''
        new_password = data.get('new_password') or ''
        if not username or not answer or not new_password:
            return jsonify({'success': False, 'error': _t('recovery.fieldsRequired', 'Username, answer and new password are required')}), 400
        if len(new_password) < 6:
            return jsonify({'success': False, 'error': _t('recovery.passwordShort', 'New password must be at least 6 characters')}), 400

        database = get_database()
        profile = database.get_profile_by_name(username)
        if not profile or not database.verify_profile_recovery_answer(profile['id'], answer):
            login_limiter.record_failure(_ip, username, _now)
            return jsonify({'success': False, 'error': _t('recovery.incorrectAnswer', 'Incorrect answer')}), 401

        login_limiter.record_success(_ip, username)
        database.set_profile_password(profile['id'], new_password)
        # a reset password signs out every other browser on that profile
        database.bump_profile_session_epoch(profile['id'])
        from core.security.session_epoch import forget
        forget(profile['id'])
        session['login_authenticated'] = True
        session['profile_id'] = profile['id']
        # the epoch this sign-in counts under ("sign out everywhere" moves it)
        session['profile_epoch'] = (database.get_profile(profile['id']) or {}).get('session_epoch', 0)
        from core.security.devices import start_device
        start_device(session, database.add_profile_device, profile['id'],
                     request.headers.get('User-Agent', ''), request.remote_addr or '',
                     revoke_row=database.revoke_profile_device)
        session['device_owner'] = profile['id']
        session.pop('launch_pin_verified', None)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def create_blueprint() -> Blueprint:
    return bp
