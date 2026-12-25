"""sound mixes: playlists of songs that belong together, from your own library.

the groups come from core/analysis/sound_groups.py (one set for the server).
this is one profile's shelf of them: the groups nearest what it's been
playing lead, the rest take turns week by week, so a big library shows a
different side of itself every monday. each mix draws from its group leaning
on the songs at its heart, a little on what you like, away from what you heard
this week, and plays in an order that flows.

every song is one you own. a shelf keeps for the week, or until the groups,
the blocklist or what the profile may play change.
"""

from __future__ import annotations

import hashlib
import math
import random
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from utils.logging_config import get_logger

logger = get_logger("personalized.sound_mixes")

CURATED_KEY = "sound_mixes_v1"
VERSION = 2                  # v2: cards carry cue/reason_lead so names can be localized
SHELF = 18                   # mixes on the shelf
YOURS = 6                    # of them, picked by what you've been playing
PER_STYLE = 3                # mixes of one style at most
SIZE = 50
MIN_TRACKS = 15
DRAW_FROM = 200              # the songs nearest a group's heart
PER_ARTIST = 3
LATELY_DAYS = 120
FEW_PLAYS = 60               # fewer plays lately than this: look at all of them


def week_of(today: date) -> str:
    y, w, _d = today.isocalendar()
    return f"{y}-w{w:02d}"


def seed_of(*parts: Any) -> int:
    return int(hashlib.sha1(":".join(str(p) for p in parts).encode()).hexdigest()[:12], 16)


def _artist_plays(conn, owner: int, now: datetime) -> Dict[int, int]:
    """library artist id -> plays lately (all time when there are few)"""
    from core.personalized.left_out import plays_from
    sql = ("SELECT al.primary_artist_id, COUNT(*) FROM " + plays_from(conn) + " h "
           "JOIN lib2_tracks t ON t.id = h.lib2_track_id JOIN lib2_albums al ON al.id = t.album_id "
           "WHERE h.profile_id = ? {since} GROUP BY al.primary_artist_id")
    since = (now - timedelta(days=LATELY_DAYS)).isoformat(sep=" ", timespec="seconds")
    out = {int(r[0]): int(r[1]) for r in conn.execute(sql.format(since="AND h.played_at >= ?"), (owner, since))
           if r[0] is not None}
    if sum(out.values()) < FEW_PLAYS:
        out = {int(r[0]): int(r[1]) for r in conn.execute(sql.format(since=""), (owner,)) if r[0] is not None}
    return out


def artists_of(conn, ids: Sequence[int]) -> Dict[int, int]:
    out: Dict[int, int] = {}
    for i in range(0, len(ids), 800):
        chunk = list(ids[i:i + 800])
        out.update((int(r[0]), int(r[1])) for r in conn.execute(
            "SELECT t.id, al.primary_artist_id FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
            f"WHERE t.id IN ({','.join('?' * len(chunk))})", chunk) if r[1] is not None)
    return out


def closeness(group: Dict[str, Any], artist: Dict[int, int], plays: Dict[int, int]) -> float:
    """how much of a group is by artists you play, big discographies held to a
    few songs so one favourite band isn't the whole answer"""
    songs = Counter(artist[t] for t in group.get("songs") or [] if t in artist)
    total = sum(min(n, 4) for n in songs.values())
    if not total:
        return 0.0
    return sum(min(n, 4) * math.log1p(plays.get(a, 0)) for a, n in songs.items()) / total


