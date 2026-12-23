"""the library sorted into groups of songs that belong together.

a genre tag puts a ballad next to a stomper because one band made both. these
groups start from how songs sound (the sonic index) and use the tags to keep a
group about one kind of music, so "dark, driving techno" and "warm, slow
techno" come out as two groups and an acoustic song by a metal band lands with
the acoustic ones.

one set for the whole server, worked out in the background: a few seconds of
arithmetic over fingerprints that already exist, no audio is read. a group
keeps its id while it stays mostly the same songs, so a mix you liked last
week is still there after new music arrives. each profile's mixes are drawn
from these in core/personalized/sound_mixes.py.
"""

from __future__ import annotations

import json
import math
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from utils.logging_config import get_logger

logger = get_logger("analysis.sound_groups")

STORE_KEY = "sound_groups_v1"
VERSION = 1
MIN_SONGS = 300              # fewer analysed songs than this isn't a library to sort yet
SAMPLE = 24000               # songs sorted; the rest join their nearest group
PER_ARTIST_SAMPLE = 60       # one huge discography mustn't become ten groups
SONGS_PER_GROUP = 220
MAX_GROUPS = 110
TAG_WEIGHT = 0.8
KEEP = 300                   # songs remembered per group, the closest first
KEEP_PER_ARTIST = 8
MIN_GROUP = 30
MIN_ARTISTS = 8
SAME_GROUP = 0.93            # two centres closer than this are one group
CARRY = 0.35                 # this much of an old group's songs: it's that group, grown
MIN_MS, MAX_MS = 90_000, 480_000
STALE_DAYS = 7
GROWN = 1.15

SKIP_TAGS = {"holiday", "christmas", "xmas", "audiobook", "audiobooks", "podcast", "spoken word", "spoken",
             "comedy", "stand-up", "children's music", "kids", "non-music", "asmr", "sound effects", "white noise"}
# tags that say nothing about how it sounds
NOT_A_STYLE = {"music", "seen live", "favorites", "favourites", "favorite", "albums i own", "male vocalists",
               "female vocalists", "male vocalist", "female vocalist", "under 2000 listeners", "american", "british",
               "usa", "uk", "german", "french", "swedish", "canadian", "australian", "other", "various", "compilation",
               "awesome", "love", "beautiful", "cool", "epic", "good", "best", "all", "remix", "remixes", "single",
               "ep", "album", "singer-songwriters", "spotify", "vinyl", "cover", "covers", "live", "misc", "unknown"}


# one spelling for a style, on top of the pairs core/library2/genre_source knows
SPELLED = {"rap": "hip-hop", "hip-hop & rap": "hip-hop", "hip hop/rap": "hip-hop", "instrumental hip hop":
           "instrumental hip-hop", "electronica": "electronic", "rhythm and blues": "r&b", "pop/rock": "pop rock",
           "pop-rock": "pop rock", "funk / soul": "funk", "funk/soul": "funk", "stage & screen": "soundtrack",
           "score": "soundtrack", "original score": "soundtrack", "singer/songwriter": "singer-songwriter",
           "folk, world, & country": "folk", "lofi": "lo-fi", "lo-fi beat": "lo-fi", "lofi hip hop": "lo-fi",
           "lo-fi hip hop": "lo-fi", "drum n bass": "drum & bass", "drum and bass": "drum & bass",
           "dnb": "drum & bass", "alternative": "alternative", "alt rock": "alternative rock",
           "synth-pop": "synthpop", "synth pop": "synthpop", "electro-pop": "electropop", "trip hop": "trip-hop",
           "nu disco": "nu-disco", "chill out": "chillout", "indie-pop": "indie pop", "indie-rock": "indie rock"}


def _spell(tag: str) -> str:
    from core.library2.genre_source import UNIFIED_NAMES
    tag = " ".join(str(tag).lower().split())
    # electro and electronic are two sounds here, whatever a genre list calls them
    known = UNIFIED_NAMES.get(tag, tag).lower() if tag != "electro" else tag
    return SPELLED.get(known, known)


