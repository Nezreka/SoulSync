"""SoulSync next to the media server: counts side by side, what each side has
that the other doesn't, and linking the tracks that are the same (#2722,
#2723).

Two dashboards gave 2,764 / 23,495 / 136,730 on Plex and 2,514 / 20,597 /
123,574 in SoulSync, and the only way to see why was SQL. Here:

- ``compare``: both sides' counts, each with when it was measured. A side
  that couldn't be read says so, never a zero. Every comparison is kept, and
  a deep scan or full refresh keeps one before and one after (SoulSync's
  side: the scan just read the server), so a scan's effect can be read back.
- the census: one pass over every track the server has (its id, file path,
  size and names), kept in its own small database beside the library one.
  Against it: the server's tracks SoulSync has no link to, and for each
  SoulSync track with no link, the server track it is:
    confident  the same file (the same artist folder, album folder and file
               name, whatever mount the server reads it by, or the same name and
               byte size), or one track with the same artist, album and title
    ambiguous  more than one server track could be it
    none       nothing on the server looks like it
- ``link``: writes the server ids for the chosen tracks, confident ones only,
  through the same mapping writer the scans use. Files, metadata and other
  servers' links are left alone; linking twice changes nothing.

Reads only, except ``link`` and the census file.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading

from contextlib import closing
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library.server_reconcile")

SNAPSHOT_KEY = "server_reconcile_snapshots"
KEEP_SNAPSHOTS = 30
PAGE = 500

_lock = threading.Lock()
_census_state: Dict[str, Any] = {"running": False, "server": None, "read": 0, "error": None,
                                  "started_at": None, "finished_at": None}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _norm(text: Any) -> str:
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", str(text or "").casefold())
    s = re.sub(r"[^\w]+", " ", s)
    return " ".join(s.split())


def _path_tail(path: Any, parts: int = 3) -> str:
    bits = [b for b in re.split(r"[\\/]+", str(path or "").casefold()) if b]
    return "/".join(bits[-parts:])


# ── counts ─────────────────────────────────────────────────────────────────

def soulsync_counts(db, server: str) -> Dict[str, Any]:
    """what SoulSync holds for this server: the card's artists / albums /
    tracks, and how many tracks have a file on disk and a link to the server"""
    out: Dict[str, Any] = {"measured_at": _now()}
    try:
        info = db.get_database_info_for_server(server) if server else db.get_database_info()
        for key in ("artists", "albums", "tracks"):
            out[key] = int(info.get(key) or 0)
    except Exception as e:  # noqa: BLE001
        out["error"] = f"SoulSync's counts couldn't be read: {e}"
        return out
    try:
        with closing(db._get_connection()) as conn:
            row = conn.execute(
                "SELECT COUNT(DISTINCT f.track_id) AS with_file, "
                "COUNT(DISTINCT CASE WHEN EXISTS (SELECT 1 FROM lib2_media_server_mappings m "
                " WHERE m.entity_type='track' AND m.entity_id=f.track_id AND m.server_source=?) "
                " THEN f.track_id END) AS linked "
                "FROM lib2_track_files f WHERE f.track_id IS NOT NULL "
                "AND COALESCE(f.file_state,'active')='active' AND TRIM(COALESCE(f.path,''))<>''",
                (str(server or "").lower(),),
            ).fetchone()
        out["tracks_with_file"] = int(row[0] or 0)
        out["tracks_linked"] = int(row[1] or 0)
        out["tracks_unlinked"] = out["tracks_with_file"] - out["tracks_linked"]
    except Exception as e:  # noqa: BLE001
        out["detail_error"] = f"file and link counts couldn't be read: {e}"
    return out


def server_counts(server: str, client: Any) -> Dict[str, Any]:
    """the server's own artist / album / track totals. a total the server
    can't give is left out and named in ``unavailable``, never a zero"""
    out: Dict[str, Any] = {"measured_at": _now(), "unavailable": []}
    if client is None:
        out["error"] = "No media server is connected."
        return out
    kind = str(server or "").lower()
    try:
        if kind == "plex":
            sections = client._get_music_sections() if hasattr(client, "_get_music_sections") else []
            if not sections and getattr(client, "music_library", None) is not None:
                sections = [client.music_library]
            if not sections:
                out["error"] = "Plex has no music library selected."
                return out
            for key, libtype in (("artists", "artist"), ("albums", "album"), ("tracks", "track")):
                out[key] = sum(int(s.totalViewSize(libtype=libtype, includeCollections=False) or 0)
                               for s in sections)
        elif kind == "jellyfin":
            if not client.ensure_connection() or not getattr(client, "music_library_id", None):
                out["error"] = "Jellyfin isn't reachable or has no music library selected."
                return out
            for key, item in (("artists", "MusicArtist"), ("albums", "MusicAlbum"), ("tracks", "Audio")):
                res = client._make_request(f"/Users/{client.user_id}/Items", {
                    "ParentId": client.music_library_id, "IncludeItemTypes": item,
                    "Recursive": True, "Limit": 0})
                if res is None:
                    out["unavailable"].append(key)
                else:
                    out[key] = int(res.get("TotalRecordCount") or 0)
        elif kind == "navidrome":
            if not client.ensure_connection():
                out["error"] = "Navidrome isn't reachable."
                return out
            arts = client._make_request("getArtists", {})
            if arts is None:
                out["unavailable"].append("artists")
            else:
                out["artists"] = sum(len(i.get("artist") or [])
                                     for i in ((arts.get("artists") or {}).get("index") or []))
            albums = songs = 0
            offset = 0
            while True:
                params = {"type": "alphabeticalByName", "size": 500, "offset": offset}
                if getattr(client, "music_folder_id", None):
                    params["musicFolderId"] = client.music_folder_id
                res = client._make_request("getAlbumList2", params)
                if res is None:
                    out["unavailable"] += ["albums", "tracks"]
                    break
                page = (res.get("albumList2") or {}).get("album") or []
                albums += len(page)
                songs += sum(int(a.get("songCount") or 0) for a in page)
                if len(page) < 500:
                    out["albums"], out["tracks"] = albums, songs
                    break
                offset += 500
        else:
            out["error"] = f"Counting isn't supported for {server or 'this server'}."
    except Exception as e:  # noqa: BLE001
        logger.warning("server counts for %s failed: %s", server, e)
        out["error"] = f"The server's counts couldn't be read: {e}"
    return out


