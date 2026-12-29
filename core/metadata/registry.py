"""Metadata client registry and source selection.

Owns shared metadata client singletons, runtime client registration, and
canonical source selection. Package-internal code should use this module
instead of importing `web_server`.
"""

from __future__ import annotations

import threading
import hashlib
import time
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("metadata.registry")

MetadataClientFactory = Callable[[], Any]

METADATA_SOURCE_PRIORITY = ("deezer", "itunes", "spotify", "discogs", "hydrabase", "musicbrainz", "jiosaavn", "bandcamp")
METADATA_SOURCE_LABELS = {
    "spotify": "Spotify",
    "itunes": "iTunes",
    "deezer": "Deezer",
    "discogs": "Discogs",
    "hydrabase": "Hydrabase",
    "musicbrainz": "MusicBrainz",
    "jiosaavn": "JioSaavn",
}

_UNSET = object()
_client_cache_lock = threading.RLock()
_client_cache: Dict[str, Any] = {}

_runtime_clients_lock = threading.RLock()
_runtime_clients: Dict[str, Any] = {
    "spotify": None,
    "hydrabase": None,
}
_dev_mode_enabled_provider: Callable[[], bool] = lambda: False
_profile_spotify_credentials_provider: Callable[[int], Any] = lambda profile_id: None


# Experimental metadata sources: source name -> its config flag key. Each is
# opt-in (off by default) and individually toggleable. To add a new experimental
# provider, register it here — the gating helpers below then cover it everywhere
# (client routing, primary-source downgrade, search fan-out, quick-switch,
# watchlist, config-status, and the UI `_experimental` payload) automatically.
EXPERIMENTAL_SOURCES: Dict[str, str] = {
    "jiosaavn": "experimental.jiosaavn_enabled",
    "bandcamp": "experimental.bandcamp_enabled",
}


def is_experimental_source(source: Optional[str]) -> bool:
    """True when ``source`` is an opt-in experimental metadata source."""
    return (source or "").strip().lower() in EXPERIMENTAL_SOURCES


def is_source_enabled(source: Optional[str]) -> bool:
    """True unless ``source`` is an experimental source whose flag is off.

    Non-experimental sources are always considered enabled.
    """
    flag_key = EXPERIMENTAL_SOURCES.get((source or "").strip().lower())
    if flag_key is None:
        return True
    return bool(_get_config_value(flag_key, False))


def experimental_source_rejected(source: Optional[str]) -> bool:
    """True when ``source`` is experimental AND currently disabled.

    The single gate callers use to reject an explicit request for a
    disabled experimental source (returns False for every normal source).
    """
    return is_experimental_source(source) and not is_source_enabled(source)


def primary_metadata_source_rejection_error(source: Optional[str]) -> Optional[str]:
    """Return a user-facing error when ``source`` cannot be primary, else None."""
    if not source or not experimental_source_rejected(source):
        return None
    label = METADATA_SOURCE_LABELS.get(source, source)
    return (
        f"{label} is not enabled — turn it on under Settings → Advanced → Experimental."
    )


def resolve_settings_metadata_primary(
    experimental_in: Optional[dict],
    metadata_in: Optional[dict],
    get_config: Callable[[str], Any],
) -> tuple[Optional[str], Optional[str]]:
    """Validate prospective primary metadata source for a settings save.

    Returns ``(error_message, fallback_source_override)``. When the user disables
    an experimental source that remains the stored primary (without explicitly
    re-selecting it in the same payload), returns ``(None, default)`` so the
    save can reset primary without persisting other changes first.
    """
    jiosaavn_enabled = bool(get_config("experimental.jiosaavn_enabled"))
    if isinstance(experimental_in, dict) and "jiosaavn_enabled" in experimental_in:
        jiosaavn_enabled = bool(experimental_in["jiosaavn_enabled"])

    prospective_primary = get_config("metadata.fallback_source")
    if isinstance(metadata_in, dict) and "fallback_source" in metadata_in:
        prospective_primary = metadata_in["fallback_source"]

    if prospective_primary != "jiosaavn":
        return None, None

    if jiosaavn_enabled:
        return None, None

    explicitly_setting_primary = (
        isinstance(metadata_in, dict)
        and metadata_in.get("fallback_source") == "jiosaavn"
    )
    if explicitly_setting_primary:
        return primary_metadata_source_rejection_error("jiosaavn"), None

    return None, METADATA_SOURCE_PRIORITY[0]


