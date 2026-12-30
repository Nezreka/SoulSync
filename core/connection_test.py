"""Service connection test — lifted from web_server.py.

The function body is byte-identical to the original. download_orchestrator,
qobuz_enrichment_worker, hydrabase_client, docker_resolve_url, and
docker_resolve_path are injected at runtime because they live in
web_server.py and are constructed there.
"""
import logging
import os

import requests

from core import settings_i18n
from core.settings import config_manager
from core.jellyfin_client import JellyfinClient
from core.metadata.registry import get_primary_source
from core.plex_client import PlexClient
from core.spotify_client import SpotifyClient
from core.tidal_client import TidalClient
from utils.async_helpers import run_async

logger = logging.getLogger(__name__)


def _get_metadata_fallback_source():
    """Mirror of web_server._get_metadata_fallback_source — delegates to registry."""
    return get_primary_source()


# Injected at runtime via init().
download_orchestrator = None
qobuz_enrichment_worker = None
hydrabase_client = None
docker_resolve_url = None
docker_resolve_path = None


def init(
    download_orchestrator_obj,
    qobuz_worker,
    hydrabase_client_obj,
    docker_resolve_url_fn,
    docker_resolve_path_fn,
):
    """Bind web_server-side helpers/globals so the lifted body can resolve them."""
    global download_orchestrator, qobuz_enrichment_worker, hydrabase_client
    global docker_resolve_url, docker_resolve_path
    download_orchestrator = download_orchestrator_obj
    qobuz_enrichment_worker = qobuz_worker
    hydrabase_client = hydrabase_client_obj
    docker_resolve_url = docker_resolve_url_fn
    docker_resolve_path = docker_resolve_path_fn


# Prefix on a message that means "this works, but something needs your
# attention". A test can succeed and still have something worth saying, and
# collapsing that into pass/fail is how a broken cookie file ended up drawing a
# red light on a source that downloads perfectly well.
WARNING_MARKER = "\u26a0"


def _msg(key: str, fallback: str, lang=None, **params):
    """A message in `lang` (None = the request's language); English fallback when unknown."""
    return settings_i18n.text(f'settings.server.conn.{key}', fallback, lang, **params)


