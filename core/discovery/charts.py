"""Charts: what's played most in a country, with how each song moved.

two public sources, no keys:
- songs: Deezer's own "Top <Country>" playlists (the Deezer Charts account,
  100 songs, the same lists the Deezer app shows), Apple's most-played songs
  when Deezer has no list for the country
- albums: Apple's most-played albums (rss.marketingtools.apple.com)

each fetch is kept as that day's snapshot for 30 days, so every row says how
it moved since the day before (up, down, new, back), how many of the last 14
days it spent at #1, and its peak. a chart is fetched again after 5 hours,
in the background: the page answers from the last snapshot at once.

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
UA = {"User-Agent": "SoulSync (charts)"}
KINDS = ("songs", "albums")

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
    "uy": "Uruguay", "ve": "Venezuela", "vn": "Vietnam",
}
_ALIASES = {"United States": "us", "UK": "gb", "Brasil": "br"}


def _norm(text: Any) -> str:
    t = str(text or "").casefold()
    t = re.sub(r"\s*[\(\[][^)\]]*(feat|with|remaster|version|edit)[^)\]]*[\)\]]", "", t)
    return re.sub(r"[^\w]+", " ", t).strip()


def row_key(artist: Any, title: Any) -> str:
    return f"{_norm(artist)}>{_norm(title)}"


# ── storage ─────────────────────────────────────────────────────────────────

def ensure_tables(conn) -> None:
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


# ── fetching ────────────────────────────────────────────────────────────────

_deezer_lists: Dict[str, Any] = {"at": 0.0, "by_code": {}}


def deezer_chart_playlists(http=requests) -> Dict[str, str]:
    """country code -> the Deezer Charts "Top <Country>" playlist id (cached a day)"""
    if time.time() - _deezer_lists["at"] < 86400 and _deezer_lists["by_code"]:
        return _deezer_lists["by_code"]
    by_name: Dict[str, str] = {}
    url = f"https://api.deezer.com/user/{DEEZER_CHARTS_USER}/playlists?limit=300"
    _deezer_slot()
    data = http.get(url, timeout=TIMEOUT, headers=UA).json()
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
    if "Worldwide" in by_name:
        by_code["world"] = by_name["Worldwide"]
    _deezer_lists.update(at=time.time(), by_code=by_code)
    return by_code


def _deezer_slot() -> None:
    """every deezer call shares the app's deezer budget (core/deezer_throttle)"""
    from core.deezer_throttle import wait_for_slot
    if not wait_for_slot(max_wait_seconds=30):
        raise RuntimeError("deezer is busy, try again shortly")


def _deezer_songs(region: str, http=requests) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    # deezer_chart_playlists takes its own slot from the shared budget
    pid = deezer_chart_playlists(http).get(region)
    if not pid:
        return [], None
    from core.deezer_throttle import wait_for_slot
    if not wait_for_slot(max_wait_seconds=30):
        raise RuntimeError("deezer is busy, try again shortly")
    data = http.get(f"https://api.deezer.com/playlist/{pid}/tracks?limit=100", timeout=TIMEOUT, headers=UA).json()
    rows = []
    for i, t in enumerate(data.get("data") or [], start=1):
        album = t.get("album") or {}
        rows.append({"rank": i, "title": t.get("title"), "artist": (t.get("artist") or {}).get("name"),
                     "album": album.get("title"), "image": album.get("cover_medium"),
                     "deezer_id": str(t.get("id") or "") or None})
    return rows, pid


def _apple(region: str, kind: str, http=requests) -> List[Dict[str, Any]]:
    cc = "us" if region == "world" else region
    url = f"https://rss.marketingtools.apple.com/api/v2/{cc}/music/most-played/100/{kind}.json"
    res = http.get(url, timeout=TIMEOUT, headers=UA)
    if res.status_code != 200:
        return []
    rows = []
    for i, r in enumerate(((res.json().get("feed") or {}).get("results")) or [], start=1):
        art = str(r.get("artworkUrl100") or "").replace("100x100", "300x300")
        rows.append({"rank": i, "title": r.get("name"), "artist": r.get("artistName"),
                     "album": r.get("name") if kind == "albums" else None, "image": art or None,
                     "apple_id": str(r.get("id") or "") or None})
    return rows