def apply_primary_metadata_source(
    source: str,
    set_config: Callable[[str, Any], None],
) -> Optional[str]:
    """Persist primary metadata source from a UI id (e.g. ``spotify_free``, ``jiosaavn``).

    ``set_config`` receives dotted config keys such as ``metadata.fallback_source``.
    Returns an error message when the source is rejected, else None.
    """
    if source == "spotify_free":
        set_config("metadata.fallback_source", "spotify")
        set_config("metadata.spotify_free", True)
        return None

    err = primary_metadata_source_rejection_error(source)
    if err:
        return err

    set_config("metadata.fallback_source", source)
    set_config("metadata.spotify_free", False)
    return None


def experimental_status() -> Dict[str, bool]:
    """``{'<source>_enabled': bool}`` map for the UI ``_experimental`` payload."""
    return {f"{name}_enabled": is_source_enabled(name) for name in EXPERIMENTAL_SOURCES}


def is_jiosaavn_enabled() -> bool:
    """Back-compat shim — prefer ``is_source_enabled('jiosaavn')``."""
    return is_source_enabled("jiosaavn")


def register_runtime_clients(
    *,
    spotify_client: Any = _UNSET,
    hydrabase_client: Any = _UNSET,
    dev_mode_enabled_provider: Optional[Callable[[], bool]] = _UNSET,
) -> None:
    """Register app-owned runtime clients.

    `None` is a valid value and clears the registered client. Omitted
    arguments leave the current registration unchanged.
    """
    global _dev_mode_enabled_provider
    with _runtime_clients_lock:
        if spotify_client is not _UNSET:
            _runtime_clients["spotify"] = spotify_client
        if hydrabase_client is not _UNSET:
            _runtime_clients["hydrabase"] = hydrabase_client
        if dev_mode_enabled_provider is not _UNSET:
            _dev_mode_enabled_provider = dev_mode_enabled_provider or (lambda: False)


def register_profile_spotify_credentials_provider(
    provider: Optional[Callable[[int], Any]] = _UNSET,
) -> None:
    """Register a callable that returns per-profile Spotify credentials."""
    global _profile_spotify_credentials_provider
    with _runtime_clients_lock:
        if provider is not _UNSET:
            _profile_spotify_credentials_provider = provider or (lambda profile_id: None)


def get_registered_runtime_client(name: str) -> Any:
    with _runtime_clients_lock:
        return _runtime_clients.get(name)


def clear_cached_metadata_clients() -> None:
    """Clear lazily-created client singletons.

    Runtime clients registered by the host app stay in place.
    """
    with _client_cache_lock:
        _client_cache.clear()


def clear_cached_metadata_client(cache_key: str) -> None:
    """Clear one lazily-created client singleton by cache key."""
    with _client_cache_lock:
        _client_cache.pop(cache_key, None)


def clear_cached_profile_spotify_client(profile_id: int) -> None:
    """Clear any cached Spotify client for a specific profile."""
    prefix = f"spotify_profile::{profile_id}::"
    with _client_cache_lock:
        for key in [key for key in _client_cache if key.startswith(prefix)]:
            _client_cache.pop(key, None)


def _get_config_value(key: str, default: Any = None) -> Any:
    try:
        from core.settings import config_manager

        return config_manager.get(key, default)
    except Exception:
        return default


def _get_spotify_factory(client_factory: Optional[MetadataClientFactory]) -> MetadataClientFactory:
    if client_factory is not None:
        return client_factory
    from core.spotify_client import SpotifyClient

    return SpotifyClient


def _get_itunes_factory(client_factory: Optional[MetadataClientFactory]) -> MetadataClientFactory:
    if client_factory is not None:
        return client_factory
    from core.itunes_client import iTunesClient

    return iTunesClient


def _get_deezer_factory(client_factory: Optional[MetadataClientFactory]) -> MetadataClientFactory:
    if client_factory is not None:
        return client_factory
    from core.deezer_client import DeezerClient

    return DeezerClient


def _get_discogs_factory(client_factory: Optional[MetadataClientFactory]) -> MetadataClientFactory:
    if client_factory is not None:
        return client_factory
    from core.discogs_client import DiscogsClient

    return DiscogsClient


def _get_amazon_factory(client_factory: Optional[MetadataClientFactory]) -> MetadataClientFactory:
    if client_factory is not None:
        return client_factory
    from core.amazon_client import AmazonClient

    return AmazonClient


