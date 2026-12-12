"""Torrents added to the download client by hand, picked up and imported (#2570).

Radarr / Sonarr style: put a torrent in one of SoulSync's video categories
(the global one, or a library's own) and SoulSync finds it on its next look,
works out which movie or episode it is, and tracks it on Downloads like a
grab it made itself. the download monitor then imports it the usual way.

- off until switched on (Settings > Library > Video folders)
- only SoulSync's categories: the global video category and the ones the
  libraries name. anything else in the client is never looked at
- a library's own category files into that library; the global one goes
  where the title would go anyway
- only a sure match is taken (TMDB title and year agree, or the only title
  by that name). anything else is listed for you, never guessed
- a torrent SoulSync already tracks, or tracked before, is left alone, so an
  imported one is never taken twice
- it was there before SoulSync knew it: its files are never deleted, it
  keeps seeding (client_grab.remember_adopted)
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.client_adopt")

SETTING_ON = "adopt_client_downloads"
# what was looked at and left, so the same torrent isn't matched every minute:
# {hash: {"name", "why", "at"}}
SETTING_SEEN = "adopt_client_seen"
INTERVAL = 60
_SEEN_KEEP = 500


def enabled(db) -> bool:
    return str(db.get_setting(SETTING_ON) or "").strip().lower() in ("1", "true", "yes", "on")


def set_enabled(db, on: bool) -> bool:
    db.set_setting(SETTING_ON, "1" if on else "0")
    return enabled(db)


def _seen(db) -> Dict[str, Any]:
    try:
        d = json.loads(db.get_setting(SETTING_SEEN) or "{}")
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


def _remember(db, seen: Dict[str, Any], ref: str, name: str, why: str) -> None:
    seen[ref] = {"name": name, "why": why, "at": int(time.time())}
    if len(seen) > _SEEN_KEEP:
        for old in sorted(seen, key=lambda k: seen[k].get("at", 0))[:len(seen) - _SEEN_KEEP]:
            seen.pop(old, None)
    db.set_setting(SETTING_SEEN, json.dumps(seen))


def left_for_you(db) -> List[Dict[str, Any]]:
    """the torrents in SoulSync's categories it didn't take, and why"""
    return [{"hash": k, **v} for k, v in sorted(_seen(db).items(), key=lambda kv: -kv[1].get("at", 0))
            if v.get("why")]


def categories(db, client_id: Optional[str] = None) -> Dict[str, Optional[Dict[str, Any]]]:
    """{category: library or None} for one client. None: SoulSync's video
    category on that client (its own, else the global one), the title goes
    where it would anyway. a library's own category files into it"""
    from core.video import libraries
    from core.video.client_grab import _torrent_category
    out: Dict[str, Optional[Dict[str, Any]]] = {}
    glob = str(_torrent_category(None if client_id in (None, "default") else client_id) or "").strip()
    if glob:
        out[glob.lower()] = None
    for lib in libraries.list_libraries(db):
        cat = str((lib.get("options") or {}).get("torrent_category") or "").strip()
        if cat and lib.get("usable"):
            out[cat.lower()] = lib
    return out


def _tracked_refs(db) -> set:
    """every torrent SoulSync has a download row for, live or done"""
    conn = db._get_connection() if hasattr(db, "_get_connection") else db.connect()
    try:
        rows = conn.execute(
            "SELECT DISTINCT lower(client_ref) FROM video_downloads "
            "WHERE client_ref IS NOT NULL AND client_ref <> ''").fetchall()
        return {r[0] for r in rows}
    finally:
        conn.close()


def _entry_for(t) -> Dict[str, Any]:
    """the shape import_folder.identify reads, from what the client says"""
    files = [{"path": f, "size_bytes": 0} for f in (getattr(t, "files", None) or [])]
    return {"name": getattr(t, "name", "") or "", "path": getattr(t, "content_path", "") or "",
            "is_dir": len(files) > 1, "files": files, "size": int(getattr(t, "size", 0) or 0)}


