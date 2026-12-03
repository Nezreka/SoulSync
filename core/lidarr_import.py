"""coming from lidarr: bring a lidarr setup into soulsync in one step.

reads lidarr's api only (never changes lidarr): its root folders, its artists
(monitored or not, with their musicbrainz ids), how many monitored albums it's
still missing. ``preview`` says what's there and what soulsync can see;
``apply`` brings the parts you pick:

  * root folders become soulsync music folders, read-only by default
    (core/library/read_only.py), so lidarr's files are never touched while
    both run. a folder lidarr sees at another path (docker) takes the path
    soulsync sees it at.
  * artists join your watchlist by musicbrainz id, monitored ones by default.
    the watchlist's discography backfill then fills what's missing, the same
    as for any watchlisted artist.

running it again adds nothing twice.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Optional

import requests

from utils.logging_config import get_logger

logger = get_logger("lidarr_import")

TIMEOUT = 20
MAX_ARTISTS = 20000


class LidarrImportError(Exception):
    pass


class LidarrReader:
    """the few lidarr reads this needs, with the user's own url and key"""

    def __init__(self, url: str, api_key: str, session: Any = None):
        self.url = str(url or "").strip().rstrip("/")
        self.api_key = str(api_key or "").strip()
        if not self.url or not self.api_key:
            raise LidarrImportError("Lidarr's address and API key are needed (Settings > Downloads > Lidarr).")
        if not self.url.startswith(("http://", "https://")):
            raise LidarrImportError("Lidarr's address starts with http:// or https://")
        self.session = session or requests

    def get(self, path: str, **params: Any) -> Any:
        try:
            r = self.session.get(f"{self.url}/api/v1/{path}", params=params or None,
                                 headers={"X-Api-Key": self.api_key}, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise LidarrImportError(f"Couldn't reach Lidarr at {self.url}: {e}") from None
        if r.status_code == 401:
            raise LidarrImportError("Lidarr refused the API key.")
        if r.status_code != 200:
            raise LidarrImportError(f"Lidarr answered {r.status_code} for {path}.")
        try:
            return r.json()
        except ValueError:
            raise LidarrImportError(f"Lidarr's answer for {path} wasn't JSON. Is that the right address?") from None


def reader_from_config(config_manager: Any, url: Optional[str] = None, api_key: Optional[str] = None) -> LidarrReader:
    """the lidarr soulsync already knows (the download source), unless given another"""
    return LidarrReader(url or config_manager.get("lidarr_download.url", "") or "",
                        api_key or config_manager.get("lidarr_download.api_key", "") or "")


def _norm(path: Any) -> str:
    return os.path.normcase(os.path.normpath(str(path or ""))).rstrip("\\/")


def _visible(path: str) -> bool:
    try:
        return bool(path) and os.path.isdir(path)
    except OSError:
        return False


def preview(reader: LidarrReader, config_manager: Any) -> Dict[str, Any]:
    roots = reader.get("rootfolder") or []
    artists = reader.get("artist") or []
    if not isinstance(roots, list) or not isinstance(artists, list):
        raise LidarrImportError("Lidarr's answer didn't look like Lidarr's.")
    try:
        missing = (reader.get("wanted/missing", page=1, pageSize=1, monitored="true") or {}).get("totalRecords")
    except LidarrImportError:
        missing = None
    have = {_norm(p) for p in (config_manager.get("library.music_paths", []) or []) if isinstance(p, str)}
    for key in ("soulseek.transfer_path",):
        v = config_manager.get(key, "")
        if isinstance(v, str) and v.strip():
            have.add(_norm(v))
    per_root: Dict[str, int] = {}
    for a in artists:
        rp = _norm(a.get("rootFolderPath") or "")
        if rp:
            per_root[rp] = per_root.get(rp, 0) + 1
    out_roots = []
    for r in roots:
        path = str(r.get("path") or "").rstrip("\\/")
        if not path:
            continue
        out_roots.append({
            "lidarr_path": path,
            "name": r.get("name") or os.path.basename(path) or path,
            "artists": per_root.get(_norm(path), 0),
            "free_bytes": r.get("freeSpace"),
            "visible": _visible(path),
            "already_added": _norm(path) in have,
        })
    monitored = [a for a in artists if a.get("monitored")]
    return {
        "roots": out_roots,
        "artists": {
            "total": len(artists),
            "monitored": len(monitored),
            "with_mbid": sum(1 for a in artists if a.get("foreignArtistId")),
            "sample": sorted((a.get("artistName") or "") for a in monitored)[:12],
        },
        "missing_albums": missing,
    }


def plan_folders(folders: Iterable[Dict[str, Any]], config_manager: Any) -> Dict[str, Any]:
    """the music folders and read-only folders after adding ``folders``
    ({path, read_only}), and what can't be added and why"""
    from core.library.read_only import _inside, _norm_root, problems
    music = [p for p in (config_manager.get("library.music_paths", []) or []) if isinstance(p, str)]
    ro = [p for p in (config_manager.get("library.read_only_paths", []) or []) if isinstance(p, str)]
    managed = [v for v in (config_manager.get(k, "") for k in ("soulseek.transfer_path", "soulseek.download_path",
                                                                "import.staging_path"))
               if isinstance(v, str) and v.strip()]
    added, refused = [], []
    have = {_norm(p) for p in music}
    for f in folders or []:
        path = str((f or {}).get("path") or "").strip().rstrip("\\/")
        if not path:
            continue
        if not _visible(path):
            refused.append({"path": path, "why": "SoulSync can't see this folder. In Docker, mount it and use the path inside the container."})
            continue
        want_ro = (f or {}).get("read_only", True) is not False
        if want_ro:
            issues = problems([path], managed)
            if issues:
                refused.append({"path": path, "why": " ".join(issues)})
                continue
        new = _norm(path) not in have
        if want_ro:
            # read-only folders never nest (settings refuses to save a list
            # that does): a folder inside one already is read-only, and one
            # holding some takes their place
            here = _norm_root(path)
            covered = any(_inside(here, _norm_root(r) or "") for r in ro)
            if not covered:
                ro = [r for r in ro if not _inside(_norm_root(r) or "", here)]
                ro.append(path)
            if not new and covered:
                continue  # already a music folder, already read-only
        if new:
            music.append(path)
            have.add(_norm(path))
        elif not want_ro:
            continue      # already a music folder: only its read-only mark may change
        added.append({"path": path, "read_only": want_ro, "new": new})
    return {"music_paths": music, "read_only_paths": ro, "added": added, "refused": refused}


def import_artists(reader: LidarrReader, database: Any, *, profile_id: int = 1,
                   monitored_only: bool = True) -> Dict[str, Any]:
    artists = reader.get("artist") or []
    added = already = skipped = 0
    for a in artists[:MAX_ARTISTS]:
        if monitored_only and not a.get("monitored"):
            continue
        mbid = str(a.get("foreignArtistId") or "").strip()
        name = str(a.get("artistName") or "").strip()
        if not mbid or not name:
            skipped += 1
            continue
        try:
            if database.is_artist_in_watchlist(mbid, profile_id=profile_id, artist_name=name):
                already += 1
                continue
        except Exception:  # noqa: BLE001 - the add below dedupes too
            logger.debug("watchlist lookup failed for %s", name)
        if database.add_artist_to_watchlist(mbid, name, profile_id=profile_id, source="musicbrainz"):
            added += 1
        else:
            skipped += 1
    return {"added": added, "already": already, "skipped": skipped}


__all__ = ["LidarrImportError", "LidarrReader", "import_artists", "plan_folders", "preview", "reader_from_config"]
