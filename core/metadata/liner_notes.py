"""Album Liner Notes, Recording Relations & Music Person Credits (MusicBrainz).

Extracts production/writing/mixing/engineering/performance credits and
recording-to-recording relations (Samples, Sampled by, Remixes) from
MusicBrainz release data, cached for 14 days.
"""

from __future__ import annotations

from collections import OrderedDict
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Tuple

import requests

from core.integrations.picard import resolve_first_official_release
from core.outage import call as outage_call
from utils.logging_config import get_logger

logger = get_logger("metadata.liner_notes")

_MBID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

_CACHE_TTL_S = 14 * 86_400
_CACHE_MAX = 512
_CACHE_LOCK = threading.Lock()
_ALBUM_CACHE: OrderedDict[str, tuple[float, Dict[str, Any]]] = OrderedDict()
_PERSON_CACHE: OrderedDict[str, tuple[float, Dict[str, Any]]] = OrderedDict()

# Map MusicBrainz relation types into clean, human-readable liner-note groups.
_CREDIT_GROUPS: List[Tuple[str, frozenset[str]]] = [
    ("Produced by", frozenset({
        "producer", "co-producer", "executive producer", "recording supervisor",
    })),
    ("Written by", frozenset({
        "writer", "composer", "lyricist", "librettist", "arranger", "orchestrator",
    })),
    ("Mixed & mastered", frozenset({
        "mix", "mix-dj", "mastering", "sound", "audio",
    })),
    ("Engineered by", frozenset({
        "engineer", "recording", "balance", "programming", "editor",
    })),
    ("Performed by", frozenset({
        "instrument", "vocal", "performer", "orchestra", "conductor", "chorus master",
    })),
]


def _bucket_for_rel(rel_type: str) -> str | None:
    key = str(rel_type or "").strip().lower()
    for label, members in _CREDIT_GROUPS:
        if key in members:
            return label
    return None


def _artist_credit_name(credits: Any) -> str:
    parts: List[str] = []
    for entry in credits or []:
        if isinstance(entry, dict):
            name = str(entry.get("name") or (entry.get("artist") or {}).get("name") or "")
            join = str(entry.get("joinphrase") or "")
            parts.append(name + join)
    return "".join(parts).strip()


def extract_liner_notes(release_payload: Dict[str, Any]) -> Dict[str, Any]:
    """Pure projection from a MusicBrainz release JSON payload into structured
    ``credits`` (grouped by role) and ``relations`` (samples / sampled_by / remixes)."""
    buckets: Dict[str, Dict[str, Dict[str, Any]]] = {label: {} for label, _ in _CREDIT_GROUPS}
    samples: Dict[str, Dict[str, Any]] = {}
    sampled_by: Dict[str, Dict[str, Any]] = {}
    remixes: Dict[str, Dict[str, Any]] = {}

    def _add_artist_rels(rels: Iterable[Dict[str, Any]], *, per_track: bool) -> None:
        for rel in rels or ():
            if not isinstance(rel, dict):
                continue
            artist = rel.get("artist")
            if not isinstance(artist, dict):
                continue
            mbid = str(artist.get("id") or "").strip().lower()
            name = str(artist.get("name") or "").strip()
            if not mbid or not name:
                continue
            bucket = _bucket_for_rel(str(rel.get("type") or ""))
            if not bucket:
                continue
            attrs = [str(a).strip() for a in (rel.get("attributes") or []) if str(a).strip()]
            role_label = ", ".join(attrs) if attrs else str(rel.get("type") or "").strip()
            entry = buckets[bucket].get(mbid)
            if entry is None:
                entry = {
                    "mbid": mbid,
                    "name": name,
                    "roles": [],
                    "track_count": 0,
                }
                buckets[bucket][mbid] = entry
            if role_label and role_label not in entry["roles"]:
                entry["roles"].append(role_label)
            if per_track:
                entry["track_count"] += 1

    def _add_recording_rels(rels: Iterable[Dict[str, Any]], source_title: str) -> None:
        for rel in rels or ():
            if not isinstance(rel, dict):
                continue
            rec = rel.get("recording")
            if not isinstance(rec, dict):
                continue
            rec_id = str(rec.get("id") or "").strip().lower()
            title = str(rec.get("title") or "").strip()
            if not rec_id or not title:
                continue
            rel_type = str(rel.get("type") or "").strip().lower()
            direction = str(rel.get("direction") or "forward").strip().lower()
            artist_name = _artist_credit_name(rec.get("artist-credit"))
            row = {
                "recording_mbid": rec_id,
                "title": title,
                "artist": artist_name,
                "track": source_title,
            }
            if rel_type == "samples material":
                target = sampled_by if direction == "backward" else samples
                target[rec_id] = row
            elif rel_type in ("remix", "remixer", "mash-up", "dj-mix"):
                remixes[rec_id] = row

    _add_artist_rels(release_payload.get("relations") or (), per_track=False)
    for medium in release_payload.get("media") or ():
        for track in (medium or {}).get("tracks") or ():
            recording = (track or {}).get("recording") or {}
            title = str(recording.get("title") or (track or {}).get("title") or "").strip()
            rels = recording.get("relations") or ()
            _add_artist_rels(rels, per_track=True)
            _add_recording_rels(rels, title)
            # Work-level writer/composer/lyricist credits attached via recording -> work
            for rel in rels:
                work = (rel or {}).get("work")
                if isinstance(work, dict):
                    _add_artist_rels(work.get("relations") or (), per_track=True)

    credits_out = []
    for label, _ in _CREDIT_GROUPS:
        people = sorted(
            buckets[label].values(),
            key=lambda p: (-int(p["track_count"]), p["name"].lower()),
        )
        if people:
            credits_out.append({"group": label, "people": people})

    return {
        "release_mbid": str(release_payload.get("id") or ""),
        "credits": credits_out,
        "relations": {
            "samples": list(samples.values()),
            "sampled_by": list(sampled_by.values()),
            "remixes": list(remixes.values()),
        },
    }