def _get_musicbrainz_factory(client_factory: Optional[MetadataClientFactory]) -> MetadataClientFactory:
    if client_factory is not None:
        return client_factory
    from core.musicbrainz_search import MusicBrainzSearchClient

    return MusicBrainzSearchClient


def _get_jiosaavn_factory(client_factory: Optional[MetadataClientFactory]) -> MetadataClientFactory:
    if client_factory is not None:
        return client_factory
    from core.jiosaavn_client import JioSaavnClient

    return JioSaavnClient


def _get_bandcamp_factory(client_factory: Optional[MetadataClientFactory]) -> MetadataClientFactory:
    if client_factory is not None:
        return client_factory
    from core.bandcamp_client import BandcampClient

    return BandcampClient


def get_spotify_client(client_factory: Optional[MetadataClientFactory] = None):
    """Get shared Spotify client.

    Prefers the app-registered runtime client. Falls back to a lazily
    cached singleton if no runtime client was registered.
    """
    runtime_client = get_registered_runtime_client("spotify")
    if runtime_client is not None:
        return runtime_client

    cache_key = "spotify"
    factory = _get_spotify_factory(client_factory)
    with _client_cache_lock:
        client = _client_cache.get(cache_key)
        if client is None:
            client = factory()
            _client_cache[cache_key] = client
        return client


def _build_profile_spotify_cache_key(profile_id: int, creds: Dict[str, Any]) -> str:
    fingerprint = hashlib.sha256(
        f"{profile_id}:{creds.get('client_id', '')}:{creds.get('client_secret', '')}:{creds.get('redirect_uri', '')}".encode(
            "utf-8"
        )
    ).hexdigest()
    return f"spotify_profile::{profile_id}::{fingerprint}"


def get_spotify_client_for_profile(profile_id: Optional[int] = None):
    """Get a profile-specific Spotify client or fall back to the global one.

    Shared-app model: a profile authenticates its OWN Spotify account through
    the GLOBAL app credentials (client_id/secret) and gets its own token cache
    (``.spotify_cache_profile_<id>``). A profile that set its own app creds
    (legacy) still works. A profile that hasn't connected — no token cache —
    falls back to the global/admin client, so nothing changes for them or for
    background workers (which run as profile 1)."""
    if profile_id is None or profile_id == 1:
        return get_spotify_client()

    try:
        creds = _profile_spotify_credentials_provider(profile_id) or {}
    except Exception:
        return get_spotify_client()

    import os
    cache_path = f"config/.spotify_cache_profile_{profile_id}"
    own_app = bool(creds.get("client_id") and creds.get("client_secret"))
    connected = os.path.exists(cache_path)
    # Build a per-profile client when the profile has its OWN app creds (legacy)
    # OR has connected via the shared app (its own token cache exists). A profile
    # with neither uses the global/admin client — so background workers and
    # unconnected users are unaffected.
    if not own_app and not connected:
        return get_spotify_client()

    # Effective OAuth app creds: the profile's own (legacy) else the global app.
    client_id = creds.get("client_id") or _get_config_value("spotify.client_id", "")
    client_secret = creds.get("client_secret") or _get_config_value("spotify.client_secret", "")
    redirect_uri = (creds.get("redirect_uri")
                    or _get_config_value("spotify.redirect_uri", "http://127.0.0.1:8888/callback"))
    if not client_id:
        return get_spotify_client()

    cache_key = _build_profile_spotify_cache_key(
        profile_id, {"client_id": client_id, "client_secret": client_secret, "redirect_uri": redirect_uri})
    with _client_cache_lock:
        client = _client_cache.get(cache_key)
        if client is not None and getattr(client, "sp", None) is not None:
            return client

    try:
        from core.spotify_client import SPOTIFY_OAUTH_SCOPE, SPOTIPY_KEEP_ANSWERS, SpotifyClient, normalize_spotify_oauth_config
        from spotipy.oauth2 import SpotifyOAuth
        import spotipy

        normalized_creds = normalize_spotify_oauth_config({
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
        })
        auth_manager = SpotifyOAuth(
            client_id=normalized_creds.get("client_id", client_id),
            client_secret=normalized_creds.get("client_secret", client_secret),
            redirect_uri=normalized_creds.get("redirect_uri", redirect_uri),
            scope=SPOTIFY_OAUTH_SCOPE,
            cache_path=cache_path,
            state=f"profile_{profile_id}",
        )

        profile_client = SpotifyClient()
        profile_client.sp = spotipy.Spotify(auth_manager=auth_manager, retries=0, requests_timeout=15,
                                            status_forcelist=SPOTIPY_KEEP_ANSWERS)
        from core.outage import guard_session
        guard_session(getattr(profile_client.sp, '_session', None), 'spotify')
        profile_client.user_id = None

        with _client_cache_lock:
            _client_cache[cache_key] = profile_client

        logger.info("Created per-profile Spotify client for profile %s", profile_id)
        return profile_client
    except Exception as e:
        logger.error("Failed to create per-profile Spotify client for profile %s: %s", profile_id, e)
        return get_spotify_client()


