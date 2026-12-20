"""the services a player watchlist syncs with (#2845), each as a list with
fetch / add / remove (core.player.watchlist_sync decides what moves).

plex: the account's own watchlist on plex.tv, read and written with that
account's token. it holds any title; a title is found by searching plex's
catalog and checking its tmdb id, never by name alone.

jellyfin and emby: the user's favorites (their nearest thing: per user, but
only titles on that server). a title the server doesn't have can't be
favorited, so add says so (None) and the sync tries again later.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import requests

from core.player.watchlist_sync import SyncError, Title
from utils.logging_config import get_logger

logger = get_logger("player.watchlist_remotes")

PLEX_DISCOVER = "https://discover.provider.plex.tv"
PLEX_METADATA = "https://metadata.provider.plex.tv"
TIMEOUT = 15
PAGE = 100
MAX_TITLES = 2000


def sync_allowed() -> bool:
    """the admin's switch for the whole feature (Player settings, admins only)"""
    try:
        from core.settings import config_manager
        return bool(config_manager.get("player.watchlist_sync_enabled", True))
    except Exception:  # noqa: BLE001
        return True


def _tmdb_from_guids(guids: Any) -> Optional[int]:
    for g in guids or []:
        gid = str((g or {}).get("id") if isinstance(g, dict) else getattr(g, "id", "") or "")
        if gid.startswith("tmdb://"):
            try:
                return int(gid.split("//", 1)[1])
            except ValueError:
                return None
    return None


def _year(v: Any) -> Optional[int]:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if 1800 < n < 3000 else None


# ── plex ─────────────────────────────────────────────────────────────────────

class PlexWatchlist:
    can_remove = True

    def __init__(self, account_token: str, client_id: str, session: Optional[requests.Session] = None):
        if not account_token:
            raise SyncError("no plex account is connected")
        self._token = account_token
        self._cid = client_id
        self._http = session or requests

    def _headers(self) -> Dict[str, str]:
        return {"Accept": "application/json", "X-Plex-Token": self._token,
                "X-Plex-Product": "SoulSync", "X-Plex-Client-Identifier": self._cid}

    def _get(self, url: str, params: Optional[dict] = None) -> dict:
        r = self._http.get(url, headers=self._headers(), params=params or {}, timeout=TIMEOUT)
        if r.status_code == 401:
            raise SyncError("Plex turned the account down. Connect Plex again.")
        r.raise_for_status()
        return r.json() if r.content else {}

    def _put(self, url: str, params: dict) -> None:
        r = self._http.put(url, headers=self._headers(), params=params, timeout=TIMEOUT)
        if r.status_code == 401:
            raise SyncError("Plex turned the account down. Connect Plex again.")
        r.raise_for_status()

    def _guids_of(self, key: str) -> Any:
        data = self._get(f"{PLEX_METADATA}/library/metadata/{key}", {"includeGuids": 1})
        meta = ((data.get("MediaContainer") or {}).get("Metadata") or [{}])[0]
        return meta.get("Guid")

    def fetch(self) -> List[Title]:
        out: List[Title] = []
        start = 0
        while start < MAX_TITLES:
            data = self._get(f"{PLEX_DISCOVER}/library/sections/watchlist/all",
                             {"includeGuids": 1, "includeExternalMedia": 1,
                              "X-Plex-Container-Start": start, "X-Plex-Container-Size": PAGE})
            mc = data.get("MediaContainer") or {}
            items = mc.get("Metadata") or []
            for m in items:
                kind = {"movie": "movie", "show": "show"}.get(m.get("type"))
                key = str(m.get("ratingKey") or str(m.get("guid") or "").rsplit("/", 1)[-1])
                if not kind or not key:
                    continue
                guids = m.get("Guid")
                if guids is None:
                    guids = self._guids_of(key)
                tmdb = _tmdb_from_guids(guids)
                if not tmdb:
                    continue   # nothing to match it by (plex has no tmdb id for it)
                out.append(Title(kind, tmdb, m.get("title") or "", _year(m.get("year")),
                                 _public_image(m.get("thumb")), key))
            total = int(mc.get("totalSize") or mc.get("size") or 0)
            start += len(items)
            if not items or start >= total:
                break
        return out

    def find(self, t: Title) -> Optional[str]:
        """plex's own id for a title, checked by its tmdb id"""
        if not t.title:
            return None
        data = self._get(f"{PLEX_DISCOVER}/library/search",
                         {"query": t.title, "limit": 10, "searchTypes": "movies" if t.kind == "movie" else "tv",
                          "searchProviders": "discover", "includeMetadata": 1, "includeGuids": 1})
        results = []
        for group in (data.get("MediaContainer") or {}).get("SearchResults") or []:
            for r in group.get("SearchResult") or []:
                m = r.get("Metadata") or {}
                if m.get("type") == ("movie" if t.kind == "movie" else "show"):
                    results.append(m)
        # the right year first, then plex's order; each one checked by tmdb id
        results.sort(key=lambda m: 0 if (t.year and _year(m.get("year")) == t.year) else 1)
        for m in results[:5]:
            key = str(m.get("ratingKey") or str(m.get("guid") or "").rsplit("/", 1)[-1])
            if not key:
                continue
            guids = m.get("Guid")
            if guids is None:
                guids = self._guids_of(key)
            if _tmdb_from_guids(guids) == t.tmdb:
                return key
        return None

    def add(self, t: Title) -> Optional[str]:
        key = t.key or self.find(t)
        if not key:
            return None
        self._put(f"{PLEX_DISCOVER}/actions/addToWatchlist", {"ratingKey": key})
        return key

    def remove(self, t: Title) -> None:
        key = t.key or self.find(t)
        if key:
            self._put(f"{PLEX_DISCOVER}/actions/removeFromWatchlist", {"ratingKey": key})


