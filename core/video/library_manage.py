"""The "Your library" tab on a movie or show page.

What you own of a title, where each file sits, how good it is against your
quality profile, and whether its name matches your template. The music side
has had this beside an artist's discography for a long time; the video side
only ever showed a quality line and a subtitle button.

Reads come from the database. Anything that needs the disk (is the file
reachable from here, which subtitles sit beside it, what would the template
name it) goes through the path resolver and only runs for the files asked
about: a whole movie, or ONE season of a show. A show's overview stays a
database read, because some shows have a thousand episodes on a network share.

A file SoulSync can't reach is reported as exactly that. Its facts still show
(the server reported them); only the disk-backed ones are left unknown.
"""

from __future__ import annotations

import os
import re
from datetime import date
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.video.direct_play import direct_play_verdict
from core.video.duplicate_copies import describe_copies, mount_root
from core.video.library_paths import file_quality
from core.video.quality_eval import evaluate_owned, resolution_label, resolution_rank
from utils.logging_config import get_logger

logger = get_logger("video.library_manage")

_RES_ORDER = ("4K", "1080p", "720p", "SD")


def _res_label(res: Any) -> str:
    return resolution_label(res) or ("Unknown" if res else "Unknown")


def _langs_or_none(raw):
    from core.video.mediainfo import language_list
    return None if raw is None else language_list(raw)


def light_file(row: dict) -> Dict[str, Any]:
    """one file's facts from the database alone (no disk)."""
    path = row.get("relative_path") or ""
    return {
        "id": row.get("file_id"),
        "path": path,
        "filename": os.path.basename(path.replace("\\", "/")),
        "root": mount_root(path),
        "size_bytes": row.get("size_bytes") or 0,
        "resolution": row.get("resolution"),
        "resolution_label": _res_label(row.get("resolution")),
        "quality": file_quality(row.get("quality"), path) or None,
        "video_codec": row.get("video_codec"),
        "audio_codec": row.get("audio_codec"),
        "audio_channels": row.get("audio_channels"),
        "dynamic_range": row.get("dynamic_range"),
        "edition": row.get("edition") or None,
        "atmos": bool(row.get("atmos")),
        # None = not read yet (the media info job gets to it), [] = no tags
        "audio_languages": _langs_or_none(row.get("audio_languages")),
        "subtitle_languages": _langs_or_none(row.get("subtitle_languages")),
        "release_source": row.get("release_source"),
        "runtime_seconds": row.get("runtime_seconds"),
        "added_at": row.get("added_at"),
        "aspect": row.get("aspect"),
        "playable": direct_play_verdict(path, row.get("video_codec"), row.get("audio_codec")),
    }


