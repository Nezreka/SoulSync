"""Charts: what's played most in a country, with how each song moved.

two public sources, no keys:
- songs: Deezer's own "Top <Country>" playlists (the Deezer Charts account,
  100 songs, the same lists the Deezer app shows), Apple's most-played songs
  when Deezer has no list for the country
- albums: Apple's most-played albums (rss.marketingtools.apple.com)
- "world" is a country like any other here. apple has no world list, so its
  albums are deezer's too
- one style (#3044): deezer's chart of that genre for the world. for a country
  nobody lists plays per style, so it's what sells there on iTunes. a style is
  part of the stored region ("fr:rock"), so it moves and ages like any chart

each fetch is kept as that day's snapshot for 30 days, so every row says how
it moved since the day before (up, down, new, back), how many of the last 14
days it spent at #1, and its peak. a chart is fetched again after 5 hours,
in the background: the page answers from the last snapshot at once.

a chart nobody has opened yet is fetched as interactive: its deezer calls
jump the background queue (core.deezer_throttle) and wait 3 s at most before
apple answers instead. the rows show as soon as they're fetched, ownership
fills in after.

each row also says whether you own it (the same matcher downloads use),
worked out when the chart is fetched, not on every page view (a library
lookup is a few hundred ms on a big library).

the region is the profile's own (charts.region), not the server's ip.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

import requests

from utils.logging_config import get_logger

logger = get_logger("discovery.charts")

FRESH_FOR_S = 5 * 3600
RETRY_AFTER_S = 15 * 60   # a failed fetch is tried again soon, not in 5 h
KEEP_DAYS = 30
DEEZER_CHARTS_USER = 637006841
TIMEOUT = 20
APPLE_TIMEOUT = (5, 10)   # connect, read
COLD_WAIT_S = 4.0         # how long a page's first ask waits for a cold chart
INTERACTIVE_SLOT_S = 3.0  # a person waits this long for deezer, then apple answers
GIVE_UP_S = 120           # a fetch running longer than this is treated as dead
UA = {"User-Agent": "SoulSync (charts)"}
KINDS = ("songs", "albums")
WORLD = "world"

# style -> (name, deezer genre, itunes genre)
STYLES: Dict[str, Tuple[str, int, int]] = {
    "pop": ("Pop", 132, 14), "rap": ("Rap & Hip-Hop", 116, 18), "rock": ("Rock", 152, 21),
    "electro": ("Electronic", 106, 7), "dance": ("Dance", 113, 17), "rnb": ("R&B & Soul", 165, 15),
    "alternative": ("Alternative", 85, 20), "metal": ("Metal", 464, 1153), "latin": ("Latin", 197, 12),
    "country": ("Country", 84, 6), "jazz": ("Jazz", 129, 11), "blues": ("Blues", 153, 2),
    "reggae": ("Reggae", 144, 24), "classical": ("Classical", 98, 5), "soundtrack": ("Soundtracks", 173, 16),
    "kids": ("Kids", 95, 4),
}

# iso code -> the english name Deezer's chart playlists use ("Top France")
COUNTRIES: Dict[str, str] = {
    "dz": "Algeria", "ar": "Argentina", "au": "Australia", "at": "Austria", "be": "Belgium",
    "bo": "Bolivia", "br": "Brazil", "bg": "Bulgaria", "ca": "Canada", "cl": "Chile",
    "co": "Colombia", "cr": "Costa Rica", "hr": "Croatia", "cz": "Czech Republic", "dk": "Denmark",
    "ec": "Ecuador", "eg": "Egypt", "sv": "El Salvador", "ee": "Estonia", "fi": "Finland",
    "fr": "France", "de": "Germany", "gt": "Guatemala", "hn": "Honduras", "hu": "Hungary",
    "in": "India", "id": "Indonesia", "ie": "Ireland", "il": "Israel", "it": "Italy",
    "jp": "Japan", "ke": "Kenya", "lv": "Latvia", "lt": "Lithuania", "my": "Malaysia",
    "mx": "Mexico", "ma": "Morocco", "nl": "Netherlands", "nz": "New Zealand", "ng": "Nigeria",
    "no": "Norway", "pa": "Panama", "py": "Paraguay", "pe": "Peru", "ph": "Philippines",
    "pl": "Poland", "pt": "Portugal", "ro": "Romania", "rs": "Serbia", "sg": "Singapore",
    "sk": "Slovakia", "si": "Slovenia", "za": "South Africa", "kr": "South Korea", "es": "Spain",
    "se": "Sweden", "ch": "Switzerland", "th": "Thailand", "tn": "Tunisia", "tr": "Turkey",
    "ua": "Ukraine", "ae": "United Arab Emirates", "gb": "United Kingdom", "us": "USA",
    "uy": "Uruguay", "ve": "Venezuela", "vn": "Vietnam", WORLD: "Worldwide",
}
_ALIASES = {"United States": "us", "UK": "gb", "Brasil": "br"}


def chart_key(region: str, style: Optional[str] = None) -> str:
    """what a chart is stored under: the country, with the style when there is one"""
    return f"{region}:{style}" if style else region


def _norm(text: Any) -> str:
    t = str(text or "").casefold()
    t = re.sub(r"\s*[\(\[][^)\]]*(feat|with|remaster|version|edit)[^)\]]*[\)\]]", "", t)
    return re.sub(r"[^\w]+", " ", t).strip()


def row_key(artist: Any, title: Any) -> str:
    return f"{_norm(artist)}>{_norm(title)}"


# ── storage ─────────────────────────────────────────────────────────────────

_TABLES = ("chart_entries", "chart_profile_regions", "chart_fetches", "idx_chart_entries_key")
# columns added after the table shipped. file_path: an owned song's library
# file, so play starts from the library. album_id, explicit (#2545): deezer's
# album for a song, so a wishlist add or a download files it on its real
# album, and its explicit flag, so a kids profile's chart leaves it out
_LATE_COLUMNS = {"file_path": "TEXT", "album_id": "TEXT", "explicit": "INTEGER"}


def ensure_tables(conn) -> None:
    # every page view lands here. CREATE TABLE IF NOT EXISTS wants the write
    # lock even when the table is there, and on a busy db that sat 4 s behind
    # the scanners. so look first, read only
    have = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE name IN (?, ?, ?, ?)", _TABLES)}
    if have == set(_TABLES) and set(_LATE_COLUMNS) <= {
            r[1] for r in conn.execute("PRAGMA table_info(chart_entries)")}:
        return
    conn.execute("""CREATE TABLE IF NOT EXISTS chart_entries (
        source TEXT NOT NULL, region TEXT NOT NULL, kind TEXT NOT NULL, day TEXT NOT NULL,
        rank INTEGER NOT NULL, row_key TEXT NOT NULL, title TEXT, artist TEXT, album TEXT,
        image TEXT, deezer_id TEXT, apple_id TEXT, owned INTEGER,
        PRIMARY KEY (source, region, kind, day, rank))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chart_entries_key ON chart_entries (region, kind, row_key, day)")
    conn.execute("""CREATE TABLE IF NOT EXISTS chart_profile_regions (
        profile_id INTEGER PRIMARY KEY, region TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS chart_fetches (
        region TEXT NOT NULL, kind TEXT NOT NULL, source TEXT, fetched_at REAL NOT NULL,
        playlist_id TEXT, error TEXT, PRIMARY KEY (region, kind))""")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(chart_entries)")}
    for name, kind in _LATE_COLUMNS.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE chart_entries ADD COLUMN {name} {kind}")


