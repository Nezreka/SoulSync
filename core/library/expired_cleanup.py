"""Pure expiry decision for the Expired Download Cleaner job.

Decides which origin-tracked downloads (watchlist / playlist, recorded by the
Download Origins provenance) are past their retention window and safe to
propose for deletion. No DB, no clock, no I/O — the job annotates each entry
with the facts (play_count, whether it's still in an active mirror) and this
module decides. Fully unit-testable.

A download is proposed for deletion ONLY when ALL hold:
- its origin's retention is set (not 'off') and it's older than that window,
  OR it left a rotating playlist (``rotated_out``, #2039) long enough ago,
- it's NOT protected (still in an actively-mirrored playlist / watched artist),
- nobody has expressed that they want it (``curated`` — see ``is_curated``),
- it does NOT predate the current library database (``grandfathered``),
- its play count is KNOWN and is FEWER than ``min_plays`` times (default 2 →
  "played more than once is kept"; play_count is the reliable signal,
  last_played is not).

Anything failing a check is kept. Deliberately conservative — this deletes the
user's files, so every unknown fails toward keeping.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from core.text.normalize import normalize_key

# Retention option → days. 'off' (or anything unmapped) disables that origin.
RETENTION_DAYS = {
    "1w": 7, "2w": 14, "3w": 21, "4w": 28,
    "2mo": 60, "3mo": 90, "6mo": 180,
}
RETENTION_OPTIONS = ["off", "1w", "2w", "3w", "4w", "2mo", "3mo", "6mo"]

# how long a track must stay gone from a rotating playlist before its download
# is cleaned up (#2039). the wait covers one bad sync that dropped tracks the
# source still has.
ROTATION_GRACE_DAYS = {"none": 0, "1d": 1, "3d": 3, "1w": 7}
ROTATION_GRACE_OPTIONS = ["none", "1d", "3d", "1w"]
# the cleaner runs about once a day and never at the exact same minute, so a
# one day wait would slip to the third run without some slack
_ROTATION_GRACE_SLACK = timedelta(hours=2)


def rotation_grace_passed(left_at: Any, grace: Optional[str], now: datetime) -> bool:
    """True when a track that left its rotating playlist at ``left_at`` has
    been gone long enough. an unreadable time or an unknown grace is a no."""
    days = ROTATION_GRACE_DAYS.get((grace or "").strip().lower())
    if days is None:
        return False
    left = parse_ts(left_at)
    if left is None:
        return False
    if days == 0:
        return True
    return now - left >= timedelta(days=days) - _ROTATION_GRACE_SLACK


def retention_cutoff(retention: Optional[str], now: datetime) -> Optional[datetime]:
    """Datetime before which an entry of this retention is expired, or None
    when the retention is off/unknown (origin never auto-cleaned)."""
    days = RETENTION_DAYS.get((retention or "").strip().lower())
    if not days:
        return None
    return now - timedelta(days=days)


def path_suffix_key(path: Any, segments: int = 2) -> str:
    """Normalised trailing path segments — the key that identifies the SAME
    file across two path namespaces.

    ``library_history.file_path`` is where SoulSync put the file;
    ``tracks.file_path`` is what the media server reported after scanning it;
    a curation signal carries whatever path that server hands back. On
    Docker/NAS installs those share no prefix, but the album folder and the
    filename survive intact, so the last two segments identify the file.

    Lives here, in the pure module, because the candidate query, the curation
    sweep and the cleanup job must all derive byte-identical keys — if any two
    of them disagree, protection silently stops matching.
    """
    text = str(path or '').replace('\\', '/').strip().rstrip('/')
    if not text:
        return ''
    parts = [p for p in text.split('/') if p]
    return '/'.join(parts[-segments:]).casefold()


# Qualifier noise stripped before a track key is built. The two sides of a
# membership check come from different metadata provenances — the mirror row
# carries the playlist source's title (e.g. Spotify), while the download was
# recorded under the discovery provider's matched title (often Deezer) — so
# "Song (Remastered)" vs "Song" drift is realistic. Stripping qualifiers can
# only ever ADD matches (more protection), never remove them: the fail-safe
# direction for a job that deletes files.
_PAREN_RE = re.compile(r'\([^()]*\)|\[[^\[\]]*\]')
_FEAT_RE = re.compile(r'\s*\b(?:feat|ft|featuring)\.?\s+.*$', re.IGNORECASE)
_DASH_QUALIFIER_RE = re.compile(
    r'\s+-\s+(?:remaster(?:ed)?|live|acoustic|demo|edit|remix|version|deluxe|'
    r'explicit|radio\s+edit|single\s+version|album\s+version|original(?:\s+mix)?|'
    r'extended\s+mix|bonus(?:\s+track)?|instrumental)\s*$',
    re.IGNORECASE)


def normalize_track_key(artist: Any, title: Any) -> str:
    """Normalized ``artist|title`` identity — the key that matches a download
    (``library_history``) to a mirrored-playlist track
    (``mirrored_playlist_tracks``).

    Both sides originate from the same sync pipeline but pass through
    different metadata (source listing vs the discovery provider's matched
    title), so the comparison is deliberately coarse: parenthetical/bracket
    qualifiers ("(Remastered)", "[Live]"), trailing "feat." clauses and
    " - <qualifier>" suffixes are stripped, then the codebase's canonical
    ``normalize_key`` folds accents, case and punctuation
    ("Beyoncé" == "beyonce", "AC/DC" == "acdc").

    '' when the artist or title is unusable — a track that cannot be
    identified must never be treated as "not in the playlist".

    Lives here, in the pure module, so the membership check is unit-testable
    without a database.
    """
    def _base(text):
        text = _PAREN_RE.sub('', str(text or ''))
        text = _FEAT_RE.sub('', text)
        text = _DASH_QUALIFIER_RE.sub('', text)
        return normalize_key(text)

    a, t = _base(artist), _base(title)
    if not a or not t:
        return ''
    return f"{a}|{t}"


def parse_ts(value: Any) -> Optional[datetime]:
    """Parse a SQLite CURRENT_TIMESTAMP (UTC, no zone) or ISO string."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    text = str(value).strip().replace(" ", "T")
    try:
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def is_curated(signals: Iterable[Any], *, min_rating: int = 3) -> bool:
    """True when any user has expressed that they want this track kept.

    Three deliberate acts count, from any user on the server: favouriting it,
    rating it at or above ``min_rating``, or putting it in a playlist. Play
    count is not among them — it records what happened, not what anyone chose.

    **A favourite outranks a rating.** People star a song they like but rate it
    low, or not at all, precisely to keep it out of their mixes (Cremonies), so
    a low rating must never cancel a favourite. Because every signal here can
    only ever add protection, that ordering falls out for free — there is no
    branch that turns a keep back into a delete.

    A rating of 0 means "unrated" on both Subsonic and Jellyfin, not "rated
    zero". Anything unreadable is treated as a keep: this decides whether to
    delete the user's file, so a malformed row must not be read as consent.
    """
    curated = False
    for signal in signals or ():
        if not isinstance(signal, dict):
            return True  # unreadable — refuse to conclude "nobody wants it"
        if signal.get("favorite") or signal.get("in_playlist"):
            curated = True
            continue
        rating = signal.get("rating")
        if rating in (None, 0, ""):
            continue
        try:
            if float(rating) >= float(min_rating):
                curated = True
        except (TypeError, ValueError):
            return True  # ditto
    return curated


