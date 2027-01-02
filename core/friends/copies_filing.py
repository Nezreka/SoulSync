"""what happens to a friend's copy at this end: found for the wishlist, started
once they say yes, and filed by the same import as any other download. names,
art and tags come from our own sources, by the ids the friend's copy has.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

from core.friends import copies_in as IN
from core.friends import shelf as SHELF
from utils.logging_config import get_logger

logger = get_logger("friend_copies")

# set by web_server: the song download pipelines
song_batch: Optional[Callable[[List[Dict[str, Any]], int], Any]] = None
wish_search: Optional[Callable[[List[str], int], Any]] = None


def configure(*, songs, wishes) -> None:
    globals().update(song_batch=songs, wish_search=wishes)


# ── video: a copy as a release ───────────────────────────────────────────

_RES = {"4k": "2160p", "2160": "2160p", "2160p": "2160p", "2k": "1080p", "1080": "1080p", "1080p": "1080p",
        "720": "720p", "720p": "720p", "576": "576p", "480": "480p", "sd": "480p"}
_CODEC = {"h264": "x264", "x264": "x264", "avc": "x264", "hevc": "HEVC", "h265": "HEVC", "x265": "HEVC", "av1": "AV1"}
_SOUND = {"truehd": "TrueHD", "dca-ma": "DTS-HD", "dts-hd": "DTS-HD", "dca": "DTS", "dts": "DTS", "eac3": "DDP",
          "ac3": "AC3", "aac": "AAC"}
_FROM = {"remux": "REMUX", "bluray": "BluRay", "web-dl": "WEB-DL", "webrip": "WEBRip", "hdtv": "HDTV", "dvd": "DVDRip"}
_LANG = {"en": "English", "fr": "French", "de": "German", "it": "Italian", "es": "Spanish", "pt": "Portuguese",
         "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "ru": "Russian", "pl": "Polish", "nl": "Dutch",
         "sv": "Swedish", "da": "Danish", "no": "Norwegian", "fi": "Finnish", "hi": "Hindi", "tr": "Turkish",
         "cs": "Czech", "hu": "Hungarian", "ar": "Arabic", "uk": "Ukrainian"}


def release_name(kind: str, title: Any, row: Mapping[str, Any]) -> str:
    """the copy written the way releases are named, so the quality profile
    judges it with the same rules as every other release"""
    q = row.get("quality") or {}
    parts = [re.sub(r"[^\w']+", ".", str(title or "")).strip(".")]
    if kind == "movie":
        parts.append(str(row.get("year") or ""))
    else:
        parts.append(f"S{int(row.get('season') or 0):02d}E{int(row.get('episode') or 0):02d}")
    langs = [_LANG[c] for c in str(q.get("languages") or "").lower().replace(" ", "").split(",") if c in _LANG]
    parts += langs if langs not in ([], ["English"]) else []
    parts.append(_RES.get(str(q.get("resolution") or "").lower(), ""))
    parts.append(_FROM.get(str(q.get("source") or "").lower(), ""))
    hdr = str(q.get("hdr") or "").upper()
    parts += [tag for tag in ("DV", "HDR10") if tag in hdr.split() or tag in hdr.split(",")]
    if hdr and not any(t in hdr for t in ("DV", "HDR10")):
        parts.append("HDR")
    parts.append(_SOUND.get(str(q.get("audio") or "").lower(), ""))
    if q.get("atmos"):
        parts.append("Atmos")
    parts.append(_CODEC.get(str(q.get("video") or "").lower(), ""))
    return ".".join(p for p in parts if p)


def hit(kind: str, title: Any, row: Mapping[str, Any], friend_name: str) -> Dict[str, Any]:
    name = release_name(kind, title, row)
    return {"title": name, "filename": name, "size_bytes": int(row.get("size") or 0), "username": friend_name,
            "indexer": friend_name, "protocol": "friend", "availability": 1,
            "download_url": f"friend://{int(row['friend_id'])}/{kind}/{int(row['id'])}"}


def video_hits(ctx: Mapping[str, Any], media_type: str) -> Optional[List[Dict[str, Any]]]:
    """what friends have of one wished movie or episode. None when no friend
    is searched. a season pack is never one: each episode is its own copy"""
    from core.friends import store as S
    db = IN._db()
    friends = SHELF.searched(db)
    if not friends:
        return None
    kind = "movie" if media_type == "movie" else "episode"
    if ctx.get("scope") not in (None, kind):
        return []
    at = named = (ctx.get("season"), ctx.get("episode"))
    if kind == "episode":
        # asked for in TMDB's numbers, and named by the one the search takes
        # (#3224: a show kept in another season order)
        from api.video import get_video_db
        from core.video.season_order import tmdb_number
        at = tmdb_number(get_video_db(), ctx.get("tmdb_id"), *at)
        if ctx.get("alt_exclusive"):
            named = (ctx.get("alt_season"), ctx.get("alt_episode"))
    rows = [{**r, "season": named[0], "episode": named[1]} if at != (ctx.get("season"), ctx.get("episode")) else r
            for r in SHELF.videos(db, kind, ctx.get("tmdb_id"), *at)]
    names = {f["id"]: f["name"] for f in S.every(db)}
    return [hit(kind, ctx.get("title"), r, names.get(r["friend_id"], "A friend")) for r in rows]


_URL = re.compile(r"friend://(\d+)/(movie|episode)/(\d+)")


def grab(item: Mapping[str, Any], best: Mapping[str, Any], media_type: str, target_dir: str) -> Dict[str, Any]:
    """the video pipeline picked a friend's copy: {ok, ref} when it may start,
    else why not. an ask that waits is held, not refused"""
    m = _URL.fullmatch(str(best.get("download_url") or ""))
    if not m:
        return {"ok": False, "error": "That copy can't be found any more."}
    fid, kind, ident = int(m.group(1)), m.group(2), int(m.group(3))
    keep = {k: v for k, v in item.items() if not str(k).startswith("_")}
    try:
        pull = IN.request(IN._db(), fid, kind, [ident], by=str(item.get("_copy_by") or "wishlist"), payloads={ident: {
            "item": keep, "best": {k: v for k, v in best.items() if not str(k).startswith("_") or k == "_avail"},
            "media_type": media_type, "target_dir": target_dir}})[0]
    except IN.Turned as exc:
        return {"ok": False, "held": True, "skip": True, "error": exc.message}
    if pull["state"] == IN.ASKED:
        return {"ok": False, "held": True, "error": f"Waiting for {pull['friend_name']} to say yes."}
    if pull["state"] in IN.OVER:
        return {"ok": False, "held": True, "skip": True, "error": pull["note"]}
    if pull["next_try"] > time.time():
        return {"ok": False, "held": True, "error": pull["note"]}
    IN._set(IN._db(), pull["ref"], state=IN.QUEUED, only=(IN.READY,))
    IN.wake()
    return {"ok": True, "ref": pull["ref"]}


def _start_video(pull: Dict[str, Any]) -> None:
    """they said yes: the same enqueue the wishlist uses, with this one release"""
    from core.automation.handlers import video_process_wishlist as VW
    p = pull["payload"]
    media_type = "movie" if pull["kind"] == "movie" else "episode"
    item = dict(p.get("item") or item_for(pull))
    if pull["asked_by"] == "wishlist":
        if not VW._default_still_wanted(item, media_type):
            raise IN.Over(IN.CANCELLED, "Not on the wishlist any more.")
    else:
        item["_user_initiated"] = True
    item["_copy_by"] = pull["asked_by"]
    if VW.item_key(item, media_type) in VW._default_active_keys(media_type):
        raise IN.Later("Already downloading from somewhere else.", 1800)
    target = p.get("target_dir") or VW.grab_target_dir(item, media_type, VW._default_target_dir(media_type))
    if not target:
        raise IN.Later("Set the library folder for this type on Settings → Downloads.", 3600)
    best = p.get("best") or judged(pull, item)
    out = VW._default_enqueue(item, {**best, "source": IN.SOURCE}, [], media_type, target)
    if not out.get("ok"):
        raise IN.Later(str(out.get("error") or "Couldn't start."), 1800)


def item_for(pull: Mapping[str, Any]) -> Dict[str, Any]:
    """the wish a copy from a friend's page stands for, from their copy's ids"""
    t = pull["payload"].get("theirs") or {}
    if pull["kind"] == "movie":
        return {"tmdb_id": t.get("tmdb_id"), "title": t.get("title"), "year": t.get("year"),
                "imdb_id": t.get("imdb_id")}
    out = {"show_tmdb_id": t.get("tmdb_id"), "show_title": t.get("title"), "season_number": t.get("season"),
           "episode_number": t.get("episode"), "episode_title": t.get("name")}
    here = _filed_as(t)
    if here != (t.get("season"), t.get("episode")):
        out.update(season_number=here[0], episode_number=here[1], alt_season=t.get("season"),
                   alt_episode=t.get("episode"), alt_exclusive=True)
    return out


def _filed_as(t: Mapping[str, Any]) -> tuple:
    """a friend's episode under the number this library has for it (#3224)"""
    from api.video import get_video_db
    from core.video.season_order import current
    at = (t.get("season"), t.get("episode"))
    order = current(get_video_db(), t.get("tmdb_id"))
    return (order.here(at) if order else None) or at