def get_deezer_client(client_factory: Optional[MetadataClientFactory] = None):
    """Get cached Deezer client keyed by current access token."""
    current_token = _get_config_value("deezer.access_token", None)
    cache_key = f"deezer::{current_token or ''}"
    factory = _get_deezer_factory(client_factory)
    with _client_cache_lock:
        client = _client_cache.get(cache_key)
        if client is None:
            client = factory()
            _client_cache[cache_key] = client
        return client


def get_itunes_client(client_factory: Optional[MetadataClientFactory] = None):
    """Get cached iTunes client."""
    cache_key = "itunes"
    factory = _get_itunes_factory(client_factory)
    with _client_cache_lock:
        client = _client_cache.get(cache_key)
        if client is None:
            client = factory()
            _client_cache[cache_key] = client
        return client


def get_discogs_client(
    token: Optional[str] = None,
    client_factory: Optional[MetadataClientFactory] = None,
):
    """Get cached Discogs client keyed by token."""
    if token is None:
        current_token = _get_config_value("discogs.token", "") or ""
    else:
        current_token = token or ""

    cache_key = f"discogs::{current_token}"
    factory = _get_discogs_factory(client_factory)
    with _client_cache_lock:
        client = _client_cache.get(cache_key)
        if client is None:
            client = factory(token=current_token or None)  # type: ignore[misc]
            _client_cache[cache_key] = client
        return client


def get_amazon_client(client_factory: Optional[MetadataClientFactory] = None):
    """Get cached Amazon Music client."""
    cache_key = "amazon"
    factory = _get_amazon_factory(client_factory)
    with _client_cache_lock:
        client = _client_cache.get(cache_key)
        if client is None:
            client = factory()
            _client_cache[cache_key] = client
        return client


def get_musicbrainz_client(client_factory: Optional[MetadataClientFactory] = None):
    """Get cached MusicBrainz primary source client."""
    cache_key = "musicbrainz"
    factory = _get_musicbrainz_factory(client_factory)
    with _client_cache_lock:
        client = _client_cache.get(cache_key)
        if client is None:
            client = factory()
            _client_cache[cache_key] = client
        return client


def get_jiosaavn_client(client_factory: Optional[MetadataClientFactory] = None):
    """Get cached JioSaavn metadata client keyed by base URL."""
    base_url = _get_config_value("jiosaavn.base_url", "https://saavn.sumit.co") or "https://saavn.sumit.co"
    cache_key = f"jiosaavn::{base_url.rstrip('/')}"
    factory = _get_jiosaavn_factory(client_factory)
    with _client_cache_lock:
        client = _client_cache.get(cache_key)
        if client is None:
            client = factory()
            _client_cache[cache_key] = client
        return client


def get_bandcamp_client(client_factory: Optional[MetadataClientFactory] = None):
    """Get cached Bandcamp client. Keyless — no config-dependent cache key."""
    cache_key = "bandcamp"
    factory = _get_bandcamp_factory(client_factory)
    with _client_cache_lock:
        client = _client_cache.get(cache_key)
        if client is None:
            client = factory()
            _client_cache[cache_key] = client
        return client


def is_hydrabase_enabled() -> bool:
    """Return True when Hydrabase is connected and app-enabled."""
    try:
        client = get_registered_runtime_client("hydrabase")
        if not client or not client.is_connected():
            return False
        return bool(_dev_mode_enabled_provider())
    except Exception:
        return False


def get_hydrabase_client(allow_fallback: bool = True, require_enabled: bool = True):
    """Return registered Hydrabase client or iTunes fallback."""
    try:
        client = get_registered_runtime_client("hydrabase")
        if client and client.is_connected():
            if not require_enabled or bool(_dev_mode_enabled_provider()):
                return client
    except Exception as e:
        logger.debug("hydrabase client lookup: %s", e)

    if allow_fallback:
        return get_itunes_client()
    return None