def choose(groups: Sequence[Dict[str, Any]], score: Dict[str, float], week: str, profile_id: int) -> List[Dict[str, Any]]:
    """this week's shelf: yours first, then a turn of the rest"""
    styles: Counter = Counter()
    out: List[Dict[str, Any]] = []

    def take(g: Dict[str, Any], limit: int, yours: bool) -> None:
        style = (g.get("styles") or [""])[0]
        if len(out) < limit and styles[style] < PER_STYLE - (1 if yours else 0):
            styles[style] += 1
            out.append({**g, "yours": yours})

    ranked = sorted(groups, key=lambda g: (-score.get(g["id"], 0.0), g["id"]))
    for g in ranked:
        if score.get(g["id"], 0.0) > 0:
            take(g, YOURS, True)
    have = {g["id"] for g in out}
    top = max(score.values(), default=0.0) or 1.0

    def turn(g: Dict[str, Any]) -> float:
        rng = random.Random(seed_of(week, profile_id, g["id"]))
        return rng.random() ** (1.0 / (0.4 + score.get(g["id"], 0.0) / top))
    for g in sorted((g for g in groups if g["id"] not in have), key=lambda g: -turn(g)):
        take(g, SHELF, False)
    return out


def _names(rows: Sequence[Dict[str, Any]], few: int = 3) -> str:
    names = [n for n, _c in Counter(r["artist"] for r in rows if r.get("artist")).most_common(few)]
    return ", ".join(names) + (" and more" if len({r["artist"] for r in rows}) > len(names) else "")


def mix_track(r: Dict[str, Any]) -> Dict[str, Any]:
    """a daily mix's track shape, so every surface that shows one shows this.
    the library id comes along: it plays exactly this file"""
    from core.metadata import normalize_image_url
    cover = normalize_image_url(r["image_url"]) if r.get("image_url") else None
    return {
        "name": r["title"], "artists": [{"name": r["artist"]}],
        "album": {"name": r.get("album") or "", "images": [{"url": cover}] if cover else []},
        "duration_ms": int(r.get("duration") or 0), "play_count": r.get("play_count") or 0,
        "owned": True, "lib2_track_id": int(r["id"]),
    }


class Drawer:
    """one profile's rules and listening, read once for a whole shelf"""

    def __init__(self, database, profile_id: int, now: datetime):
        from core.discovery.blocked import BlockedArtists
        from core.discovery.feedback import Taste
        from core.holiday_music import policy
        from core.listening_scope import listening_owner
        from core.radio.smart import visible_to_me
        self.db, self.profile_id, self.now = database, int(profile_id), now
        self.blocked = BlockedArtists.load(database, profile_id)
        self.skip = self.blocked.library_artist_ids()
        self.taste = Taste.load(database, profile_id)
        self.holiday = policy(database)
        self.allow = visible_to_me(database)
        self.owner = listening_owner(database, profile_id)
        self.rows: Dict[int, Dict[str, Any]] = {}
        self.heard: Dict[int, Tuple[int, float]] = {}
        self.heard_all = False       # whoever set ``heard`` read every play already

    def load(self, conn, ids: Sequence[int]) -> None:
        from core.radio.smart import listening, rows_for
        need = [t for t in dict.fromkeys(ids) if t not in self.rows]
        if self.allow is not None and need:
            ok = self.allow(need)
            need = [t for t in need if t in ok]
        self.rows.update(rows_for(conn, need))
        if not self.heard_all:
            self.heard.update(listening(conn, self.owner, need, self.now))

    def usable(self, track_id: int) -> bool:
        """loaded, not by an artist you blocked, and no christmas in july"""
        from core.radio.smart import _holiday_row
        r = self.rows.get(track_id)
        return bool(r) and r["artist_id"] not in self.skip and self.holiday.keep(_holiday_row(r))

    def draw(self, group: Dict[str, Any], week: str, idx: Any) -> List[Dict[str, Any]]:
        from core.discovery.moods import is_song
        from core.radio.smart import draw, flow, listening_factor
        songs = [t for t in (group.get("songs") or [])[:DRAW_FROM] if t in self.rows]
        pool, weight = [], {}
        for n, t in enumerate(songs):
            r = self.rows[t]
            if not self.usable(t) or not is_song(r["title"] or ""):
                continue
            pool.append(r)
            weight[t] = ((1.0 - 0.6 * n / max(1, len(songs))) * listening_factor(*self.heard.get(t, (0, 9999.0)))
                         * self.taste.artist_factor(r["artist"]))
        rng = random.Random(seed_of(week, self.profile_id, group["id"], "songs"))
        picked = draw(pool, weight, SIZE, rng, artist_cap=PER_ARTIST)
        return flow(picked, idx) if len(picked) >= MIN_TRACKS else []