def run_service_test(service, test_config, lang=None):
    """
    Performs the actual connection test for a given service.
    This logic is adapted from your ServiceTestThread.
    It temporarily modifies the config, runs the test, then restores the config.
    """
    original_config = {}
    try:
        # 1. Save original config for the specific service
        original_config = config_manager.get(service, {})

        # 2. Temporarily set the new config for the test (with Docker URL resolution)
        for key, value in test_config.items():
            # Apply Docker URL resolution for URL/URI fields
            if isinstance(value, str) and ('url' in key.lower() or 'uri' in key.lower()):
                value = docker_resolve_url(value)
            config_manager.set(f"{service}.{key}", value)

        # 3. Run the test with the temporary config
        if service == "spotify":
            temp_client = SpotifyClient()
            
            # Check if Spotify credentials are configured
            spotify_config = config_manager.get('spotify', {})
            spotify_configured = bool(spotify_config.get('client_id') and spotify_config.get('client_secret'))
            
            if temp_client.is_authenticated():
                 # Determine which source is active
                 if temp_client.is_spotify_authenticated():
                     return True, _msg('spotifyOk', "Spotify connection successful!", lang)
                 else:
                     # Spotify-Free (no-auth) metadata path: officially unauthenticated,
                     # but the no-creds source is selected and available. Report it as the
                     # working source rather than the generic Deezer/Discogs/iTunes fallback.
                     try:
                         spotify_free_available = temp_client.is_spotify_metadata_available()
                     except Exception:
                         spotify_free_available = False
                     if spotify_free_available:
                         return True, _msg('spotifyNoAuthOk', "Spotify (no-auth) connection successful!", lang)
                     # Using a different fallback metadata source
                     fb_src = _get_metadata_fallback_source()
                     fallback_name = 'Deezer' if fb_src == 'deezer' else 'Discogs' if fb_src == 'discogs' else 'iTunes'
                     if spotify_configured:
                         return True, _msg('spotifyFallbackConfigured', f"{fallback_name} connection successful! (Spotify configured but not authenticated)", lang, name=fallback_name)
                     else:
                         return True, _msg('spotifyFallbackNotConfigured', f"{fallback_name} connection successful! (Spotify not configured)", lang, name=fallback_name)
            else:
                 return False, _msg('spotifyAuthFailed', "Music service authentication failed. Check credentials and complete OAuth flow in browser if prompted.", lang)
        elif service == "tidal_download":
            # the download source (#2616): its own oauth session in the
            # orchestrator, not the metadata client's api keys. tested on its
            # own, so another source in hybrid mode can't answer for it
            if download_orchestrator is None:
                return False, _msg('downloadOrchestratorFailed', "Download orchestrator failed to initialize. Check server logs for startup errors.", lang)
            tidal_dl = download_orchestrator.client("tidal") if hasattr(download_orchestrator, 'client') else None
            if tidal_dl is None:
                return False, _msg('tidalDownloadNotLoaded', "The Tidal download source isn't loaded. Check server logs for startup errors.", lang)
            try:
                import tidalapi as _tidalapi  # noqa: F401
            except ImportError:
                return False, _msg('tidalapiMissing', "Tidal downloads need the tidalapi package, which isn't installed.", lang)
            if not tidal_dl.is_authenticated():
                return False, _msg('tidalDownloadSignedOut', "Tidal isn't signed in for downloads. Press Authenticate and finish the sign in on Tidal's page.", lang)
            return True, _msg('tidalDownloadReady', "Tidal download source signed in. Downloads will use this session.", lang)
        elif service == "tidal":
            temp_client = TidalClient()
            if temp_client.is_authenticated():
                user_info = temp_client.get_user_info()
                username = user_info.get('display_name', 'Tidal User') if user_info else 'Tidal User'
                return True, _msg('tidalConnected', f"Tidal connection successful! Connected as: {username}", lang, username=username)
            else:
                return False, _msg('tidalAuthFailed', "Tidal authentication failed. Please use the 'Authenticate' button and complete the flow in your browser.", lang)
        elif service == "plex":
            temp_client = PlexClient()
            if temp_client.is_connected():
                return True, _msg('plexConnected', f"Successfully connected to Plex server: {temp_client.server.friendlyName}", lang, server=temp_client.server.friendlyName)
            else:
                return False, _msg('plexConnectFailed', "Could not connect to Plex. Check URL and Token.", lang)
        elif service == "jellyfin":
            temp_client = JellyfinClient()
            if temp_client.is_connected():
                # FIX: Check if server_info exists before accessing it.
                server_name = "Unknown Server"
                if hasattr(temp_client, 'server_info') and temp_client.server_info:
                    server_name = temp_client.server_info.get('ServerName', 'Unknown Server')
                return True, _msg('jellyfinConnected', f"Successfully connected to Jellyfin server: {server_name}", lang, server=server_name)
            elif getattr(temp_client, 'no_music_library', False) is True:
                return False, _msg('jellyfinNoMusic', "Connected to Jellyfin, but none of its users can see a Music library. Films and shows don't need one: their Jellyfin is set in the video settings.", lang)
            else:
                # Say what actually happened. The same generic line for a
                # 401, a 404 and an unreachable host is why a server that had
                # simply stopped accepting the old auth header looked like a
                # mistyped URL (#1232).
                detail = getattr(temp_client, 'last_error', '') or ''
                base = _msg('jellyfinConnectFailed', "Could not connect to Jellyfin. Check URL and API Key.", lang)
                return False, f"{base} ({detail})" if detail else base
        elif service == "navidrome":
            # Test Navidrome connection using Subsonic API
            base_url = test_config.get('base_url', '')
            username = test_config.get('username', '')
            password = test_config.get('password', '')

            if not all([base_url, username, password]):
                return False, _msg('navidromeMissingFields', "Missing Navidrome URL, username, or password.", lang)

            try:
                import hashlib
                import random
                import string

                # Generate salt and token for Subsonic API authentication
                salt = ''.join(random.choices(string.ascii_letters + string.digits, k=6))
                token = hashlib.md5((password + salt).encode()).hexdigest()

                # Test ping endpoint
                url = f"{base_url.rstrip('/')}/rest/ping"
                response = requests.get(url, params={
                    'u': username,
                    't': token,
                    's': salt,
                    'v': '1.16.1',
                    'c': 'SoulSync',  # one player in navidrome, not two (#2005)
                    'f': 'json'
                }, timeout=5)

                if response.status_code == 200:
                    data = response.json()
                    if data.get('subsonic-response', {}).get('status') == 'ok':
                        server_version = data.get('subsonic-response', {}).get('version', 'Unknown')
                        return True, _msg('navidromeConnected', f"Successfully connected to Navidrome server (v{server_version})", lang, version=server_version)
                    else:
                        error = data.get('subsonic-response', {}).get('error', {})
                        return False, _msg('navidromeAuthFailed', f"Navidrome authentication failed: {error.get('message', 'Unknown error')}", lang, message=error.get('message', 'Unknown error'))
                else:
                    return False, _msg('navidromeHttpError', f"Could not connect to Navidrome server (HTTP {response.status_code})", lang, status=response.status_code)

            except Exception as e:
                return False, _msg('navidromeError', f"Navidrome connection error: {str(e)}", lang, error=str(e))
        elif service == "music_assistant":
            base_url = (test_config.get('base_url') or '').strip()
            token = (test_config.get('token') or '').strip()
            if not base_url or not token:
                return False, _msg('musicAssistantMissingFields', "Missing Music Assistant URL or token.", lang)
            try:
                from core.music_assistant_client import MusicAssistantClient
                client = MusicAssistantClient()
                client.base_url = base_url.rstrip('/')
                client.token = token
                client.source_instance = (test_config.get('source_instance') or '').strip() or None
                return client.test_connection()
            except Exception as e:
                return False, _msg('musicAssistantError', f"Music Assistant connection error: {str(e)}", lang, error=str(e))
        elif service == "soulsync":
            transfer_path = docker_resolve_path(config_manager.get('soulseek.transfer_path', './Transfer'))
            if os.path.isdir(transfer_path):
                # Quick check — count a few audio files to confirm it's a music folder
                audio_exts = {'.mp3', '.flac', '.ogg', '.opus', '.m4a', '.aac', '.wav'}
                count = 0
                found_enough = False
                for _root, _dirs, files in os.walk(transfer_path):
                    for f in files:
                        if os.path.splitext(f)[1].lower() in audio_exts:
                            count += 1
                            if count >= 10:
                                found_enough = True
                                break
                    if found_enough:
                        break
                suffix = (
                    _msg('soulsyncAudioCount', f" ({count}+ audio files)", lang, count=count)
                    if count > 0
                    else _msg('soulsyncLibraryEmpty', " (empty)", lang)
                )
                return True, _msg('soulsyncReady', f"SoulSync standalone ready! Music library folder: {transfer_path}", lang, path=transfer_path) + suffix
            else:
                return False, _msg('soulsyncLibraryMissing', f"Music library folder not found: {transfer_path}", lang, path=transfer_path)
        elif service == "soulseek":
            if download_orchestrator is None:
                return False, _msg('downloadOrchestratorFailed', "Download orchestrator failed to initialize. Check server logs for startup errors.", lang)

            # Test the orchestrator's configured download source (not just Soulseek)
            download_mode = config_manager.get('download_source.mode', 'hybrid')

            if run_async(download_orchestrator.check_connection()):
                # Success message based on active mode
                mode_messages = {
                    'soulseek': _msg('soulseekReady', "Successfully connected to Soulseek network via slskd.", lang),
                    'youtube': _msg('youtubeReady', "YouTube download source ready.", lang),
                    'tidal': _msg('tidalDlReady', "Tidal download source ready.", lang),
                    'qobuz': _msg('qobuzDlReady', "Qobuz download source ready.", lang),
                    'hifi': _msg('hifiDlReady', "HiFi download source ready.", lang),
                    'deezer_dl': _msg('deezerDlReady', "Deezer download source ready.", lang),
                    'amazon': _msg('amazonDlReady', "Amazon download source ready.", lang),
                    'lidarr': _msg('lidarrDlReady', "Lidarr download source ready.", lang),
                    'soundcloud': _msg('soundcloudDlReady', "SoundCloud download source ready.", lang),
                    'torrent': _msg('torrentDlReady', "Torrent download source ready.", lang),
                    'usenet': _msg('usenetDlReady', "Usenet download source ready.", lang),
                    'hybrid': _msg('hybridDlReady', "Download sources ready (Hybrid mode).", lang)
                }
                message = mode_messages.get(download_mode, _msg('dlSourceConnected', "Download source connected.", lang))
                return True, message
            else:
                # Failure message based on active mode
                mode_errors = {
                    'soulseek': _msg('soulseekNotConnected', "slskd is not connected to the Soulseek network. Check slskd status and credentials.", lang),
                    'youtube': _msg('youtubeNotAvailable', "YouTube download source not available.", lang),
                    'tidal': _msg('tidalNotAvailableAuth', "Tidal download source not available. Check authentication.", lang),
                    'qobuz': _msg('qobuzNotAvailableAuth', "Qobuz download source not available. Check authentication.", lang),
                    'hifi': _msg('hifiNotAvailable', "HiFi download source not available. Public API instances may be down.", lang),
                    'deezer_dl': _msg('deezerNotAvailableAuth', "Deezer download source not available. Check authentication.", lang),
                    'amazon': _msg('amazonNotAvailable', "Amazon download source not available.", lang),
                    'lidarr': _msg('lidarrNotAvailable', "Lidarr download source not available. Check Lidarr URL and API key.", lang),
                    'soundcloud': _msg('soundcloudNotAvailable', "SoundCloud download source not available.", lang),
                    'torrent': _msg('torrentNotAvailable', "Torrent download source not available. Check Prowlarr and torrent client settings.", lang),
                    'usenet': _msg('usenetNotAvailable', "Usenet download source not available. Check Prowlarr and usenet client settings.", lang),
                    'hybrid': _msg('hybridConnectFailed', "Could not connect to download sources. Check configuration.", lang)
                }
                error = mode_errors.get(download_mode, _msg('dlSourceConnectionFailed', "Download source connection failed.", lang))
                # Prefer what the source actually said. "YouTube download source
                # not available." told fabian42069 (#1126) nothing he could act
                # on, while yt-dlp had already reported a bot-block. Sources that
                # can explain themselves expose last_failure_reason().
                # `client()` is the public accessor (it also resolves aliases like
                # deezer_dl -> deezer); the `_client` alias is for callers inside
                # the orchestrator.
                try:
                    source = download_orchestrator.client(download_mode)
                    explain = getattr(source, 'last_failure_reason', None)
                    reason = explain() if callable(explain) else None
                    if reason:
                        error = f"{error} {reason}"
                except Exception as e:      # noqa: BLE001 - a status probe must not raise
                    logger.debug("No detailed reason from %s: %s", download_mode, e)
                return False, error
        elif service == "listenbrainz":
            token = test_config.get('token', '')

            if not token:
                return False, _msg('lbMissingToken', "Missing ListenBrainz user token.", lang)

            try:
                # Test ListenBrainz API by validating the token
                custom_base = test_config.get('base_url', '').rstrip('/')
                if custom_base:
                    if not custom_base.endswith('/1'):
                        custom_base += '/1'
                    lb_api_base = custom_base
                else:
                    lb_api_base = "https://api.listenbrainz.org/1"
                url = f"{lb_api_base}/validate-token"
                headers = {
                    'Authorization': f'Token {token}'
                }
                response = requests.get(url, headers=headers, timeout=5)

                if response.status_code == 200:
                    data = response.json()
                    if data.get('valid'):
                        username = data.get('user_name', 'Unknown')
                        return True, _msg('lbConnected', f"Successfully connected to ListenBrainz! Connected as: {username}", lang, username=username)
                    else:
                        return False, _msg('lbInvalidToken', "Invalid ListenBrainz token.", lang)
                elif response.status_code == 401:
                    return False, _msg('lbInvalidTokenUnauthorized', "Invalid ListenBrainz token (unauthorized).", lang)
                else:
                    return False, _msg('lbHttpError', f"Could not connect to ListenBrainz (HTTP {response.status_code})", lang, status=response.status_code)

            except Exception as e:
                return False, _msg('lbError', f"ListenBrainz connection error: {str(e)}", lang, error=str(e))
        elif service == "acoustid":
            # the key lookups send: the env var, then the one this install
            # registered (the setting under test), then soulsync's own (#2390)
            import os as _os
            from core import acoustid_account
            api_key = ((_os.environ.get(acoustid_account.APP_KEY_ENV) or '').strip()
                       or (test_config.get('api_key', '') or '').strip()
                       or acoustid_account.builtin_app_key())

            if not api_key:
                return False, _msg('acoustidMissingKey', "Missing AcoustID API key.", lang)

            try:
                from core.acoustid_client import AcoustIDClient, CHROMAPRINT_AVAILABLE, ACOUSTID_AVAILABLE, FPCALC_PATH

                if not ACOUSTID_AVAILABLE:
                    return False, _msg('acoustidPyacoustidMissing', "pyacoustid library not installed. Run: pip install pyacoustid", lang)

                client = AcoustIDClient()

                # Override the cached API key with the key under test
                client._api_key = api_key

                # Check chromaprint/fpcalc availability
                if CHROMAPRINT_AVAILABLE and FPCALC_PATH:
                    fingerprint_status = _msg('acoustidFpcalcReady', f"fpcalc ready: {FPCALC_PATH}", lang, path=FPCALC_PATH)
                elif CHROMAPRINT_AVAILABLE:
                    fingerprint_status = _msg('acoustidFingerprintReady', "Fingerprint backend available", lang)
                else:
                    fingerprint_status = _msg('acoustidFpcalcNotFound', "fpcalc not found (will auto-download on first use)", lang)

                # Validate API key with test request
                success, message = client.test_api_key()
                if success:
                    return True, _msg('acoustidKeyValid', f"AcoustID API key is valid! {fingerprint_status}", lang, status=fingerprint_status)
                else:
                    return False, _msg('acoustidKeyInvalid', f"{message}. {fingerprint_status}", lang, message=message, status=fingerprint_status)
            except Exception as e:
                return False, _msg('acoustidError', f"AcoustID test error: {str(e)}", lang, error=str(e))
        elif service == "lastfm":
            api_key = test_config.get('api_key', '')

            if not api_key:
                return False, _msg('lastfmMissingKey', "Missing Last.fm API key.", lang)

            try:
                from core.lastfm_client import LastFMClient
                client = LastFMClient(api_key=api_key)
                # a refused key (no pro subscription) answers with the plain
                # pro message, not "invalid"
                return client.check_api_key()
            except Exception as e:
                return False, _msg('lastfmError', f"Last.fm connection error: {str(e)}", lang, error=str(e))
        elif service == "genius":
            access_token = test_config.get('access_token', '')

            if not access_token:
                return False, _msg('geniusMissingToken', "Missing Genius access token.", lang)

            try:
                from core.genius_client import GeniusClient
                client = GeniusClient(access_token=access_token)
                if client.validate_token():
                    return True, _msg('geniusConnected', "Successfully connected to Genius!", lang)
                else:
                    return False, _msg('geniusInvalidToken', "Invalid Genius access token.", lang)
            except Exception as e:
                return False, _msg('geniusError', f"Genius connection error: {str(e)}", lang, error=str(e))
        elif service == "fanart":
            from core.metadata.artist_artwork import check_fanart_key
            return check_fanart_key(config_manager.get('fanart.api_key', ''))
        elif service == "pollinations":
            from core.playlists.cover_art import check_key
            return check_key(config_manager.get('pollinations.api_key', ''))
        elif service == "usenet_client":
            from core.usenet_clients import default_client_type as _usenet_default_type
            client_type = _usenet_default_type()
            url = config_manager.get('usenet_client.url', '')
            if not url:
                return False, _msg('usenetUrlRequired', "Usenet client URL is required.", lang)
            if not client_type:
                return False, _msg('usenetPickClient', "Pick a usenet client (SABnzbd or NZBGet).", lang)
            try:
                from core.usenet_clients import adapter_for_type as _usenet_adapter_for_type
                adapter = _usenet_adapter_for_type(client_type)
                if adapter is None:
                    return False, _msg('usenetUnknownType', f"Unknown usenet client type: {client_type}", lang, client=client_type)
                if not adapter.is_configured():
                    if client_type == "sabnzbd":
                        return False, _msg('sabnzbdNeedsUrlKey', "SABnzbd needs both URL and API key.", lang)
                    return False, _msg('nzbgetNeedsFields', "NZBGet needs URL, username, and password.", lang)
                if not run_async(adapter.check_connection()):
                    return False, _msg('clientProbeFailed', f"{client_type} probe failed — check URL, credentials, and that the client is running.", lang, client=client_type)
                if client_type == "sabnzbd":
                    category = str(config_manager.get(
                        'usenet_client.category', 'soulsync') or 'soulsync'
                    ).strip() or 'soulsync'
                    if not run_async(adapter.category_exists(category)):
                        return False, _msg(
                            'sabnzbdCategoryMissing',
                            f"Connected to SABnzbd, but category '{category}' "
                            "is not configured there. Add the same category "
                            "in SABnzbd before enabling acquisition.",
                            lang,
                            category=category,
                        )
                return True, _msg('connectedToClient', f"Connected to {client_type}", lang, client=client_type)
            except Exception as e:
                return False, _msg('usenetClientError', f"Usenet client connection error: {str(e)}", lang, error=str(e))
        elif service == "torrent_client":
            from core.torrent_clients import default_client_type as _torrent_default_type
            client_type = _torrent_default_type()
            url = config_manager.get('torrent_client.url', '')
            if not url:
                return False, _msg('torrentUrlRequired', "Torrent client URL is required.", lang)
            if not client_type:
                return False, _msg('torrentPickClient', "Pick a torrent client (qBittorrent, Transmission, or Deluge).", lang)
            try:
                from core.torrent_clients import adapter_for_type
                adapter = adapter_for_type(client_type)
                if adapter is None:
                    return False, _msg('torrentUnknownType', f"Unknown torrent client type: {client_type}", lang, client=client_type)
                if not adapter.is_configured():
                    return False, _msg('torrentMissingCredentials', "Torrent client missing required credentials.", lang)
                if run_async(adapter.check_connection()):
                    return True, _msg('connectedToClient', f"Connected to {client_type}", lang, client=client_type)
                return False, _msg('clientProbeFailed', f"{client_type} probe failed — check URL, credentials, and that the client is running.", lang, client=client_type)
            except Exception as e:
                return False, _msg('torrentClientError', f"Torrent client connection error: {str(e)}", lang, error=str(e))
        elif service == "prowlarr":
            url = config_manager.get('prowlarr.url', '')
            api_key = config_manager.get('prowlarr.api_key', '')
            if not url or not api_key:
                return False, _msg('prowlarrMissingFields', "Prowlarr URL and API key are required.", lang)
            try:
                import requests as _req
                resp = _req.get(f"{url.rstrip('/')}/api/v1/system/status",
                                headers={'X-Api-Key': api_key}, timeout=10)
                if resp.ok:
                    version = resp.json().get('version', '?')
                    return True, _msg('prowlarrConnected', f"Connected to Prowlarr v{version}", lang, version=version)
                return False, _msg('prowlarrHttpError', f"Prowlarr returned HTTP {resp.status_code}", lang, status=resp.status_code)
            except Exception as e:
                return False, _msg('prowlarrError', f"Prowlarr connection error: {str(e)}", lang, error=str(e))
        elif service == "jackett":
            # #2860: the same call a search makes, so a pass means searches work
            from core.jackett_client import JackettClient, clear_cache
            from core.prowlarr_client import ProwlarrSearchError
            client = JackettClient()
            if not client.is_configured():
                return False, _msg('jackettMissingFields', "Jackett URL and API key are required.", lang)
            clear_cache()
            try:
                count = len(client.indexers_with_slugs())
            except ProwlarrSearchError as e:
                return False, str(e)
            except Exception as e:  # noqa: BLE001 - reported to the person
                return False, _msg('jackettError', f"Jackett connection error: {str(e)}", lang, error=str(e))
            if not count:
                return True, _msg('jackettNoIndexers', "Connected to Jackett, but it has no indexers set up yet", lang)
            return True, _msg('jackettIndexerCount', f"Connected to Jackett: {count} indexer{'s' if count != 1 else ''}", lang, count=count, plural='s' if count != 1 else '')
        elif service == "lidarr" or service == "lidarr_download":
            url = config_manager.get('lidarr_download.url', '')
            api_key = config_manager.get('lidarr_download.api_key', '')
            if not url or not api_key:
                return False, _msg('lidarrMissingFields', "Lidarr URL and API key are required.", lang)
            try:
                import requests as _req
                resp = _req.get(f"{url.rstrip('/')}/api/v1/system/status",
                                headers={'X-Api-Key': api_key}, timeout=10)
                if resp.ok:
                    version = resp.json().get('version', '?')
                    return True, _msg('lidarrConnected', f"Connected to Lidarr v{version}", lang, version=version)
                return False, _msg('lidarrHttpError', f"Lidarr returned HTTP {resp.status_code}", lang, status=resp.status_code)
            except Exception as e:
                return False, _msg('lidarrError', f"Lidarr connection error: {str(e)}", lang, error=str(e))
        elif service == "seerr_compat":
            # the seerr in front of soulsync (#2324)
            from api.seerr_compat import test_seerr
            return test_seerr()
        elif service == "readmeabook":
            # readmeabook's audiobook requests (#2592)
            from api.readmeabook import test_readmeabook
            return test_readmeabook()
        elif service == "itunes":
            # Public API — just confirm we can reach it with a cheap search
            try:
                storefront = config_manager.get('itunes.storefront', 'US') or 'US'
                resp = requests.get(
                    'https://itunes.apple.com/search',
                    params={'term': 'beatles', 'limit': 1, 'country': storefront, 'media': 'music'},
                    timeout=5,
                )
                if resp.ok and resp.json().get('resultCount', 0) >= 0:
                    return True, _msg('itunesReachable', f"iTunes Search API reachable (storefront: {storefront})", lang, storefront=storefront)
                return False, _msg('itunesHttpError', f"iTunes returned HTTP {resp.status_code}", lang, status=resp.status_code)
            except Exception as e:
                return False, _msg('itunesError', f"iTunes connection error: {str(e)}", lang, error=str(e))
        elif service == "deezer":
            # Public API — anon search works without credentials
            try:
                # shared deezer budget. a connection test is user-initiated, so
                # it declines rather than sit behind a background scan draining
                # the window — and HONOURS the decline. Reserving nothing and
                # then calling anyway would be an unbudgeted request wearing a
                # safeguard's clothes.
                from core.deezer_throttle import wait_for_slot
                if not wait_for_slot(max_wait_seconds=3.0):
                    return False, _msg('deezerRateLimited', "Deezer is rate limited right now — try again shortly", lang)
                resp = requests.get(
                    'https://api.deezer.com/search/artist',
                    params={'q': 'beatles', 'limit': 1},
                    timeout=5,
                )
                if not (resp.ok and isinstance(resp.json(), dict)):
                    return False, _msg('deezerHttpError', f"Deezer returned HTTP {resp.status_code}", lang, status=resp.status_code)
                # the public api answering says nothing about the login that
                # favorites and playlists ride on, so check that too when it's set.
                # deezer answers a dead token with 200 and an error body.
                token = config_manager.get('deezer.access_token', None)
                if not token:
                    return True, _msg('deezerPublicOk', "Deezer Public API reachable", lang)
                if not wait_for_slot(max_wait_seconds=3.0):
                    return True, _msg('deezerPublicRateLimited', "Deezer Public API reachable (login not checked, rate limited)", lang)
                me = requests.get('https://api.deezer.com/user/me',
                                  params={'access_token': token}, timeout=5)
                body = me.json() if me.ok else {}
                if isinstance(body, dict) and body.get('id') and not body.get('error'):
                    return True, _msg('deezerConnectedAs', f"Deezer connected as {body.get('name') or 'Deezer user'}", lang, name=body.get('name') or 'Deezer user')
                return True, _msg('deezerLoginExpired', f"{WARNING_MARKER} Deezer public API works, but your Deezer login expired. Authenticate again.", lang, marker=WARNING_MARKER)
            except Exception as e:
                return False, _msg('deezerError', f"Deezer connection error: {str(e)}", lang, error=str(e))
        elif service == "jiosaavn":
            from core.metadata.registry import get_jiosaavn_client, is_jiosaavn_enabled
            if not is_jiosaavn_enabled():
                return False, _msg('jiosaavnDisabled', "JioSaavn is disabled (experimental feature off)", lang)
            try:
                client = get_jiosaavn_client()
                results = client.search_artists("beatles", limit=1)
                if results:
                    return True, _msg('jiosaavnReachable', "JioSaavn API reachable", lang)
                return False, _msg('jiosaavnNoResults', "JioSaavn API returned no results", lang)
            except Exception as e:
                return False, _msg('jiosaavnError', f"JioSaavn connection error: {str(e)}", lang, error=str(e))
        elif service == "discogs":
            token = test_config.get('token', '') or config_manager.get('discogs.token', '')
            if not token:
                return False, _msg('discogsMissingToken', "Missing Discogs personal token.", lang)
            try:
                resp = requests.get(
                    'https://api.discogs.com/database/search',
                    params={'q': 'beatles', 'per_page': 1},
                    headers={'Authorization': f'Discogs token={token}', 'User-Agent': 'SoulSync/1.0'},
                    timeout=10,
                )
                if resp.ok:
                    return True, _msg('discogsReachable', "Discogs API reachable with provided token", lang)
                if resp.status_code == 401:
                    return False, _msg('discogsTokenRejected', "Discogs token rejected (HTTP 401)", lang)
                return False, _msg('discogsHttpError', f"Discogs returned HTTP {resp.status_code}", lang, status=resp.status_code)
            except Exception as e:
                return False, _msg('discogsError', f"Discogs connection error: {str(e)}", lang, error=str(e))
        elif service == "qobuz":
            try:
                if qobuz_enrichment_worker and qobuz_enrichment_worker.client and qobuz_enrichment_worker.client.is_authenticated():
                    return True, _msg('qobuzAuthed', "Qobuz client authenticated", lang)
                return False, _msg('qobuzNotAuthed', "Qobuz not authenticated. Provide email/password or user auth token.", lang)
            except Exception as e:
                return False, _msg('qobuzError', f"Qobuz connection error: {str(e)}", lang, error=str(e))
        elif service == "hydrabase":
            try:
                if hydrabase_client and hydrabase_client.is_connected():
                    return True, _msg('hydrabaseConnected', "Hydrabase connected", lang)
                return False, _msg('hydrabaseNotConnected', "Hydrabase not connected. Configure URL + API key and click Connect.", lang)
            except Exception as e:
                return False, _msg('hydrabaseError', f"Hydrabase connection error: {str(e)}", lang, error=str(e))
        elif service == "concerts":
            from core.concerts_client import check_keys
            return check_keys()
        elif service == "musicbrainz":
            try:
                from core.metadata.registry import get_musicbrainz_client
                mb = get_musicbrainz_client()
                results = mb.search_artists("radiohead", limit=1)
                if results:
                    return True, _msg('musicbrainzReachable', "MusicBrainz reachable", lang)
                return False, _msg('musicbrainzNoResults', "MusicBrainz returned no results — may be rate-limited or unreachable.", lang)
            except Exception as e:
                return False, _msg('musicbrainzError', f"MusicBrainz connection error: {str(e)}", lang, error=str(e))
        elif service == "youtube":
            # There was no branch here at all, and the Settings probe for
            # YouTube was hardcoded to "true" on the page — so the dot was green
            # no matter what, while downloads were being bot-blocked (#1233,
            # a continuation of #1126 from the same reporter).
            #
            # The client's own check_connection runs a cookie-authenticated
            # yt-dlp probe and records a classified reason on failure, which is
            # the whole point of the work done for #1126. Ask it, then say what
            # it said.
            try:
                import os as _os

                from core.youtube_client import YouTubeClient
                from core.youtube_cookies import cookie_setup_problem

                # Ask this BEFORE probing. Paste mode with a missing file falls
                # back to anonymous silently, so the probe would come back with a
                # bot gate and send the user off to fix cookies that were never
                # being sent in the first place.
                _mode = config_manager.get('youtube.cookies_browser', '')
                _file = config_manager.get('youtube.cookies_file', '')
                _problem = cookie_setup_problem(
                    _mode, _file,
                    cookiefile_exists=bool(_file) and _os.path.exists(_file),
                )
                yt = YouTubeClient()
                if not yt.is_available():
                    return False, _msg('youtubeUnavailableNoYtdlp', "YouTube unavailable — yt-dlp not installed.", lang)
                if run_async(yt.check_connection()):
                    # Broken cookies are a WARNING, not a failure. YouTube serves
                    # anonymous requests perfectly well from most connections, so
                    # failing the source here painted a red light on something
                    # that downloads fine — which says "this is broken, go fix
                    # it" about the one thing that is working. The leading marker
                    # is what the UI reads to draw the amber dot.
                    if _problem:
                        return True, _msg('youtubeWorksWithProblem', f"{WARNING_MARKER} YouTube works, but {_problem[0].lower()}{_problem[1:]}", lang, marker=WARNING_MARKER, problem=_problem[0].lower() + _problem[1:])
                    return True, _msg('youtubeReady', "YouTube download source ready.", lang)
                # It genuinely is not reachable. If cookies are also broken, say
                # that first — it is the thing they can actually act on.
                if _problem:
                    return False, _msg('youtubeNotAvailableWith', f"YouTube download source not available. {_problem}", lang, reason=_problem)
                # Re-read the classified reason with the browser the user actually
                # picked. The client cannot always tell from the error text — a
                # DPAPI failure names no browser at all.
                reason = yt.last_failure_reason()
                _raw_for_reason = getattr(yt, "last_failure_raw", None)
                if callable(_raw_for_reason) and _raw_for_reason() and _mode and _mode != "custom":
                    from core.youtube_errors import human_reason as _hr
                    reason = _hr(_raw_for_reason(), has_cookies=True, cookie_source=_mode) or reason
                if reason:
                    # Keep yt-dlp's own line alongside our explanation. Replacing
                    # a specific error with a general one is how the useless
                    # "check app.log" message happened in the first place, and an
                    # explanation that turns out to be wrong is only debuggable
                    # if the thing it was explaining is still on screen.
                    _raw_fn = getattr(yt, "last_failure_raw", None)
                    raw = (_raw_fn() if callable(_raw_fn) else "") or ""
                    while raw.startswith("ERROR: "):
                        raw = raw[7:]
                    raw = raw.strip()
                    if raw and raw[:60].lower() not in reason.lower():
                        if len(raw) > 160:
                            raw = raw[:157] + "..."
                        reason = _msg('youtubeYtdlpSaid', f"{reason}  (yt-dlp said: {raw})", lang, reason=reason, raw=raw)
                    return False, _msg('youtubeNotAvailableWith', f"YouTube download source not available. {reason}", lang, reason=reason)
                # No classified reason. Show the error itself rather than
                # sending somebody to a log file for a string we already have.
                _raw_fn = getattr(yt, "last_failure_raw", None)
                raw = _raw_fn() if callable(_raw_fn) else None
                if raw:
                    while raw.startswith("ERROR: "):
                        raw = raw[7:]
                    if len(raw) > 240:
                        raw = raw[:237] + "..."
                    return False, _msg('youtubeNotAvailableWith', f"YouTube download source not available. {raw}", lang, reason=raw)
                return False, _msg('youtubeNotAvailable', "YouTube download source not available.", lang)
            except Exception as e:
                return False, _msg('youtubeError', f"YouTube connection error: {str(e)}", lang, error=str(e))
        elif service == "soundcloud":
            # Anonymous SoundCloud has no auth, so "test" really means
            # "is yt-dlp installed and can it reach SoundCloud right now."
            # This mirrors the /api/soundcloud/status check.
            try:
                from core.soundcloud_client import SoundcloudClient
                sc = SoundcloudClient()
                if not sc.is_available():
                    return False, _msg('soundcloudUnavailableNoYtdlp', "SoundCloud unavailable — yt-dlp not installed.", lang)
                # Run a tiny live probe via asyncio so the dashboard test
                # gives a meaningful pass/fail.
                import asyncio
                reachable = asyncio.new_event_loop().run_until_complete(sc.check_connection())
                if reachable:
                    return True, _msg('soundcloudReachable', "SoundCloud reachable (anonymous)", lang)
                return False, _msg('soundcloudUnreachable', "SoundCloud unreachable — search probe failed. Try again.", lang)
            except Exception as e:
                return False, _msg('soundcloudError', f"SoundCloud connection error: {str(e)}", lang, error=str(e))
        return False, _msg('unknownService', "Unknown service.", lang)
    except AttributeError as e:
        # This specifically catches the error you reported for Jellyfin
        if "'JellyfinClient' object has no attribute 'server_info'" in str(e):
            return False, _msg('jellyfinAttributeFailure', "Connection failed. Please check your Jellyfin URL and API Key.", lang)
        else:
            return False, _msg('unexpectedError', f"An unexpected error occurred: {e}", lang, error=e)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return False, str(e)
    finally:
        # 4. CRITICAL: Restore the original config
        if original_config:
            for key, value in original_config.items():
                config_manager.set(f"{service}.{key}", value)
            logger.debug(f"Restored original config for '{service}' after test.")