class _Disk:
    """the disk-backed half, injectable for tests. one folder listing per
    folder per request."""

    def __init__(self, db, resolve: Optional[Callable] = None,
                 listdir: Optional[Callable] = None, roots: Optional[Callable] = None,
                 settings: Optional[dict] = None):
        from core.video import organization
        from core.video.path_resolver import resolve_video_file_path, video_base_dirs
        self.db = db
        self._resolve = resolve or resolve_video_file_path
        self._listdir = listdir or os.listdir
        self._base = video_base_dirs(db)
        self._roots_fn = roots
        self._roots: Dict[str, list] = {}
        self._settings = settings if settings is not None else organization.load(db)
        self._names: Dict[str, Optional[list]] = {}

    def roots(self, scope: str) -> list:
        if scope not in self._roots:
            if self._roots_fn is not None:
                self._roots[scope] = list(self._roots_fn(scope) or [])
            else:
                from core.video.library_roots import library_roots
                self._roots[scope] = library_roots(self.db, scope)
        return self._roots[scope]

    def names(self, folder: str) -> Optional[list]:
        if folder not in self._names:
            try:
                self._names[folder] = list(self._listdir(folder))
            except OSError:
                self._names[folder] = None
        return self._names[folder]

    def locate(self, row: dict) -> Optional[str]:
        try:
            return self._resolve(row.get("relative_path"), self._base,
                                 size_bytes=row.get("size_bytes"))
        except Exception:   # noqa: BLE001 - an unreachable share is a fact, not an error
            return None

    def describe(self, row: dict) -> Dict[str, Any]:
        from core.video.file_ops import expected_path, naming_change, same_path
        from core.video.subtitles.existing import external_tracks
        out = light_file(row)
        local = self.locate(row)
        out["reachable"] = bool(local)
        out["local_path"] = local
        out["subtitles"] = None
        out["naming"] = None
        if not local:
            return out
        names = self.names(os.path.dirname(local))
        if names is not None:
            # language comes from the sidecar's name; reading every .srt to
            # detect an unnamed one is the subtitle worker's job, not a page load
            tracks = external_tracks(local, names=names, read_text=lambda _p: None)
            out["subtitles"] = [{"language": t.language, "hi": t.hi, "forced": t.forced}
                                for t in tracks if t.language]
        try:
            want = expected_path(row, local, self.roots(row.get("scope")), self._settings)
        except Exception:   # noqa: BLE001 - a template that won't render is shown as unknown
            logger.debug("template render failed for file %s", row.get("file_id"), exc_info=True)
            want = None
        if want:
            out["naming"] = {"expected": want, "expected_name": os.path.basename(want),
                             "conforms": same_path(local, want),
                             **naming_change(local, want, self.roots(row.get("scope")))}
        return out


def _profile(db, profile_id) -> Dict[str, Any]:
    from core.video import quality_profile
    prof = quality_profile.profile_by_id(db, profile_id)
    name = "Default"
    try:
        for p in quality_profile.list_profiles(db) or []:
            if str(p.get("id")) == str(profile_id):
                name = p.get("name") or name
    except Exception:   # noqa: BLE001 - a name is a label, never a blocker
        pass
    return {"id": profile_id, "name": name, "profile": prof,
            "cutoff_label": resolution_label(prof.get("cutoff_resolution")) or "Best available"}


def _best(files: List[dict]) -> Optional[dict]:
    if not files:
        return None
    return max(files, key=lambda f: (resolution_rank(f.get("resolution")), f.get("size_bytes") or 0))


def _res_mix(files: Iterable[dict]) -> List[Dict[str, Any]]:
    counts: Dict[str, int] = {}
    for f in files:
        lab = f.get("resolution_label") or "Unknown"
        counts[lab] = counts.get(lab, 0) + 1
    order = list(_RES_ORDER) + sorted(k for k in counts if k not in _RES_ORDER)
    return [{"label": k, "count": counts[k]} for k in order if counts.get(k)]


def _quality_block(db, profile_id, best: Optional[dict]) -> Dict[str, Any]:
    p = _profile(db, profile_id)
    out = {"profile_id": p["id"], "profile_name": p["name"], "cutoff_label": p["cutoff_label"]}
    if best:
        ev = evaluate_owned(best, p["profile"])
        out.update({"meets": ev["meets"], "reasons": ev["reasons"]})
    return out


def _identity(db, kind: str, item_id: int) -> Dict[str, Any]:
    ident = db.title_identity(kind, item_id) or {}
    locked = set(ident.get("locked_fields") or [])
    return {"tmdb_id": ident.get("tmdb_id"), "imdb_id": ident.get("imdb_id"),
            "tvdb_id": ident.get("tvdb_id"), "match_status": ident.get("tmdb_match_status"),
            "fixed": "tmdb_id" in locked, "manual_link": ident.get("manual_link"),
            "server": ident.get("server_source")}


def _leaving(db, kind: str, item_id) -> Optional[Dict[str, Any]]:
    try:
        from core.video.leaving_soon import for_title
        return for_title(db, kind, item_id)
    except Exception:   # noqa: BLE001 - the page never fails on it
        return None