def fetch(region: str, kind: str, http=requests) -> Tuple[str, List[Dict[str, Any]], Optional[str]]:
    """(source, rows, deezer playlist id)"""
    if kind == "songs":
        try:
            rows, pid = _deezer_songs(region, http)
        except Exception as exc:  # noqa: BLE001 - deezer down: apple has the country too
            logger.info("deezer chart for %s unavailable, using apple: %s", region, exc)
            rows, pid = [], None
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
            r["owned"] = 1 if match is not None else 0
        except Exception:  # noqa: BLE001 - unknown, not missing
            r["owned"] = None


def store(conn, region: str, kind: str, source: str, rows: List[Dict[str, Any]],
          playlist_id: Optional[str], day: Optional[str] = None, now: Optional[float] = None) -> None:
    ensure_tables(conn)
    day = day or date.today().isoformat()
    conn.execute("DELETE FROM chart_entries WHERE region=? AND kind=? AND day=?", (region, kind, day))
    conn.executemany(
        """INSERT INTO chart_entries (source, region, kind, day, rank, row_key, title, artist, album, image,
                                      deezer_id, apple_id, owned)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [(source, region, kind, day, r["rank"], row_key(r.get("artist"), r.get("title")), r.get("title"),
          r.get("artist"), r.get("album"), r.get("image"), r.get("deezer_id"), r.get("apple_id"), r.get("owned"))
         for r in rows])
    cutoff = (date.fromisoformat(day) - timedelta(days=KEEP_DAYS)).isoformat()
    conn.execute("DELETE FROM chart_entries WHERE day < ?", (cutoff,))
    conn.execute("""INSERT INTO chart_fetches (region, kind, source, fetched_at, playlist_id, error)
                    VALUES (?, ?, ?, ?, ?, NULL)
                    ON CONFLICT(region, kind) DO UPDATE SET source=excluded.source,
                      fetched_at=excluded.fetched_at, playlist_id=excluded.playlist_id, error=NULL""",
                 (region, kind, source, now or time.time(), playlist_id))


_running: set = set()
_lock = threading.Lock()


def refresh(db, region: str, kind: str, http=requests) -> bool:
    """fetch now (in the caller's thread). False when it failed"""
    try:
        source, rows, pid = fetch(region, kind, http)
        if not rows:
            raise RuntimeError("the chart came back empty")
        _owned(db, kind, rows)
        with db._get_connection() as conn:
            store(conn, region, kind, source, rows, pid)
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


def refresh_if_stale(db, region: str, kind: str, *, force: bool = False) -> bool:
    """start a background fetch when the chart is older than 5 h. True when one started"""
    key = (region, kind)
    with db._get_connection() as conn:
        ensure_tables(conn)
        row = conn.execute("SELECT fetched_at, error FROM chart_fetches WHERE region=? AND kind=?", key).fetchone()
    if not force and row and time.time() - float(row[0] or 0) < (RETRY_AFTER_S if row[1] else FRESH_FOR_S):
        return False
    with _lock:
        if key in _running:
            return False
        _running.add(key)

    def run():
        try:
            refresh(db, region, kind)
        finally:
            with _lock:
                _running.discard(key)
    threading.Thread(target=run, name=f"chart-{region}-{kind}", daemon=True).start()
    return True


def is_running(region: str, kind: str) -> bool:
    with _lock:
        return (region, kind) in _running


# ── reading ─────────────────────────────────────────────────────────────────

def read(conn, region: str, kind: str) -> Dict[str, Any]:
    """the latest snapshot with each row's movement, days at #1 (14 days),
    peak and days on the chart (30 days)"""
    ensure_tables(conn)
    days = [r[0] for r in conn.execute(
        "SELECT DISTINCT day FROM chart_entries WHERE region=? AND kind=? ORDER BY day DESC", (region, kind))]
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
            "SELECT row_key, day, rank FROM chart_entries WHERE region=? AND kind=?", (region, kind)):
        history.setdefault(key, []).append((day, int(rank)))
    two_weeks = (date.fromisoformat(today) - timedelta(days=13)).isoformat()
    for r in conn.execute(
            """SELECT rank, row_key, title, artist, album, image, deezer_id, apple_id, owned FROM chart_entries
               WHERE region=? AND kind=? AND day=? ORDER BY rank""", (region, kind, today)):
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
            "deezer_id": r[6], "apple_id": r[7],
            "owned": None if r[8] is None else bool(r[8]),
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
    out.sort(key=lambda r: r["name"])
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


__all__ = ["COUNTRIES", "FRESH_FOR_S", "fetch", "read", "refresh", "refresh_if_stale", "regions",
           "row_key", "store", "profile_region", "set_profile_region"]