def _title_tail(group: Dict[str, Any]) -> str:
    """the style part of a group's English title: 'Heavy House & Disco' -> 'House & Disco'"""
    cue, title = str(group.get("cue") or ""), str(group.get("title") or "")
    if cue and title.startswith(cue):
        return title[len(cue):].strip().lstrip(",").strip()
    return ""


def card(group: Dict[str, Any], rows: Sequence[Dict[str, Any]], plays: Optional[Dict[int, int]] = None) -> Dict[str, Any]:
    facts = [f"{group['bpm']} bpm" if group.get("bpm") else "",
             f"mostly {group['decade']}s" if group.get("decade") else ""]
    known = [r["artist"] for r in rows if plays and plays.get(r["artist_id"], 0) >= 5]
    lead = list(dict.fromkeys(known))[:2]
    return {
        "key": f"sound_{group['id']}", "name": group["title"], "subtitle": _names(rows),
        "about": " · ".join(f for f in facts if f), "styles": group.get("styles") or [],
        "cue": group.get("cue") or None,
        "style_title": (_title_tail(group) or None) if (group.get("styles") or []) else None,
        "reason": f"Because you play {' and '.join(lead)}" if group.get("yours") and lead else None,
        "reason_lead": lead if group.get("yours") and lead else None,
        "yours": bool(group.get("yours")), "songs_in_group": group.get("size") or 0,
        "tracks": [mix_track(r) for r in rows],
    }


def sonic_index(database) -> Any:
    try:
        from core.analysis import sonic
        return sonic.get_index(database)
    except Exception as exc:  # noqa: BLE001 - only the order needs it
        logger.debug("sound mixes without the index: %s", exc)
        return None


def _rules_key(drawer_allow: Any) -> str:
    if drawer_allow is None:
        return "all"
    from core.profile_visibility import current_rules
    r = current_rules()
    return f"{r.music_allowed}:{r.hide_explicit}:{r.music_scope}"