def get_configured_primary_source() -> str:
    """Return metadata.fallback_source as stored in config, without runtime downgrade.

    Unlike get_primary_source(), this never probes Spotify auth. Use at boot and
    anywhere blocking network I/O must be avoided (gunicorn worker import, Docker
    cold start when Spotify is unreachable).
    """
    _default = METADATA_SOURCE_PRIORITY[0]
    return _get_config_value("metadata.fallback_source", _default) or _default


def get_primary_source(spotify_client_factory: Optional[MetadataClientFactory] = None) -> str:
    """Return configured primary metadata source."""
    from core.boot_phase import is_boot_phase

    _default = METADATA_SOURCE_PRIORITY[0]

    if is_boot_phase():
        source = get_configured_primary_source()
        if experimental_source_rejected(source):
            if source != _default:
                logger.warning(
                    "Primary metadata source %r is not enabled; using %r instead",
                    source,
                    _default,
                )
            return _default
        return source

    source = get_configured_primary_source()

    if experimental_source_rejected(source):
        if source != _default:
            logger.warning(
                "Primary metadata source %r is not enabled; using %r instead",
                source,
                _default,
            )
        return _default

    if source == "spotify":
        try:
            spotify = get_spotify_client(client_factory=spotify_client_factory)
            if not spotify:
                return _spotify_stand_in(_default)
            # Availability, NOT auth: a user who picked Spotify Free
            # (metadata.spotify_free) has no credentials by design, so
            # is_spotify_authenticated() is False for them forever. Gating on it
            # here silently demoted their configured source to the default —
            # every caller then ran on Deezer while the UI still said Spotify,
            # and watchlist scans for artists the fallback can't resolve found
            # nothing. is_spotify_metadata_available() accepts real auth OR the
            # no-creds source, which is what the other availability gates
            # already use (see spotify_client's docstring on that method).
            #
            # Fall back to the auth probe when the object doesn't carry the
            # availability one: a client shape we don't recognise must keep its
            # old meaning, never be read as "Spotify is unavailable".
            probe = getattr(spotify, "is_spotify_metadata_available", None)
            if probe is None:
                probe = spotify.is_spotify_authenticated
            if not probe():
                return _spotify_stand_in(_default)
        except Exception:
            return _spotify_stand_in(_default)

    _note_spotify_back(source)
    return source


# #2486: while spotify is unavailable (a rate-limit ban and its cooldown, a
# lost sign-in) imports used the first source of the fixed list (deezer)
# without a word, while the setting still said spotify. the stand-in is a
# setting now (metadata.spotify_unavailable_source, empty: as before), and the
# switch is logged once per stretch, not on every call
_SPOTIFY_STAND_IN_KEY = "metadata.spotify_unavailable_source"
_stand_in_noted: Optional[str] = None


def _spotify_stand_in(default: str) -> str:
    global _stand_in_noted
    chosen = str(_get_config_value(_SPOTIFY_STAND_IN_KEY, "") or "").strip().lower()
    source = chosen if (chosen and chosen != "spotify" and chosen in METADATA_SOURCE_PRIORITY
                        and not experimental_source_rejected(chosen)) else default
    if _stand_in_noted != source:
        _stand_in_noted = source
        logger.warning("Spotify isn't available right now (a rate limit or the sign-in); "
                       "metadata comes from %s until it is back (Settings > Connections > "
                       "Metadata source, While Spotify is unavailable)", source)
    return source


def _note_spotify_back(source: str) -> None:
    global _stand_in_noted
    if source == "spotify" and _stand_in_noted is not None:
        _stand_in_noted = None
        logger.info("Spotify is available again: metadata comes from Spotify")


def get_primary_source_label() -> str:
    """Configured primary source for UI that *names* "your primary source" (the
    import-search fallback banner, etc.).

    Identical to ``get_primary_source()`` except it does NOT downgrade a no-auth
    Spotify Free user to the working fallback: Spotify Free (fallback_source=
    'spotify' + metadata.spotify_free) is reported as 'spotify', because that IS
    their configured source — even though free-text album search itself has no
    free-path implementation and legitimately falls back to another provider.
    ``get_primary_source()`` keeps the downgrade so client routing always yields a
    usable client; labels want the user's actual intent, not the fallback."""
    _default = METADATA_SOURCE_PRIORITY[0]
    source = _get_config_value("metadata.fallback_source", _default) or _default
    if source == "spotify" and _get_config_value("metadata.spotify_free", False):
        return "spotify"
    return get_primary_source()