def judged(pull: Mapping[str, Any], item: Mapping[str, Any]) -> Dict[str, Any]:
    """a copy somebody picked by hand, as the release the pipeline carries"""
    from api.video.downloads import _evaluate_hits
    t = {**(pull["payload"].get("theirs") or {}), "friend_id": pull["friend_id"], "id": pull["item_id"]}
    title = item.get("title") or item.get("show_title")
    raw = hit(pull["kind"], title, t, pull["friend_name"])
    try:
        from api.video import get_video_db
        from core.video.quality_profile import load_for_item
        got = _evaluate_hits([raw], load_for_item(get_video_db(), dict(item)), pull["kind"], t.get("season"),
                             t.get("episode"), want_year=t.get("year"), want_title=title)[0]
        return {**got, "download_url": raw["download_url"]}
    except Exception:  # noqa: BLE001 - it was picked by hand: only its label is missing
        logger.debug("friend copy not judged", exc_info=True)
        return raw


# ── songs ────────────────────────────────────────────────────────────────

PIN = "friend_copy"


def pinned(track_info: Any) -> Optional[Dict[str, Any]]:
    """the copy a song's download should take first, or None"""
    info = track_info if isinstance(track_info, dict) else {}
    ref = info.get(PIN)
    if not ref:
        source = info.get("source_info")
        if isinstance(source, str) and PIN in source:
            try:
                source = json.loads(source)
            except ValueError:
                source = None
        ref = source.get(PIN) if isinstance(source, dict) else None
    pull = IN.get(IN._db(), ref) if ref else None
    return pull if pull and pull["state"] in (IN.READY, *IN.MOVING) else None


