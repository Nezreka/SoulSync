"""The words Settings > System prints about security, ReadMeABook and the
sidebar weather: PIN, password, recovery, sign-in checks, weather condition
names and route errors, read in the language of the current request.

Same shape as ``core/tasks_i18n.py``: status codes, error codes, JSON keys,
header names, WMO codes, profile names and every value the page branches on
stay as they are; only the words a person reads go through the catalog.

* No request context (a worker, a script, a test): the English fallback.
* A key the catalog does not carry: the fallback unchanged.
* English sentences raised in core modules (the OIDC/Plex/proxy sign-in
  helpers, ReadMeABook sync) are relabelled here at the API boundary, so the
  English output stays byte for byte as it was.
"""

from __future__ import annotations

import re
from typing import Any, Dict

from core.settings_i18n import text

SECURITY_PREFIX = 'settings.server.security.'
WEATHER_PREFIX = 'settings.server.weather.'
READ_PREFIX = 'settings.server.readmeabook.'


def security_text(key: str, fallback: str, **params: Any) -> str:
    """``security`` words: PIN, password, recovery, sign-in, profile security."""
    return text(SECURITY_PREFIX + key, fallback, **params)


def weather_text(key: str, fallback: str, **params: Any) -> str:
    """``weather`` words: WMO condition names and the /api/weather errors."""
    return text(WEATHER_PREFIX + key, fallback, **params)


def read_text(key: str, fallback: str, **params: Any) -> str:
    """``readmeabook`` words: the ReadMeABook card's errors."""
    return text(READ_PREFIX + key, fallback, **params)


# ── ReadMeABook: sentences raised in core.readmeabook.sync ────────────────

_RMAB_ERROR_FIXED: Dict[str, str] = {
    "Pick the profile unmatched ReadMeABook requests are filed under first.": 'errors.pickProfileFirst',
    "That profile doesn't exist.": 'errors.profileMissing',
    "That profile is switched off.": 'errors.profileOff',
    "The Guest profile can't be mapped.": 'errors.guestProfile',
    "SoulSync hasn't seen that ReadMeABook user yet. Run the test first.": 'errors.userNotSeen',
    "Map this ReadMeABook user to a profile first.": 'errors.mapFirst',
    "Could not reach ReadMeABook": 'errors.couldNotReach',
    "Add the ReadMeABook URL and an admin API token first.": 'errors.addConfigFirst',
    "profile_id must be a profile's id or null": 'errors.badProfileId',
}

_RMAB_READ_OLDER = re.compile(
    r"^Couldn't read ReadMeABook to find older requests: (?P<error>.+)$"
)


def localize_readmeabook_error(message: Any) -> Any:
    """The translated ReadMeABook error for a known English sentence; anything
    else as it came."""
    if not isinstance(message, str) or not message:
        return message
    leaf = _RMAB_ERROR_FIXED.get(message)
    if leaf:
        return read_text(leaf, message)
    m = _RMAB_READ_OLDER.match(message)
    if m:
        return read_text('errors.readOlderFailed', message, error=m.group('error'))
    return message


# ── sign-in: sentences raised in core.security* ────────────────────────────

