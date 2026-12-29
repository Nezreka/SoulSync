"""which settings there are, what they are called, and which are secrets.

settings_directory.json is generated from the settings page itself
(webui/src/features/settings/guard/settings-directory.test.tsx): per key of
/api/settings the words beside its control and the values it takes. the config
has the keys and no words, so this is how somebody who isn't looking at the
page finds one (api/settings_areas.py).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterator, Tuple

# the config sections POST /api/settings saves
SECTIONS = (
    'spotify', 'plex', 'jellyfin', 'navidrome', 'music_assistant', 'soulseek', 'download_source', 'settings',
    'database', 'metadata_enhancement', 'file_organization', 'playlist_sync', 'tidal', 'tidal_download', 'qobuz',
    'hifi', 'hifi_download', 'soundcloud_download', 'deezer_download', 'amazon_download', 'lidarr_download',
    'prowlarr', 'jackett', 'flaresolverr', 'lrclib', 'torrent_client', 'usenet_client', 'listenbrainz', 'acoustid',
    'lastfm', 'genius', 'pollinations', 'fanart', 'import', 'lossy_copy', 'album_downloads', 'listening_stats',
    'holiday_music', 'ui_appearance', 'youtube', 'content_filter', 'itunes', 'm3u_export', 'musicbrainz', 'deezer',
    'audiodb', 'metadata', 'hydrabase', 'security', 'discogs', 'concerts', 'library', 'discover', 'wishlist',
    'genre_whitelist', 'post_processing', 'loudness', 'playlists', 'podcasts', 'audiobooks', 'experimental',
    'image_cache', 'beatport', 'lidarr_compat', 'seerr_compat', 'readmeabook', 'mcp', 'server_activity', 'media_server',
)

# a name that says it holds a secret, whichever settings it is among
_SECRET = re.compile(r'(^|[._])(api_?keys?|user_key|pool_key|local_api_key|\w+_api_key|key|tokens?|token_info|secret|'
                     r'password|passwd|passphrase|arl|pin|cookies?(_paste)?|session|credentials?|webhook(_url)?)$',
                     re.IGNORECASE)


@lru_cache(maxsize=1)
def directory() -> Dict[str, Dict[str, Any]]:
    """{key: {label, help, type, options, min, max}}, as the page has them"""
    from core.media_server import specs
    known = json.loads(Path(__file__).with_name('settings_directory.json').read_text(encoding='utf-8'))
    known['active_media_server']['options'] = specs.names()
    return known


def is_secret(name: str) -> bool:
    """an api key, a password, a sign-in: by the config's own list, else by its name"""
    from core.settings import ConfigManager
    if any(name == path or name.startswith(path + '.') for path in ConfigManager._SENSITIVE_PATHS):
        return True
    # a musical key is a tag (beatport.tags.key)
    return '.tags.' not in name and bool(_SECRET.search(name))


def leaves(node: Dict[str, Any], prefix: str = '') -> Iterator[Tuple[str, Any]]:
    """(key, value) of every setting in a config. an object the page saves
    whole is one setting"""
    known = directory()
    for name, value in node.items():
        key = f'{prefix}{name}'
        if isinstance(value, dict) and value and key not in known and not is_secret(key):
            yield from leaves(value, key + '.')
        else:
            yield key, value
