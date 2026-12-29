"""what an app may count on, said by name instead of by server version (#3142).

a feature is listed when its route is on this server, so the list can't
promise something that isn't there. names are only ever added: an app out
there keeps asking for the old one.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping

API_CONTRACT_VERSION = 1

# feature -> the route that is the feature
API_FEATURES: Dict[str, str] = {
    "api.bootstrap": "/api/health/bootstrap",
    "music.explore": "/api/player/explore",
    "music.favorites": "/api/player/music/favorites",
    "music.playlist_folders": "/api/player/playlists/folders",
    "music.credits": "/api/player/music/credits/<mbid>",
    "music.blend": "/api/player/music/blend/<int:from_id>/<int:to_id>",
    "music.endless": "/api/player/music/endless/<int:track_id>",
    "music.hear": "/api/hear/session",
    "music.shared_playlists": "/api/playlist-catalog/search",
    "player.skins": "/api/player/skins",
    "friends.servers": "/api/friends",
    "friends.profiles": "/api/social/friends/request",
    "guide.favorites": "/api/player/guide/favorites",
}


def features_of(routes: Iterable[str]) -> List[str]:
    there = set(routes)
    return [name for name, route in API_FEATURES.items() if route in there]


def build_bootstrap_payload(routes: Iterable[str], *, server_version: str = "dev",
                            sides: Mapping[str, bool] | None = None, key: str = "") -> Dict[str, Any]:
    server = {"version": str(server_version or "dev"), "sides": dict(sides or {})}
    if key:
        server["key"] = key
    return {
        "ok": True,
        "api": {"version": API_CONTRACT_VERSION, "features": features_of(routes)},
        "server": server,
    }