# ── fetching ────────────────────────────────────────────────────────────────

_deezer_lists: Dict[str, Any] = {"at": 0.0, "by_code": {}}


def deezer_chart_playlists(http=requests, interactive: bool = False) -> Dict[str, str]:
    """country code -> the Deezer Charts "Top <Country>" playlist id (cached a day)"""
    if time.time() - _deezer_lists["at"] < 86400 and _deezer_lists["by_code"]:
        return _deezer_lists["by_code"]
    by_name: Dict[str, str] = {}
    url = f"https://api.deezer.com/user/{DEEZER_CHARTS_USER}/playlists?limit=300"
    data = _deezer_json(url, http, interactive)
    for p in data.get("data") or []:
        m = re.fullmatch(r"Top ([A-Za-z .'-]+)", str(p.get("title") or "").strip())
        if m:  # "Top France", not "Top France 2025" or "Top Femmes France"
            by_name[m.group(1).strip()] = str(p["id"])
    by_code = {}
    for code, name in COUNTRIES.items():
        if name in by_name:
            by_code[code] = by_name[name]
    for name, code in _ALIASES.items():
        if name in by_name and code not in by_code:
            by_code[code] = by_name[name]
    _deezer_lists.update(at=time.time(), by_code=by_code)
    return by_code


def _deezer_slot(interactive: bool = False) -> None:
    """every deezer call shares the app's deezer budget (core/deezer_throttle).
    a person waiting jumps the background queue and waits 3 s at most"""
    from core.deezer_throttle import wait_for_slot
    if not wait_for_slot(max_wait_seconds=INTERACTIVE_SLOT_S if interactive else 30, interactive=interactive):
        raise RuntimeError("deezer is busy, try again shortly")


