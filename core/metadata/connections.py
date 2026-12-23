"""Who is in the band, who else they play with, and who made the album.

MusicBrainz knows both: an artist's relations (members, the bands someone is
in, side projects) and a release's credits (who played, wrote, produced and
engineered it). Read when a page asks, through the shared MusicBrainz client
and its rate limiter, and kept in musicbrainz_cache for its usual 90 days, an
empty answer included. No database connection is held while MusicBrainz is
asked, and an outage is never stored as "nobody".
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("metadata.connections")

#: in every stored answer: raise it when the shape changes and old rows are
#: read again instead of drawn wrong
_VERSION = 1

# ── artist relations ─────────────────────────────────────────────────────────

#: words MusicBrainz puts beside the instrument that aren't one
_NOT_A_ROLE = {"original", "eponymous", "minor", "additional", "guest", "solo", "founder"}

#: relation type -> what it is called here, by the way it points. a pair of
#: None drops that way round: every band has a list of tribute acts
_RELATED = {
    "is person": ("same person", "same person"),
    "artist rename": ("later name", "earlier name"),
    "subgroup": ("related group", "related group"),
    "collaboration": ("collaboration", "collaborator"),
    "founder": ("founded", "founder"),
    "supporting musician": ("plays with", "touring and session"),
    "vocal supporting musician": ("plays with", "touring and session"),
    "instrumental supporting musician": ("plays with", "touring and session"),
    "tribute": ("tribute to", None),
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _target(rel: Any) -> Optional[Tuple[str, str]]:
    """(id, name) of the artist a relation points at. "[unknown]" and its like
    are MusicBrainz's placeholders, not people"""
    artist = rel.get("artist") if isinstance(rel, dict) else None
    if not isinstance(artist, dict):
        return None
    mbid, name = _text(artist.get("id")).lower(), _text(artist.get("name"))
    if not mbid or not name or name.startswith("["):
        return None
    return mbid, name


def _roles(rel: Dict[str, Any]) -> List[str]:
    return [a for a in (_text(a).lower() for a in rel.get("attributes") or []) if a and a not in _NOT_A_ROLE]


