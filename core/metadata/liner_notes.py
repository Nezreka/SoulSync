"""who made a record, from musicbrainz: producers, writers, engineers and
players of an album, what its songs sample, who sampled them, and what one
person worked on.

answers are kept in the provider cache for two weeks. a lookup that failed is
never kept, so a slow moment doesn't leave an album without credits.
"""

from __future__ import annotations

import re
import threading
from typing import Any, Dict, Iterable, List, Optional

from core import provider_cache
from utils.logging_config import get_logger

logger = get_logger("metadata.liner_notes")

_MBID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_TTL_S = 14 * provider_cache.DAY
# songs, albums and works one person's page lists per role
MOST_PER_ROLE = 300

# musicbrainz's relation types, in the order a booklet names them
_GROUPS = (
    ("produced", frozenset({"producer"})),
    ("written", frozenset({
        "writer", "composer", "lyricist", "librettist", "arranger", "orchestrator",
        "instrument arranger", "vocal arranger"})),
    ("mixed", frozenset({"mix", "mix-dj", "mastering"})),
    ("engineered", frozenset({"engineer", "recording", "sound", "audio", "balance", "programming", "editor"})),
    ("remixed", frozenset({"remixer"})),
    ("performed", frozenset({
        "instrument", "vocal", "performer", "performing orchestra", "conductor", "chorus master",
        "concertmaster"})),
)
GROUPS = tuple(name for name, _types in _GROUPS)
_GROUP_OF = {rel: name for name, types in _GROUPS for rel in types}
# "guitar" and "lead vocals" say it all, "executive" needs its "producer"
_ATTRIBUTE_IS_THE_ROLE = ("instrument", "vocal")

_client = None
_client_lock = threading.Lock()


def client():
    """the shared-limit musicbrainz client: their one request a second is per
    server, and a self-hosted copy is asked instead when one is set"""
    global _client
    with _client_lock:
        if _client is None:
            from core.musicbrainz_client import MusicBrainzClient
            _client = MusicBrainzClient("SoulSync", "2")
        return _client