def pinned_candidate(track_info: Any):
    pull = pinned(track_info)
    if pull is None:
        return None
    from core.download_plugins.friend import candidate
    return candidate({**(pull["payload"].get("theirs") or {}), "friend_id": pull["friend_id"], "id": pull["item_id"],
                      "size": pull["size"], "ext": pull["ext"]}, pull["friend_name"])


def _start_songs(pulls: List[Dict[str, Any]]) -> None:
    """songs they said yes to: the wished ones are searched again, picked ones
    start as one batch per album"""
    picked = [p for p in pulls if p["asked_by"] != "wishlist"]
    for p in pulls:
        if p["asked_by"] == "wishlist":
            _search_wish(p)
    if not picked:
        return
    if song_batch is None:
        raise IN.Later("SoulSync is still starting.", 60)
    tracks = payloads(picked)
    started = song_batch(tracks, 1)
    if not (isinstance(started, dict) and started.get("success")):
        raise IN.Later("Couldn't start.", 1800)
    for p in picked:
        # its own task takes it from here; looked at again if that never came
        IN.pause(p["ref"], 6 * 3600)


def _search_wish(pull: Dict[str, Any]) -> None:
    db = IN._db()
    wish = pull["payload"].get("wish") or {}
    title, artist = SHELF.title_key(wish.get("title")), SHELF.title_key(wish.get("artist"))
    found: Dict[int, List[str]] = {}
    with db._get_connection() as conn:
        rows = conn.execute("SELECT spotify_track_id, spotify_data, profile_id FROM wishlist_tracks "
                            "WHERE spotify_data LIKE ?", (f"%{str(wish.get('title') or '')[:60]}%",)).fetchall()
    for r in rows:
        try:
            data = json.loads(r[1])
        except (TypeError, ValueError):
            continue
        artists = data.get("artists") or []
        first = artists[0].get("name") if artists and isinstance(artists[0], dict) else (artists[0] if artists else "")
        if SHELF.title_key(data.get("name")) == title and SHELF.title_key(first) == artist:
            found.setdefault(int(r[2] or 1), []).append(str(r[0]))
    if not found:
        IN._finish(db, pull["ref"], IN.CANCELLED, "Not on the wishlist any more.")
        return
    for profile, ids in found.items():
        if wish_search is not None:
            wish_search(ids, profile)
    # found by its search now; looked at again if something stops that
    IN.pause(pull["ref"], 6 * 3600)


