"""local comparative math over two §3.1 stats_snapshots.

pure functions, no database, no network: the same math serves MetaSync
friends (snapshots fetched through the node) and household profiles
(snapshots built locally by snapshots.py), so /player/social is useful
before MetaSync is ever connected.

an artist is keyed by MusicBrainz artist id when either snapshot knows
it, else by its normalized name. a track is keyed by recording MBID,
else by normalized title+artist.
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable, Dict, List, Optional, Sequence

PERIODS = ("period_30d", "period_6m")
# the recent month says more about taste now than the half year behind it
PERIOD_WEIGHTS = {"period_30d": 0.6, "period_6m": 0.4}
ARTIST_WEIGHT = 0.7
GENRE_WEIGHT = 0.3
MAX_BLEND_TRACKS = 200


def normalize_name(value: Any) -> str:
    """the comparison form of a name: casefolded, punctuation-light,
    whitespace-collapsed"""
    text = str(value or "").casefold()
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def artist_key(entry: Dict[str, Any]) -> str:
    mbid = str(entry.get("mbid") or "").strip()
    return f"mbid:{mbid}" if mbid else f"name:{normalize_name(entry.get('name'))}"


def _artist_alias_map(*snapshots: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """normalized artist name -> mbid, learned from any snapshot entry
    that carries both. one side of a comparison often knows an artist's
    mbid while the other side has the name only; without this map the
    two key forms never unify and the artist scores as two strangers"""
    out: Dict[str, str] = {}
    for snap in snapshots:
        for period in PERIODS:
            for entry in _period(snap, period).get("top_artists") or []:
                if isinstance(entry, dict) and entry.get("name") and entry.get("mbid"):
                    out.setdefault(normalize_name(entry["name"]), str(entry["mbid"]).strip())
    return out


def _canonical_artist_key(entry: Dict[str, Any], alias: Dict[str, str]) -> str:
    """the comparison key for one top-artists entry: its own mbid, else
    the mbid the alias map knows for its name, else the name itself"""
    mbid = str(entry.get("mbid") or "").strip()
    if mbid:
        return f"mbid:{mbid}"
    known = alias.get(normalize_name(entry.get("name")))
    return f"mbid:{known}" if known else f"name:{normalize_name(entry.get('name'))}"


def track_key(entry: Dict[str, Any]) -> str:
    mbid = str(entry.get("recording_mbid") or "").strip()
    if mbid:
        return f"mbid:{mbid}"
    return f"name:{normalize_name(entry.get('title'))}|{normalize_name(entry.get('artist'))}"


def _period(snapshot: Optional[Dict[str, Any]], name: str) -> Dict[str, Any]:
    if not isinstance(snapshot, dict):
        return {}
    period = snapshot.get(name)
    return period if isinstance(period, dict) else {}


def _artist_counts(snapshot: Optional[Dict[str, Any]], period: str,
                   alias: Optional[Dict[str, str]] = None) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for entry in _period(snapshot, period).get("top_artists") or []:
        if isinstance(entry, dict) and entry.get("name"):
            key = _canonical_artist_key(entry, alias or {})
            out[key] = out.get(key, 0.0) + float(entry.get("play_count") or 0)
    return out


def _genre_shares(snapshot: Optional[Dict[str, Any]], period: str) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for entry in _period(snapshot, period).get("top_genres") or []:
        if isinstance(entry, dict) and entry.get("name"):
            out[normalize_name(entry["name"])] = float(entry.get("share") or 0)
    return out


def _weighted_jaccard(a: Dict[str, float], b: Dict[str, float]) -> float:
    keys = set(a) | set(b)
    if not keys:
        return 0.0
    low = sum(min(a.get(k, 0.0), b.get(k, 0.0)) for k in keys)
    high = sum(max(a.get(k, 0.0), b.get(k, 0.0)) for k in keys)
    return low / high if high else 0.0


def _cosine(a: Dict[str, float], b: Dict[str, float]) -> float:
    keys = set(a) | set(b)
    if not keys:
        return 0.0
    dot = sum(a.get(k, 0.0) * b.get(k, 0.0) for k in keys)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def taste_breakdown(snapshot_a: Optional[Dict[str, Any]],
                    snapshot_b: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """the pieces behind taste_match, for the friend page's breakdown:
    per-period artist overlap and genre similarity, and the artists both
    snapshots name (display forms from snapshot_a first)"""
    alias = _artist_alias_map(snapshot_a, snapshot_b)
    per_period: Dict[str, Dict[str, float]] = {}
    shared: List[str] = []
    seen_shared = set()
    names: Dict[str, str] = {}
    for snap in (snapshot_a, snapshot_b):
        for period in PERIODS:
            for entry in _period(snap, period).get("top_artists") or []:
                if isinstance(entry, dict) and entry.get("name"):
                    names.setdefault(_canonical_artist_key(entry, alias), str(entry["name"]))
    score = 0.0
    weight_total = 0.0
    for period in PERIODS:
        a_counts = _artist_counts(snapshot_a, period, alias)
        b_counts = _artist_counts(snapshot_b, period, alias)
        a_genres = _genre_shares(snapshot_a, period)
        b_genres = _genre_shares(snapshot_b, period)
        per_period[period] = {
            "artist_overlap": _weighted_jaccard(a_counts, b_counts),
            "genre_similarity": _cosine(a_genres, b_genres),
        }
        for key in set(a_counts) & set(b_counts):
            if key not in seen_shared:
                seen_shared.add(key)
                shared.append(names.get(key, key))
        # a period counts toward the score whenever EITHER side has any
        # artist or genre data for it: a period one side has and the
        # other lacks is a real zero overlap, not an absence — dropping
        # it would renormalize the weights and inflate the score (two
        # people identical over 6m but disjoint over 30d are a partial
        # match, not a perfect one)
        if a_counts or b_counts or a_genres or b_genres:
            weight = PERIOD_WEIGHTS[period]
            parts = per_period[period]
            score += weight * (ARTIST_WEIGHT * parts["artist_overlap"]
                               + GENRE_WEIGHT * parts["genre_similarity"])
            weight_total += weight
    return {"score": round(100.0 * score / weight_total, 1) if weight_total else 0.0,
            "per_period": per_period, "shared_artists": shared}


def taste_match(snapshot_a: Optional[Dict[str, Any]],
                snapshot_b: Optional[Dict[str, Any]]) -> float:
    """0..100: weighted Jaccard over artist play counts plus cosine over
    genre shares, per period, the 30d period weighing more. two empty
    snapshots match at 0, never at 100"""
    return taste_breakdown(snapshot_a, snapshot_b)["score"]


def in_their_rotation(their_snapshot: Optional[Dict[str, Any]],
                      my_library_artist_keys: Sequence[str],
                      my_played_artist_keys: Sequence[str]) -> List[Dict[str, Any]]:
    """their top artists (30d first, then 6m, in their order) whose key is
    in neither of my key sets: in their rotation, not in mine at all.
    keys are artist_key() values (mbid:… or name:…)"""
    mine = set(my_library_artist_keys or ()) | set(my_played_artist_keys or ())
    out: List[Dict[str, Any]] = []
    seen = set()
    for period in PERIODS:
        for entry in _period(their_snapshot, period).get("top_artists") or []:
            if not isinstance(entry, dict) or not entry.get("name"):
                continue
            # an artist counts as known when EITHER key form is in my
            # sets: the mbid form when the entry carries one, and the
            # name form always (callers pass both forms for their own
            # artists, so an mbid-keyed library artist still matches a
            # name-only snapshot entry for the same artist)
            forms = {artist_key(entry), f"name:{normalize_name(entry.get('name'))}"}
            if forms & mine or forms & seen:
                continue
            seen |= forms
            item: Dict[str, Any] = {"name": str(entry["name"]),
                                    "play_count": int(entry.get("play_count") or 0),
                                    "genres": list(entry.get("genres") or [])[:5]}
            if entry.get("mbid"):
                item["mbid"] = str(entry["mbid"])
            out.append(item)
    return out


def genre_lift(my_snapshot: Optional[Dict[str, Any]],
               baselines: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """[{genre, lift, plays}] for genres I play far more than the global
    baseline share: lift = my share / baseline share, kept when lift >=
    1.5 and the genre stands for at least 5 plays. plays are estimated
    from the period's share x its play_count (a snapshot carries shares,
    not per-genre counts). the 30d period wins; 6m fills in when 30d
    names no genres"""
    shares = (baselines or {}).get("genre_shares") if isinstance(baselines, dict) else None
    if not isinstance(shares, dict) or not shares:
        return []
    period = _period(my_snapshot, "period_30d")
    if not period.get("top_genres"):
        period = _period(my_snapshot, "period_6m")
    total_plays = float(period.get("play_count") or 0)
    out: List[Dict[str, Any]] = []
    for entry in period.get("top_genres") or []:
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        base = shares.get(entry["name"])
        if base is None:  # baseline keys may differ in case/form
            base = next((v for k, v in shares.items()
                         if normalize_name(k) == normalize_name(entry["name"])), None)
        if not base:
            continue
        share = float(entry.get("share") or 0)
        lift = share / float(base)
        plays = int(round(share * total_plays))
        if lift >= 1.5 and plays >= 5:
            out.append({"genre": str(entry["name"]), "lift": round(lift, 2), "plays": plays})
    out.sort(key=lambda item: -item["lift"])
    return out


def obscurity_percentile(my_snapshot: Optional[Dict[str, Any]],
                         baselines: Optional[Dict[str, Any]]) -> Optional[float]:
    """where my taste sits against the baseline obscurity bands, as a
    percentile (higher = more obscure), or None when the bands can't
    answer. two band shapes are understood: a mapping of artist mbid or
    name -> percentile, and a list of {mbid|artist|name, percentile}
    rows. the answer is the median percentile over my top artists
    (30d, then 6m) the bands know"""
    bands = (baselines or {}).get("obscurity_bands") if isinstance(baselines, dict) else None
    lookup: Dict[str, float] = {}
    if isinstance(bands, dict):
        for key, value in bands.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                lookup[str(key)] = float(value)
                lookup[normalize_name(key)] = float(value)
    elif isinstance(bands, list):
        for row in bands:
            if not isinstance(row, dict):
                continue
            pct = row.get("percentile")
            if not isinstance(pct, (int, float)) or isinstance(pct, bool):
                continue
            for field in ("mbid", "artist", "name"):
                if row.get(field):
                    lookup[str(row[field])] = float(pct)
                    lookup[normalize_name(row[field])] = float(pct)
    if not lookup:
        return None
    found: List[float] = []
    seen = set()
    for period in PERIODS:
        for entry in _period(my_snapshot, period).get("top_artists") or []:
            if not isinstance(entry, dict):
                continue
            key = artist_key(entry)
            if key in seen:
                continue
            seen.add(key)
            # explicit None checks, never `or`: the 0th percentile is a
            # real answer (the most mainstream artist there is) and a
            # falsy chain would drop it or fall through to the name key
            pct = lookup.get(str(entry.get("mbid") or ""))
            if pct is None:
                pct = lookup.get(normalize_name(entry.get("name")))
            if pct is not None:
                found.append(pct)
    if not found:
        return None
    found.sort()
    mid = len(found) // 2
    median = found[mid] if len(found) % 2 else (found[mid - 1] + found[mid]) / 2
    return round(median, 1)


def _snapshot_tracks(snapshot: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for period in PERIODS:
        for entry in _period(snapshot, period).get("top_tracks") or []:
            if isinstance(entry, dict) and entry.get("title"):
                key = track_key(entry)
                if key not in seen:
                    seen.add(key)
                    out.append(entry)
    return out


def _track_alias_map(*snapshots: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """normalized title|artist -> recording mbid, learned from any
    snapshot track entry that carries both, so a track one side knows
    by mbid and the other by name only still dedupes to one blend item"""
    out: Dict[str, str] = {}
    for snap in snapshots:
        for period in PERIODS:
            for entry in _period(snap, period).get("top_tracks") or []:
                if isinstance(entry, dict) and entry.get("recording_mbid"):
                    name_form = (f"name:{normalize_name(entry.get('title'))}"
                                 f"|{normalize_name(entry.get('artist'))}")
                    out.setdefault(name_form, str(entry["recording_mbid"]).strip())
    return out


def _canonical_track_key(entry: Dict[str, Any], alias: Dict[str, str]) -> str:
    mbid = str(entry.get("recording_mbid") or "").strip()
    if mbid:
        return f"mbid:{mbid}"
    name_form = (f"name:{normalize_name(entry.get('title'))}"
                 f"|{normalize_name(entry.get('artist'))}")
    known = alias.get(name_form)
    return f"mbid:{known}" if known else name_form


def build_blend(my_snapshot: Optional[Dict[str, Any]], their_snapshot: Optional[Dict[str, Any]],
                my_library_lookup: Callable[[Dict[str, Any]], Optional[int]]) -> List[Dict[str, Any]]:
    """an ordered blend of both snapshots' top tracks: the two lists
    interleaved, then the shared-artist deep cuts (tracks by artists
    both snapshots name, past the interleaved head). each item is
    marked owned (with the local track id my_library_lookup found) or
    missing. at most MAX_BLEND_TRACKS items"""
    mine, theirs = _snapshot_tracks(my_snapshot), _snapshot_tracks(their_snapshot)
    artist_alias = _artist_alias_map(my_snapshot, their_snapshot)
    track_alias = _track_alias_map(my_snapshot, their_snapshot)
    my_artists = set()
    their_artists = set()
    for period in PERIODS:
        my_artists |= set(_artist_counts(my_snapshot, period, artist_alias))
        their_artists |= set(_artist_counts(their_snapshot, period, artist_alias))
    shared_artists = my_artists & their_artists

    ordered: List[Any] = []
    for i in range(max(len(mine), len(theirs))):
        if i < len(mine):
            ordered.append((mine[i], "mine"))
        if i < len(theirs):
            ordered.append((theirs[i], "theirs"))
    head: List[Any] = []
    deep: List[Any] = []
    seen = set()
    for entry, source in ordered:
        key = _canonical_track_key(entry, track_alias)
        if key in seen:
            continue
        seen.add(key)
        # a snapshot track names its artist by name only (there is no
        # artist_mbid field on track entries): the shared-artist check
        # goes through the alias map learned from both snapshots' top
        # artists, the same canonical form _artist_counts produced
        artist_mbid = artist_alias.get(normalize_name(entry.get("artist")))
        artist_form = f"mbid:{artist_mbid}" if artist_mbid else f"name:{normalize_name(entry.get('artist'))}"
        if len(head) < 50 or artist_form not in shared_artists:
            head.append((entry, source))
        else:
            deep.append((entry, source))
    out: List[Dict[str, Any]] = []
    for entry, source in head + deep:
        local_id = None
        try:
            local_id = my_library_lookup(entry)
        except Exception:  # noqa: BLE001 - a failed lookup is a missing track, not a failed blend
            local_id = None
        item: Dict[str, Any] = {"title": str(entry.get("title") or ""),
                                "artist": str(entry.get("artist") or ""),
                                "album": str(entry.get("album") or ""),
                                "duration_ms": int(entry.get("duration_ms") or 0),
                                "owned": local_id is not None,
                                "local_track_id": local_id,
                                "source": source}
        if entry.get("recording_mbid"):
            item["recording_mbid"] = str(entry["recording_mbid"])
        if entry.get("release_group_mbid"):
            item["release_group_mbid"] = str(entry["release_group_mbid"])
        out.append(item)
        if len(out) >= MAX_BLEND_TRACKS:
            break
    return out


__all__ = ["artist_key", "build_blend", "genre_lift", "in_their_rotation", "normalize_name",
           "obscurity_percentile", "taste_breakdown", "taste_match", "track_key"]