def _deezer_json(url: str, http, interactive: bool = False) -> Dict[str, Any]:
    """one deezer call, once it has its turn"""
    _deezer_slot(interactive)
    return http.get(url, timeout=TIMEOUT, headers=UA).json()


def _deezer_songs(region: str, http=requests, interactive: bool = False) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    # deezer_chart_playlists takes its own slot from the shared budget
    pid = deezer_chart_playlists(http, interactive).get(region)
    if not pid:
        return [], None
    return _deezer_rows(f"https://api.deezer.com/playlist/{pid}/tracks?limit=100", http, interactive), pid


def _deezer_rows(url: str, http=requests, interactive: bool = False) -> List[Dict[str, Any]]:
    data = _deezer_json(url, http, interactive)
    rows = []
    for i, t in enumerate(data.get("data") or [], start=1):
        album = t.get("album") or {}
        rows.append({"rank": i, "title": t.get("title"), "artist": (t.get("artist") or {}).get("name"),
                     "album": album.get("title"), "image": album.get("cover_medium"),
                     "deezer_id": str(t.get("id") or "") or None,
                     "album_id": str(album.get("id") or "") or None,
                     "explicit": _explicit_flag(t.get("explicit_lyrics"))})
    return rows


def _deezer_world(kind: str, genre: int = 0, http=requests, interactive: bool = False) -> List[Dict[str, Any]]:
    """deezer's own chart of a genre (0: all of them), not tied to a country"""
    if kind == "songs":
        return _deezer_rows(f"https://api.deezer.com/chart/{genre}/tracks?limit=100", http, interactive)
    data = _deezer_json(f"https://api.deezer.com/chart/{genre}/albums?limit=100", http, interactive)
    return [{"rank": i, "title": a.get("title"), "artist": (a.get("artist") or {}).get("name"),
             "album": a.get("title"), "image": a.get("cover_medium"),
             "album_id": str(a.get("id") or "") or None, "explicit": _explicit_flag(a.get("explicit_lyrics"))}
            for i, a in enumerate(data.get("data") or [], start=1)]


def _explicit_flag(value) -> Optional[int]:
    """deezer's explicit_lyrics as 1 / 0, None when it didn't say"""
    return None if value is None else (1 if value else 0)


def _apple_feed(url: str, http=requests) -> Dict[str, Any]:
    # apple's feed answers in 1-2 s but now and then just hangs (1 in 6 live
    # calls sat the full 20 s). a hung call gets one fresh try, not a 15 min wait
    res = None
    for attempt in (1, 2):
        try:
            res = http.get(url, timeout=APPLE_TIMEOUT, headers=UA)
        except requests.RequestException:
            if attempt == 2:
                raise
            continue
        if res.status_code < 500:
            break
    if res is None or res.status_code != 200:
        return {}
    return res.json().get("feed") or {}