def parse_connections(artist: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """``{members, member_of, related}`` out of an artist with ``artist-rels``.

    One person can have several relations to a band, one per instrument or
    stint: they become one entry with every role and every stretch of years."""
    bands: Dict[str, Dict[str, Dict[str, Any]]] = {"members": {}, "member_of": {}}
    related: Dict[str, Dict[str, Any]] = {}
    for rel in artist.get("relations") or []:
        found = _target(rel)
        if not found:
            continue
        mbid, name = found
        kind = _text(rel.get("type")).lower()
        forward = _text(rel.get("direction")).lower() != "backward"
        if kind == "member of band":
            group = bands["member_of" if forward else "members"]
            entry = group.setdefault(mbid, {"mbid": mbid, "name": name, "roles": [], "years": [],
                                            "current": False})
            entry["roles"] += [r for r in _roles(rel) if r not in entry["roles"]]
            start, end = _text(rel.get("begin"))[:4], _text(rel.get("end"))[:4]
            over = bool(rel.get("ended")) or bool(end)
            stint = {"from": start or None, "to": end or None}
            if (start or end) and stint not in entry["years"]:
                entry["years"].append(stint)
            entry["current"] = entry["current"] or not over
            continue
        how = _RELATED.get(kind, (None, None))[0 if forward else 1]
        if how:
            related.setdefault(mbid, {"mbid": mbid, "name": name, "how": how})

    def first_year(entry):
        entry["years"].sort(key=lambda y: y["from"] or y["to"] or "9999")
        return entry["years"][0]["from"] or "9999" if entry["years"] else "9999"

    out: Dict[str, List[Dict[str, Any]]] = {}
    for key, group in bands.items():
        rows = list(group.values())
        rows.sort(key=lambda e: (first_year(e), e["name"].lower()))
        rows.sort(key=lambda e: not e["current"])
        out[key] = rows
    # someone who founded the band and is in it is listed once, as a member
    out["related"] = [r for m, r in related.items() if m not in bands["members"] and m not in bands["member_of"]]
    return out


# ── release credits ──────────────────────────────────────────────────────────

_PERFORMERS = {
    "instrument": "", "vocal": "vocals", "performer": "performer", "performing orchestra": "orchestra",
    "orchestra": "orchestra", "conductor": "conductor", "concertmaster": "concertmaster",
    "chorus master": "chorus master",
}
_WRITERS = {
    "writer": "writer", "composer": "composer", "lyricist": "lyrics", "librettist": "libretto",
    "translator": "translation", "arranger": "arranger", "instrument arranger": "arranger",
    "vocal arranger": "vocal arranger", "orchestrator": "orchestration",
}
_PRODUCTION = {
    "producer": "producer", "remixer": "remixer", "mix-dj": "dj mix", "programming": "programming",
    "compiler": "compiler",
}
_ENGINEERING = {
    "engineer": "engineer", "audio": "engineer", "sound": "sound engineer", "balance": "balance engineer",
    "recording": "recording", "mix": "mixing", "mastering": "mastering", "editor": "editing",
    "field recordist": "field recording", "lacquer cut": "lacquer cut", "transfer": "transfer",
}
_ARTWORK = {
    "art direction": "art direction", "creative direction": "creative direction", "design": "design",
    "graphic design": "graphic design", "design/illustration": "design and illustration",
    "illustration": "illustration", "artwork": "artwork", "photography": "photography",
    "liner notes": "liner notes", "booklet editor": "booklet",
}
_GROUPS = (("performers", _PERFORMERS), ("writers", _WRITERS), ("production", _PRODUCTION),
           ("engineering", _ENGINEERING), ("artwork", _ARTWORK))
_BY_TYPE = {kind: (key, label) for key, kinds in _GROUPS for kind, label in kinds.items()}
#: said in front of the job: "executive producer"
_KINDS_OF = ("executive", "co", "additional", "assistant", "associate")


def _credit(rel: Any) -> Optional[Tuple[str, str, str, List[str]]]:
    """(group, mbid, name, roles) of one relation, None when it isn't a credit
    this page shows (a copyright line, a label)"""
    found = _target(rel)
    spot = _BY_TYPE.get(_text(rel.get("type")).lower()) if found else None
    if not found or not spot:
        return None
    group, label = spot
    attributes = [_text(a).lower() for a in rel.get("attributes") or []]
    if group == "performers":
        roles = [a for a in attributes if a and a not in _NOT_A_ROLE] or [label or "performer"]
    else:
        ahead = [k for k in _KINDS_OF if k in attributes]
        roles = [f"{ahead[0]}-{label}" if ahead[0] == "co" else f"{ahead[0]} {label}"] if ahead else [label]
    return group, *found, roles


def _recording_credits(recording: Dict[str, Any]) -> Iterable[Tuple[str, str, str, List[str]]]:
    """a recording's own credits, and its song's: who wrote it hangs off the
    work the recording performs"""
    for rel in recording.get("relations") or []:
        if not isinstance(rel, dict):
            continue
        work = rel.get("work")
        rels = work.get("relations") or [] if isinstance(work, dict) else [rel]
        for one in rels:
            credit = _credit(one)
            if credit:
                yield credit


def parse_credits(release: Dict[str, Any]) -> List[Dict[str, Any]]:
    """``[{group, people: [{mbid, name, roles, tracks}]}]`` out of a release
    read with its recordings, works and their relations. ``tracks`` is None
    for the whole album, else the tracks as printed ("3", "2-3" on disc 2)."""
    people: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def note(credit, track: Optional[str]) -> None:
        group, mbid, name, roles = credit
        entry = people.setdefault((group, mbid), {"mbid": mbid, "name": name, "roles": [], "tracks": [],
                                                  "whole": False})
        entry["roles"] += [r for r in roles if r not in entry["roles"]]
        if track is None:
            entry["whole"] = True
        elif track not in entry["tracks"]:
            entry["tracks"].append(track)

    for rel in release.get("relations") or []:
        credit = _credit(rel)
        if credit:
            note(credit, None)
    media = [m for m in release.get("media") or [] if isinstance(m, dict)]
    total = 0
    for disc, medium in enumerate(media, start=1):
        for track in medium.get("tracks") or []:
            total += 1
            number = _text(track.get("position") or track.get("number"))
            label = f"{medium.get('position') or disc}-{number}" if len(media) > 1 else number
            for credit in _recording_credits(track.get("recording") or {}):
                note(credit, label)

    out = []
    for group, _kinds in _GROUPS:
        rows = [e for (g, _mbid), e in people.items() if g == group]
        rows.sort(key=lambda e: (not e["whole"], -len(e["tracks"])))
        if rows:
            out.append({"group": group, "people": [
                {"mbid": e["mbid"], "name": e["name"], "roles": e["roles"],
                 "tracks": None if e["whole"] or len(e["tracks"]) >= total else e["tracks"]} for e in rows]})
    return out


def pick_release(releases: Any, track_count: int = 0) -> Optional[str]:
    """The pressing to read an album's credits from when only its release group
    is known: an official one, as long as ours when it says, then the oldest."""
    rows = [r for r in releases or [] if isinstance(r, dict) and r.get("id")]
    if not rows:
        return None

    def length(row) -> int:
        return sum(int(m.get("track-count") or 0) for m in row.get("media") or [] if isinstance(m, dict))

    rows.sort(key=lambda r: (_text(r.get("status")).lower() != "official",
                             bool(track_count) and length(r) != track_count,
                             _text(r.get("date")) or "9999"))
    return str(rows[0]["id"])


# ── asking, with the cache in front ──────────────────────────────────────────

_CREDIT_INCLUDES = ["recordings", "artist-rels", "recording-level-rels", "work-rels", "work-level-rels"]


def _stored(service, kind: str, key: str) -> Optional[Dict[str, Any]]:
    # '' and not None: two NULLs are two rows to sqlite, so a None never replaced
    # its older self
    hit = service._check_cache(kind, key, "")
    data = (hit or {}).get("metadata")
    return data if isinstance(data, dict) and data.get("v") == _VERSION else None


def find_artist_id(service, name: str) -> Optional[str]:
    """The MusicBrainz id for a page that only has a name: the library's own,
    else MusicBrainz's when exactly one artist is called that."""
    name = _text(name)
    if not name:
        return None
    known = service._artist_row_mbid(name)
    if known:
        return known
    try:
        return service._resolve_unambiguous_artist_mbid(name)
    except Exception as exc:  # noqa: BLE001 - an outage: nothing to show today
        logger.debug("no MusicBrainz id for %r: %s", name, exc)
        return None


def artist_connections(service, mbid: str) -> Optional[Dict[str, List[Dict[str, Any]]]]:
    """The artist's connections, or None when MusicBrainz couldn't be asked."""
    clean = service.mb_client._sanitize_mbid(mbid)
    if not clean:
        return {"members": [], "member_of": [], "related": []}
    data = _stored(service, "artist_connections", clean)
    if data is None:
        try:
            artist = service.mb_client.get_artist(clean, includes=["artist-rels"], raise_on_error=True)
        except Exception as exc:  # noqa: BLE001 - an outage isn't an answer
            logger.debug("artist connections for %s not read: %s", clean, exc)
            return None
        data = {"v": _VERSION, **parse_connections(artist or {})}
        service._save_to_cache("artist_connections", clean, "", clean, data, 100)
    return {key: data.get(key) or [] for key in ("members", "member_of", "related")}


def album_credits(service, *, release_id: Optional[str], release_group_id: Optional[str],
                  track_count: int = 0) -> Optional[Dict[str, Any]]:
    """``{release, groups}`` for an album, ``groups`` empty when MusicBrainz has
    none, or None when it couldn't be asked."""
    client = service.mb_client
    release_id = client._sanitize_mbid(release_id)
    group_id = client._sanitize_mbid(release_group_id)
    key = release_id or (f"rg:{group_id}:{int(track_count or 0)}" if group_id else "")
    if not key:
        return {"release": None, "groups": []}
    data = _stored(service, "release_credits", key)
    if data is None:
        try:
            release = client.get_release(release_id, includes=_CREDIT_INCLUDES, raise_on_error=True) \
                if release_id else None
            if release is None:
                # no pressing known, or one MusicBrainz has since removed
                found = client.browse_release_group_releases(group_id) if group_id else []
                if group_id and not found:
                    # every group has a release: the client answers an outage
                    # with an empty list
                    return None
                picked = pick_release(found, track_count)
                release = client.get_release(picked, includes=_CREDIT_INCLUDES, raise_on_error=True) \
                    if picked else None
        except Exception as exc:  # noqa: BLE001 - an outage isn't an answer
            logger.debug("credits for %s not read: %s", key, exc)
            return None
        data = {"v": _VERSION, "release": (release or {}).get("id") or release_id,
                "groups": parse_credits(release or {})}
        service._save_to_cache("release_credits", key, "", data["release"], data, 100)
    return {"release": data.get("release"), "groups": data.get("groups") or []}


# ── which of them are in the library ─────────────────────────────────────────

def add_library_ids(conn, people: List[Dict[str, Any]]) -> None:
    """``library_id`` on everyone the caller's library has, None on the rest,
    so the page opens the artist you have and not a second page about them.

    By MusicBrainz id, then by name for a row nobody matched yet. A row of the
    same name with another MusicBrainz id is somebody else."""
    from core.library2.sql_util import library_member_sql
    from core.text.normalize import artist_name_key

    if not people:
        return
    names = {artist_name_key(p["name"]) for p in people} - {""}
    rows = conn.execute(
        f"""SELECT a.id, COALESCE(a.canonical_artist_id, a.id) AS shown, a.name_key,
                   LOWER(COALESCE(a.musicbrainz_id, '')) AS mbid
              FROM lib2_artists a
             WHERE a.id IN (SELECT id FROM lib2_artists
                             WHERE musicbrainz_id IN (SELECT value FROM json_each(:mbids))
                            UNION
                            SELECT id FROM lib2_artists
                             WHERE name_key IN (SELECT value FROM json_each(:names)))
               AND EXISTS (SELECT 1 FROM lib2_artists c
                            WHERE c.id = COALESCE(a.canonical_artist_id, a.id) AND {library_member_sql('c')})
             ORDER BY a.id""",
        {"mbids": json.dumps([p["mbid"] for p in people]), "names": json.dumps(sorted(names))}).fetchall()
    by_mbid: Dict[str, int] = {}
    by_name: Dict[str, int] = {}
    for row in rows:
        if row[3]:
            by_mbid.setdefault(row[3], int(row[1]))
        elif row[2]:
            by_name.setdefault(row[2], int(row[1]))
    for person in people:
        person["library_id"] = by_mbid.get(person["mbid"]) or by_name.get(artist_name_key(person["name"]))