def _recycle_on(db) -> bool:
    from core.video import organization
    try:
        return bool(organization.load(db).get("recycle_deletes", True))
    except Exception:   # noqa: BLE001
        return True


def _title_extras(db, kind: str, item_id: int, specials=None, title=None) -> list:
    """the title's trailers and featurettes, read off its folder (core/video/extras.py).
    a show's carry the special each looks like (#2857)"""
    from core.video import extras
    found = extras.title_extras(db, kind, item_id)
    if specials:
        extras.with_special_guesses(found, specials, title)
    return extras.public(found)


def language_miss(profile: Dict[str, Any], languages: Any) -> Optional[list]:
    """the profile's audio languages when a file has none of them, else None
    (#2366). only when the profile asks for languages (prefer or require), and
    only for a file whose tracks were read and named a language: an untagged
    track says nothing, so it's never called a miss. 'pt-br' counts as 'pt'."""
    mode = str((profile or {}).get("audio_language_mode") or "off").lower()
    wanted = [str(c).lower() for c in ((profile or {}).get("audio_languages") or []) if c]
    if mode not in ("prefer", "require") or not wanted or not languages:
        return None
    have = {str(c).lower().split("-")[0] for c in languages if c}
    if not have or have & {w.split("-")[0] for w in wanted}:
        return None
    return wanted


def movie_library(db, movie_id: int, *, disk: Optional[_Disk] = None,
                  watcher=None) -> Optional[Dict[str, Any]]:
    """the whole tab for one movie (every file gets the disk checks).
    ``watcher``: whose watch state the summary shows (core.video.watch_scope)."""
    ident = db.title_identity("movie", movie_id)
    if not ident:
        return None
    detail = db.movie_detail(movie_id, watcher=watcher) or {}
    disk = disk or _Disk(db)
    files = [disk.describe(r) for r in db.library_title_files("movie", movie_id)]
    libraries = _with_libraries(db, files)
    best = _best(files)
    # the best of each library is kept (#2501): a movie in Movies and Movies
    # 4K has a best in each
    tops = {id(_best(group)) for group in _by_library([files])}
    for f in files:
        f["best"] = best is not None and (f["id"] == best["id"] or (len(libraries) > 1 and id(f) in tops))
    profile = _profile(db, detail.get("quality_profile_id"))["profile"]
    cutoff = profile.get("cutoff_resolution")
    for f in files:
        f["below_cutoff"] = bool(cutoff) and resolution_rank(f.get("resolution")) < resolution_rank(cutoff)
        f["language_miss"] = language_miss(profile, f.get("audio_languages"))
    _attach_sources(db, "movie", ident.get("tmdb_id"), files)
    return {
        "kind": "movie", "id": movie_id, "title": ident.get("title"), "year": ident.get("year"),
        "extra_copies": _extras(_by_library([files])),
        # every library its files sit in (#2501)
        "libraries": libraries,
        "identity": _identity(db, "movie", movie_id),
        "summary": {"files": len(files), "size_bytes": sum(f["size_bytes"] for f in files),
                    "watched": bool(detail.get("watched")), "play_count": detail.get("play_count"),
                    "last_viewed_at": detail.get("last_viewed_at"),
                    "monitored": bool(detail.get("monitored", True)),
                    "added_at": min((f["added_at"] for f in files if f.get("added_at")), default=None)},
        "quality": _quality_block(db, detail.get("quality_profile_id"), best),
        "copies": _copies(files),
        "files": files,
        "extras": _title_extras(db, "movie", movie_id),
        "locked": db.is_hands_off("movie", movie_id),
        "recycle": _recycle_on(db),
        # on the Leaving Soon list (#2503): when it leaves, and why
        "leaving": _leaving(db, "movie", movie_id),
    }


def _basename(path: Any) -> str:
    return os.path.basename(str(path or "").replace("\\", "/")).lower()


