"""Shared helpers for background workers."""

import logging
import re
import threading
from difflib import SequenceMatcher

logger = logging.getLogger(__name__)

# Artist-match acceptance gate. Stricter than the 0.80 each worker uses for
# album/track titles: artist names are short, so 0.80 lets distinct artists
# slip through ("ODESZA"/"odessa", "Blance"/"Blanke", "Lady A"/"Lady Gaga" all
# score 0.80-0.83). 0.85 rejects those while still tolerating real variation
# that survives normalization.
ARTIST_NAME_MATCH_THRESHOLD = 0.85

def normalize_artist_name(name: str) -> str:
    """Lowercase, drop ' - ...' suffixes / parentheticals / punctuation, and
    collapse whitespace — the same normalization the per-worker matchers use."""
    name = (name or '').lower().strip()
    name = re.sub(r'\s+[-–—]\s+.*$', '', name)
    name = re.sub(r'\s*\(.*?\)\s*', ' ', name)
    name = re.sub(r'[^\w\s]', '', name)
    name = re.sub(r'\s+', ' ', name).strip()
    return name


def bare_name(name: str) -> str:
    """a name the way the workers compare it: small letters, no punctuation,
    without what stands in brackets or behind " - ".

    [square] brackets too: "Steel Haze (...) [Synthwave Arrangement]" and
    "Majula (...) [Synthwave Arrangement]" were 0.80 alike for the part they
    share, and one song got the other's id (#3026). a name that is all square
    brackets keeps its words ("[Alexandros]")"""
    name = re.sub(r'\s*\(.*?\)\s*', ' ', (name or '').lower().strip())
    without = re.sub(r'\s*\[.*?\]\s*', ' ', name)
    name = without if without.strip() else name
    name = re.sub(r'\s+[-–—]\s+.*$', '', name)
    name = re.sub(r'[^\w\s]', '', name)
    return re.sub(r'\s+', ' ', name).strip()


def artist_name_matches(query: str, result: str,
                        threshold: float = ARTIST_NAME_MATCH_THRESHOLD) -> bool:
    """True if two artist names match at/above ``threshold`` after normalization."""
    nq, nr = normalize_artist_name(query), normalize_artist_name(result)
    if not nq or not nr:
        return False
    return SequenceMatcher(None, nq, nr).ratio() >= threshold


# --- Same-name artist disambiguation by owned-catalog overlap -------------
# The name gate (above) can't separate two artists who share a name ("Rone" has
# ~5). The decisive signal is the library itself: the user owns albums by the
# RIGHT one. So when several candidates clear the name gate, fetch each one's
# catalog and pick the one whose releases overlap the albums actually owned.