def _itunes(region: str, kind: str, genre: int, http=requests) -> List[Dict[str, Any]]:
    """the songs or albums of one genre that sell in a country"""
    feed = _apple_feed(f"https://itunes.apple.com/{region}/rss/top{kind}/limit=100/genre={genre}/json", http)
    entries = feed.get("entry") or []
    if isinstance(entries, dict):  # a list of one comes without the list
        entries = [entries]

    def label(entry, *path) -> Optional[str]:
        for part in path:
            entry = (entry or {}).get(part)
        return (entry or {}).get("label")
    rows = []
    for i, e in enumerate(entries, start=1):
        art = str(((e.get("im:image") or [{}])[-1]).get("label") or "")
        title = label(e, "im:name")
        rows.append({"rank": i, "title": title, "artist": label(e, "im:artist"),
                     "album": title if kind == "albums" else label(e, "im:collection", "im:name"),
                     "image": re.sub(r"/\d+x\d+bb", "/300x300bb", art) or None,
                     "apple_id": ((e.get("id") or {}).get("attributes") or {}).get("im:id")})
    return rows


def _apple(region: str, kind: str, http=requests) -> List[Dict[str, Any]]:
    if region == WORLD:
        return []  # apple only counts by country
    feed = _apple_feed(f"https://rss.marketingtools.apple.com/api/v2/{region}/music/most-played/100/{kind}.json", http)
    rows = []
    for i, r in enumerate(feed.get("results") or [], start=1):
        art = str(r.get("artworkUrl100") or "").replace("100x100", "300x300")
        rows.append({"rank": i, "title": r.get("name"), "artist": r.get("artistName"),
                     "album": r.get("name") if kind == "albums" else None, "image": art or None,
                     "apple_id": str(r.get("id") or "") or None})
    return rows


# region -> when deezer last let a song chart down (busy, down), so apple's
# stand-in is swapped for deezer's in minutes, not hours
_deezer_missed: Dict[str, float] = {}


def fetch(region: str, kind: str, http=requests, interactive: bool = False) -> Tuple[str, List[Dict[str, Any]], Optional[str]]:
    """(source, rows, deezer playlist id)"""
    region, _, style = region.partition(":")
    genres = STYLES.get(style)
    if region == WORLD and (genres or kind == "albums"):
        return "deezer", _deezer_world(kind, genres[1] if genres else 0, http, interactive), None
    if genres:
        return "itunes", _itunes(region, kind, genres[2], http), None
    if kind == "songs":
        try:
            rows, pid = _deezer_songs(region, http, interactive)
            _deezer_missed.pop(region, None)
        except Exception as exc:  # noqa: BLE001 - deezer down: apple has the country too
            logger.info("deezer chart for %s unavailable, using apple: %s", region, exc)
            rows, pid = [], None
            _deezer_missed[region] = time.time()
        if rows:
            return "deezer", rows, pid
        return "apple", _apple(region, "songs", http), None
    return "apple", _apple(region, "albums", http), None


def _owned(db, kind: str, rows: List[Dict[str, Any]], budget_s: float = 60.0) -> None:
    started = time.monotonic()
    for r in rows:
        if time.monotonic() - started > budget_s:
            r["owned"] = None  # unknown: too slow today, asked again next fetch
            continue
        try:
            if kind == "albums":
                match, _ = db.check_album_exists(r.get("title") or "", r.get("artist") or "")
            else:
                match, _ = db.check_track_exists(r.get("title") or "", r.get("artist") or "")
                r["file_path"] = getattr(match, "file_path", None) or None
            r["owned"] = 1 if match is not None else 0
        except Exception:  # noqa: BLE001 - unknown, not missing
            r["owned"] = None