def mbid(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if _MBID_RE.fullmatch(text) else ""


def _role(rel: Dict[str, Any]) -> str:
    kind = str(rel.get("type") or "").strip()
    attrs = [str(a).strip() for a in rel.get("attributes") or [] if str(a).strip()]
    if not attrs:
        return kind
    if kind.lower() in _ATTRIBUTE_IS_THE_ROLE:
        return ", ".join(attrs)
    return " ".join(["co-" + kind if a.lower() == "co" else a for a in attrs]
                    + ([] if any(a.lower() == "co" for a in attrs) else [kind]))


def _credit_name(credits: Any) -> str:
    return "".join(
        str(c.get("name") or (c.get("artist") or {}).get("name") or "") + str(c.get("joinphrase") or "")
        for c in credits or [] if isinstance(c, dict)).strip()


def extract_liner_notes(release: Dict[str, Any]) -> Dict[str, Any]:
    """a musicbrainz release as ``credits`` (people by group) and ``relations``
    (samples, sampled_by, remixes, remix_of)"""
    people: Dict[str, Dict[str, Dict[str, Any]]] = {name: {} for name in GROUPS}
    songs: Dict[str, Dict[str, Dict[str, Any]]] = {
        "samples": {}, "sampled_by": {}, "remixes": {}, "remix_of": {}}

    def credit(rels: Iterable[Any], track: Optional[str]) -> None:
        for rel in rels or ():
            artist = rel.get("artist") if isinstance(rel, dict) else None
            group = _GROUP_OF.get(str(rel.get("type") or "").lower()) if isinstance(rel, dict) else None
            if not group or not isinstance(artist, dict):
                continue
            pid, name = str(artist.get("id") or "").lower(), str(artist.get("name") or "").strip()
            if not pid or not name:
                continue
            entry = people[group].setdefault(pid, {"mbid": pid, "name": name, "roles": [], "tracks": []})
            role = _role(rel)
            if role and role not in entry["roles"]:
                entry["roles"].append(role)
            if track and track not in entry["tracks"]:
                entry["tracks"].append(track)

    def relate(rels: Iterable[Any], track: str) -> None:
        for rel in rels or ():
            other = rel.get("recording") if isinstance(rel, dict) else None
            if not isinstance(other, dict):
                continue
            rid, title = str(other.get("id") or "").lower(), str(other.get("title") or "").strip()
            back = str(rel.get("direction") or "forward").lower() == "backward"
            where = {"samples material": "sampled_by" if back else "samples",
                     "remix": "remixes" if back else "remix_of"}.get(str(rel.get("type") or "").lower())
            if rid and title and where:
                songs[where].setdefault(rid, {
                    "recording_mbid": rid, "title": title,
                    "artist": _credit_name(other.get("artist-credit")), "track": track})

    credit(release.get("relations") or (), None)
    for medium in release.get("media") or ():
        for track in (medium or {}).get("tracks") or ():
            recording = (track or {}).get("recording") or {}
            title = str(recording.get("title") or (track or {}).get("title") or "").strip()
            rels = [r for r in recording.get("relations") or () if isinstance(r, dict)]
            credit(rels, title)
            relate(rels, title)
            for rel in rels:            # writers hang on the work, not the recording
                if isinstance(rel.get("work"), dict):
                    credit(rel["work"].get("relations") or (), title)

    credits = []
    for group in GROUPS:
        listed = sorted(people[group].values(), key=lambda p: (-len(p["tracks"]), p["name"].lower()))
        if listed:
            credits.append({"group": group, "people": listed})
    return {"release_mbid": mbid(release.get("id")),
            "release_group_mbid": mbid((release.get("release-group") or {}).get("id")),
            "credits": credits,
            "relations": {name: list(rows.values()) for name, rows in songs.items()}}


def _nothing(release: str = "", group: str = "", failed: bool = False) -> Dict[str, Any]:
    out = {"release_mbid": release, "release_group_mbid": group, "credits": [],
           "relations": {"samples": [], "sampled_by": [], "remixes": [], "remix_of": []}}
    if failed:
        out["failed"] = True
    return out


def first_official_release(release_group: str) -> str:
    """a release group's first official release, '' when there is none"""
    group = mbid(release_group)
    if not group:
        return ""

    def fetch():
        found = client().get_release_group(group, includes=["releases"])
        if not isinstance(found, dict):
            return None
        releases = [r for r in found.get("releases") or [] if isinstance(r, dict) and mbid(r.get("id"))]
        official = [r for r in releases if str(r.get("status") or "").lower() == "official"] or releases
        official.sort(key=lambda r: str(r.get("date") or "9999"))
        return {"id": mbid(official[0]["id"])} if official else {"id": ""}

    found, _how = provider_cache.cached("musicbrainz", "first-release", {"id": group}, _TTL_S, fetch)
    return (found or {}).get("id") or ""


def album_notes(release: Any = "", release_group: Any = "") -> Dict[str, Any]:
    """the liner notes of one release, or of its group's first official one"""
    rel, group = mbid(release), mbid(release_group)
    if not rel and group:
        rel = first_official_release(group)
    if not rel:
        return _nothing(group=group)

    def fetch():
        found = client().get_release(rel, includes=[
            "recordings", "artist-credits", "release-groups", "artist-rels", "recording-level-rels",
            "recording-rels", "work-rels", "work-level-rels"], raise_on_error=True)
        # gone from musicbrainz: an answer too, worth keeping
        return extract_liner_notes(found) if isinstance(found, dict) else _nothing(rel, group)

    notes, how = provider_cache.cached("musicbrainz", "liner-notes", {"id": rel}, _TTL_S, fetch)
    if notes is None:
        return _nothing(rel, group, failed=how == "none")
    return {**notes, "release_group_mbid": notes.get("release_group_mbid") or group}


def person(artist: Any) -> Optional[Dict[str, Any]]:
    """{mbid, name, about, credits: [{group, items: [{kind, mbid, title,
    artist, roles}]}]} for one musicbrainz artist, None when it didn't answer"""
    pid = mbid(artist)
    if not pid:
        return None

    def fetch():
        found = client().get_artist(pid, includes=[
            "recording-rels", "release-rels", "release-group-rels", "work-rels", "artist-credits"],
            raise_on_error=True)
        return extract_person(found) if isinstance(found, dict) else None

    return provider_cache.cached("musicbrainz", "person-credits", {"id": pid}, _TTL_S, fetch)[0]


def extract_person(data: Dict[str, Any]) -> Dict[str, Any]:
    groups: Dict[str, Dict[str, Dict[str, Any]]] = {name: {} for name in GROUPS}
    for rel in data.get("relations") or ():
        if not isinstance(rel, dict):
            continue
        group = _GROUP_OF.get(str(rel.get("type") or "").lower())
        kind = next((k for k in ("release", "release_group", "recording", "work")
                     if isinstance(rel.get(k), dict)), None)
        if not group or not kind:
            continue
        target = rel[kind]
        tid, title = mbid(target.get("id")), str(target.get("title") or "").strip()
        if not tid or not title:
            continue
        item = groups[group].setdefault(tid, {
            "kind": kind, "mbid": tid, "title": title, "roles": [],
            "artist": _credit_name(target.get("artist-credit"))})
        role = _role(rel)
        if role and role not in item["roles"]:
            item["roles"].append(role)
    return {"mbid": mbid(data.get("id")), "name": str(data.get("name") or ""),
            "about": str(data.get("disambiguation") or ""), "country": str(data.get("country") or ""),
            "credits": [{"group": name, "total": len(items), "items": list(items.values())[:MOST_PER_ROLE]}
                        for name, items in groups.items() if items]}


__all__ = ["GROUPS", "album_notes", "extract_liner_notes", "extract_person", "first_official_release", "mbid",
           "person"]