def _row_for(t, client_id: str, ident: Dict[str, Any], g: Dict[str, Any], target: str,
             lib: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """the same row a grab writes, so the monitor follows and imports it"""
    kind = "movie" if g.get("kind") == "movie" else "show"
    if kind == "movie":
        scope, ctx = "movie", {}
    elif g.get("scope") == "episode":
        scope, ctx = "episode", {"season": g.get("season"), "episode": g.get("episode")}
    else:
        scope, ctx = "season", {"season": g.get("season")}
    ctx.update({"scope": scope, "title": ident.get("title"), "year": ident.get("year"),
                "via": "client_adopt", "adopted": True})
    ref = str(getattr(t, "info_hash", None) or getattr(t, "id", "")).lower()
    return {
        "kind": "show" if scope == "season" else ("movie" if kind == "movie" else "episode"),
        "title": ident.get("title"), "year": ident.get("year"),
        "source": "torrent", "username": "added by hand",
        "release_title": getattr(t, "name", ""), "filename": getattr(t, "name", ""),
        "size_bytes": int(getattr(t, "size", 0) or 0),
        "media_id": str(ident.get("tmdb_id")), "media_source": "tmdb",
        "poster_url": ident.get("poster_url"), "target_dir": target,
        "status": "downloading", "attempts": 0,
        "progress": float(getattr(t, "progress", 0) or 0),
        "search_ctx": json.dumps(ctx), "client_ref": ref, "client_id": client_id,
        "video_library_id": (lib or {}).get("id"),
        "candidates": "[]", "tried_queries": "[]", "tried_files": "[]",
    }


def adopt_once(db, *, clients: Optional[Callable[[], List[tuple]]] = None,
               identify: Optional[Callable] = None,
               target_for: Optional[Callable] = None) -> Dict[str, Any]:
    """look in the client once. returns {"adopted": [...], "left": [...]}.
    ``clients()`` -> [(client_id, [TorrentStatus])], the seams for tests"""
    out: Dict[str, Any] = {"adopted": [], "left": []}
    if not enabled(db):
        return out
    from core.video import import_folder
    from core.video.client_grab import remember_adopted
    identify = identify or import_folder.identify
    target_for = target_for or import_folder._default_target_for
    tracked = _tracked_refs(db)
    seen = _seen(db)
    for client_id, torrents in (clients or _all_clients)():
        cats = categories(db, client_id)
        for t in torrents or []:
            cat = str(getattr(t, "category", "") or "").strip().lower()
            if cat not in cats:
                continue
            ref = str(getattr(t, "info_hash", None) or getattr(t, "id", "")).lower()
            name = str(getattr(t, "name", "") or "")
            if not ref or ref in tracked or ref in seen:
                continue
            lib = cats[cat]
            try:
                res = identify(_entry_for(t))
            except Exception as e:  # noqa: BLE001 - a lookup that fails is tried next time
                logger.debug("adopt: couldn't identify %s: %s", name, e)
                continue
            g, m = res.get("guess") or {}, res.get("match") or {}
            why = None
            if m.get("why", "").startswith("TMDB search failed"):
                continue                                  # TMDB was down: next time
            if m.get("confidence") != "high" or not m.get("tmdb_id"):
                why = m.get("why") or "No sure match"
            elif lib and lib.get("kind") != ("movie" if g.get("kind") == "movie" else "show"):
                why = "Its category is the %s library's, but it reads as a %s" % (
                    lib.get("name"), "movie" if g.get("kind") == "movie" else "show")
            elif g.get("kind") != "movie" and g.get("scope") not in ("episode",) and not g.get("season"):
                why = "A pack of more than one season: import it from the import folder"
            if why:
                _remember(db, seen, ref, name, why)
                out["left"].append({"hash": ref, "name": name, "why": why})
                continue
            ident = {"tmdb_id": m.get("tmdb_id"), "title": m.get("title"), "year": m.get("year"),
                     "poster_url": m.get("poster_url")}
            kind = "movie" if g.get("kind") == "movie" else "show"
            target = (lib or {}).get("path") or target_for(
                db, kind, {"media_id": ident["tmdb_id"], "media_source": "tmdb", "title": ident["title"]})
            row = _row_for(t, client_id, ident, g, target, lib)
            remember_adopted(ref)                        # its files are never ours to delete
            dl_id = db.add_video_download(row)
            tracked.add(ref)
            _remember(db, seen, ref, name, "")
            logger.info("picked up %s from the download client as %s (%s)", name, ident["title"], ident["year"])
            out["adopted"].append({"id": dl_id, "hash": ref, "name": name, "title": ident["title"]})
    if out["adopted"]:
        try:
            from core.video.download_monitor import ensure_started
            from api.video import get_video_db
            ensure_started(get_video_db)
        except Exception:  # noqa: BLE001 - the monitor's own start picks it up
            logger.debug("monitor not started after adopting", exc_info=True)
    return out


def _all_clients() -> List[tuple]:
    """every configured torrent client and what it holds"""
    import asyncio

    from core.torrent_clients import get_adapter_for_client, list_configured_clients
    out = []
    for c in list_configured_clients():
        adapter = get_adapter_for_client(c.get("id"))
        if adapter is None or not adapter.is_configured():
            continue
        try:
            out.append((c.get("id") or "default", asyncio.run(adapter.get_all())))
        except Exception as e:  # noqa: BLE001 - a client that's down is asked again next time
            logger.debug("adopt: client %s unreachable: %s", c.get("id"), e)
    return out