def _tags(raw: Any) -> List[str]:
    if not raw:
        return []
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        items = str(raw).split(",")
    if not isinstance(items, list):
        return []
    return list(dict.fromkeys(_spell(t) for t in items if isinstance(t, str) and t.strip()))


def _is_style(tag: str, artists: Set[str]) -> bool:
    return (2 < len(tag) <= 28 and tag not in NOT_A_STYLE and tag not in artists
            and not tag.replace("s", "").isdigit())


def load_facts(conn, ids: Sequence[int]) -> Dict[int, Dict[str, Any]]:
    """length, year and weighted tags for these songs. last.fm's tags describe
    the record best, the album's genres next, the artist's last"""
    out: Dict[int, Dict[str, Any]] = {}
    albums: Dict[int, Tuple[Dict[str, float], Optional[int]]] = {}
    for i in range(0, len(ids), 800):
        chunk = [int(t) for t in ids[i:i + 800]]
        songs = conn.execute(
            "SELECT t.id, t.duration, t.album_id FROM lib2_tracks t "
            f"WHERE t.id IN ({','.join('?' * len(chunk))})", chunk).fetchall()
        need = sorted({int(r[2]) for r in songs if r[2] is not None} - set(albums))
        for j in range(0, len(need), 800):
            part = need[j:j + 800]
            for r in conn.execute(
                    "SELECT al.id, al.genres, ar.genres, json_extract(al.enrichment, '$.lastfm.tags'), "
                    "COALESCE(CAST(substr(al.release_date, 1, 4) AS INTEGER), al.year), al.year, ar.name "
                    "FROM lib2_albums al LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                    f"WHERE al.id IN ({','.join('?' * len(part))})", part):
                names = {str(r[6] or "").casefold()}
                weights: Dict[str, float] = {}
                for raw, first, step in ((r[3], 1.0, 0.12), (r[1], 0.8, 0.05), (r[2], 0.5, 0.05)):
                    for n, tag in enumerate(_tags(raw)[:8]):
                        if tag in SKIP_TAGS or _is_style(tag, names):
                            weights[tag] = max(weights.get(tag, 0.0), first - step * n)
                year = r[4] or r[5]
                albums[int(r[0])] = (weights, int(year) if year and 1900 < int(year) < 2100 else None)
        for tid, duration, album in songs:
            tags, year = albums.get(int(album) if album is not None else -1, ({}, None))
            out[int(tid)] = {"ms": int(duration or 0), "tags": tags, "year": year}
    return out


def _centres(F: np.ndarray, start: np.ndarray, rounds: int = 16) -> np.ndarray:
    """spherical k-means from these starting points"""
    C = start.copy()
    last = None
    for _ in range(rounds):
        S = F @ C.T
        lab = S.argmax(1)
        if last is not None and (lab != last).mean() < 0.002:
            break
        last = lab
        new = np.zeros_like(C)
        np.add.at(new, lab, F)
        size = np.linalg.norm(new, axis=1)
        gone = size < 1e-6
        if gone.any():
            # an empty group starts again from the songs nobody holds well
            new[gone] = F[np.argsort(S.max(1))[: int(gone.sum())]]
        C = new / (np.linalg.norm(new, axis=1, keepdims=True) + 1e-9)
    return C


def _start(F: np.ndarray, ids: np.ndarray, k: int, before: Sequence[Dict[str, Any]],
           rng: np.random.Generator) -> np.ndarray:
    """last time's groups first (where their songs sit now), then songs far
    from every start so far, so small styles get one of their own"""
    at = {int(t): i for i, t in enumerate(ids)}
    centres = []
    for g in before[:k]:
        rows = [at[t] for t in g.get("songs") or [] if t in at]
        if len(rows) >= MIN_GROUP // 2:
            c = F[rows].mean(0)
            centres.append(c / (np.linalg.norm(c) + 1e-9))
    if not centres:
        centres.append(F[int(rng.integers(len(F)))])
    near = np.max(F @ np.array(centres).T, axis=1)
    while len(centres) < k:
        p = np.maximum(1.0 - near, 0.0) ** 2
        total = p.sum()
        i = int(rng.choice(len(F), p=p / total)) if total > 0 else int(rng.integers(len(F)))
        centres.append(F[i])
        near = np.maximum(near, F @ F[i])
    return np.array(centres, np.float32)


# ── what a group is called ──────────────────────────────────────────────────

# a word and the measures it stands for (+1 high, -1 low). plain words for what
# was measured; one that needs two measures wins only when both are there
CUES: Tuple[Tuple[str, Dict[str, int]], ...] = (
    ("Loud", {"loud": 1}), ("Quiet", {"loud": -1}), ("Bright", {"bright": 1}), ("Warm", {"bright": -1}),
    ("Gritty", {"noisy": 1}), ("Smooth", {"noisy": -1}), ("Bass-heavy", {"bass": 1}), ("Light", {"bass": -1}),
    ("Punchy", {"drums": 1}), ("Drifting", {"drums": -1}), ("Dramatic", {"range": 1}), ("Steady", {"range": -1}),
    ("Moody", {"minor": 1}), ("Sunny", {"minor": -1}), ("Fast", {"tempo": 1}), ("Slow", {"tempo": -1}),
    ("Driving", {"tempo": 1, "drums": 1}), ("Heavy", {"loud": 1, "noisy": 1}), ("Big", {"loud": 1, "bright": 1}),
    ("Mellow", {"loud": -1, "bright": -1}), ("Gentle", {"loud": -1, "drums": -1}),
    ("Dreamy", {"drums": -1, "noisy": -1}), ("Upbeat", {"tempo": 1, "minor": -1}),
    ("Late-night", {"bright": -1, "minor": 1}), ("Deep", {"bass": 1, "bright": -1}),
    ("Airy", {"bass": -1, "bright": 1}), ("Raw", {"noisy": 1, "range": 1}),
    ("Slow-burning", {"tempo": -1, "minor": 1}), ("Bouncy", {"drums": 1, "minor": -1}),
    ("Hushed", {"loud": -1, "noisy": -1}), ("Laid-back", {"tempo": -1, "loud": -1}),
    ("Hard-hitting", {"drums": 1, "loud": 1}), ("Stripped-back", {"loud": -1, "range": 1}),
)
AXES = ("loud", "bright", "noisy", "bass", "drums", "range", "minor", "tempo")
SHOUT = {"edm", "idm", "uk", "r&b", "ebm", "us", "nyc", "ost", "aor", "opm", "mpb"}


def _title_case(tag: str) -> str:
    def word(w: str) -> str:
        if w in SHOUT:
            return w.upper()
        return "-".join(p.upper() if p in SHOUT else p[:1].upper() + p[1:] for p in w.split("-"))
    return " ".join(word(w) for w in tag.split())


def _cues(gap: Dict[str, float], used: Counter) -> List[str]:
    """the words that fit, best first. a word half the shelf already has gives
    way to one that fits nearly as well"""
    scored = []
    for word, needs in CUES:
        parts = [sign * gap.get(axis, 0.0) for axis, sign in needs.items()]
        fit = min(parts) * (1.25 if len(parts) > 1 else 1.0) + 0.25 * sum(parts) / len(parts)
        scored.append((fit - 0.06 * used[word], word))
    return [w for _s, w in sorted(scored, key=lambda x: -x[0])]


def name_groups(groups: List[Dict[str, Any]], before: Sequence[Dict[str, Any]] = ()) -> None:
    """a title for each, no two alike: the style its songs share more than the
    library does, and a word for what sets it apart from the other groups of
    that style. a group that was here before keeps its name while its style
    is still the same"""
    old = {g.get("id"): g for g in before}
    taken: Set[str] = set()
    used: Counter = Counter()
    for g in groups:
        was = old.get(g.get("id")) or {}
        if was.get("title") and was.get("styles", [])[:1] == g["styles"][:1] and was["title"].casefold() not in taken:
            g["title"] = was["title"]
            taken.add(g["title"].casefold())
            used[was.get("cue") or ""] += 1
            g["cue"] = was.get("cue")
    by_style: Dict[str, List[Dict[str, Any]]] = {}
    for g in groups:
        by_style.setdefault(g["styles"][0] if g["styles"] else "", []).append(g)
    for style, same in sorted(by_style.items(), key=lambda kv: (len(kv[1]), kv[0])):
        middle = {k: float(np.mean([g["feel"].get(k, 0.0) for g in same])) for k in AXES}
        for g in sorted(same, key=lambda g: (-g["size"], g.get("id") or "")):
            if g.get("title"):
                continue
            # against its own kind when there are several, else against the library
            gap = {k: g["feel"].get(k, 0.0) - (middle[k] if len(same) > 2 else 0.0) for k in AXES}
            words = _cues(gap, used)
            base = _title_case(style) if style else "Mixed Styles"
            second = _title_case(g["styles"][1]) if len(g["styles"]) > 1 else ""
            tries = [(w, f"{w} {base}") for w in words[:4]]
            if second:
                tries += [(w, f"{w} {base} & {second}") for w in words[:2]]
            tries += [(w, f"{w} {base}") for w in words[4:10]]
            tries += [(a, f"{a}, {b} {base}") for a in words[:4] for b in words[:6] if a != b]
            cue, title = next(((w, t) for w, t in tries if t.casefold() not in taken),
                              (words[0], f"{words[0]} {base} {len(taken) + 1}"))
            taken.add(title.casefold())
            used[cue] += 1
            g["title"], g["cue"] = title, cue


def _describe(rows: np.ndarray, facts: List[Dict[str, Any]], feel: Optional[np.ndarray], bpm: np.ndarray,
              common: Counter, total: int) -> Dict[str, Any]:
    from core.analysis.features import FEEL
    votes: Counter = Counter()
    for i in rows:
        votes.update(facts[i]["tags"])
    n = len(rows)
    # shared by much of the group and rarer outside it
    lift = {t: (v / n) * math.log((v / n) / (common[t] / total) + 1e-9) for t, v in votes.items() if v / n >= 0.18}
    styles = [t for t, s in sorted(lift.items(), key=lambda kv: -kv[1]) if s > 0][:3]
    # "house" adds nothing after "deep house", nor the other way round
    kept: List[str] = []
    for t in styles:
        if not any(set(t.split()) <= set(k.split()) or set(k.split()) <= set(t.split()) for k in kept):
            kept.append(t)
    years = [facts[i]["year"] for i in rows if facts[i]["year"]]
    decade = None
    if len(years) >= n * 0.5:
        d, c = Counter(y // 10 * 10 for y in years).most_common(1)[0]
        decade = int(d) if c / len(years) >= 0.6 else None
    beat = bpm[rows]
    beat = beat[np.isfinite(beat)]
    return {"styles": kept, "decade": decade,
            "bpm": round(float(np.median(beat))) if len(beat) else None,
            "feel": {k: round(float(feel[rows, j].mean()), 3) for j, k in enumerate(FEEL)} if feel is not None else {}}


def group_library(idx: Any, facts: Dict[int, Dict[str, Any]], before: Sequence[Dict[str, Any]] = (),
                  *, seed: int = 7) -> List[Dict[str, Any]]:
    """the groups: {id, title, styles, decade, bpm, feel, size, artists, songs}"""
    rng = np.random.default_rng(seed)
    songs = [facts.get(int(t)) or {"ms": 0, "tags": {}, "year": None} for t in idx.ids]
    ok = np.array([(not f["ms"] or MIN_MS <= f["ms"] <= MAX_MS) and not (SKIP_TAGS & set(f["tags"]))
                   and int(idx.artist[i]) != -1 for i, f in enumerate(songs)], bool)
    usable = np.where(ok)[0]
    if len(usable) < MIN_SONGS:
        return []
    # the sorting set: at most so many per artist, one copy of each song
    pick, per, seen = [], Counter(), set()
    for i in rng.permutation(usable):
        a, key = int(idx.artist[i]), (int(idx.artist[i]), idx.title[i])
        if per[a] >= PER_ARTIST_SAMPLE or (idx.title[i] and key in seen):
            continue
        per[a] += 1
        seen.add(key)
        pick.append(int(i))
        if len(pick) >= SAMPLE:
            break
    rows = np.sort(np.array(pick))
    common: Counter = Counter()
    for i in rows:
        common.update(songs[i]["tags"])
    vocab = {t: n for n, (t, c) in enumerate((common.most_common(300))) if c >= max(5, len(rows) * 0.0008)}

    def blended(at: np.ndarray) -> np.ndarray:
        T = np.zeros((len(at), max(1, len(vocab))), np.float32)
        for r, i in enumerate(at):
            for t, w in songs[i]["tags"].items():
                if t in vocab:
                    T[r, vocab[t]] = w * math.log(1 + len(rows) / common[t])
        T /= np.linalg.norm(T, axis=1, keepdims=True) + 1e-9
        F = np.hstack([idx.vecs[at], TAG_WEIGHT * T]).astype(np.float32)
        return F / (np.linalg.norm(F, axis=1, keepdims=True) + 1e-9)

    F = blended(rows)
    k = int(np.clip(len(rows) // SONGS_PER_GROUP, 6, MAX_GROUPS))
    C = _centres(F, _start(F, idx.ids[rows], k, before, rng))
    # two centres in the same place are one group, the fuller one stays
    size = np.bincount((F @ C.T).argmax(1), minlength=len(C))
    keep: List[int] = []
    for j in np.argsort(-size, kind="stable"):
        if size[j] >= MIN_GROUP // 2 and all(float(C[j] @ C[h]) < SAME_GROUP for h in keep):
            keep.append(int(j))
    C = C[keep]
    # everyone joins, the songs left out of the sorting too
    near = np.empty(len(usable), np.float32)
    lab = np.empty(len(usable), np.int32)
    for i in range(0, len(usable), 8000):
        S = blended(usable[i:i + 8000]) @ C.T
        lab[i:i + 8000] = S.argmax(1)
        near[i:i + 8000] = S.max(1)
    out: List[Dict[str, Any]] = []
    for j in range(len(C)):
        mine = np.where(lab == j)[0]
        mine = mine[np.argsort(-near[mine], kind="stable")]
        chosen, artists, titles = [], Counter(), set()
        for m in mine:
            i = int(usable[m])
            a, key = int(idx.artist[i]), (int(idx.artist[i]), idx.title[i])
            if artists[a] >= KEEP_PER_ARTIST or (idx.title[i] and key in titles):
                continue
            artists[a] += 1
            titles.add(key)
            chosen.append((i, float(near[m])))
            if len(chosen) >= KEEP:
                break
        if len(chosen) < MIN_GROUP or len(artists) < MIN_ARTISTS:
            continue
        at = np.array([i for i, _s in chosen])
        g = _describe(at, songs, idx.feel, idx.bpm, common, len(rows))
        # tempo as a feel: how far from the library's middle, in 20 bpm steps
        mid = float(np.nanmedian(idx.bpm)) if np.isfinite(idx.bpm).any() else 0.0
        g["feel"]["tempo"] = round((g["bpm"] - mid) / 20.0, 3) if g["bpm"] and mid else 0.0
        g.update(size=int(len(mine)), artists=len(artists), songs=[int(idx.ids[i]) for i in at],
                 close=[round(s, 3) for _i, s in chosen])
        out.append(g)
    _carry_ids(out, before)
    name_groups(out, before)
    out.sort(key=lambda g: (-g["size"], g["id"]))
    return out


def _carry_ids(groups: List[Dict[str, Any]], before: Sequence[Dict[str, Any]]) -> None:
    """a group that's mostly an old one keeps its id. best overlap first, each
    old id once"""
    pairs = []
    old = [(g["id"], set(g.get("songs") or [])) for g in before if g.get("id")]
    for n, g in enumerate(groups):
        mine = set(g["songs"])
        for gid, theirs in old:
            share = len(mine & theirs) / max(1, min(len(mine), len(theirs)))
            if share >= CARRY:
                pairs.append((share, n, gid))
    used: Set[str] = set()
    for _share, n, gid in sorted(pairs, key=lambda p: (-p[0], p[1])):
        if "id" not in groups[n] and gid not in used:
            groups[n]["id"] = gid
            used.add(gid)
    for g in groups:
        g.setdefault("id", uuid.uuid4().hex[:10])


# ── stored, and built in the background ─────────────────────────────────────

_building = threading.Lock()


def stored(db: Any) -> Optional[Dict[str, Any]]:
    try:
        p = db.get_curated_playlist(STORE_KEY, 1)
    except Exception as exc:  # noqa: BLE001 - an unreadable copy is built again
        logger.debug("stored sound groups unreadable: %s", exc)
        return None
    return p if isinstance(p, dict) and p.get("v") == VERSION else None


def build(db: Any) -> Dict[str, Any]:
    from core.analysis import sonic
    from core.library_scope import library_scope
    started = time.time()
    idx = sonic.get_index(db)
    before = (stored(db) or {}).get("groups") or []
    groups: List[Dict[str, Any]] = []
    if len(idx.ids) >= MIN_SONGS:
        with library_scope(None), db._get_connection() as conn:
            facts = load_facts(conn, idx.ids.tolist())
        groups = group_library(idx, facts, before)
    payload = {"v": VERSION, "groups": groups, "analysed": int(len(idx.ids)),
               "built_at": datetime.now(timezone.utc).isoformat()}
    db.save_curated_playlist(STORE_KEY, payload, 1)
    logger.info("sorted %s songs into %s sound groups in %.1fs", len(idx.ids), len(groups), time.time() - started)
    return payload


def is_due(payload: Optional[Dict[str, Any]], analysed: int) -> bool:
    """a week old, or the analysis has got a good way further since"""
    if not payload:
        return analysed >= MIN_SONGS
    before = int(payload.get("analysed") or 0)
    if analysed >= MIN_SONGS and analysed >= before * GROWN + 50:
        return True
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(str(payload.get("built_at")))
    except ValueError:
        return True
    return age.days >= STALE_DAYS and analysed != before


def analysed_count(db: Any) -> int:
    from core.analysis.features import FEATURE_VERSION
    try:
        with db._get_connection() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM sonic_embeddings WHERE feature_version >= ?",
                                    (FEATURE_VERSION,)).fetchone()[0])
    except Exception:  # noqa: BLE001 - no analysis tables yet
        return 0


def get_groups(db: Any, *, wait: bool = False) -> Dict[str, Any]:
    """{"groups", "analysed", "building"}: what's stored, at once. a build
    that's due runs in the background (``wait`` runs it here)"""
    payload = stored(db)
    count = analysed_count(db)
    due = is_due(payload, count)
    if due and wait:
        with _building:
            payload = stored(db)
            if is_due(payload, count):
                payload = build(db)
        due = False
    elif due and _building.acquire(blocking=False):
        def run():
            try:
                build(db)
            except Exception as exc:  # noqa: BLE001 - the old groups still serve
                logger.warning("sound groups build failed: %s", exc)
            finally:
                _building.release()
        threading.Thread(target=run, name="sound-groups", daemon=True).start()
    return {"groups": (payload or {}).get("groups") or [], "analysed": count,
            "building": due, "needed": MIN_SONGS, "built_at": (payload or {}).get("built_at")}


__all__ = ["get_groups", "group_library", "load_facts", "name_groups", "build", "is_due", "MIN_SONGS"]