def _attach_sources(db, kind: str, tmdb_id, files: List[dict]) -> None:
    """say where each file came from: the download that landed it, matched by
    file name. a file SoulSync didn't download has no source and says nothing."""
    if not files or not tmdb_id:
        return
    try:
        grabs = db.library_title_grabs(kind, tmdb_id)
    except Exception:   # noqa: BLE001 - provenance is a nicety, never a blocker
        logger.debug("title grabs failed for %s %s", kind, tmdb_id, exc_info=True)
        return
    by_name: Dict[str, dict] = {}
    for g in grabs:   # newest first: the first one seen per name is the latest
        by_name.setdefault(_basename(g.get("dest_path")), g)
    for f in files:
        g = by_name.get(_basename(f.get("path") or f.get("filename")))
        if g:
            f["source"] = {"release": g.get("release_title"), "via": g.get("source"),
                           "indexer": g.get("username"), "at": g.get("completed_at")}


def _with_libraries(db, files: List[dict]) -> List[Dict[str, Any]]:
    """mark each file with the library it sits in (#2501) and return the
    libraries the title is in, in order: [{id, name}]"""
    try:
        from core.video.libraries import file_libraries, list_libraries
        lib_of = file_libraries(db, files, id_key="id", path_key="path")
        names = {x["id"]: x["name"] for x in list_libraries(db)}
    except Exception:   # noqa: BLE001 - no libraries: one group, as before
        return []
    seen: List[Dict[str, Any]] = []
    for f in files:
        lid = lib_of.get(int(f["id"])) if f.get("id") is not None else None
        f["library_id"] = lid
        f["library"] = names.get(lid) if lid is not None else None
        if lid is not None and not any(x["id"] == lid for x in seen):
            seen.append({"id": lid, "name": names.get(lid) or "Library"})
    if len(seen) < 2:
        # in one library: no card needs to say which
        for f in files:
            f["library"] = None
    return seen


def _by_library(groups: Iterable[List[dict]]) -> List[List[dict]]:
    """each group split by library (#2501): a 1080p file in Movies and a 4K
    file in Movies 4K are two versions kept on purpose, never each other's
    extra copy, and each library has its own best"""
    out: List[List[dict]] = []
    for group in groups:
        parts: Dict[Any, List[dict]] = {}
        for f in group:
            parts.setdefault(f.get("library_id"), []).append(f)
        out.extend(parts.values())
    return out


def _extras(groups: Iterable[List[dict]]) -> Dict[str, int]:
    """the copies beyond the best one of each movie or episode: how many
    titles have any, how many files that is, and the space they hold."""
    titles = files = size = 0
    for group in groups:
        if len(group) < 2:
            continue
        best = _best(group)
        titles += 1
        files += len(group) - 1
        size += sum((f.get("size_bytes") or 0) for f in group if f is not best)
    return {"titles": titles, "files": files, "size_bytes": size}


def _copies(files: List[dict]) -> Dict[str, Any]:
    c = describe_copies([{"file_id": f["id"], "relative_path": f["path"],
                          "size_bytes": f["size_bytes"], "resolution": f["resolution"]} for f in files])
    return {"count": len(files), "roots": c["roots"], "spans_drives": c["spans_drives"],
            "same_resolution": c["same_resolution"] if len(files) > 1 else False}


def _aired(ep: dict, today: str) -> bool:
    return bool(ep.get("has_file")) or bool(ep.get("air_date") and str(ep["air_date"])[:10] <= today)


# "Season 01", "S01", "Specials", and the Plex-style "Breaking Bad Season 5"
_SEASON_DIR = re.compile(r"(?:^|[\s._-])(?:season|series|staffel|saison|temporada)[\s._-]*\d+$"
                         r"|^specials?$|^s\d{1,3}$", re.IGNORECASE)


