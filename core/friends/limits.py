"""the visitor's own limits, sent along to a friend's place.

a kids profile is a kids profile there too. this server knows the limit, the
friend's server has the titles, so every request made for someone here says
what they may see (``X-Friend-Limits``), and the friend's server narrows what
it shares by it: the stricter age, the kinds both allow, explicit songs hidden
when either hides them. it can only ever take away.

the friend says it did, with the same header on its answer. an answer that
doesn't say so is not passed on: it was made without the limits.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Mapping, Optional

HEADER = "X-Friend-Limits"
APPLIED = "applied"
_KINDS = {"movies": "movies.access", "tv": "tv.access", "music": "music.access"}
_NOTHING = {"movies": False, "tv": False, "music": False, "movie_age": "G", "tv_age": "G", "clean": True}


def of(*, is_admin: bool, perms: Optional[Mapping[str, Any]], clean: bool) -> Dict[str, Any]:
    """what one profile may see, to send. no permissions to read is nothing"""
    if is_admin:
        return {"movies": True, "tv": True, "music": True, "movie_age": "any", "tv_age": "any", "clean": bool(clean)}
    if not isinstance(perms, Mapping):
        return dict(_NOTHING)
    movie = perms.get("movies.max_rating") or "G"
    tv = perms.get("tv.max_rating") or "follow"
    return {**{k: perms.get(row) is True for k, row in _KINDS.items()},
            "movie_age": movie, "tv_age": movie if tv == "follow" else tv, "clean": bool(clean)}


def of_request() -> str:
    """the header for whoever is asking right now"""
    from core.permissions import context_from_g
    from core.player.sources.music import hides_explicit
    ctx = context_from_g()
    out = of(is_admin=bool(ctx.get("is_admin")), perms=ctx.get("perms"), clean=hides_explicit())
    return json.dumps(out, separators=(",", ":"))


def _stricter(a: Any, b: Any) -> str:
    from core.content_filter import cap_age

    def age(v):
        return 999 if v == "any" else (cap_age(str(v or "G")) or 0)
    return str(a or "G") if age(a) <= age(b) else str(b or "G")


def narrow(perms: Mapping[str, Any], header: str) -> Dict[str, Any]:
    """the share's permissions, held to the visitor's too. a header that can't
    be read lets nothing through"""
    try:
        got = json.loads(header)
        if not isinstance(got, dict):
            raise ValueError
    except ValueError:
        got = dict(_NOTHING)
    share_tv = perms.get("tv.max_rating")
    share_tv = perms["movies.max_rating"] if share_tv in (None, "follow") else share_tv
    out = {**perms,
           "movies.max_rating": _stricter(perms["movies.max_rating"], got.get("movie_age")),
           "tv.max_rating": _stricter(share_tv, got.get("tv_age")),
           "music.hide_explicit": bool(perms.get("music.hide_explicit")) or got.get("clean") is not False}
    for kind, row in _KINDS.items():
        out[row] = bool(perms.get(row)) and got.get(kind) is True
    out["music.library"] = bool(perms.get("music.library")) and out["music.access"]
    out["video.library"] = out["movies.access"] or out["tv.access"]
    return out


__all__ = ["HEADER", "APPLIED", "of", "of_request", "narrow"]
