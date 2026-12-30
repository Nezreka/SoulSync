"""Which profile a web request acts as.

the old rule was ``session.get('profile_id', 1)``: no profile in the session
meant the admin. that turned three ordinary things into admin rights:

  * a member posting /api/profiles/logout (it popped profile_id, kept the
    login/launch-pin flags, and the next request was profile 1)
  * a member whose profile got deleted (the gate popped the stale id, and
    the next request was profile 1)
  * a fresh browser on a multi-profile install, before anyone picked a card

the rule now: a session profile wins. with none, a single-profile install is
still the admin (one person, trust the lan, nothing changes for them). with
more than one profile, or in login mode, no profile means no rights until one
is picked.

pure so the matrix is unit-testable without the app.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Optional

logger = logging.getLogger(__name__)


def resolve_session_profile(*, session_pid, login_mode: bool,
                            profile_count: int) -> Optional[int]:
    """the profile id this request acts as, or None for no rights."""
    try:
        pid = int(session_pid) if session_pid is not None else None
    except (TypeError, ValueError):
        pid = None
    if pid is not None and pid > 0:
        return pid
    if login_mode:
        return None
    if profile_count <= 1:
        return 1
    return None


# oauth callbacks carry their profile in the state param and can land on a
# host with no session cookie, so they stay open. so does /status (uptime
# monitors poll it).
_DATA_PREFIXES = ('/api/', '/stream/', '/auth/')

# what a browser with no profile picked yet may still reach: the page shell,
# the picker and the unlock flows. the same shape as the launch lock's list.
_ALLOWED_GET = frozenset({
    '/api/profiles',
    '/api/profiles/current',
    '/api/setup/status',
    '/api/auth/recovery-question',
    '/api/auth/plex/available',      # sign in with plex: show the button or not
    '/api/auth/oidc/available',      # sign in with oidc: show the button, last error
    '/api/auth/oidc/start',          # sign in with oidc: off to the provider
    '/api/auth/oidc/callback',       # sign in with oidc: back from the provider
})

_ALLOWED_POST = frozenset({
    '/api/profiles/select',
    '/api/profiles/verify-launch-pin',
    '/api/profiles/reset-pin-via-credential',
    '/api/profiles/logout',
    '/api/auth/login',
    '/api/auth/logout',
    '/api/auth/recovery-reset',
    '/api/auth/plex/start',          # sign in with plex: the pin, bound to this session
    '/api/auth/plex/check',          # sign in with plex: poll it, sign in on approval
    '/api/auth/plex/home',           # sign in with plex: the plex home user picked (#2612)
})


def is_open_profile_path(path: str, method: str) -> bool:
    """paths every gate leaves open: accepting an invite link (the token is
    the credential, an admin minted it), a profile's video calendar feed (same,
    its token), the signed stream routes (same, the token in the url, minted
    for one profile and one item), and a profile's avatar image, which the
    picker draws before anyone is signed in."""
    import re
    method = (method or 'GET').upper()
    if path.startswith('/api/invite/') and method in ('GET', 'POST'):
        return True
    # a one-time share link: its page, and what its token opens
    # (core/player/share_links.py checks it)
    if re.match(r'^/share/[\w-]+$', path) and method in ('GET', 'HEAD'):
        return True
    if path.startswith('/api/shared/') and method in ('GET', 'HEAD', 'POST'):
        return True
    # the signed stream routes (chromecast's cast-stream/cast-hls and the
    # header-less player's token-stream): the HMAC ?ct= token in the url is
    # the credential, scoped to one profile, one item and one part. a player
    # fetching one has no session to unlock the launch PIN or sign in with,
    # so every gate leaves these open and the route checks the token itself.
    # reads only: anything but a stream fetch stays closed
    if method in ('GET', 'HEAD', 'OPTIONS') and (
        path.startswith('/api/player/cast-stream/') or path.startswith('/api/player/cast-hls/')
        or path.startswith('/api/player/token-stream/')
        or path.startswith('/api/player/token-transcode/')
    ):
        return True
    # a device redeeming its pairing code (the code is the credential, an
    # admin minted it; api/devices.py redeem_code)
    if path == '/api/devices/redeem' and method == 'POST':
        return True
    # a Processync worker opening a pairing claim (the claim is bound to
    # the worker's own key and does nothing until an admin approves it;
    # api/workers.py open_claim)
    if path == '/api/workers/claims' and method == 'POST':
        return True
    # pairing on the home network: finding the server and its sealed answer
    # (the routes refuse anything outside the home; api/devices.py local_*)
    if (path, method) in (('/api/devices/local/hello', 'GET'), ('/api/devices/local/lookup', 'POST')):
        return True
    # the reachability check's one-time URL (the nonce only lives in this
    # process and the answer is the nonce itself; api/devices.py)
    if method == 'GET' and path.startswith('/api/devices/reachability/'):
        return True
    # the server proving its address is its own: public and signed, the app
    # and the tunnel check fetch it with no profile (api/remote_access.py)
    if method == 'GET' and path == '/api/devices/whoami':
        return True
    # a header-less player on a friend's title: the friend's own signed ?ct=
    # token is the credential (api/friend_place.py visit_by_token)
    if method in ('GET', 'HEAD') and re.match(r'^/api/friends/\d+/api/player/token-', path or ''):
        return True
    # another SoulSync server: linking with a code, or a linked friend saying
    # hello. each request is signed by that server's key and the route checks
    # it, and only answers on the connect port (api/friend_servers.py)
    if method == 'POST' and path in ('/api/friend-servers/peer/link', '/api/friend-servers/peer/contact',
                                     '/api/friend-servers/peer/unlink'):
        return True
    # the video calendar's iCal feed: calendar apps fetch it with no cookie, and
    # the token in the path is the credential (the route refuses unknown ones)
    from core.video.calendar_feed import is_feed_path
    if is_feed_path(path, method):
        return True
    # a playlist lidarr follows: the same, its secret is in the path
    from core.playlists.lidarr_feed import is_feed_path as is_playlist_feed_path
    if is_playlist_feed_path(path, method):
        return True
    # what a profile plays, for the helper next to its Discord: the same
    from core.playback.discord_status import is_link_path as is_discord_path
    if is_discord_path(path, method):
        return True
    return method == 'GET' and re.fullmatch(r'/api/profiles/\d+/avatar', path or '') is not None


def no_profile_request_is_blocked(path: str, method: str) -> bool:
    """True when a request with no profile must be turned away."""
    path = path or ''
    method = (method or 'GET').upper()
    # page shells (deep links like /library) render the picker themselves;
    # only these carry data or act for a profile
    if not path.startswith(_DATA_PREFIXES):
        return False
    # key-authed public api: the key is the credential there
    if path.startswith('/api/v1/') and not path.startswith('/api/v1/api-keys-internal'):
        return False
    # signed short-lived stream endpoints (Chromecast's, and the header-less
    # player's token-stream): the HMAC ?ct= token is the credential there.
    # HEAD rides on the whole block: a player probing the bytes before it
    # plays sends one, and the cast answers already advertise it as a
    # method they take
    if method in ('GET', 'HEAD', 'OPTIONS') and (
        path.startswith('/api/player/cast-stream/') or path.startswith('/api/player/cast-hls/')
        or path.startswith('/api/player/token-stream/')
        or path.startswith('/api/player/token-transcode/')
    ):
        return False
    if method == 'GET' and path in _ALLOWED_GET:
        return False
    if is_open_profile_path(path, method):
        return False
    if method == 'POST' and path in _ALLOWED_POST:
        return False
    return True


def client_gate_rules() -> dict:
    """the rules above, for profile-api-gate.js. the browser holds a call the
    server would 401 until a profile is picked, and needs the same open list:
    a path missing from a copy would hang the picker (#1763)."""
    from core.permissions import PAGE_EXCLUSIVE_APIS
    return {
        'data_prefixes': list(_DATA_PREFIXES),
        'open_get': sorted(_ALLOWED_GET),
        'open_post': sorted(_ALLOWED_POST),
        'page_apis': [list(pair) for pair in PAGE_EXCLUSIVE_APIS],
    }


__all__ = ['resolve_session_profile', 'no_profile_request_is_blocked', 'is_open_profile_path',
           'client_gate_rules', 'keep_stamp']


# what the page shell needs to draw the sidebar before the profile fetch
# lands (#2156). nothing secret: the same fields /api/profiles/current hands
# this session anyway.
_BOOT_PROFILE_FIELDS = ('id', 'is_admin', 'allowed_pages', 'allowed_sides', 'can_download', 'home_page', 'theme')


# the permissions webui/static/early-data.js checks before it asks for a
# page's first data from <head>: the @requires of the routes it may start
EARLY_DATA_PERMISSIONS = ('music.access', 'music.discover', 'music.library', 'music.plugins', 'movies.access',
                          'tv.access', 'anime.access', 'books.access', 'podcasts.access')


def boot_profile(profile_id, get_profile, can=None) -> Optional[dict]:
    """the slice of the request's profile the page renders in, or None.

    profile_id is what the request acts as (g.profile_id: None when signed
    out, locked or nobody picked). None means the page hides the nav until
    init.js knows who it is, so a member never sees the admin's sidebar.
    can: permission -> bool for this request (core.permissions.can); when
    given, out['can'] holds EARLY_DATA_PERMISSIONS, so early-data.js never
    starts a call the route would refuse.
    """
    if not profile_id:
        return None
    try:
        profile = get_profile(int(profile_id))
    except Exception as e:
        logger.debug("boot profile lookup failed: %s", e)
        return None
    if not profile:
        return None
    # a turned off member is about to be signed out, not shown a sidebar
    if profile.get('disabled') and not profile.get('is_admin'):
        return None
    out = {k: profile.get(k) for k in _BOOT_PROFILE_FIELDS}
    out['is_admin'] = bool(out['is_admin'])
    out['can_download'] = out['can_download'] is not False and out['can_download'] != 0
    out['theme'] = out.get('theme') or 'dark'
    if can is not None:
        granted = {}
        for perm in EARLY_DATA_PERMISSIONS:
            try:
                granted[perm] = bool(can(perm))
            except Exception as e:  # noqa: BLE001 - unknown means no early call
                logger.debug("boot permission %s failed: %s", perm, e)
                granted[perm] = False
        out['can'] = granted
    return out


def keep_stamp(profile_id, perms, *, guest: bool, sides_off=(), build='', secret='') -> Optional[str]:
    """whose the answers are that a browser keeps for its next visit
    (webui/src/app/kept-answers.ts), or None when it may keep nothing.

    another profile, other rights, a side turned off, another server or another
    build (its answers may look different) gives another stamp, and the browser
    throws away what it has. a guest's screen is anybody's, and rights that
    couldn't be read are no rights.
    """
    if not profile_id or guest or perms is None:
        return None
    said = json.dumps([int(profile_id), perms, sorted(sides_off), str(build)], sort_keys=True, default=sorted)
    key = secret if isinstance(secret, bytes) else str(secret or '').encode()
    return hmac.new(key, said.encode(), hashlib.sha256).hexdigest()[:24]


def counted_profiles(profiles, *, setup_done: bool = True) -> int:
    """the profiles that decide whether a request with no session is the
    admin's: every one but the built-in guest while it's switched off. 3.7.1
    made the guest on first boot, which made every single-user install look
    like two profiles, and their tokenless scripts got 401 (#2428).

    until setup is finished the guest doesn't count at all: the browser
    running setup is the admin's, and with the guest on it got 401
    profile_required on its first save (#2578)"""
    return sum(1 for p in (profiles or [])
               if not ((p or {}).get('is_guest') and (not setup_done or (p or {}).get('disabled'))))
