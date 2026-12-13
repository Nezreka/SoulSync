"""Guide data health for Live TV (#2675).

What an admin needs to tell an import failure from a channel that didn't
match the XMLTV and from listings that ran out: per source its last and
next refresh, its last error with any credentials taken out, how many
programs it holds and how far they run; per channel which XMLTV id it
matched and how (the manual guide id, its tvg-id, its number or its name),
how many programs and until when, and what's on now and next.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from . import store

DEFAULT_REFRESH_HOURS = 12.0
REFRESH_KEY = "refresh_hours"

_USERINFO = re.compile(r"(\w+://)[^/@\s]+@")
_SECRET_ARGS = re.compile(r"([?&](?:token|key|apikey|api_key|password|pass|pwd|auth|username|user|u|p)=)[^&\s]+",
                          re.I)


def sanitize(text: Any) -> Optional[str]:
    """an error as it can be shown: no user:password@ in a url, no token or
    password in its query"""
    if not text:
        return None
    out = _USERINFO.sub(r"\1***@", str(text))
    out = _SECRET_ARGS.sub(r"\1***", out)
    return out[:500]


def refresh_hours(db: Any) -> float:
    try:
        hours = float(store.get_setting(db, REFRESH_KEY, DEFAULT_REFRESH_HOURS))
    except (TypeError, ValueError):
        hours = DEFAULT_REFRESH_HOURS
    return min(168.0, max(1.0, hours))


def _match(ch: Dict[str, Any], known: set) -> tuple:
    for how, cand in (("guide id", ch.get("epg_id")), ("tvg-id", ch.get("tvg_id")),
                      ("number", ch.get("guide_number")), ("name", ch.get("display_name"))):
        key = str(cand or "").strip().lower()
        if key and key in known:
            return how, key
    return None, None


def epg_health(db: Any, now: Optional[float] = None) -> Dict[str, Any]:
    store.ensure_schema(db)
    ts = time.time() if now is None else float(now)
    hours = refresh_hours(db)
    with db._get_connection() as conn:
        per_source = {r[0]: {"programs": r[1], "first": r[2], "last": r[3], "epg_channels": r[4]}
                      for r in conn.execute(
                          f"SELECT source_id, COUNT(*), MIN(start_ts), MAX(end_ts), "
                          f"COUNT(DISTINCT epg_channel_id) FROM {store.PROGRAMS} GROUP BY source_id")}
        per_epg = {}
        for key, count, last in conn.execute(
                f"SELECT LOWER(TRIM(epg_channel_id)), COUNT(*), MAX(end_ts) FROM {store.PROGRAMS} "
                f"WHERE end_ts > ? GROUP BY LOWER(TRIM(epg_channel_id))", (ts,)):
            per_epg[key] = {"programs": count, "until": last}
        airing = {}
        for key, title, start, end in conn.execute(
                f"SELECT LOWER(TRIM(epg_channel_id)), title, start_ts, end_ts FROM {store.PROGRAMS} "
                f"WHERE end_ts > ? AND start_ts < ? ORDER BY start_ts", (ts, ts + 6 * 3600)):
            slot = airing.setdefault(key, [])
            if len(slot) < 2:
                slot.append({"title": title, "start_ts": start, "end_ts": end})

    sources = []
    for src in store.list_sources(db):
        facts = per_source.get(src["id"], {})
        last = float(src.get("last_refresh_at") or 0) or None
        sources.append({
            "id": src["id"], "kind": src["kind"], "name": src["name"], "enabled": src["enabled"],
            "channel_count": src.get("channel_count", 0),
            "last_refresh_at": last,
            "next_refresh_at": (last + hours * 3600) if (last and src["enabled"]) else None,
            "last_error": sanitize(src.get("last_error")),
            "programs": facts.get("programs", 0),
            "epg_channels": facts.get("epg_channels", 0),
            "coverage_start": facts.get("first"), "coverage_end": facts.get("last"),
            "offset_minutes": int(float((src.get("meta") or {}).get("offset_minutes") or 0)),
        })

    known = set(per_epg)
    channels: List[Dict[str, Any]] = []
    matched = 0
    for ch in store.list_channels(db):
        how, key = _match(ch, known)
        if how:
            matched += 1
        facts = per_epg.get(key or "", {})
        slots = airing.get(key or "", [])
        on_now = next((p for p in slots if p["start_ts"] <= ts), None)
        up_next = next((p for p in slots if p["start_ts"] > ts), None)
        channels.append({
            "id": ch["id"], "source_id": ch["source_id"], "guide_number": ch.get("guide_number"),
            "display_name": ch.get("display_name"), "tvg_id": ch.get("tvg_id"),
            "epg_id": ch.get("epg_id"), "matched_by": how, "matched_epg": key,
            "programs": facts.get("programs", 0), "until": facts.get("until"),
            "now": on_now, "next": up_next,
        })
    # unmatched first: those are what to fix
    channels.sort(key=lambda c: (c["matched_by"] is not None, str(c["guide_number"] or ""), c["display_name"] or ""))
    return {"sources": sources, "channels": channels, "refresh_hours": hours,
            "counts": {"matched": matched, "unmatched": len(channels) - matched},
            "guide_ids": sorted(known)}