def get_spotify_disconnect_source(configured_source: Optional[str] = None) -> str:
    """Return the active metadata source after Spotify is disconnected."""
    _default = METADATA_SOURCE_PRIORITY[0]
    source = configured_source if configured_source is not None else _get_config_value("metadata.fallback_source", _default)
    source = source or _default
    return _default if source == "spotify" else source


def get_metadata_source_label(source: str) -> str:
    """Return a human-readable label for a metadata source."""
    return METADATA_SOURCE_LABELS.get(source, "Unmapped")


def get_source_priority(preferred_source: str):
    """Return source priority with preferred source first."""
    ordered = []
    if preferred_source in METADATA_SOURCE_PRIORITY:
        ordered.append(preferred_source)

    for source in METADATA_SOURCE_PRIORITY:
        if source not in ordered:
            ordered.append(source)
    return ordered


def get_primary_client(
    *,
    spotify_client_factory: Optional[MetadataClientFactory] = None,
    itunes_client_factory: Optional[MetadataClientFactory] = None,
    deezer_client_factory: Optional[MetadataClientFactory] = None,
    discogs_client_factory: Optional[MetadataClientFactory] = None,
    amazon_client_factory: Optional[MetadataClientFactory] = None,
    musicbrainz_client_factory: Optional[MetadataClientFactory] = None,
    jiosaavn_client_factory: Optional[MetadataClientFactory] = None,
):
    """Return client for configured primary source."""
    return get_client_for_source(
        get_primary_source(spotify_client_factory=spotify_client_factory),
        spotify_client_factory=spotify_client_factory,
        itunes_client_factory=itunes_client_factory,
        deezer_client_factory=deezer_client_factory,
        discogs_client_factory=discogs_client_factory,
        amazon_client_factory=amazon_client_factory,
        musicbrainz_client_factory=musicbrainz_client_factory,
        jiosaavn_client_factory=jiosaavn_client_factory,
    )


def get_primary_source_status(
    *,
    spotify_client_factory: Optional[MetadataClientFactory] = None,
    itunes_client_factory: Optional[MetadataClientFactory] = None,
    deezer_client_factory: Optional[MetadataClientFactory] = None,
    discogs_client_factory: Optional[MetadataClientFactory] = None,
    amazon_client_factory: Optional[MetadataClientFactory] = None,
    musicbrainz_client_factory: Optional[MetadataClientFactory] = None,
    jiosaavn_client_factory: Optional[MetadataClientFactory] = None,
) -> Dict[str, Any]:
    """Return a generic status snapshot for the active primary metadata source."""
    from core.boot_phase import is_boot_phase

    source = _get_config_value("metadata.fallback_source", "deezer") or "deezer"
    if is_boot_phase():
        display_source = source
        if source == "spotify" and _get_config_value("metadata.spotify_free", False):
            display_source = "spotify_free"
        return {
            "source": display_source,
            "connected": False,
            "response_time": 0,
        }

    started = time.time()
    connected = False

    try:
        client = get_client_for_source(
            source,
            spotify_client_factory=spotify_client_factory,
            itunes_client_factory=itunes_client_factory,
            deezer_client_factory=deezer_client_factory,
            discogs_client_factory=discogs_client_factory,
            amazon_client_factory=amazon_client_factory,
            musicbrainz_client_factory=musicbrainz_client_factory,
            jiosaavn_client_factory=jiosaavn_client_factory,
        )
        if source == "spotify":
            connected = bool(client and client.is_spotify_authenticated())
            # No-auth composite (fallback_source='spotify' + metadata.spotify_free):
            # works without authentication, so treat the free path's availability
            # as "connected" too. (get_client_for_source() resolves free-served
            # clients itself now; the direct probe stays as the belt for a
            # client the resolver declined for any other reason.)
            if not connected and _get_config_value("metadata.spotify_free", False):
                free_client = client
                if free_client is None:
                    try:
                        free_client = get_spotify_client(client_factory=spotify_client_factory)
                    except Exception:
                        free_client = None
                try:
                    connected = bool(free_client and free_client.is_spotify_metadata_available())
                except Exception:
                    connected = False
        elif source == "hydrabase":
            connected = bool(client and (client.is_connected() if hasattr(client, "is_connected") else client.is_authenticated()))
        elif client is not None and hasattr(client, "is_authenticated"):
            connected = bool(client.is_authenticated())
        else:
            connected = client is not None
    except Exception:
        connected = False

    # Report the composite-aware source for DISPLAY: "Spotify (no auth)" is
    # stored as fallback_source='spotify' + metadata.spotify_free=true. The raw
    # 'spotify' is kept above for the connected/auth checks; consumers that
    # label the source (sidebar, dashboard card) get 'spotify_free' so they
    # stop mislabeling no-auth as plain Spotify.
    display_source = source
    if source == "spotify" and _get_config_value("metadata.spotify_free", False):
        display_source = "spotify_free"

    return {
        "source": display_source,
        "connected": connected,
        "response_time": round((time.time() - started) * 1000, 1),
    }


