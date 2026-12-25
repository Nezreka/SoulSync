"""on repeat, repeat rewind, flow and blend: mixes read straight off what you play.

every one of these is owned tracks only. a play in listening_history carries
lib2_track_id when it matched a library track (125k of boulder's 162k do), so
these mixes play the moment you press play, nothing to download first.

- on repeat: what you've played most in the last 30 days.
- repeat rewind: what you had on repeat 2 to 12 months ago and then stopped.
- flow: an endless-feeling queue of your favourites mixed with the corners
  of your library you never play: rarely-played tracks by artists you love,
  and owned tracks by artists similar to them. new every time you press it.
- blend: one mix out of two people's listening. only between profiles that
  each have their own listening history (#1293), and only when both share
  their listening (core.personalized.listening_privacy). the closest tastes
  (most artists in common) get the cards.

more of them, by the hour, by style, by artist, are in
core/personalized/moments.py.

each reads the listening pile the profile owns (core.listening_scope).
"""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

from utils.logging_config import get_logger

logger = get_logger("personalized.for_you")

ON_REPEAT_DAYS = 30
ON_REPEAT_MIN_PLAYS = 2
REWIND_FROM_DAYS = 365
REWIND_QUIET_DAYS = 60
REWIND_MIN_PLAYS = 4
MIX_SIZE = 30
FLOW_SIZE = 60
BLEND_SIZE = 50
BLEND_DAYS = 180
# a mix needs at least this many tracks to be worth a card
MIN_TRACKS = 8


def _stamp(dt: datetime) -> str:
    return dt.strftime('%Y-%m-%d %H:%M:%S')


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _chunks(items: Sequence[Any], n: int) -> Iterable[Sequence[Any]]:
    for i in range(0, len(items), n):
        yield items[i:i + n]


# ── reading ─────────────────────────────────────────────────────────────────

def _plays(conn, owner: int, since: str, until: Optional[str] = None) -> Dict[str, int]:
    """library track id -> plays in [since, until). Library v2: the catalogue
    link is ``lib2_track_id``; ``db_track_id`` is the media server's own id."""
    from core.personalized.left_out import plays_from
    sql = (f"SELECT lib2_track_id, COUNT(*) FROM {plays_from(conn)} "
           "WHERE profile_id = ? AND lib2_track_id IS NOT NULL AND played_at >= ?")
    args: List[Any] = [owner, since]
    if until:
        sql += " AND played_at < ?"
        args.append(until)
    sql += " GROUP BY lib2_track_id"
    return {str(tid): n for tid, n in conn.execute(sql, args).fetchall()}


# Library v2: a track's artist is its first credit, else its album's artist.
_TRACK_ROW_SQL = """
    SELECT t.id, t.title, t.duration, COALESCE(credited.name, ar.name), al.title,
           COALESCE(al.image_url, ar.image_url)
    FROM lib2_tracks t
    JOIN lib2_albums al ON al.id = t.album_id
    JOIN lib2_artists ar ON ar.id = al.primary_artist_id
    LEFT JOIN lib2_artists credited ON credited.id = (
         SELECT ta.artist_id FROM lib2_track_artists ta
          WHERE ta.track_id = t.id
          ORDER BY CASE ta.role WHEN 'primary' THEN 0 ELSE 1 END,
                   ta.position, ta.artist_id LIMIT 1)
"""