def without_playlists(signals: Iterable[Any], names: Iterable[str]) -> list:
    """The signals, minus "it's in a playlist" where the only playlists are
    ``names`` (case-folded). Deleting a playlist takes its copy on the media
    server into account this way, or everything it ever synced would count as
    wanted by that copy. No names means only playlists that fill themselves.
    A sweep that didn't record which playlists keeps the signal: not knowing
    is not a reason to delete."""
    gone = set(names)
    out = []
    for signal in signals or ():
        held_by = signal.get("playlists") if isinstance(signal, dict) else None
        if (isinstance(held_by, list) and signal.get("in_playlist")
                and all(str(n or "").strip().casefold() in gone for n in held_by)):
            signal = dict(signal, in_playlist=False)
        out.append(signal)
    return out


def is_expired(
    entry: Dict[str, Any],
    *,
    watchlist_retention: Optional[str],
    playlist_retention: Optional[str],
    min_plays: int,
    now: datetime,
    rotation_keeps_played: bool = True,
) -> bool:
    """True if this origin entry should be proposed for deletion.

    ``entry`` needs: ``origin`` ('watchlist'|'playlist'), ``created_at``,
    ``play_count`` (int, or None when it could not be determined),
    ``protected`` (bool — still in an active mirror/watch), ``grandfathered``
    (bool — predates this database's lifetime, see below). ``rotated_out``
    (bool, optional) marks a download that left a rotating playlist: it skips
    the retention window and nothing else, unless ``rotation_keeps_played``
    is off (#2047): then having listened to it does not keep it either. A
    favourite, a rating or another playlist still does."""
    if entry.get("protected"):
        return False
    if entry.get("curated"):
        # Someone favourited it, rated it, or put it in a playlist. A
        # deliberate act outranks every passive measure below.
        return False
    if entry.get("grandfathered"):
        # Downloaded before the current library database was built, so every
        # local signal about it (play_count above all) was destroyed by the
        # rebuild while library_history kept the original created_at — it
        # would read as "old and never played" no matter how loved it is.
        # A rebuild must leave the user's library safe, so anything predating
        # it is out of scope permanently.
        return False
    if entry.get("rotated_out") and not rotation_keeps_played:
        # a rotating playlist is there to be listened to. its owner asked for
        # a play not to count as a reason to keep (#2047), so the play count,
        # known or not, has no say here
        return True
    play_count = entry.get("play_count")
    if play_count is None:
        # UNKNOWN, which is not the same as zero. The candidate query could
        # not match this download to a library track, so we have no idea
        # whether it was played. Guessing "never" is how a played track gets
        # deleted on any install where SoulSync's paths and the media
        # server's paths differ.
        return False
    if play_count >= max(1, int(min_plays or 1)):
        return False  # listened to enough to keep
    if entry.get("rotated_out"):
        # left a rotating playlist (#2039). every keep rule above still held,
        # only the retention window is skipped
        return True
    origin = (entry.get("origin") or "").strip().lower()
    retention = watchlist_retention if origin == "watchlist" else playlist_retention
    cutoff = retention_cutoff(retention, now)
    if cutoff is None:
        return False  # this origin's auto-clean is off
    created = parse_ts(entry.get("created_at"))
    if created is None:
        return False  # unknown age → never delete
    return created < cutoff


def select_expired(
    entries: Iterable[Dict[str, Any]],
    *,
    watchlist_retention: Optional[str],
    playlist_retention: Optional[str],
    min_plays: int = 2,
    now: Optional[datetime] = None,
    rotation_keeps_played: bool = True,
) -> List[Dict[str, Any]]:
    """Return the subset of ``entries`` that are expired + safe to delete."""
    now = now or datetime.now(timezone.utc)
    return [
        e for e in (entries or [])
        if is_expired(e, watchlist_retention=watchlist_retention,
                      playlist_retention=playlist_retention,
                      min_plays=min_plays, now=now,
                      rotation_keeps_played=rotation_keeps_played)
    ]