def get_client_for_source(
    source: str,
    *,
    spotify_client_factory: Optional[MetadataClientFactory] = None,
    itunes_client_factory: Optional[MetadataClientFactory] = None,
    deezer_client_factory: Optional[MetadataClientFactory] = None,
    discogs_client_factory: Optional[MetadataClientFactory] = None,
    amazon_client_factory: Optional[MetadataClientFactory] = None,
    musicbrainz_client_factory: Optional[MetadataClientFactory] = None,
    jiosaavn_client_factory: Optional[MetadataClientFactory] = None,
):
    """Return exact client for a source, or None if unavailable."""
    from core.boot_phase import is_boot_phase

    # Disabled experimental source — never hand back a client.
    if experimental_source_rejected(source):
        return None

    if source == "spotify":
        try:
            client = get_spotify_client(client_factory=spotify_client_factory)
            if is_boot_phase():
                return client if client and getattr(client, "sp", None) else None
            # Availability, not auth. is_spotify_metadata_available() is True
            # when officially authenticated OR when the 'Spotify (no auth)'
            # free source can serve — its docstring names availability gates
            # like this one as exactly where it belongs. For a plain-Spotify
            # user this is identical to the old is_spotify_authenticated()
            # check; for a Spotify-Free user it is the difference between
            # working and "provider is unavailable": the strict discography
            # path resolves its client HERE, and everything downstream
            # (provider_access's auth gate, the adapter's free search, the
            # client's own _free_active routing) is already free-aware.
            if client and client.is_spotify_metadata_available():
                return client
        except Exception as e:
            logger.debug("spotify client get_for_source: %s", e)
        return None

    if source == "deezer":
        return get_deezer_client(client_factory=deezer_client_factory)

    if source == "discogs":
        return get_discogs_client(client_factory=discogs_client_factory)

    if source == "hydrabase":
        return get_hydrabase_client(allow_fallback=False)

    if source == "itunes":
        return get_itunes_client(client_factory=itunes_client_factory)

    if source == "amazon":
        return get_amazon_client(client_factory=amazon_client_factory)

    if source == "musicbrainz":
        return get_musicbrainz_client(client_factory=musicbrainz_client_factory)

    if source == "jiosaavn":
        return get_jiosaavn_client(client_factory=jiosaavn_client_factory)

    if source == "bandcamp":
        return get_bandcamp_client()

    # Optional providers use their already-initialized enrichment client.
    # Never construct a second authenticated client or trigger a login here.
    from core.enrichment.services import get_service
    service = get_service(source)
    worker = service.get_worker() if service else None
    return getattr(worker, 'client', None)


def available_sources(candidates) -> list:
    """Which of ``candidates`` can actually serve right now.

    The UI needs this to avoid ASKING for a provider the user has switched
    off. The strict discography path treats an explicit source request as
    exclusive and fatal-if-unavailable — deliberately, because falling back
    would look up a foreign provider's artist id, miss, and search by NAME,
    which can serve a DIFFERENT artist's discography under this one's name.
    So the honest fix is to never pin a dead provider in the first place,
    and only this module knows which are alive.

    A provider that raises while resolving counts as unavailable — this
    feeds a UI affordance, never a correctness decision.
    """
    out = []
    for source in candidates or ():
        name = str(source or "").strip().lower()
        if not name:
            continue
        try:
            if get_client_for_source(name) is not None:
                out.append(name)
        except Exception as e:  # noqa: BLE001 - availability probe, never fatal
            logger.debug("available_sources: %s probe failed: %s", name, e)
    return out