def store(conn, region: str, kind: str, source: str, rows: List[Dict[str, Any]],
          playlist_id: Optional[str], day: Optional[str] = None, now: Optional[float] = None) -> None:
    ensure_tables(conn)
    day = day or date.today().isoformat()
    # rows not checked yet keep what the last snapshot knew, so a refetch
    # doesn't blank the badges while ownership is worked out again
    known: Dict[str, Tuple[Any, Any]] = {}
    if any(r.get("owned") is None for r in rows):
        for key, owned, path in conn.execute(
                """SELECT row_key, owned, file_path FROM chart_entries
                   WHERE region=? AND kind=? AND owned IS NOT NULL ORDER BY day""", (region, kind)):
            known[key] = (owned, path)
    conn.execute("DELETE FROM chart_entries WHERE region=? AND kind=? AND day=?", (region, kind, day))
    out = []
    for r in rows:
        key = row_key(r.get("artist"), r.get("title"))
        owned, path = (r.get("owned"), r.get("file_path")) if r.get("owned") is not None else known.get(key, (None, None))
        out.append((source, region, kind, day, r["rank"], key, r.get("title"), r.get("artist"), r.get("album"),
                    r.get("image"), r.get("deezer_id"), r.get("apple_id"), owned, path,
                    r.get("album_id"), r.get("explicit")))
    conn.executemany(
        """INSERT INTO chart_entries (source, region, kind, day, rank, row_key, title, artist, album, image,
                                      deezer_id, apple_id, owned, file_path, album_id, explicit)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", out)
    cutoff = (date.fromisoformat(day) - timedelta(days=KEEP_DAYS)).isoformat()
    conn.execute("DELETE FROM chart_entries WHERE day < ?", (cutoff,))
    conn.execute("""INSERT INTO chart_fetches (region, kind, source, fetched_at, playlist_id, error)
                    VALUES (?, ?, ?, ?, ?, NULL)
                    ON CONFLICT(region, kind) DO UPDATE SET source=excluded.source,
                      fetched_at=excluded.fetched_at, playlist_id=excluded.playlist_id, error=NULL""",
                 (region, kind, source, now or time.time(), playlist_id))


def store_owned(conn, region: str, kind: str, day: str, rows: List[Dict[str, Any]]) -> None:
    conn.executemany("UPDATE chart_entries SET owned=?, file_path=? WHERE region=? AND kind=? AND day=? AND rank=?",
                     [(r.get("owned"), r.get("file_path"), region, kind, day, r["rank"])
                      for r in rows if r.get("owned") is not None])


# (region, kind) -> a fetch that's in but not in the db yet: the page shows it
# while the write waits for the lock
_fetched: Dict[Tuple[str, str], Dict[str, Any]] = {}
_running: Dict[Tuple[str, str], float] = {}
_published: Dict[Tuple[str, str], threading.Event] = {}
_lock = threading.Lock()


def _event(key: Tuple[str, str]) -> threading.Event:
    with _lock:
        return _published.setdefault(key, threading.Event())


def refresh(db, region: str, kind: str, http=requests, interactive: bool = False) -> bool:
    """fetch now (in the caller's thread). False when it failed"""
    key = (region, kind)
    try:
        source, rows, pid = fetch(region, kind, http, interactive)
        if not rows:
            raise RuntimeError("the chart came back empty")
        day, now = date.today().isoformat(), time.time()
        for r in rows:
            r.setdefault("owned", None)
        with _lock:
            _fetched[key] = {"source": source, "rows": [dict(r) for r in rows], "playlist_id": pid,
                             "fetched_at": now, "day": day}
        _event(key).set()
        # the list goes in first, ownership after: on a big library the
        # matcher takes up to a minute, and nobody should wait on it
        with db._get_connection() as conn:
            store(conn, region, kind, source, rows, pid, day=day, now=now)
            conn.commit()
        with _lock:
            _fetched.pop(key, None)
        _owned(db, kind, rows)
        with db._get_connection() as conn:
            store_owned(conn, region, kind, day, rows)
            conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001 - the last snapshot still answers
        logger.warning("chart %s/%s failed: %s", region, kind, exc)
        try:
            with db._get_connection() as conn:
                ensure_tables(conn)
                conn.execute("""INSERT INTO chart_fetches (region, kind, fetched_at, error) VALUES (?, ?, ?, ?)
                                ON CONFLICT(region, kind) DO UPDATE SET error=excluded.error,
                                  fetched_at=excluded.fetched_at""",
                             (region, kind, time.time(), str(exc)[:200]))
                conn.commit()
        except Exception:  # noqa: BLE001
            logger.debug("couldn't note the chart failure", exc_info=True)
        return False


def refresh_if_stale(db, region: str, kind: str, *, force: bool = False, interactive: bool = False) -> bool:
    """start a background fetch when the chart is older than 5 h (15 min after
    a failure, or when apple stood in for a busy deezer). True when one started.
    interactive: a person is waiting on it, so deezer doesn't keep them"""
    key = (region, kind)
    with db._get_connection() as conn:
        ensure_tables(conn)
        row = conn.execute("SELECT fetched_at, error, source FROM chart_fetches WHERE region=? AND kind=?",
                           key).fetchone()
    if not force and row:
        age = time.time() - float(row[0] or 0)
        stood_in = kind == "songs" and row[2] == "apple" and region in _deezer_missed
        if age < (RETRY_AFTER_S if (row[1] or stood_in) else FRESH_FOR_S):
            return False
    with _lock:
        started = _running.get(key)
        if started is not None and time.monotonic() - started < GIVE_UP_S:
            return False
        _running[key] = time.monotonic()
        ev = _published.setdefault(key, threading.Event())
        ev.clear()

    def run():
        try:
            refresh(db, region, kind, interactive=interactive)
        finally:
            with _lock:
                _running.pop(key, None)
            ev.set()
    threading.Thread(target=run, name=f"chart-{region}-{kind}", daemon=True).start()
    return True


def is_running(region: str, kind: str) -> bool:
    with _lock:
        started = _running.get((region, kind))
    return started is not None and time.monotonic() - started < GIVE_UP_S


def wait_for_rows(region: str, kind: str, timeout: float = COLD_WAIT_S) -> None:
    """hold a page's first ask for a cold chart a moment: most fetches are in
    within a couple of seconds, and the page gets them in one go"""
    _event((region, kind)).wait(timeout)


def fetched(region: str, kind: str) -> Optional[Dict[str, Any]]:
    """a fetch that's in but not written yet, shaped like read()"""
    with _lock:
        got = _fetched.get((region, kind))
    if not got:
        return None
    rows = [{"rank": r["rank"], "title": r.get("title"), "artist": r.get("artist"), "album": r.get("album"),
             "image": r.get("image"), "deezer_id": r.get("deezer_id"), "apple_id": r.get("apple_id"),
             "album_id": r.get("album_id"), "explicit": _explicit_out(r.get("explicit")),
             "owned": None, "file_path": None, "move": None, "peak": r["rank"], "days_on_chart": 1,
             "days_at_1": 1 if r["rank"] == 1 else 0} for r in got["rows"]]
    return {"region": region, "kind": kind, "rows": rows, "day": got["day"], "source": got["source"],
            "fetched_at": got["fetched_at"], "playlist_id": got["playlist_id"], "error": None}


# ── reading ─────────────────────────────────────────────────────────────────

def _explicit_out(value) -> Optional[bool]:
    """the stored flag for the page and the kids guard: true, false or unknown"""
    return None if value is None else bool(value)


def read(conn, region: str, kind: str) -> Dict[str, Any]:
    """the latest snapshot with each row's movement, days at #1 (14 days),
    peak and days on the chart (30 days)"""
    ensure_tables(conn)
    # movement only compares like with like: a day apple stood in for deezer
    # is a different list, not a reshuffle
    latest = conn.execute("SELECT source FROM chart_entries WHERE region=? AND kind=? ORDER BY day DESC LIMIT 1",
                          (region, kind)).fetchone()
    src = latest[0] if latest else None
    days = [r[0] for r in conn.execute(
        "SELECT DISTINCT day FROM chart_entries WHERE region=? AND kind=? AND source=? ORDER BY day DESC",
        (region, kind, src))]
    meta = conn.execute("SELECT source, fetched_at, playlist_id, error FROM chart_fetches WHERE region=? AND kind=?",
                        (region, kind)).fetchone()
    out: Dict[str, Any] = {"region": region, "kind": kind, "rows": [], "day": days[0] if days else None,
                           "source": meta[0] if meta else None, "fetched_at": meta[1] if meta else None,
                           "playlist_id": meta[2] if meta else None, "error": meta[3] if meta else None}
    if not days:
        return out
    today, prev = days[0], (days[1] if len(days) > 1 else None)
    history: Dict[str, List[Tuple[str, int]]] = {}
    for key, day, rank in conn.execute(
            "SELECT row_key, day, rank FROM chart_entries WHERE region=? AND kind=? AND source=?",
            (region, kind, src)):
        history.setdefault(key, []).append((day, int(rank)))
    two_weeks = (date.fromisoformat(today) - timedelta(days=13)).isoformat()
    for r in conn.execute(
            """SELECT rank, row_key, title, artist, album, image, deezer_id, apple_id, owned, file_path,
                      album_id, explicit
               FROM chart_entries WHERE region=? AND kind=? AND day=? ORDER BY rank""", (region, kind, today)):
        hist = history.get(r[1], [])
        before = next((rank for day, rank in hist if day == prev), None) if prev else None
        seen_before = any(day < today for day, _ in hist)
        if prev is None:
            move = None
        elif before is None:
            move = "back" if seen_before else "new"
        else:
            move = before - int(r[0])  # positive: up
        out["rows"].append({
            "rank": r[0], "title": r[2], "artist": r[3], "album": r[4], "image": r[5],
            "deezer_id": r[6], "apple_id": r[7], "album_id": r[10], "explicit": _explicit_out(r[11]),
            "owned": None if r[8] is None else bool(r[8]),
            "file_path": r[9] if r[8] else None,
            "move": move, "peak": min(rank for _d, rank in hist) if hist else r[0],
            "days_on_chart": len({d for d, _ in hist}),
            "days_at_1": len({d for d, rank in hist if rank == 1 and d >= two_weeks}),
        })
    return out


def regions(http=requests) -> List[Dict[str, Any]]:
    """the countries there are charts for: Deezer's song lists and Apple's.
    answers from what's known (the page never waits on deezer); a stale or
    missing deezer list is fetched in the background for next time"""
    deezer = dict(_deezer_lists["by_code"] or {})
    if time.time() - _deezer_lists["at"] >= 86400 or not deezer:
        _warm_deezer_lists(http)
    out = [{"code": code, "name": name, "deezer": code in deezer} for code, name in COUNTRIES.items()]
    out.sort(key=lambda r: (r["code"] != WORLD, r["name"]))  # the world leads
    return out


_warming = threading.Lock()


def _warm_deezer_lists(http=requests) -> None:
    if not _warming.acquire(blocking=False):
        return

    def run():
        try:
            deezer_chart_playlists(http)
        except Exception as exc:  # noqa: BLE001
            logger.debug("deezer chart lists unavailable: %s", exc)
            # a failure waits an hour before the next try, not every page open
            _deezer_lists["at"] = time.time() - 86400 + 3600
        finally:
            _warming.release()
    threading.Thread(target=run, name="chart-lists", daemon=True).start()


def profile_region(database, profile_id: int) -> str:
    """the profile's chart country; else the server's (charts.region); else the US"""
    try:
        with database._get_connection() as conn:
            ensure_tables(conn)
            row = conn.execute("SELECT region FROM chart_profile_regions WHERE profile_id=?",
                               (int(profile_id or 1),)).fetchone()
        if row and row[0] in COUNTRIES:
            return row[0]
    except Exception:  # noqa: BLE001
        logger.debug("chart region unreadable", exc_info=True)
    try:
        from core.settings import config_manager
        g = str(config_manager.get("charts.region", "") or "").lower()
        if g in COUNTRIES:
            return g
    except Exception:  # noqa: BLE001
        logger.debug("server chart region unreadable", exc_info=True)
    return "us"


def set_profile_region(database, profile_id: int, region: str) -> bool:
    region = str(region or "").lower()
    if region not in COUNTRIES:
        return False
    with database._get_connection() as conn:
        ensure_tables(conn)
        conn.execute("""INSERT INTO chart_profile_regions (profile_id, region) VALUES (?, ?)
                        ON CONFLICT(profile_id) DO UPDATE SET region=excluded.region""",
                     (int(profile_id or 1), region))
        conn.commit()
    return True


__all__ = ["COUNTRIES", "FRESH_FOR_S", "STYLES", "WORLD", "chart_key", "fetch", "fetched", "read", "refresh", "refresh_if_stale", "regions",
           "row_key", "store", "store_owned", "profile_region", "set_profile_region", "wait_for_rows"]