def normalize_release_title(title: str) -> str:
    """Collapse an album/release title for tolerant comparison — drop edition
    suffixes ('(Deluxe)', ' - Remastered'), punctuation, and case."""
    t = (title or '').lower().strip()
    t = re.sub(r'\s*\(.*?\)\s*', ' ', t)
    t = re.sub(r'\s*\[.*?\]\s*', ' ', t)
    t = re.sub(r'\s+[-–—]\s+.*$', '', t)
    t = re.sub(r'[^\w\s]', '', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def catalog_overlap_score(owned_titles, candidate_titles, threshold: float = 0.85) -> int:
    """How many OWNED album titles appear in the candidate's catalog (fuzzy,
    edition-insensitive). The disambiguation signal — higher = better match."""
    owned = {normalize_release_title(t) for t in (owned_titles or []) if t}
    owned.discard('')
    cand = {normalize_release_title(t) for t in (candidate_titles or []) if t}
    cand.discard('')
    if not owned or not cand:
        return 0
    score = 0
    for o in owned:
        if o in cand or any(SequenceMatcher(None, o, c).ratio() >= threshold for c in cand):
            score += 1
    return score


def pick_artist_by_catalog(candidates, owned_titles, fetch_titles) -> tuple:
    """Choose, among same-name candidates, the one whose catalog best overlaps the
    OWNED albums. Returns ``(chosen, overlap_score)``.

    ``candidates``   — artist objects already past the name gate (order = the
                       worker's existing best-by-name order; candidates[0] is the
                       current behavior's pick).
    ``owned_titles`` — the library artist's owned album titles.
    ``fetch_titles(candidate) -> list[str]`` — that candidate's album titles;
                       called ONLY when disambiguation is actually needed (2+
                       candidates and we have owned albums), so the common
                       single-candidate path costs no extra API calls.

    Falls back to candidates[0] (unchanged behavior) when there's nothing to
    disambiguate or no candidate overlaps the owned catalog.
    """
    candidates = list(candidates or [])
    if not candidates:
        return None, 0
    if len(candidates) == 1:
        return candidates[0], 0
    owned = [t for t in (owned_titles or []) if t]
    if not owned:
        return candidates[0], 0

    best, best_score = None, 0
    for cand in candidates:
        try:
            titles = fetch_titles(cand) or []
        except Exception as exc:
            logger.debug("catalog disambiguation: fetch_titles failed: %s", exc)
            titles = []
        score = catalog_overlap_score(owned, titles)
        if score > best_score:
            best, best_score = cand, score
    if best is not None and best_score > 0:
        return best, best_score
    return candidates[0], 0  # no overlap signal → keep the best-by-name pick


def release_titles(albums) -> list:
    """Extract titles from a list of album objects/dicts (handles ``.title``/
    ``.name`` / dict keys) — the candidate side of catalog disambiguation."""
    out = []
    for al in albums or []:
        if isinstance(al, dict):
            t = al.get('title') or al.get('name')
        else:
            t = getattr(al, 'title', None) or getattr(al, 'name', None)
        if t:
            out.append(t)
    return out


def _numbers_name_another_release(a: str, b: str) -> bool:
    """a number in one title's own words ('Vessels 2.0') that the other title
    has nowhere. a number only inside brackets is an edition note ('(25th
    Anniversary)') and a number the other side has in brackets is the same
    one written differently ('Hits, Vol. 2' / 'Hits (Vol. 2)')."""
    from core.text.title_match import _title_numbers

    def bare(title):
        t = re.sub(r'\s*[\(\[].*?[\)\]]\s*', ' ', title or '')
        return _title_numbers(re.sub(r'\s+[-–—]\s+.*$', '', t))

    return bool(bare(a) - _title_numbers(b) or bare(b) - _title_numbers(a))


def pick_album_match(title, albums, score, threshold, name_of=None, holds_the_songs=None):
    """the best of an artist's releases for one library album title (#2391).

    the album batches took the first release scoring over ``threshold``, and
    the list comes newest first, so 'Vessels' got 'Vessels 2.0' and a plain
    album got its deluxe reissue. now an exact title wins, then the highest
    score, then the closest raw title. a release whose own title carries a
    number the other doesn't have ('Vessels 2.0') is another release, never
    a match. ``score(title, name) -> float``; returns the album or None.

    '(TV Ver.)' is not '(YUC'e Remix)' either (#3026): another version of the
    name only counts when ``holds_the_songs(album)`` says the songs on disk are
    on it. that asks the source, so two of them at most.
    """
    from core.text.fold import fold_title
    from core.text.title_match import another_version
    name_of = name_of or (lambda album: getattr(album, 'name', None) or '')
    want = fold_title(title or '', drop_brackets=False)
    fits = []
    for album in albums or []:
        name = name_of(album) or ''
        if _numbers_name_another_release(title or '', name):
            continue
        value = score(title, name)
        if value < threshold:
            continue
        have = fold_title(name, drop_brackets=False)
        fits.append(((bool(want) and have == want, value, SequenceMatcher(None, want, have).ratio()),
                     another_version(title or '', name), album))
    asked = 0
    # the first listed goes first among equals
    for _key, other, album in sorted(fits, key=lambda fit: fit[0], reverse=True):
        if not other:
            return album
        if holds_the_songs is not None and asked < 2:
            asked += 1
            if holds_the_songs(album):
                return album
    return None


def album_current_id(db, album_id, service):
    """the id a library album already carries for ``service`` (spotify_id or
    external_ids), or None. never raises: no id is the old behaviour (#2475)"""
    conn = None
    try:
        from core.library2.provider_ids import parse_external_ids
        conn = db._get_connection()
        row = conn.execute("SELECT * FROM lib2_albums WHERE id=?", (int(album_id),)).fetchone()
        if row is None:
            return None
        keys = row.keys()
        column = row["spotify_id"] if service == "spotify" and "spotify_id" in keys else None
        return column or parse_external_ids(row["external_ids"] if "external_ids" in keys else None).get(service)
    except Exception:  # noqa: BLE001 - no id is the old behaviour
        return None
    finally:
        if conn is not None:
            conn.close()


# --- Idle-queue back-off ----------------------------------------------------
# Enrichment workers poll their queue on a fixed cadence even once there's
# nothing left to enrich — a fully-caught-up library still runs the full
# multi-query "find next item" lookup every idle wake, forever. Escalating the
# sleep the longer the queue stays empty (reset the moment work appears) cuts
# that idle DB/CPU cost without adding latency once real work shows up.

IDLE_BACKOFF_BASE = 10   # first (and normal) idle sleep, seconds — matches the old fixed interval
IDLE_BACKOFF_CAP = 60    # cap so a freshly-idle worker still notices new work within a minute


def idle_backoff_seconds(empty_streak: int) -> float:
    """Seconds to sleep after finding the queue empty, escalating with
    ``empty_streak`` (consecutive empty polls) up to IDLE_BACKOFF_CAP."""
    if empty_streak <= 0:
        return IDLE_BACKOFF_BASE
    return min(IDLE_BACKOFF_BASE * (2 ** min(empty_streak, 3)), IDLE_BACKOFF_CAP)


def interruptible_sleep(stop_event: threading.Event, seconds: float, step: float = 0.5) -> bool:
    """Sleep in chunks so shutdown can interrupt long waits."""
    if seconds <= 0:
        return stop_event.is_set()

    remaining = float(seconds)
    while remaining > 0 and not stop_event.is_set():
        wait_for = min(step, remaining)
        if stop_event.wait(wait_for):
            break
        remaining -= wait_for
    return stop_event.is_set()


# --- Enrichment "process this group first" override -----------------------
# Each enrichment worker normally processes artist -> album -> track. A user
# can pin one entity type to run first via the Manage Enrichment Workers modal;
# the choice is stored in config as "<service>_enrichment_priority" and read
# at the top of each worker's _get_next_item so it takes effect live. When the
# pinned group is exhausted (or unset), the worker falls back to its normal
# chain — so the default path is unchanged.

PRIORITY_ENTITIES = ('artist', 'album', 'track')


def read_enrichment_priority(service: str) -> str:
    """Return the pinned entity ('artist'|'album'|'track') for a worker, or ''.

    Read every loop so the override applies without restarting the worker.
    Any error / unset / invalid value yields '' (no override)."""
    try:
        from core.settings import config_manager
        val = (config_manager.get(f'{service}_enrichment_priority', '') or '')
        val = str(val).strip().lower()
        return val if val in PRIORITY_ENTITIES else ''
    except Exception:
        return ''