_SIGNIN_ERROR_FIXED: Dict[str, str] = {
    "Couldn't reach the sign-in provider. Try again in a moment.": 'signIn.providerUnreachable',
    "The sign-in provider's settings don't match its issuer url": 'signIn.providerIssuerMismatch',
    "The sign-in provider's discovery document is incomplete": 'signIn.providerDiscoveryIncomplete',
    "The sign-in provider doesn't say it supports PKCE (S256), which a client without a secret needs":
        'signIn.providerNoPkce',
    "Sign-in expired. Try again.": 'signIn.expired',
    "The sign-in provider needs a client authentication SoulSync doesn't support":
        'signIn.providerUnsupportedAuth',
    "The sign-in provider refused the sign-in. Try again.": 'signIn.providerRefusedTryAgain',
    "The sign-in provider sent an unreadable token": 'signIn.unreadableToken',
    "The sign-in token came from the wrong provider": 'signIn.tokenWrongProvider',
    "The sign-in token wasn't meant for SoulSync": 'signIn.tokenWrongAudience',
    "The sign-in token has no expiry": 'signIn.tokenNoExpiry',
    "The sign-in token has expired. Try again.": 'signIn.tokenExpired',
    "The sign-in token doesn't say who you are": 'signIn.tokenNoIdentity',
    "The session can't be renewed": 'signIn.sessionNotRenewed',
    "Couldn't reach the sign-in provider": 'signIn.providerUnreachableShort',
    "The sign-in provider refused to renew the session": 'signIn.renewRefused',
    "The renewed session is for another account": 'signIn.renewOtherAccount',
    "Couldn't check the account's groups": 'signIn.checkGroupsFailed',
    "The account is no longer in the required group": 'signIn.notInGroup',
    "The sign-in provider didn't say how long the session lasts": 'signIn.sessionNoLifetime',
    "The sign-in provider didn't say when you signed in, so it can't confirm it's you":
        'signIn.sessionNoAuthTime',
    "The sign-in provider used an old sign-in. Sign in there again.": 'signIn.oldSignIn',
    "Your account isn't allowed to use SoulSync. Ask your admin.": 'signIn.accountNotAllowed',
    "This profile is turned off. Ask your admin.": 'signIn.profileDisabledAskAdmin',
    "Your account isn't linked to a SoulSync profile yet. Ask your admin.": 'signIn.accountNotLinked',
    "Couldn't create a profile for your account": 'signIn.createProfileFailed',
    "That account is connected to another SoulSync profile": 'signIn.accountConnectedOther',
    "Couldn't save the connection": 'signIn.saveConnectionFailed',
    "That account already has a SoulSync profile. Sign in instead.": 'signIn.accountHasProfile',
    "Couldn't create your profile": 'signIn.createYourProfileFailed',
    "That Plex account doesn't have access to this server": 'signIn.plexNoServerAccess',
    "SoulSync has no admin profile to sign you in to": 'signIn.plexNoAdmin',
    "This Plex account can't sign in as an admin profile": 'signIn.plexAdminCannot',
    "Your Plex account isn't linked to a SoulSync profile yet. Ask your admin.":
        'signIn.plexNotLinked',
    "Couldn't create a profile for your Plex account": 'signIn.plexCreateProfileFailed',
    "That's the server owner's Plex account. Connect your own.": 'signIn.plexOwnerAccount',
    "That Plex account is connected to another SoulSync profile": 'signIn.plexConnectedOther',
    "Couldn't save the Plex connection": 'signIn.plexSaveConnectionFailed',
    "That isn't a username the proxy could send.": 'signIn.proxyBadUsername',
    "Profile not found": 'errors.profileNotFound',
    "The Guest profile can't be linked.": 'signIn.guestCantLink',
    "That proxy username is linked to another profile.": 'signIn.proxyLinkedOther',
    "Couldn't save the link.": 'signIn.proxySaveFailed',
    "Sign-in is OIDC only on this server. Use the sign-in button for your provider.":
        'signIn.oidcOnlyRefused',
    "Login mode is on — give this profile a login password so they can sign in.":
        'errors.loginModeNeedsPassword',
}

_SIGNIN_PROVIDER_HTTPS = re.compile(r"^The provider's (?P<what>.+) must use https$")


def localize_signin_error(message: Any) -> Any:
    """The translated sign-in / profile refusal for a known English sentence;
    anything else as it came."""
    if not isinstance(message, str) or not message:
        return message
    leaf = _SIGNIN_ERROR_FIXED.get(message)
    if leaf:
        return security_text(leaf, message)
    m = _SIGNIN_PROVIDER_HTTPS.match(message)
    if m:
        return security_text('signIn.providerMustUseHttps', message,
                             what=m.group('what'))
    return message


__all__ = [
    'SECURITY_PREFIX', 'WEATHER_PREFIX', 'READ_PREFIX',
    'security_text', 'weather_text', 'read_text',
    'localize_readmeabook_error', 'localize_signin_error',
]