def _public_image(url: Any) -> str:
    """plex's catalog posters are public https links; anything else isn't kept"""
    text = str(url or "")
    return text if text.startswith("https://") else ""


# ── jellyfin / emby ──────────────────────────────────────────────────────────

class JellyfinFavorites:
    can_remove = True

    def __init__(self, base_url: str, api_key: str, user_id: str, auth_header: str = "",
                 session: Optional[requests.Session] = None):
        if not base_url or not api_key:
            raise SyncError("no jellyfin or emby server is set up")
        if not user_id:
            raise SyncError("this profile isn't set to a jellyfin or emby user")
        self._base = base_url.rstrip("/")
        self._key = api_key
        self._uid = user_id
        self._auth = auth_header
        self._http = session or requests

    def _headers(self) -> Dict[str, str]:
        # both auth headers from the one helper (#1250): jellyfin 12 turns
        # x-emby-token alone down
        from core.jellyfin_client import jellyfin_auth_headers
        h = jellyfin_auth_headers(self._key)
        h["Accept"] = "application/json"
        return h

    def _call(self, method: str, path: str, params: Optional[dict] = None) -> Any:
        r = self._http.request(method, f"{self._base}{path}", headers=self._headers(),
                               params=params or {}, timeout=TIMEOUT)
        if r.status_code in (401, 403):
            raise SyncError("the server turned the request down (check the API key and the user)")
        r.raise_for_status()
        return r.json() if r.content else None

    def fetch(self) -> List[Title]:
        out: List[Title] = []
        start = 0
        while start < MAX_TITLES:
            data = self._call("GET", f"/Users/{self._uid}/Items", {
                "Filters": "IsFavorite", "IncludeItemTypes": "Movie,Series", "Recursive": "true",
                "Fields": "ProviderIds,ProductionYear", "StartIndex": start, "Limit": PAGE}) or {}
            items = data.get("Items") or []
            for m in items:
                t = self._title(m)
                if t:
                    out.append(t)
            start += len(items)
            if not items or start >= int(data.get("TotalRecordCount") or 0):
                break
        return out

    @staticmethod
    def _title(m: dict) -> Optional[Title]:
        kind = {"Movie": "movie", "Series": "show"}.get(m.get("Type"))
        ids = {str(k).lower(): v for k, v in (m.get("ProviderIds") or {}).items()}
        try:
            tmdb = int(ids.get("tmdb") or 0)
        except (TypeError, ValueError):
            tmdb = 0
        if not kind or tmdb <= 0 or not m.get("Id"):
            return None
        return Title(kind, tmdb, m.get("Name") or "", _year(m.get("ProductionYear")), "", str(m["Id"]))

    def find(self, t: Title) -> Optional[str]:
        data = self._call("GET", f"/Users/{self._uid}/Items", {
            "Recursive": "true", "IncludeItemTypes": "Movie" if t.kind == "movie" else "Series",
            "AnyProviderIdEquals": f"tmdb.{t.tmdb}", "Fields": "ProviderIds,ProductionYear", "Limit": 20}) or {}
        # a server that ignores the filter hands back anything: each one is checked
        for m in data.get("Items") or []:
            got = self._title(m)
            if got and got.ident == t.ident:
                return got.key
        return None

    def add(self, t: Title) -> Optional[str]:
        key = self.find(t)
        if not key:
            return None
        self._call("POST", f"/Users/{self._uid}/FavoriteItems/{key}")
        return key

    def remove(self, t: Title) -> None:
        key = t.key or self.find(t)
        if key:
            self._call("DELETE", f"/Users/{self._uid}/FavoriteItems/{key}")