def _owned(conn, track_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """library rows for these ids that are actually on disk, mix-track ready."""
    from core.library2.sql_util import owned_sql
    from core.metadata import normalize_image_url
    out: Dict[str, Dict[str, Any]] = {}
    # an album's cover comes back once per track; normalizing it (the image
    # cache registration) is ~0.25ms, ~1.6s of a 7.6k-row for-you build
    covers: Dict[str, Optional[str]] = {}
    for chunk in _chunks(list(track_ids), 900):
        rows = conn.execute(
            f"""{_TRACK_ROW_SQL}
            WHERE {owned_sql('track', 't')}
              AND t.id IN ({','.join('?' * len(chunk))})
            """,
            list(chunk),
        ).fetchall()
        for tid, title, duration, artist, album, cover in rows:
            if not title or not artist:
                continue
            out[str(tid)] = {
                'id': str(tid), 'title': title, 'artist': artist, 'album': album or '',
                'duration': duration or 0,
                'cover': (covers[cover] if cover in covers
                          else covers.setdefault(cover, normalize_image_url(cover))) if cover else None,
            }
    return out


def mix_track(row: Dict[str, Any]) -> Dict[str, Any]:
    """the shape daily mixes and moods use, so the page treats them all alike."""
    return {
        'name': row['title'],
        'artists': [{'name': row['artist']}],
        'album': {'name': row.get('album') or '',
                  'images': [{'url': row['cover']}] if row.get('cover') else []},
        'duration_ms': int(row.get('duration') or 0),
        'owned': True,
    }


# ── picking (pure) ──────────────────────────────────────────────────────────

def ranked(counts: Dict[str, int], owned: Dict[str, Dict[str, Any]], size: int,
           per_artist: int = 3) -> List[Dict[str, Any]]:
    """most-played first, a cap per artist so one artist can't be the whole mix."""
    out: List[Dict[str, Any]] = []
    per: Dict[str, int] = {}
    for tid, _n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        row = owned.get(tid)
        if not row:
            continue
        key = row['artist'].lower()
        if per.get(key, 0) >= per_artist:
            continue
        per[key] = per.get(key, 0) + 1
        out.append(row)
        if len(out) >= size:
            break
    return out


def weighted_sample(rows: Sequence[Dict[str, Any]], weights: Sequence[float], k: int,
                    rng: random.Random) -> List[Dict[str, Any]]:
    """k rows without replacement, heavier weights more likely (u^(1/w) keys)."""
    keyed = [(rng.random() ** (1.0 / w), r) for r, w in zip(rows, weights, strict=True) if w > 0]
    keyed.sort(key=lambda kv: kv[0], reverse=True)
    return [r for _, r in keyed[:k]]


def interleave(streams: Sequence[Sequence[Dict[str, Any]]], size: int,
               per_artist: int = 3) -> List[Dict[str, Any]]:
    """round-robin across streams, skipping repeats and artists at their cap."""
    out: List[Dict[str, Any]] = []
    seen, per = set(), {}
    idx = [0] * len(streams)
    while len(out) < size and any(idx[i] < len(s) for i, s in enumerate(streams)):
        for i, s in enumerate(streams):
            while idx[i] < len(s):
                row = s[idx[i]]
                idx[i] += 1
                key = row['artist'].lower()
                if row['id'] in seen or per.get(key, 0) >= per_artist:
                    continue
                seen.add(row['id'])
                per[key] = per.get(key, 0) + 1
                out.append(row)
                break
            if len(out) >= size:
                break
    return out


def in_season(row: Dict[str, Any], now: datetime) -> bool:
    """a holiday song plays only in its season. flow served colbie caillat's
    merry little christmas in september (#2332, core/holiday_music.py)"""
    from core.holiday_music import policy, today_for
    return policy(today=today_for(now)).keep(row)


# ── the mixes ───────────────────────────────────────────────────────────────

def on_repeat(conn, owner: int, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    now = now or _now()
    counts = {k: v for k, v in _plays(conn, owner, _stamp(now - timedelta(days=ON_REPEAT_DAYS))).items()
              if v >= ON_REPEAT_MIN_PLAYS}
    return ranked(counts, _owned(conn, list(counts)), MIX_SIZE)


def repeat_rewind(conn, owner: int, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """heavy then, silent lately: played REWIND_MIN_PLAYS+ times in the year
    before the quiet window, and not once inside it."""
    now = now or _now()
    quiet_since = _stamp(now - timedelta(days=REWIND_QUIET_DAYS))
    then = _plays(conn, owner, _stamp(now - timedelta(days=REWIND_FROM_DAYS)), quiet_since)
    lately = _plays(conn, owner, quiet_since)
    counts = {k: v for k, v in then.items() if v >= REWIND_MIN_PLAYS and k not in lately}
    return ranked(counts, _owned(conn, list(counts)), MIX_SIZE)


def _artists_named(conn, names: Sequence[str]) -> List[tuple]:
    """library artist rows (id, name, spotify, deezer, itunes, mbid) for these
    names. exact names go through the name index; only the ones that miss
    (scrobbled casing, say) cost a case-insensitive pass over artists.
    joining a LOWER(name) filter onto tracks scanned every track (9+ min)."""
    cols = ("id, name, spotify_id, json_extract(external_ids, '$.deezer'),"
            " json_extract(external_ids, '$.itunes'), musicbrainz_id")
    names = [n for n in dict.fromkeys(names) if n]
    if not names:
        return []
    found: List[tuple] = []
    for chunk in _chunks(names, 900):
        found += conn.execute(
            f"SELECT {cols} FROM lib2_artists WHERE name IN ({','.join('?' * len(chunk))})",
            list(chunk)).fetchall()
    have = {(r[1] or '').lower() for r in found}
    missing = {n.lower() for n in names} - have
    if missing:
        found += [r for r in conn.execute(f"SELECT {cols} FROM lib2_artists WHERE name IS NOT NULL")
                  if (r[1] or '').lower() in missing]
    return found


def _library_by_artists(conn, artist_names: Sequence[str], max_plays: int,
                        artist_rows: Optional[List[tuple]] = None) -> List[Dict[str, Any]]:
    """owned tracks by these artists that you've played at most max_plays times."""
    from core.library2.sql_util import owned_sql
    from core.metadata import normalize_image_url
    out: List[Dict[str, Any]] = []
    rows_for = artist_rows if artist_rows is not None else _artists_named(conn, artist_names)
    ids = [r[0] for r in rows_for]
    for chunk in _chunks(ids, 450):
        marks = ','.join('?' * len(chunk))
        # credited on the track, or the album's artist
        rows = conn.execute(
            f"""{_TRACK_ROW_SQL}
            WHERE (al.primary_artist_id IN ({marks})
                   OR t.id IN (SELECT ta.track_id FROM lib2_track_artists ta
                                WHERE ta.artist_id IN ({marks})))
              AND {owned_sql('track', 't')}
              AND COALESCE(t.play_count, 0) <= ?
            """,
            [*chunk, *chunk, max_plays],
        ).fetchall()
        for tid, title, duration, artist, album, cover in rows:
            if title and artist:
                out.append({'id': str(tid), 'title': title, 'artist': artist, 'album': album or '',
                            'duration': duration or 0,
                            'cover': normalize_image_url(cover) if cover else None})
    return out


def _top_artists(conn, owner: int, since: str, limit: int) -> List[str]:
    from core.personalized.left_out import plays_from
    rows = conn.execute(
        f"SELECT artist, COUNT(*) n FROM {plays_from(conn)} WHERE profile_id = ? "
        "AND played_at >= ? AND artist IS NOT NULL AND artist != '' "
        "GROUP BY LOWER(artist) ORDER BY n DESC LIMIT ?",
        (owner, since, limit),
    ).fetchall()
    return [r[0] for r in rows]


def _similar_names(conn, artists: Sequence[str], profile_id: int, limit: int,
                   artist_rows: Optional[List[tuple]] = None) -> List[str]:
    """artists similar to yours, by name. similar_artists is keyed by the
    SOURCE ids your artists carry (spotify/deezer/itunes/mbid), never artists.id."""
    rows_for = artist_rows if artist_rows is not None else _artists_named(conn, artists)
    source_ids = sorted({str(x) for r in rows_for for x in r[2:] if x})
    if not source_ids:
        return []
    counts: Dict[str, List[Any]] = {}
    for chunk in _chunks(source_ids, 900):
        for name, in conn.execute(
                f"SELECT similar_artist_name FROM similar_artists WHERE profile_id = ? "
                f"AND source_artist_id IN ({','.join('?' * len(chunk))})",
                [profile_id, *chunk]).fetchall():
            if name:
                entry = counts.setdefault(name.lower(), [name, 0])
                entry[1] += 1
    mine = {a.lower() for a in artists}
    ranked_names = sorted((v for k, v in counts.items() if k not in mine), key=lambda v: -v[1])
    return [v[0] for v in ranked_names[:limit]]


def flow(conn, owner: int, profile_id: int, *, now: Optional[datetime] = None,
         rng: Optional[random.Random] = None, size: int = FLOW_SIZE) -> List[Dict[str, Any]]:
    """favourites, the tracks of theirs you skip past, and their neighbours in
    your library, woven together. a fresh draw every time."""
    now = now or _now()
    rng = rng or random.Random()
    recent = _plays(conn, owner, _stamp(now - timedelta(days=90)))
    # the 400 most played are plenty to draw favourites from, and looking up
    # all ~3.6k recent tracks was most of flow's time
    top_ids = sorted(recent, key=lambda t: -recent[t])[:400]
    owned_recent = _owned(conn, top_ids)
    fav_rows = list(owned_recent.values())
    favourites = weighted_sample(fav_rows, [1.0 + math.log1p(recent[r['id']]) for r in fav_rows],
                                 size, rng)
    top = _top_artists(conn, owner, _stamp(now - timedelta(days=365)), 30)
    top_rows = _artists_named(conn, top)
    unplayed = [r for r in _library_by_artists(conn, top, 1, top_rows) if in_season(r, now)]
    rng.shuffle(unplayed)
    near = _similar_names(conn, top, profile_id, 60, top_rows)
    neighbours = [r for r in _library_by_artists(conn, near, 3) if in_season(r, now)]
    rng.shuffle(neighbours)
    favourites = [r for r in favourites if in_season(r, now)]
    # roughly 2 favourites : 1 deep cut : 2 neighbours
    return interleave([favourites, unplayed, neighbours, favourites[1::2], neighbours[1::2]],
                      size)


def blend(conn, owner_a: int, owner_b: int, *, now: Optional[datetime] = None,
          size: int = BLEND_SIZE) -> List[Dict[str, Any]]:
    """what you both play leads, then each person's favourites by artists you
    both play, then each person's own favourites, taking turns."""
    now = now or _now()
    since = _stamp(now - timedelta(days=BLEND_DAYS))
    a, b = _plays(conn, owner_a, since), _plays(conn, owner_b, since)
    owned = _owned(conn, list(set(a) | set(b)))
    both = sorted((t for t in a if t in b and t in owned), key=lambda t: -(a[t] + b[t]))
    artists_a = {owned[t]['artist'].lower() for t in a if t in owned}
    artists_b = {owned[t]['artist'].lower() for t in b if t in owned}
    shared = artists_a & artists_b

    def tops(counts, shared_only):
        rows = [owned[t] for t in sorted(counts, key=lambda t: -counts[t]) if t in owned]
        return [r for r in rows if (r['artist'].lower() in shared) == shared_only]

    return interleave([[owned[t] for t in both], tops(a, True), tops(b, True),
                       tops(a, False), tops(b, False)], size)


# ── the payload ─────────────────────────────────────────────────────────────

def _card(key: str, name: str, subtitle: str, rows: List[Dict[str, Any]], *,
          i18n: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    if len(rows) < MIN_TRACKS:
        return None
    card = {'key': key, 'name': name, 'subtitle': subtitle,
            'tracks': [mix_track(r) for r in rows]}
    if i18n:
        card['i18n'] = i18n
    return card


def _profile_names(conn) -> Dict[int, str]:
    try:
        return {int(i): n for i, n in conn.execute("SELECT id, name FROM profiles").fetchall()}
    except Exception:  # noqa: BLE001 - names are a label
        return {}


def _artists(conn, owner: int, since: str) -> set:
    from core.personalized.left_out import plays_from
    rows = conn.execute(
        f"SELECT DISTINCT LOWER(artist) FROM {plays_from(conn)} "
        "WHERE profile_id = ? AND played_at >= ? AND artist IS NOT NULL AND artist != ''",
        (owner, since)).fetchall()
    return {r[0] for r in rows if r[0]}


def rank_partners(conn, owner: int, partners: Sequence[int], *,
                  now: Optional[datetime] = None) -> List[int]:
    """partners with the most artists in common first; ties go to the
    closer match (shared over all), then the lower id so the order is stable"""
    since = _stamp((now or _now()) - timedelta(days=BLEND_DAYS))
    mine = _artists(conn, owner, since)
    scored = []
    for other in partners:
        theirs = _artists(conn, other, since)
        both = len(mine & theirs)
        union = len(mine | theirs) or 1
        scored.append((-both, -(both / union), other))
    scored.sort()
    return [other for _b, _j, other in scored]


def blend_partners(database, owner: int) -> List[int]:
    """the piles this pile may blend with: both have to share listening
    (core.personalized.listening_privacy), so nobody's plays turn up on
    someone else's shelf without them saying yes"""
    from core.listening_scope import listening_owners
    from core.personalized.listening_privacy import sharing_piles
    sharing = sharing_piles(database)
    if owner not in sharing:
        return []
    return [o for o in listening_owners(database) if o != owner and o in sharing]


def build_for_you(database, profile_id: int, *, now: Optional[datetime] = None,
                  moments: bool = True) -> Dict[str, Any]:
    """on repeat, repeat rewind and any blends for this profile, and the mixes
    of core/personalized/moments.py, which take longer: ``moments`` off for
    somebody who only wants the others"""
    from core.listening_scope import listening_owner
    owner = listening_owner(database, profile_id)
    try:
        partners = blend_partners(database, owner)
    except Exception as e:  # noqa: BLE001 - can't tell who shares: no blends
        logger.debug("blend partners lookup failed: %s", e)
        partners = []
    conn = database._get_connection()
    try:
        mixes = [
            _card('on_repeat', 'On Repeat', "What you can't stop playing right now",
                  on_repeat(conn, owner, now), i18n={"kind": "onRepeat"}),
            _card('repeat_rewind', 'Repeat Rewind', 'Your old favourites, gone quiet lately',
                  repeat_rewind(conn, owner, now), i18n={"kind": "repeatRewind"}),
        ]
        names = _profile_names(conn)
        me = names.get(int(profile_id or 1), 'You')
        for other in rank_partners(conn, owner, partners, now=now)[:3]:
            them = names.get(other, 'Someone')
            mixes.append(_card(f'blend_{other}', f'{me} + {them}',
                               f'A blend of what you and {them} play', blend(conn, owner, other, now=now),
                               i18n={"kind": "blend", "me": me, "them": them}))
        mixes.append(holiday_card(database, conn, now))
    finally:
        conn.close()
    if moments:
        from core.personalized.moments import cards
        more = cards(database, profile_id, now)
        # what suits this very hour first, the rest after your own two
        mixes[2:2] = [m for m in more if m['key'] != 'moment']
        mixes[:0] = [m for m in more if m['key'] == 'moment']
    return {'mixes': [m for m in mixes if m]}


def holiday_card(database, conn, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """#2332: in season, the holiday music you own as its own mix"""
    from core.holiday_music import holiday_mix, policy, today_for
    try:
        if not policy(database, today=today_for(now)).shows_holiday_mix:
            return None
        ids = [str(r['id']) for r in holiday_mix(database)]
        owned = _owned(conn, ids)
    except Exception as e:  # noqa: BLE001 - the shelf matters more
        logger.debug("holiday mix failed: %s", e)
        return None
    return _card('holiday', 'Holiday', 'The holiday music in your library',
                 [owned[i] for i in ids if i in owned], i18n={"kind": "holiday"})


_DAY_KEYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def spec_of(key: str) -> Optional[Dict[str, Any]]:
    """the words a fixed for-you card is made of (for the shelf in core.player)"""
    if key == "on_repeat":
        return {"kind": "onRepeat"}
    if key == "repeat_rewind":
        return {"kind": "repeatRewind"}
    if key == "holiday":
        return {"kind": "holiday"}
    return None


def _say(tr: Any, key: str, **params: Any) -> Optional[str]:
    said = tr(key, **params)
    return None if said == key else said


def _localized_card(spec: Dict[str, Any], tr: Any) -> tuple:
    kind = spec.get("kind")
    if kind == "onRepeat":
        return _say(tr, "discover.forYou.onRepeatName"), _say(tr, "discover.forYou.onRepeatSubtitle")
    if kind == "repeatRewind":
        return _say(tr, "discover.forYou.repeatRewindName"), _say(tr, "discover.forYou.repeatRewindSubtitle")
    if kind == "holiday":
        return _say(tr, "discover.forYou.holidayName"), _say(tr, "discover.forYou.holidaySubtitle")
    if kind == "blend":
        me, them = spec.get("me"), spec.get("them")
        if me == "You":
            me = _say(tr, "discover.forYou.you") or me
        if them == "Someone":
            them = _say(tr, "discover.forYou.someone") or them
        return (_say(tr, "discover.forYou.blendName", me=me or "", them=them or ""),
                _say(tr, "discover.forYou.blendSubtitle", them=them or ""))
    if kind == "moment":
        when_day = _DAY_KEYS[int(spec.get("day") or 0) % 7]
        day = _say(tr, "discover.forYou.day." + when_day)
        period = _say(tr, "discover.forYou.period." + str(spec.get("period") or "morning"))
        if not day or not period:
            return None, None
        if spec.get("specific"):
            name = _say(tr, "discover.forYou.momentDay", day=day, period=period)
            when = name
        else:
            kind_word = _say(tr, "discover.forYou.weekend" if spec.get("weekend")
                             else "discover.forYou.weekday") or ""
            name = _say(tr, "discover.forYou.momentKind", kind=kind_word, period=period)
            when = name.lower() if name else None
        subtitle = _say(tr, "discover.forYou.momentSubtitle", when=when or "",
                        names=", ".join(str(n) for n in (spec.get("names") or [])))
        return name, subtitle
    if kind == "era":
        decade = int(spec.get("decade") or 0)
        short = f"{decade % 100:02d}" if 0 < decade < 2000 else str(decade)
        years = _say(tr, "discover.forYou.eraYears", short=short) or ""
        name = _say(tr, "discover.forYou.eraName", years=years, genre=str(spec.get("genre") or ""))
        names = [str(n) for n in (spec.get("names") or [])]
        if names:
            and_word = _say(tr, "discover.forYou.conjunction") or "and"
            subtitle = _say(tr, "discover.forYou.eraSubtitle", names=f" {and_word} ".join(names))
        else:
            subtitle = _say(tr, "discover.forYou.eraSubtitleEmpty")
        return name, subtitle
    if kind == "rediscover":
        return _say(tr, "discover.forYou.rediscoverName"), _say(tr, "discover.forYou.rediscoverSubtitle")
    if kind == "bestOf":
        return (_say(tr, "discover.forYou.bestOfName", artist=str(spec.get("artist") or "")),
                _say(tr, "discover.forYou.bestOfSubtitle"))
    if kind == "neverPlayed":
        return (_say(tr, "discover.forYou.neverPlayedName"),
                _say(tr, "discover.forYou.neverPlayedSubtitle"))
    return None, None



def localized(mixes: Sequence[Dict[str, Any]], lang: Optional[str] = None) -> List[Dict[str, Any]]:
    """the for-you shelf in the request's language, on the way out.

    the cards carry the words they were made of (``i18n``), so their names and
    blurbs are rebuilt for the reader instead of translating stored English.
    ``lang`` names it for a caller without a request (the player's warmer)."""
    if lang:
        from core.i18n import translate

        def tr(key: str, **params: Any) -> str:
            return translate(lang, key, **params)
    else:
        from core.i18n import tr
    out: List[Dict[str, Any]] = []
    for mix in mixes or []:
        if not isinstance(mix, dict):
            continue
        item = dict(mix)
        spec = item.pop("i18n", None)  # the recipe stays out of the payload
        if isinstance(spec, dict):
            name, subtitle = _localized_card(spec, tr)
            if name:
                item["name"] = name
            if subtitle:
                item["subtitle"] = subtitle
        out.append(item)
    return out


def build_flow(database, profile_id: int) -> Dict[str, Any]:
    from core.listening_scope import listening_owner
    owner = listening_owner(database, profile_id)
    conn = database._get_connection()
    try:
        rows = flow(conn, owner, int(profile_id or 1))
    finally:
        conn.close()
    return {'tracks': [mix_track(r) for r in rows]}