def generate(database, profile_id: int = 1, *, groups: Optional[List[Dict[str, Any]]] = None,
             now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """this week's shelf for a profile"""
    if groups is None:
        from core.analysis.sound_groups import get_groups
        groups = get_groups(database)["groups"]
    if not groups:
        return []
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    week = week_of(now.date())
    d = Drawer(database, profile_id, now)
    out: List[Dict[str, Any]] = []
    used: Set[int] = set()
    with database._get_connection() as conn:
        plays = _artist_plays(conn, d.owner, now)
        artist = artists_of(conn, sorted({t for g in groups for t in g.get("songs") or []}))
        score = {g["id"]: closeness(g, artist, plays) for g in groups}
        shelf = choose(groups, score, week, d.profile_id)
        d.load(conn, [t for g in shelf for t in (g.get("songs") or [])[:DRAW_FROM]])
    idx = sonic_index(database)
    for g in shelf:
        rows = d.draw(g, week, idx)
        if rows:
            used.update(int(r["id"]) for r in rows)
            out.append(card(g, rows, plays))
    logger.debug("sound mixes for profile %s: %s mixes, %s songs", profile_id, len(out), len(used))
    return out


def one(database, profile_id: int, group_id: str, *, localize: bool = True) -> Optional[Dict[str, Any]]:
    """one group's mix for this week, on the shelf or not: a synced playlist of
    it keeps renewing after the shelf has moved on"""
    from core.analysis.sound_groups import get_groups
    group = next((g for g in get_groups(database)["groups"] if g["id"] == group_id), None)
    if not group:
        return None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    d = Drawer(database, profile_id, now)
    with database._get_connection() as conn:
        d.load(conn, (group.get("songs") or [])[:DRAW_FROM])
    rows = d.draw(group, week_of(now.date()), sonic_index(database))
    if not rows:
        return None
    made = card(group, rows)
    return localized([made])[0] if localize else made


def get_or_build(database, profile_id: int = 1, *, force: bool = False,
                 localize: bool = True) -> Dict[str, Any]:
    """{"mixes", "building", "analysed", "needed", "week"}"""
    from core.analysis.sound_groups import get_groups
    from core.discovery.blocked import BlockedArtists
    from core.radio.smart import visible_to_me
    state = get_groups(database)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    stamp = {"v": VERSION, "week": week_of(now.date()), "groups": state["built_at"],
             "blocked": BlockedArtists.load(database, profile_id).fingerprint(),
             "rules": _rules_key(visible_to_me(database))}
    answer = {"building": state["building"], "analysed": state["analysed"], "needed": state["needed"],
              "week": stamp["week"]}
    if not state["groups"]:
        return {"mixes": [], **answer}
    if not force:
        try:
            kept = database.get_curated_playlist(CURATED_KEY, profile_id)
        except Exception as exc:  # noqa: BLE001 - a bad stored copy is built again
            logger.debug("stored sound mixes unreadable: %s", exc)
            kept = None
        if isinstance(kept, dict) and all(kept.get(k) == v for k, v in stamp.items()):
            kept_mixes = kept.get("mixes") or []
            return {"mixes": localized(kept_mixes) if localize else kept_mixes,
                    "generated_at": kept.get("generated_at"), **answer}
    mixes = generate(database, profile_id, groups=state["groups"], now=now)
    made = datetime.now(timezone.utc).isoformat()
    try:
        database.save_curated_playlist(CURATED_KEY, {**stamp, "mixes": mixes, "generated_at": made}, profile_id)
    except Exception as exc:  # noqa: BLE001 - serving it matters more than storing it
        logger.warning("sound mixes save failed: %s", exc)
    return {"mixes": localized(mixes) if localize else mixes, "generated_at": made, **answer}


def localized(mixes: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """the shelf in the request's language, on the way out.

    the mixes are kept in English (the names come from the sound groups, the
    reason and the facts are built here), so the stored copy is never
    rewritten — every reader gets the words of its own language.
    """
    from core.i18n import tr

    out: List[Dict[str, Any]] = []
    for mix in mixes or []:
        if not isinstance(mix, dict):
            continue
        item = dict(mix)
        cue = str(item.get("cue") or "")
        if cue:
            key = "discover.sounds.cue." + cue.lower().replace("-", "_").replace(" ", "_")
            word = tr(key)
            if word != key and word != cue:
                styles = item.get("styles") or []
                base = item.get("style_title") or (styles[0] if styles else tr("discover.sounds.mixedStyles"))
                if base and not base.startswith("discover.sounds."):
                    item["name"] = tr("discover.sounds.title", cue=word, style=base)
        subtitle = item.get("subtitle") or ""
        if subtitle.endswith(" and more"):
            item["subtitle"] = tr("discover.sounds.namesAndMore",
                                   names=subtitle[: -len(" and more")])
        lead = item.get("reason_lead")
        if lead:
            joined = tr("discover.sounds.conjunction")
            item["reason"] = tr("discover.sounds.reasonPlayed",
                                 names=f" {joined} ".join(str(n) for n in lead))
        about = item.get("about") or ""
        if about:
            facts = []
            for token in about.split(" · "):
                if token.endswith(" bpm") and token[:-4].replace(".", "", 1).isdigit():
                    facts.append(tr("discover.sounds.aboutBpm", bpm=token[:-4]))
                elif token.startswith("mostly ") and token.endswith("s") and token[7:-1].isdigit():
                    facts.append(tr("discover.sounds.aboutDecade", decade=token[7:-1]))
                elif token:
                    facts.append(token)
            item["about"] = " · ".join(facts)
        out.append(item)
    return out


__all__ = ["CURATED_KEY", "choose", "closeness", "generate", "get_or_build", "localized", "one", "week_of"]