# ── which account a link means ───────────────────────────────────────────────

def plex_client_id() -> str:
    from core.security import plex_signin
    from core.settings import config_manager
    return plex_signin.client_identifier(config_manager)


def server_plex_token() -> str:
    """the plex account the server itself is set up with (the owner's)"""
    from core.video.sources import video_plex_config
    return (video_plex_config() or {}).get("token") or ""


def jellyfin_user_for(profile_id: int) -> str:
    """the jellyfin / emby user a profile is set to; the admin falls back to
    the user the video side reads with"""
    from core import media_accounts
    try:
        from database.music_database import get_database
        uid = (get_database().get_profile_server_library(int(profile_id)) or {}).get("jellyfin_user_id")
    except Exception:  # noqa: BLE001
        uid = None
    if uid:
        return str(uid)
    if media_accounts.profile_is_admin(profile_id):
        try:
            from api.video import get_video_db
            return str(get_video_db().get_setting("video_jellyfin_user") or "")
        except Exception:  # noqa: BLE001
            return ""
    return ""


def jellyfin_config() -> Dict[str, str]:
    from core.video.sources import video_jellyfin_config
    return video_jellyfin_config() or {}


def remote_for(link: Dict[str, Any]):
    """the service list a link reads and writes"""
    if link["service"] == "plex":
        if link.get("token_source") == "server":
            token = server_plex_token()
        else:
            from core.settings import config_manager
            token = config_manager._decrypt_value(link.get("token_enc") or "") if link.get("token_enc") else ""
        return PlexWatchlist(token, plex_client_id())
    cfg = jellyfin_config()
    return JellyfinFavorites(cfg.get("base_url") or "", cfg.get("api_key") or "",
                             jellyfin_user_for(link["profile_id"]), _jellyfin_auth(cfg.get("api_key") or ""))


def _jellyfin_auth(api_key: str) -> str:
    """the Authorization value newer jellyfin wants beside X-Emby-Token (#1232)"""
    if not api_key:
        return ""
    try:
        from core.jellyfin_client import jellyfin_auth_headers
        return jellyfin_auth_headers(api_key)["Authorization"]
    except Exception:  # noqa: BLE001
        return ""


def jellyfin_user_name(user_id: str) -> str:
    """the user's name, for the settings card. '' when the server won't say"""
    cfg = jellyfin_config()
    if not (cfg.get("base_url") and cfg.get("api_key") and user_id):
        return ""
    try:
        from core.jellyfin_client import jellyfin_auth_headers
        headers = jellyfin_auth_headers(cfg["api_key"])
        headers["Accept"] = "application/json"
        r = requests.get(f"{cfg['base_url'].rstrip('/')}/Users/{user_id}",
                         headers=headers, timeout=TIMEOUT)
        if r.ok:
            return str((r.json() or {}).get("Name") or "")
    except Exception:  # noqa: BLE001
        logger.debug("jellyfin user name read failed", exc_info=True)
    return ""