NOTES = [
    "Artists: SoulSync counts an artist once by name; a server can list one artist under two "
    "spellings, and counts album artists it has no tracks for.",
    "Albums: a server can split one release across folders or merge editions SoulSync keeps apart.",
    "Tracks: SoulSync counts the tracks it holds for this server. A file it can't read, a missing "
    "or quarantined file, and a track the server lists but SoulSync never linked all move the totals.",
    "Linked: tracks with a file on disk that the server's own id is recorded for. The rest are in "
    "'Not linked on the server' below.",
]


def _snapshots(db) -> List[Dict[str, Any]]:
    try:
        raw = db.get_metadata(SNAPSHOT_KEY)
        data = json.loads(raw) if raw else []
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _keep(db, snap: Dict[str, Any]) -> None:
    with _lock:
        data = _snapshots(db)
        data.append(snap)
        db.set_metadata(SNAPSHOT_KEY, json.dumps(data[-KEEP_SNAPSHOTS:], separators=(",", ":")))


def compare(db, server: str, client: Any, *, kind: str = "manual") -> Dict[str, Any]:
    """both sides now, kept as a snapshot"""
    snap = {"at": _now(), "server": server, "kind": kind,
            "soulsync": soulsync_counts(db, server),
            "server_side": server_counts(server, client)}
    _keep(db, snap)
    return snap