def _show_folders(paths: List[str]) -> List[Dict[str, Any]]:
    """the folders a show's files live in (server view), with how many files
    each holds. a season folder counts as its show folder, so a tidy show is
    one row and a show split across drives says exactly where each part is."""
    counts: Dict[str, int] = {}
    for p in paths:
        if not p:
            continue
        d = show_folder_of(p)
        counts[d] = counts.get(d, 0) + 1
    return [{"path": k, "files": v} for k, v in sorted(counts.items(), key=lambda kv: -kv[1])]


def show_folder_of(path: Any) -> str:
    """the show folder a file sits in (server view): its own folder, or the
    one above a season folder. the key ``_show_folders`` groups by."""
    d = os.path.dirname(str(path or "").replace("\\", "/"))
    if _SEASON_DIR.search(os.path.basename(d) or ""):
        return os.path.dirname(d)
    # a release folder left inside a season folder ("Season 2/Show.S02E10-GRP/
    # file.mkv") is still that show's folder, not a sixth place it lives
    up = os.path.dirname(d)
    if _SEASON_DIR.search(os.path.basename(up) or ""):
        return os.path.dirname(up)
    return d


def _folder_rows(files: List[dict]) -> List[Dict[str, Any]]:
    """``_show_folders`` with what a person picks a folder by: the drive it is
    on, its own name, and how much it holds. the fullest one is the main."""
    sizes: Dict[str, int] = {}
    for f in files:
        if f.get("path"):
            key = show_folder_of(f["path"])
            sizes[key] = sizes.get(key, 0) + (f.get("size_bytes") or 0)
    rows = _show_folders([f["path"] for f in files if f.get("path")])
    for i, row in enumerate(rows):
        row["size_bytes"] = sizes.get(row["path"], 0)
        row["root"] = mount_root(row["path"])
        row["name"] = os.path.basename(row["path"].rstrip("/")) or row["path"]
        row["main"] = i == 0
    return rows