def _album_of(rows: List[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """the album these songs are from, on our own music source: {album, tracks}"""
    from core.imports.album_matching import extract_tracks_from_album_data
    from core.imports.staging import search_import_albums
    from core.imports.text_matching import album_similarity, artist_similarity
    from core.metadata.album_tracks import get_album_for_source, get_album_tracks_for_source
    name = str(rows[0].get("album") or "")
    artist = str(rows[0].get("album_artist") or rows[0].get("artist") or "")
    if not name or not artist:
        return None
    best, score = None, 0.0
    for a in search_import_albums(f"{artist} {name}", limit=12):
        s = min(album_similarity(name, a.get("name")), artist_similarity(artist, a.get("artist")))
        if s > score:
            best, score = a, s
    if best is None or score < 0.8:
        return None
    source = str(best.get("source") or "")
    album = get_album_for_source(source, str(best["id"]), artist, name) or {}
    tracks = extract_tracks_from_album_data(album) or \
        extract_tracks_from_album_data(get_album_tracks_for_source(source, str(best["id"])) or {})
    images = album.get("images") if isinstance(album, dict) else None
    return {"source": source, "tracks": tracks, "album": {
        "id": str(best["id"]), "name": best.get("name") or name, "artists": [{"name": best.get("artist") or artist}],
        "release_date": best.get("release_date") or "", "total_tracks": best.get("total_tracks") or len(tracks),
        "album_type": best.get("album_type") or "album",
        "images": images or ([{"url": best["image_url"]}] if best.get("image_url") else [])}}


def payloads(pulls: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """the songs as our own music source knows them, each tied to its copy. a
    song the source doesn't know keeps the friend's names"""
    pulls = list(pulls)
    theirs = [p["payload"].get("theirs") or {} for p in pulls]
    try:
        found = _album_of(theirs)
    except Exception:  # noqa: BLE001 - the source is down: the friend's own names do
        logger.info("no album lookup for a friend's copy", exc_info=True)
        found = None
    out = []
    for pull, t in zip(pulls, theirs, strict=True):
        ours = _same_song(found["tracks"], t) if found else None
        artists = [{"name": a} for a in [t.get("artist") or t.get("album_artist") or "Unknown Artist"]]
        track = {"id": str((ours or {}).get("id") or f"friend:{pull['ref']}"),
                 "name": (ours or {}).get("name") or (ours or {}).get("title") or t.get("title"),
                 "artists": (ours or {}).get("artists") or artists,
                 "duration_ms": (ours or {}).get("duration_ms") or t.get("duration_ms") or 0,
                 "track_number": (ours or {}).get("track_number") or t.get("track") or 1,
                 "disc_number": (ours or {}).get("disc_number") or t.get("disc") or 1,
                 "album": found["album"] if found else {
                     "name": t.get("album") or t.get("title"), "artists": [{"name": t.get("album_artist")
                                                                            or artists[0]["name"]}],
                     "release_date": str(t.get("year") or ""), "album_type": "album", "images": []},
                 "source_type": "manual", "source_info": {PIN: pull["ref"]}, PIN: pull["ref"]}
        if ours:
            track["source"] = track["provider"] = found["source"]
        if t.get("isrc"):
            track["external_ids"] = {"isrc": t["isrc"]}
        out.append(track)
    return out


def _same_song(tracks: Iterable[Any], theirs: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    key = SHELF.title_key(theirs.get("title"))
    same = [t for t in tracks if isinstance(t, dict) and SHELF.title_key(t.get("name") or t.get("title")) == key]
    length = int(theirs.get("duration_ms") or 0)

    def off(t):
        mine = int(t.get("duration_ms") or 0)
        return abs(mine - length) if mine and length else 0
    same = [t for t in same if off(t) <= 20_000]
    return min(same, key=lambda t: (off(t), t.get("track_number") != theirs.get("track")), default=None)


def already_here(kind: str, rows: Iterable[Mapping[str, Any]]) -> set:
    """the ids (theirs) of what this library has already"""
    rows = list(rows)
    out = set()
    if kind == "track":
        from database.music_database import get_database
        artists = {str(r.get("album_artist") or r.get("artist") or "") for r in rows}
        here = set()
        with get_database()._get_connection() as conn:
            for artist in artists:
                here.update((SHELF.title_key(artist), SHELF.title_key(a), SHELF.title_key(t)) for t, a in conn.execute(
                    "SELECT t.title, al.title FROM lib2_artists ar JOIN lib2_albums al ON al.primary_artist_id = ar.id "
                    "JOIN lib2_tracks t ON t.album_id = al.id JOIN lib2_track_files f ON f.track_id = t.id "
                    "AND f.file_state = 'active' WHERE ar.name = ? COLLATE NOCASE", (artist,)).fetchall())
        return {r["id"] for r in rows if (SHELF.title_key(r.get("album_artist") or r.get("artist")),
                                          SHELF.title_key(r.get("album")), SHELF.title_key(r.get("title"))) in here}
    from api.video import get_video_db
    conn = get_video_db()._get_connection()
    try:
        for r in rows:
            if not r.get("tmdb_id"):
                continue
            if kind == "movie":
                found = conn.execute("SELECT 1 FROM movies m JOIN media_files f ON f.movie_id = m.id "
                                     "WHERE m.tmdb_id = ? LIMIT 1", (r["tmdb_id"],)).fetchone()
            else:
                found = conn.execute("SELECT 1 FROM shows s JOIN episodes e ON e.show_id = s.id "
                                     "JOIN media_files f ON f.episode_id = e.id WHERE s.tmdb_id = ? "
                                     "AND e.season_number = ? AND e.episode_number = ? LIMIT 1",
                                     (r["tmdb_id"], *_filed_as(r))).fetchone()
            if found:
                out.add(r["id"])
    finally:
        conn.close()
    return out


IN.starters.update({"movie": _start_video, "episode": _start_video})
IN.start_songs = _start_songs


__all__ = ["configure", "release_name", "hit", "video_hits", "grab", "item_for", "judged", "PIN", "pinned",
           "pinned_candidate", "payloads", "already_here"]