def snapshot_soulsync(db, server: str, kind: str) -> None:
    """SoulSync's side before or after a scan (scan_before / scan_after):
    best effort, never in a scan's way"""
    try:
        _keep(db, {"at": _now(), "server": server, "kind": kind,
                   "soulsync": soulsync_counts(db, server), "server_side": None})
    except Exception as e:  # noqa: BLE001
        logger.debug("scan snapshot (%s) not kept: %s", kind, e)


def history(db, server: Optional[str] = None) -> List[Dict[str, Any]]:
    snaps = _snapshots(db)
    if server:
        snaps = [s for s in snaps if str(s.get("server") or "").lower() == str(server).lower()]
    return list(reversed(snaps))


# ── the census ──────────────────────────────────────────────────────────────

def census_path(db) -> str:
    base = os.path.dirname(os.path.abspath(str(getattr(db, "database_path", "") or "database/x.db")))
    return os.path.join(base, "server_census.db")


def _census_conn(db) -> sqlite3.Connection:
    conn = sqlite3.connect(census_path(db), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS census_tracks (server TEXT NOT NULL, server_id TEXT NOT NULL, "
        "library_id TEXT NOT NULL DEFAULT '', path TEXT, size INTEGER, title TEXT, artist TEXT, "
        "album TEXT, title_key TEXT, artist_key TEXT, album_key TEXT, path_tail TEXT, "
        "PRIMARY KEY (server, server_id))")
    conn.execute("CREATE TABLE IF NOT EXISTS census_runs (server TEXT PRIMARY KEY, finished_at TEXT, "
                 "tracks INTEGER)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_census_names ON census_tracks(server, artist_key, title_key)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_census_tail ON census_tracks(server, path_tail)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_census_size ON census_tracks(server, size)")
    return conn


def _iter_server_tracks(server: str, client: Any) -> Iterable[Dict[str, Any]]:
    kind = str(server or "").lower()
    if kind == "plex":
        sections = client._get_music_sections() if hasattr(client, "_get_music_sections") else []
        if not sections and getattr(client, "music_library", None) is not None:
            sections = [client.music_library]
        for section in sections:
            start = 0
            while True:
                page = section.search(libtype="track", container_start=start, container_size=PAGE,
                                      maxresults=PAGE)
                for t in page:
                    part = None
                    try:
                        part = t.media[0].parts[0]
                    except (AttributeError, IndexError):
                        pass
                    yield {"server_id": str(t.ratingKey), "library_id": str(section.key),
                           "path": getattr(part, "file", None), "size": getattr(part, "size", None),
                           "title": t.title, "artist": getattr(t, "grandparentTitle", None),
                           "album": getattr(t, "parentTitle", None)}
                if len(page) < PAGE:
                    break
                start += PAGE
    elif kind == "jellyfin":
        start = 0
        while True:
            res = client._make_request(f"/Users/{client.user_id}/Items", {
                "ParentId": client.music_library_id, "IncludeItemTypes": "Audio", "Recursive": True,
                "Fields": "Path,MediaSources", "StartIndex": start, "Limit": PAGE})
            if res is None:
                raise RuntimeError(f"Jellyfin stopped answering at track {start}")
            items = res.get("Items") or []
            for it in items:
                src = (it.get("MediaSources") or [{}])[0]
                yield {"server_id": str(it.get("Id")), "library_id": "", "path": it.get("Path"),
                       "size": src.get("Size"), "title": it.get("Name"),
                       "artist": it.get("AlbumArtist") or ", ".join(it.get("Artists") or []),
                       "album": it.get("Album")}
            if len(items) < PAGE:
                break
            start += PAGE
    elif kind == "navidrome":
        offset = 0
        while True:
            res = client._make_request("search3", {"query": "", "songCount": PAGE, "songOffset": offset,
                                                   "artistCount": 0, "albumCount": 0})
            if res is None:
                raise RuntimeError(f"Navidrome stopped answering at track {offset}")
            songs = (res.get("searchResult3") or {}).get("song") or []
            for s in songs:
                yield {"server_id": str(s.get("id")), "library_id": "", "path": s.get("path"),
                       "size": s.get("size"), "title": s.get("title"), "artist": s.get("artist"),
                       "album": s.get("album")}
            if len(songs) < PAGE:
                break
            offset += PAGE
    else:
        raise RuntimeError(f"A census isn't supported for {server or 'this server'}.")


def run_census(db, server: str, client: Any, *, on_progress: Optional[Callable[[int], None]] = None) -> int:
    """read every track the server has into the census (replacing the last one)"""
    if client is None:
        raise RuntimeError("No media server is connected.")
    server = str(server or "").lower()
    batch: List[tuple] = []
    n = 0
    with closing(_census_conn(db)) as conn:
        conn.execute("DELETE FROM census_tracks WHERE server = ?", (server,))
        for t in _iter_server_tracks(server, client):
            batch.append((server, t["server_id"], t.get("library_id") or "", t.get("path"),
                          int(t["size"]) if str(t.get("size") or "").isdigit() else None,
                          t.get("title"), t.get("artist"), t.get("album"),
                          _norm(t.get("title")), _norm(t.get("artist")), _norm(t.get("album")),
                          _path_tail(t.get("path"))))
            n += 1
            if len(batch) >= 2000:
                conn.executemany("INSERT OR REPLACE INTO census_tracks VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", batch)
                batch.clear()
                if on_progress:
                    on_progress(n)
        if batch:
            conn.executemany("INSERT OR REPLACE INTO census_tracks VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", batch)
        conn.execute("INSERT OR REPLACE INTO census_runs VALUES (?, ?, ?)", (server, _now(), n))
        conn.commit()
    return n


def start_census(db, server: str, client: Any) -> Dict[str, Any]:
    """the census in the background: one at a time"""
    with _lock:
        if _census_state["running"]:
            return {"started": False, **census_status(db, server)}
        _census_state.update(running=True, server=server, read=0, error=None,
                             started_at=_now(), finished_at=None)

    def work() -> None:
        try:
            run_census(db, server, client, on_progress=lambda n: _census_state.update(read=n))
        except Exception as e:  # noqa: BLE001
            logger.warning("server census of %s failed: %s", server, e)
            _census_state["error"] = str(e)
        finally:
            _census_state.update(running=False, finished_at=_now())

    threading.Thread(target=work, name="server-census", daemon=True).start()
    return {"started": True, **census_status(db, server)}


def census_status(db, server: str) -> Dict[str, Any]:
    last = None
    try:
        if os.path.exists(census_path(db)):
            with closing(_census_conn(db)) as conn:
                row = conn.execute("SELECT finished_at, tracks FROM census_runs WHERE server = ?",
                                   (str(server or "").lower(),)).fetchone()
                last = dict(row) if row else None
    except sqlite3.Error:
        last = None
    live = dict(_census_state) if _census_state.get("server") == server else {"running": False}
    return {"census": last, "job": live}


def _linked_ids(db, server: str) -> set:
    with closing(db._get_connection()) as conn:
        return {str(r[0]) for r in conn.execute(
            "SELECT server_id FROM lib2_media_server_mappings WHERE entity_type='track' AND server_source=?",
            (server,))}


def server_only(db, server: str, *, offset: int = 0, limit: int = 100, query: str = "") -> Dict[str, Any]:
    """the server's tracks (per the census) SoulSync has no link to"""
    server = str(server or "").lower()
    if not os.path.exists(census_path(db)):
        return {"census": None, "total": 0, "items": []}
    linked = _linked_ids(db, server)
    q = _norm(query)
    items: List[Dict[str, Any]] = []
    total = 0
    with closing(_census_conn(db)) as conn:
        for r in conn.execute("SELECT server_id, path, size, title, artist, album, title_key, artist_key, "
                              "album_key FROM census_tracks WHERE server = ? ORDER BY artist_key, album_key, "
                              "title_key", (server,)):
            if r["server_id"] in linked:
                continue
            if q and q not in f"{r['artist_key']} {r['album_key']} {r['title_key']}":
                continue
            total += 1
            if offset < total <= offset + limit:
                items.append({k: r[k] for k in ("server_id", "path", "size", "title", "artist", "album")})
    return {"total": total, "items": items, **census_status(db, server)}


# ── SoulSync tracks with no link, and what they are on the server ──────────

def unlinked(db, server: str, *, offset: int = 0, limit: int = 100, folder: str = "",
             query: str = "") -> Dict[str, Any]:
    """SoulSync tracks with a file on disk and no link to this server"""
    server = str(server or "").lower()
    where = ["f.track_id IS NOT NULL", "COALESCE(f.file_state,'active')='active'",
             "TRIM(COALESCE(f.path,''))<>''",
             "NOT EXISTS (SELECT 1 FROM lib2_media_server_mappings m WHERE m.entity_type='track' "
             "AND m.entity_id=f.track_id AND m.server_source=?)"]
    params: List[Any] = [server]
    if folder:
        where.append("f.path LIKE ? ESCAPE '\\'")
        params.append(folder.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if query:
        where.append("(t.title LIKE ? OR ar.name LIKE ? OR al.title LIKE ?)")
        params += [f"%{query}%"] * 3
    base = ("FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id "
            "LEFT JOIN lib2_albums al ON al.id = t.album_id "
            "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
            "WHERE " + " AND ".join(where))
    with closing(db._get_connection()) as conn:
        total = conn.execute(f"SELECT COUNT(DISTINCT f.track_id) {base}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT f.track_id, MIN(f.path) AS path, MAX(f.size) AS size, MAX(f.file_state) AS file_state, "
            f"t.title, COALESCE(t.track_artist, ar.name) AS artist, al.title AS album {base} "
            f"GROUP BY f.track_id ORDER BY artist, album, t.title LIMIT ? OFFSET ?",
            [*params, int(limit), int(offset)]).fetchall()
    items = [{"track_id": int(r[0]), "path": r[1], "size": r[2], "file_state": r[3] or "active",
              "title": r[4], "artist": r[5], "album": r[6]} for r in rows]
    return {"total": int(total or 0), "items": items}


def _tracks(db, track_ids: Iterable[int]) -> List[Dict[str, Any]]:
    ids = [int(i) for i in track_ids][:500]
    if not ids:
        return []
    ph = ",".join("?" * len(ids))
    with closing(db._get_connection()) as conn:
        rows = conn.execute(
            f"SELECT t.id, t.title, COALESCE(t.track_artist, ar.name), al.title, "
            f"(SELECT f.path FROM lib2_track_files f WHERE f.track_id=t.id AND COALESCE(f.file_state,'active')='active' "
            f" ORDER BY f.is_primary DESC LIMIT 1), "
            f"(SELECT f.size FROM lib2_track_files f WHERE f.track_id=t.id AND COALESCE(f.file_state,'active')='active' "
            f" ORDER BY f.is_primary DESC LIMIT 1) "
            f"FROM lib2_tracks t LEFT JOIN lib2_albums al ON al.id=t.album_id "
            f"LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id WHERE t.id IN ({ph})", ids).fetchall()
    return [{"track_id": int(r[0]), "title": r[1], "artist": r[2], "album": r[3], "path": r[4], "size": r[5]}
            for r in rows]


def propose(db, server: str, track_ids: Iterable[int]) -> Dict[str, Any]:
    """for each SoulSync track: the server track it is (confident), the ones
    it could be (ambiguous), or none. needs a census"""
    server = str(server or "").lower()
    if not os.path.exists(census_path(db)):
        return {"error": "Read the server's tracks first (Read the server).", "proposals": []}
    linked = _linked_ids(db, server)
    out: List[Dict[str, Any]] = []
    with closing(_census_conn(db)) as conn:
        for t in _tracks(db, track_ids):
            cands: Dict[str, Dict[str, Any]] = {}
            why: Dict[str, str] = {}

            def add(rows, reason, cands=cands, why=why):
                for r in rows:
                    if r["server_id"] in linked:
                        continue
                    cands.setdefault(r["server_id"], dict(r))
                    why.setdefault(r["server_id"], reason)

            # the same file: its artist folder, album folder and file name
            # (whatever mount the server reads it through), or failing that
            # its name and exact byte size
            tail = _path_tail(t["path"])
            same_file = conn.execute("SELECT * FROM census_tracks WHERE server=? AND path_tail=?",
                                     (server, tail)).fetchall() if tail else []
            if not same_file and t.get("size"):
                name = re.split(r"[\\/]", str(t["path"] or ""))[-1].casefold()
                same_file = [r for r in conn.execute(
                    "SELECT * FROM census_tracks WHERE server=? AND size=?", (server, int(t["size"])))
                    if re.split(r"[\\/]", str(r["path"] or ""))[-1].casefold() == name]
            add(same_file, "the same file")
            if not same_file:
                named = conn.execute(
                    "SELECT * FROM census_tracks WHERE server=? AND artist_key=? AND title_key=?",
                    (server, _norm(t["artist"]), _norm(t["title"]))).fetchall()
                album = _norm(t["album"])
                exact = [r for r in named if r["album_key"] == album] if album else []
                add(exact or named, "the same artist, album and title" if exact else "the same artist and title")
            pick = list(cands.values())
            status = "none"
            if len(pick) == 1:
                status = "confident"
            elif pick:
                status = "ambiguous"
            out.append({**t, "status": status, "reason": why.get(pick[0]["server_id"]) if pick else None,
                        "candidates": [{k: c[k] for k in ("server_id", "library_id", "path", "size", "title",
                                                          "artist", "album")} for c in pick[:8]]})
    counts = {s: sum(1 for p in out if p["status"] == s) for s in ("confident", "ambiguous", "none")}
    return {"proposals": out, "counts": counts}


def link(db, server: str, pairs: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """write the server ids for these (track_id, server_id) pairs. each pair is
    checked against a fresh proposal: only a confident one, naming that very
    server track, is written"""
    server = str(server or "").lower()
    want = {int(p["track_id"]): str(p["server_id"]) for p in pairs if p.get("track_id") and p.get("server_id")}
    report = {"linked": 0, "skipped": 0, "unresolved": 0, "failed": 0, "errors": []}
    if not want:
        return report
    proposals = {p["track_id"]: p for p in propose(db, server, want.keys()).get("proposals", [])}
    from core.library2.media_mappings import upsert_mapping
    with closing(db._get_connection()) as conn:
        cur = conn.cursor()
        for track_id, server_id in want.items():
            p = proposals.get(track_id)
            if p is None:
                report["unresolved"] += 1
                continue
            if p["status"] != "confident" or p["candidates"][0]["server_id"] != server_id:
                report["skipped"] += 1
                continue
            cand = p["candidates"][0]
            try:
                upsert_mapping(cur, "track", track_id, server, server_id, cand.get("library_id") or "",
                               server_path=cand.get("path"))
                report["linked"] += 1
            except Exception as e:  # noqa: BLE001
                report["failed"] += 1
                report["errors"].append(f"track {track_id}: {e}")
        conn.commit()
    if report["linked"]:
        logger.info("server reconcile: linked %s track(s) to %s (%s skipped, %s failed)",
                    report["linked"], server, report["skipped"], report["failed"])
    return report


__all__ = ["compare", "history", "link", "propose", "server_counts", "server_only", "snapshot_soulsync",
           "soulsync_counts", "start_census", "census_status", "unlinked", "NOTES"]

