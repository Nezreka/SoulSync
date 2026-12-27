"""the interactive search on /api/v1: ask a download source, pick a hit.

for a script or an ai that lets a person choose the file instead of leaving it
to the automatic search. the web's own routes search, judge and download
(api/relay.py), the way its search window does. what they need of a hit to
download it is long and partly a secret (an indexer's link), so it stays here
under a result id, in the same store that already keeps those links: for the
profile that searched, for six hours.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional, Tuple

from flask import request

from utils.logging_config import get_logger

from .auth import require_api_key
from .helpers import api_error, api_success
from .relay import relay, said

logger = get_logger("api.source_search")

HITS_MOST = 50
HIT_PREFIX = "hit:"
CHECKS = ("quality", "acoustid")

# what a search is for -> what the web's search and its downloads call it
TARGETS = {"track_id": "lib2_track_id", "album_id": "lib2_album_id",
           "wishlist_track_id": "wishlist_track_id", "download_id": "download_task_id"}

# of a hit, what every download of one file sends
FILE_FIELDS = ("username", "filename", "size", "title", "artist", "album", "quality", "bitrate", "sample_rate",
               "bit_depth", "duration", "free_upload_slots", "upload_speed", "queue_length")


def _target(asked) -> Tuple[Dict[str, Any], Any]:
    """({the web's name: id} of the one thing a search is for, the refusal)"""
    named = [key for key in TARGETS if asked.get(key)]
    if len(named) > 1:
        return {}, api_error("BAD_REQUEST", f"Send only one of {', '.join(TARGETS)}.", 400)
    if not named:
        return {}, None
    key, value = named[0], asked[named[0]]
    if key in ("track_id", "album_id"):
        from .library import _resolve
        value = _resolve(key[:-3], value)
        if not isinstance(value, int):
            return {}, value
    return {TARGETS[key]: value}, None


def _store():
    """(the store that keeps the hits, a scope that says who is asking)"""
    from core.download_plugins.candidate_store import candidate_binding, get_candidate_store
    from core.profile_context import get_current_profile_id
    return get_candidate_store(), candidate_binding(get_current_profile_id())


def _row(hit, result_id) -> Dict[str, Any]:
    """a hit as short as somebody needs to choose it"""
    release = hit.get("result_type") == "album"
    facts = hit.get("_source_metadata") or ((hit.get("tracks") or [{}])[0].get("_source_metadata") or {})
    decision = hit.get("decision") or {}
    path = str((hit.get("album_path") if release else hit.get("filename")) or "").replace("\\", "/")
    hidden = path.startswith(("ssc1-", "http", "magnet:"))    # a link or its token says nothing
    shown = {
        "result_id": result_id, "source": hit.get("source"), "kind": "release" if release else "song",
        "title": hit.get("release_title") or (hit.get("album_title") if release else hit.get("title")),
        "artist": hit.get("artist"), "album": None if release else hit.get("album"),
        "from": hit.get("username") if hit.get("source") == "soulseek" else facts.get("indexer"),
        "file": None if hidden else "/".join(path.split("||")[-1].split("/")[-2:]),
        "quality": hit.get("dominant_quality") if release else hit.get("quality"),
        **{key: hit.get(key) for key in ("bitrate", "sample_rate", "bit_depth", "track_count")},
        "queue_length": hit.get("queue_length") if hit.get("source") == "soulseek" else None,
        "size": (hit.get("total_size") if release else hit.get("size")) or None,
        "seconds": round(hit["duration"] / 1000) if hit.get("duration") else None,
        "seeders": facts.get("seeders"), "the_linked_one": hit.get("linked"),
        "fits": decision.get("accepted"),
        "why_not": _why_not(decision),
    }
    return {key: value for key, value in shown.items() if value not in (None, "")}


def _why_not(decision) -> Optional[str]:
    if not decision or decision.get("accepted"):
        return None
    code = str(decision.get("code") or "").replace("_", " ")
    return f"{code}: {decision['detail']}" if decision.get("detail") else code


def _download(target, hit, checks) -> Tuple[str, Dict[str, Any]]:
    """(route, body) that downloads this hit for what was searched: the same
    the web's search window sends (-library-v2.api.ts)"""
    one = {key: hit[key] for key in FILE_FIELDS if hit.get(key) is not None}
    decision = hit.get("decision") or {}
    if "wishlist_track_id" in target or "download_task_id" in target:
        if decision and not decision.get("accepted"):
            checks = {**checks, "override": {"code": decision.get("code"), "stage": decision.get("stage")}}
        if "download_task_id" in target:
            return f"/api/downloads/task/{target['download_task_id']}/download-candidate", {**one, **checks}
        return "/api/wishlist/inspect/download", {"track_id": target["wishlist_track_id"], "candidate": one, **checks}
    if hit.get("result_type") == "album":
        body = {"result_type": "album", "album_name": hit.get("album_title"), "tracks": hit.get("tracks") or []}
    else:
        body = {"result_type": "track", **one, "album_name": hit.get("album") or hit.get("album_title")}
    return "/api/download", {**body, **checks, **target}


def register_routes(bp):

    @bp.route("/search/files", methods=["POST"])
    @require_api_key
    def search_files():
        """Ask one download source, like the web's Interactive Search. Body:
        {track_id | album_id | wishlist_track_id | download_id, query?, source?,
        limit?}. For a library song or album, a wishlist song or a failed
        download it asks what an automatic download would ask, and every hit
        says whether that would take it. With ``query`` alone it just searches."""
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        target, refused = _target(body)
        if refused:
            return refused
        query = str(body.get("query") or "").strip()
        if not target and not query:
            return api_error("BAD_REQUEST", f"Send a query, or one of {', '.join(TARGETS)}.", 400)
        try:
            limit = min(HITS_MOST, max(1, int(body.get("limit") or 20)))
        except (TypeError, ValueError):
            limit = 20

        there, status = relay("GET", "/api/search/sources")
        if said(there, status):
            return api_error("SEARCH_ERROR", said(there, status), 502)
        names = [s["name"] for s in [*there["sources"], *there["extra"]]]
        source = str(body.get("source") or "").strip().lower() or (names[0] if names else "")
        if source not in names:
            return api_error("BAD_REQUEST", f"No download source {source!r}. There are: {', '.join(names) or 'none'}.", 400)
        # a pasted link stands where the song's title goes, the web takes it there
        link = query.startswith(("http://", "https://")) and target and "lib2_album_id" not in target
        answer, status = relay("POST", "/api/search", body={
            **target, "source": source, **({"name" if link else "query": query} if query else {})})
        others = [name for name in names if name != source]
        why = said(answer, status)
        if why or "results" not in answer:
            return api_error("SEARCH_ERROR", f"{source}: {why or 'no answer'}. Other sources: "
                                             f"{', '.join(others) or 'none'}", status if status >= 400 else 502)

        hits = sorted(answer["results"], key=lambda hit: (hit.get("decision") or {}).get("accepted") is False)
        store, mine = _store()
        with mine:
            rows = [_row(hit, store.put(HIT_PREFIX + json.dumps({"target": target, "hit": hit}, default=str)))
                    for hit in hits[:limit]]
        return api_success({
            "searched": source, "other_sources": others,
            **{key: answer[key] for key in ("target", "queries", "warnings", "note") if answer.get(key)},
            "results": rows, "total": len(hits),
            "that_fit": sum((hit.get("decision") or {}).get("accepted") is True for hit in hits)})

    @bp.route("/search/files/download", methods=["POST"])
    @require_api_key
    def download_search_file():
        """Download exactly one hit of a search. Body: {result_id, confirmed?,
        skip_checks?}. A hit the automatic search would not take, or a check
        left out (``quality``, ``acoustid``), needs confirmed."""
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        store, mine = _store()
        with mine:
            kept = store.resolve(str(body.get("result_id") or ""))
        if not kept or not kept.startswith(HIT_PREFIX):
            return api_error("NOT_FOUND", "No such result, or it is too old. Search again.", 404)
        kept = json.loads(kept[len(HIT_PREFIX):])
        target, hit = kept["target"], kept["hit"]
        skip = body.get("skip_checks") or []
        if not isinstance(skip, list) or any(check not in CHECKS for check in skip):
            return api_error("BAD_REQUEST", f"skip_checks takes {' and '.join(CHECKS)}.", 400)

        from core.downloads.decisions import NEVER_BY_HAND
        decision, row = hit.get("decision") or {}, _row(hit, body["result_id"])
        if decision.get("accepted") is False and decision.get("code") in NEVER_BY_HAND:
            return api_error("BAD_REQUEST", NEVER_BY_HAND[decision["code"]], 400)
        asks = [f"SoulSync would not take it ({row['why_not']})"] if row.get("why_not") else []
        asks += [f"the {check} check of the file is left out" for check in skip]
        if asks and body.get("confirmed") is not True:
            return api_success({"started": False, "needs_confirmation": True, "result": row, "because": asks,
                                "note": "Nothing was started. Ask first, then send confirmed true."})
        path, asked = _download(target, hit, {"quality_check": "quality" not in skip,
                                              "skip_acoustid": "acoustid" in skip})
        answer, status = relay("POST", path, body=asked)
        if (answer or {}).get("blocked"):
            return api_error("BLOCKED", f"{answer.get('blocked_name') or 'This artist'} is on the blocklist.", 409)
        why = said(answer, status)
        if why:
            return api_error("DOWNLOAD_ERROR", why, status if status >= 400 else 500)
        return api_success({"started": True, "result": row,
                            **{key: answer[key] for key in ("batch_id", "message", "warning") if answer.get(key)},
                            "note": "It is checked and imported when it is there. list_downloads and download_history "
                                    "show how it went."})