def show_library(db, show_id: int, *, season: Optional[int] = None,
                 disk: Optional[_Disk] = None, today: Optional[str] = None,
                 watcher=None) -> Optional[Dict[str, Any]]:
    """the tab for one show. every season comes back with its counts, size and
    quality mix; only ``season`` (when given) gets the disk checks per file.
    ``watcher``: whose watch state the episodes show (core.video.watch_scope)."""
    ident = db.title_identity("show", show_id)
    if not ident:
        return None
    today = today or date.today().isoformat()
    detail_meta = db.show_library_meta(show_id, watcher=watcher) or {}
    rows = db.library_title_files("show", show_id)
    disk_ids = {r["file_id"] for r in rows if season is not None and r.get("season") == season}
    if disk_ids:
        disk = disk or _Disk(db)
    by_file = {}
    for r in rows:
        by_file[r["file_id"]] = disk.describe(r) if r["file_id"] in disk_ids else light_file(r)
    files_by_ep: Dict[int, list] = {}
    for r in rows:
        files_by_ep.setdefault(r["item_id"], []).append(by_file[r["file_id"]])
    seasons: Dict[int, Dict[str, Any]] = {}
    for ep in db.library_show_episodes(show_id, watcher=watcher):
        sn = ep.get("season_number")
        s = seasons.setdefault(sn, {"season_number": sn, "owned": 0, "total": 0, "missing": 0,
                                    "missing_unmonitored": 0, "upcoming": 0, "size_bytes": 0,
                                    "monitored": True, "episodes": [], "_files": []})
        files = files_by_ep.get(ep["id"], [])
        aired = _aired(ep, today)
        s["total"] += 1
        if ep.get("has_file"):
            s["owned"] += 1
        elif aired:
            # #2177: missing is what SoulSync is hunting, like sonarr's. an aired
            # gap nobody monitors is counted on its own so the page can say it
            # quietly instead of folding it into "273 missing"
            s["missing" if ep.get("monitored", 1) else "missing_unmonitored"] += 1
        else:
            s["upcoming"] += 1
        s["size_bytes"] += sum(f["size_bytes"] for f in files)
        s["_files"].extend(files)
        s["monitored"] = bool(ep.get("season_monitored", 1))
        s["id"] = ep.get("season_id")
        s["has_poster"] = bool(ep.get("season_has_poster"))
        s["episodes"].append({
            "has_still": bool(ep.get("has_still")), "runtime_minutes": ep.get("runtime_minutes"),
            "id": ep["id"], "episode_number": ep.get("episode_number"), "title": ep.get("title"),
            "air_date": ep.get("air_date"), "has_file": bool(ep.get("has_file")),
            "monitored": bool(ep.get("monitored", 1)), "watched": (ep.get("play_count") or 0) > 0,
            "aired": aired, "files": files,
        })
    season_list = []
    for sn in sorted(seasons, key=lambda n: (n == 0, n)):
        s = seasons[sn]
        s["res_mix"] = _res_mix(s.pop("_files"))
        s["title"] = "Specials" if sn == 0 else "Season %s" % sn
        season_list.append(s)
    all_files = list(by_file.values())
    _with_libraries(db, all_files)
    best = _best(all_files)
    prof = _profile(db, detail_meta.get("quality_profile_id"))
    cutoff = prof["profile"].get("cutoff_resolution")
    for f in all_files:
        f["below_cutoff"] = bool(cutoff) and resolution_rank(f.get("resolution")) < resolution_rank(cutoff)
        f["language_miss"] = language_miss(prof["profile"], f.get("audio_languages"))
    for s_ in season_list:
        s_["below_cutoff"] = sum(1 for e in s_["episodes"] for f in e["files"] if f.get("below_cutoff"))
        s_["extra_copies"] = _extras(_by_library(e["files"] for e in s_["episodes"]))
        for e in s_["episodes"]:
            tops = {id(_best(group)) for group in _by_library([e["files"]])}
            for f in e["files"]:
                f["best"] = len(e["files"]) > 1 and id(f) in tops
    _attach_sources(db, "show", ident.get("tmdb_id"), all_files)
    real_seasons = [s for s in season_list if s["season_number"] != 0]
    return {
        "kind": "show", "id": show_id, "title": ident.get("title"), "year": ident.get("year"),
        "identity": _identity(db, "show", show_id),
        "extras": _title_extras(db, "show", show_id, title=ident.get("title"), specials=[
            e for s_ in season_list if s_["season_number"] == 0 for e in s_["episodes"]
            if not e["has_file"]]),
        "summary": {
            "owned": sum(s["owned"] for s in real_seasons),
            "total": sum(s["total"] for s in real_seasons),
            "missing": sum(s["missing"] for s in real_seasons),
            "missing_unmonitored": sum(s["missing_unmonitored"] for s in real_seasons),
            "upcoming": sum(s["upcoming"] for s in real_seasons),
            "specials_owned": sum(s["owned"] for s in season_list if s["season_number"] == 0),
            "files": len(all_files),
            "size_bytes": sum(f["size_bytes"] for f in all_files),
            "res_mix": _res_mix(all_files),
            "roots": _copies(all_files)["roots"],
            "folders": _folder_rows(all_files),
            "seasons": len(real_seasons),
            "watched_episodes": detail_meta.get("watched_episodes") or 0,
            "series_type": detail_meta.get("series_type"),
            "monitored": bool(detail_meta.get("monitored", 1)),
        },
        "quality": dict(_quality_block(db, detail_meta.get("quality_profile_id"), best),
                        below_cutoff=sum(1 for f in all_files if f.get("below_cutoff"))),
        "extra_copies": _extras(_by_library(files_by_ep.values())),
        "seasons": season_list,
        "detail_season": season,
        "locked": db.is_hands_off("show", show_id),
        "recycle": _recycle_on(db),
        "leaving": _leaving(db, "show", show_id),
    }


__all__ = ["light_file", "movie_library", "show_library", "show_folder_of"]
