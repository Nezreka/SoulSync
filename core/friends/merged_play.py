"""playing a song of a merged friend's (core/friends/merged.py), relayed by this
server like any song that isn't here (api/player_missing.py).

so every player that plays missing songs plays these, with nothing new to
learn: it asks by name, or by the friend's own number, and gets an address
here. the friend's server is told who listens and their limits, and says no
itself. away, gone or busy: None, and the look goes on without it.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import parse_qs, urlsplit

from core.friends import limits
from core.friends import merged as M
from core.friends import place as P
from core.friends import sharing as SH
from core.friends import wire as W
from utils.logging_config import get_logger

logger = get_logger("friends.merged_play")

SHOW_NAMES_KEY = "friends.tell_who_watches"
TRIES = 3
_MAX_ANSWER = 512 * 1024
#: friend, song, and how: converted, in an mp4, smaller. an address says all of
#: it, so it still plays after a restart
_KEY = re.compile(r"f(\d{1,12})-(\d{1,15})(c?)(m?)(?:k(\d{2,3}))?")


def _headers(db, config, profile_id: Any) -> Dict[str, str]:
    profile = db.get_profile(profile_id) if profile_id is not None else None
    name = P.viewer_name(profile, tell=bool(config.get(SHOW_NAMES_KEY, True)))
    return {SH.VIEWER_HEADER: SH.write_viewer(name),
            limits.HEADER: limits.of_request(), "Accept": "*/*"}


def _ask(db, config, row: Mapping[str, Any], path: str, headers: Mapping[str, str]):
    """the friend's answer, or None when it's away or didn't hold the limits"""
    from core.connect.server_key import server_identity
    try:
        resp, _used = W.fetch(server_identity(db, config), to_id=row["lookup_id"], addresses=row["addresses"],
                              pin=row["cert_fingerprint"], path=path, headers=dict(headers))
    except W.Unreachable:
        return None
    if resp.status < 400 and next((v for k, v in resp.headers.items() if k.lower() == limits.HEADER.lower()),
                                  None) != limits.APPLIED:
        resp.release_conn()
        return None
    return resp


def _merged_with(db, profile_id: Any, friend_id: int) -> Optional[Mapping[str, Any]]:
    if not any(f["id"] == friend_id for f in M.friends_for(db, profile_id)):
        return None
    return P.may_visit(db, profile_id, friend_id)


def _exact(asked: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(asked, dict):
        return None
    try:
        return {"friend": {"id": int(asked["id"])}, "id": int(asked["song"])}
    except (KeyError, TypeError, ValueError):
        return None


def offer(db, config, profile_id: Any, song: Mapping[str, Any], *, asked: Any = None, clean: bool = False,
          kbps: int = 0, mp4: bool = False) -> Optional[Dict[str, Any]]:
    """how a friend's file of ``song`` plays, or None. ``asked``: {id, song},
    the one that was picked in a list. it's looked for by name when that one is gone"""
    friends = M.friends_for(db, profile_id)
    if not friends:
        return None
    wanted: List[Dict[str, Any]] = [x for x in (_exact(asked),) if x]
    with db._get_connection() as conn:
        wanted += [x for x in M.candidates(conn, friends, song, clean=clean) if not wanted or
                   (x["friend"]["id"], x["id"]) != (wanted[0]["friend"]["id"], wanted[0]["id"])]
    away = set()
    for one in wanted[:TRIES]:
        fid = one["friend"]["id"]
        row = _merged_with(db, profile_id, fid) if fid not in away else None
        if row is None:
            continue
        query = "&".join(x for x in (f"kbps={int(kbps)}" if kbps else "", "flac=mp4" if mp4 else "") if x)
        resp = _ask(db, config, row, f"/api/player/playable/track/{one['id']}{'?' + query if query else ''}",
                    _headers(db, config, profile_id))
        if resp is None:
            away.add(fid)
            continue
        try:
            raw, status = resp.read(_MAX_ANSWER), resp.status
            body = json.loads(raw)
        except Exception:  # noqa: BLE001 - the line dropped, or it isn't json
            continue
        finally:
            resp.release_conn()
        if status == 404:
            M.drop(db, fid, one["id"])
        if status != 200 or not isinstance(body, dict) or not body.get("url"):
            logger.info("%s doesn't play song %s (%s)", row["name"], one["id"], status)
            continue
        how = parse_qs(urlsplit(str(body["url"])).query)
        small = next(iter(how.get("kbps", [])), "")
        key = (f"f{fid}-{one['id']}{'c' if 'convert' in how else ''}{'m' if 'flac' in how else ''}"
               f"{f'k{small}' if small.isdigit() and small != '0' else ''}")
        seconds = body.get("duration")
        return {"key": key, "clip": False, "service": row["name"], "friend_id": fid,
                "seconds": seconds if isinstance(seconds, (int, float)) else round(int(song.get("duration_ms") or 0) / 1000) or None,
                "image_url": one.get("album_thumb_url"), "mime": str(body.get("mime") or "audio/mpeg"),
                "loudness": body.get("loudness") if isinstance(body.get("loudness"), dict) else None}
    return None


def passed_on(db, config, profile_id: Any, friend_id: int, path: str, range_header: Optional[str] = None):
    """a friend's answer to ``path`` as a response of ours, or None"""
    from flask import Response, stream_with_context
    row = _merged_with(db, profile_id, friend_id)
    if row is None:
        return None
    headers = _headers(db, config, profile_id)
    if range_header:
        headers["Range"] = range_header
    resp = _ask(db, config, row, path, headers)
    if resp is None:
        return None
    if resp.status not in (200, 206, 304, 416):
        resp.release_conn()
        return None

    def body():
        try:
            yield from resp.stream(256 * 1024)
        finally:
            resp.release_conn()
    return Response(stream_with_context(body()), status=resp.status,
                    headers={k: v for k, v in resp.headers.items() if k.lower() in P.PASS_HEADERS})


def is_ours(key: str) -> bool:
    return _KEY.fullmatch(str(key or "")) is not None


def sound(db, config, profile_id: Any, key: str, range_header: Optional[str]):
    """the bytes, as a response, or None"""
    m = _KEY.fullmatch(key)
    if not m:
        return None
    query = "&".join(x for x in ("convert=1" if m.group(3) else "", "flac=mp4" if m.group(4) else "",
                                 f"kbps={m.group(5)}" if m.group(5) else "") if x)
    return passed_on(db, config, profile_id, int(m.group(1)),
                     f"/api/player/stream/track/{m.group(2)}{'?' + query if query else ''}", range_header)


__all__ = ["offer", "sound", "passed_on", "is_ours"]