def fetch_album_liner_notes(
    *,
    release_mbid: str = "",
    release_group_mbid: str = "",
    timeout: int = 12,
) -> Dict[str, Any]:
    """Fetch and cache structured MusicBrainz liner notes for an album."""
    rel = str(release_mbid or "").strip().lower()
    rg = str(release_group_mbid or "").strip().lower()
    if rel and not _MBID_RE.fullmatch(rel):
        rel = ""
    if rg and not _MBID_RE.fullmatch(rg):
        rg = ""
    if not rel and rg:
        rel = resolve_first_official_release(rg)
    if not rel:
        return {
            "release_mbid": "",
            "credits": [],
            "relations": {"samples": [], "sampled_by": [], "remixes": []},
        }

    now = time.time()
    with _CACHE_LOCK:
        hit = _ALBUM_CACHE.get(rel)
        if hit and now - hit[0] < _CACHE_TTL_S:
            _ALBUM_CACHE.move_to_end(rel)
            return hit[1]

    try:
        resp = outage_call(
            "musicbrainz",
            requests.get,
            f"https://musicbrainz.org/ws/2/release/{rel}",
            params={
                "inc": "recordings+artist-rels+recording-rels+work-rels+artist-credits",
                "fmt": "json",
            },
            headers={"Accept": "application/json", "User-Agent": "SoulSync/3.7"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return {
                "release_mbid": rel,
                "credits": [],
                "relations": {"samples": [], "sampled_by": [], "remixes": []},
                "error": f"MusicBrainz returned HTTP {resp.status_code}",
            }
        parsed = extract_liner_notes(resp.json() or {})
    except Exception as exc:  # noqa: BLE001
        logger.debug("Liner notes lookup failed for %s: %s", rel, exc)
        return {
            "release_mbid": rel,
            "credits": [],
            "relations": {"samples": [], "sampled_by": [], "remixes": []},
            "error": str(exc),
        }

    with _CACHE_LOCK:
        _ALBUM_CACHE[rel] = (now, parsed)
        _ALBUM_CACHE.move_to_end(rel)
        while len(_ALBUM_CACHE) > _CACHE_MAX:
            _ALBUM_CACHE.popitem(last=False)
    return parsed


def fetch_person_credits(artist_mbid: str, *, timeout: int = 12) -> Dict[str, Any]:
    """Fetch a MusicBrainz person/artist's production/writing/engineering credits."""
    mbid = str(artist_mbid or "").strip().lower()
    if not _MBID_RE.fullmatch(mbid):
        return {"mbid": "", "name": "", "credits": [], "error": "Invalid MusicBrainz ID"}

    now = time.time()
    with _CACHE_LOCK:
        hit = _PERSON_CACHE.get(mbid)
        if hit and now - hit[0] < _CACHE_TTL_S:
            _PERSON_CACHE.move_to_end(mbid)
            return hit[1]

    try:
        resp = outage_call(
            "musicbrainz",
            requests.get,
            f"https://musicbrainz.org/ws/2/artist/{mbid}",
            params={"inc": "recording-rels+release-rels+work-rels", "fmt": "json"},
            headers={"Accept": "application/json", "User-Agent": "SoulSync/3.7"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return {"mbid": mbid, "name": "", "credits": [], "error": f"MusicBrainz returned HTTP {resp.status_code}"}
        data = resp.json() or {}
    except Exception as exc:  # noqa: BLE001
        logger.debug("Person credits lookup failed for %s: %s", mbid, exc)
        return {"mbid": mbid, "name": "", "credits": [], "error": str(exc)}

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for rel in data.get("relations") or ():
        if not isinstance(rel, dict):
            continue
        bucket = _bucket_for_rel(str(rel.get("type") or "")) or "Other credits"
        target = rel.get("release") or rel.get("recording") or rel.get("work")
        if not isinstance(target, dict):
            continue
        tid = str(target.get("id") or "").strip().lower()
        title = str(target.get("title") or "").strip()
        if not tid or not title:
            continue
        kind = "release" if "release" in rel else ("recording" if "recording" in rel else "work")
        grouped.setdefault(bucket, []).append({
            "kind": kind,
            "mbid": tid,
            "title": title,
            "role": str(rel.get("type") or ""),
        })

    result = {
        "mbid": mbid,
        "name": str(data.get("name") or ""),
        "disambiguation": str(data.get("disambiguation") or ""),
        "type": str(data.get("type") or ""),
        "country": str(data.get("country") or ""),
        "credits": [{"group": g, "items": items[:100]} for g, items in grouped.items()],
    }
    with _CACHE_LOCK:
        _PERSON_CACHE[mbid] = (now, result)
        _PERSON_CACHE.move_to_end(mbid)
        while len(_PERSON_CACHE) > _CACHE_MAX:
            _PERSON_CACHE.popitem(last=False)
    return result


def clear_cache() -> None:
    with _CACHE_LOCK:
        _ALBUM_CACHE.clear()
        _PERSON_CACHE.clear()
