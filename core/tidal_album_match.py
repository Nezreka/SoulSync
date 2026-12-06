"""finding a requested song on its own album on tidal (#2443).

an album download searched tidal once per track by artist and title, and a
search that missed (a common word, a feature in the title) fell through to
soulseek, so an album that is whole on tidal came out half mp3. now the
album is found once, its track list read, and each song taken by its exact
tidal id; only a song that doesn't line up goes to the text search.

every decision here is pure (no tidal calls), so each rule is tested on its
own: which album is the release asked for, and which of its tracks is the
song. when in doubt the answer is None and the text search runs as before:
a wrong album must never win over a search.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, List, Optional, Sequence

# the words that mark an edition rather than a different album. used only
# for a second, looser title comparison: "Ranthology (Deluxe)" is still
# Ranthology, but the exact title always wins first
_EDITION = re.compile(
    r"\s*[\(\[][^\)\]]*\b(deluxe|expanded|edition|remaster(ed)?|explicit|clean|bonus|anniversary|version)\b[^\)\]]*[\)\]]\s*$",
    re.IGNORECASE)
# a featured artist: "(feat. X)", "[with X]", or a bare "feat. X" / "ft. X" /
# "featuring X". a bare "with" is part of real titles ("Dancing with
# Myself"), so only a bracketed one counts
_FEAT = re.compile(r"\s*(?:[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s[^\)\]]*[\)\]]"
                   r"|\s(?:feat\.?|ft\.?|featuring)\s.*$)", re.IGNORECASE)
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_SPACES = re.compile(r"\s+")
# a song's length on the album against the one asked for
DURATION_SLACK_MS = 4000


def norm(text: Any) -> str:
    """lower case, accents and punctuation folded, spaces collapsed"""
    s = unicodedata.normalize("NFKC", str(text or "")).casefold()
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    s = s.replace("&", " and ")
    s = _PUNCT.sub(" ", s)
    return _SPACES.sub(" ", s).strip()


def album_key(title: Any) -> str:
    """an album title without its edition note"""
    return norm(_EDITION.sub("", str(title or "")))


def song_key(title: Any) -> str:
    """a song title without its featured artists"""
    return norm(_FEAT.sub("", str(title or ""), count=1))


def _names(album: Any) -> List[str]:
    out = []
    main = getattr(album, "artist", None)
    if main is not None and getattr(main, "name", None):
        out.append(norm(main.name))
    for a in getattr(album, "artists", None) or []:
        if getattr(a, "name", None):
            out.append(norm(a.name))
    return out


def artist_matches(album: Any, artist: str) -> bool:
    """the album is by the artist asked for (its main artist or one of its
    credited artists, either way round for "X & Y")"""
    want = norm(artist)
    if not want:
        return False
    for name in _names(album):
        if name == want or (len(want) > 2 and (want in name.split(" and ") or name in want.split(" and "))):
            return True
    return False


def pick_album(albums: Iterable[Any], artist: str, album_title: str,
               expected_tracks: Optional[int] = None) -> Optional[Any]:
    """the album that is the release asked for, or None. the artist must
    match; an exact title beats an edition-stripped one; among equals the
    track count nearest the one expected wins"""
    want_exact, want_loose = norm(album_title), album_key(album_title)
    if not want_exact:
        return None
    exact, loose = [], []
    for a in albums or []:
        if not artist_matches(a, artist):
            continue
        name = getattr(a, "name", "") or ""
        if norm(name) == want_exact:
            exact.append(a)
        elif want_loose and album_key(name) == want_loose:
            loose.append(a)
    pool = exact or loose
    if not pool:
        return None
    if expected_tracks:
        pool.sort(key=lambda a: abs(int(getattr(a, "num_tracks", 0) or 0) - int(expected_tracks)))
    return pool[0]


def _close(a_ms: Optional[int], b_ms: Optional[int]) -> bool:
    return not a_ms or not b_ms or abs(int(a_ms) - int(b_ms)) <= DURATION_SLACK_MS


def _track_ms(track: Any) -> Optional[int]:
    d = getattr(track, "duration", None)
    return int(d * 1000) if d else None


def pick_track(tracks: Sequence[Any], title: str, *, duration_ms: Optional[int] = None,
               isrc: Optional[str] = None, track_number: Optional[int] = None) -> Optional[Any]:
    """the album's track that is the song asked for, or None.

    an isrc names the recording outright. else the title must match (featured
    artists aside, tidal's version note folded in) and the length agree; two
    such (a clean and an explicit cut) are told apart by track number"""
    if isrc:
        want = str(isrc).strip().upper()
        for t in tracks:
            if str(getattr(t, "isrc", "") or "").strip().upper() == want:
                return t
    want = song_key(title)
    if not want:
        return None
    hits = []
    for t in tracks:
        name = getattr(t, "name", "") or ""
        version = (getattr(t, "version", "") or "").strip()
        full = f"{name} ({version})" if version and version.lower() not in name.lower() else name
        if song_key(full) == want or (not version and song_key(name) == want):
            if _close(_track_ms(t), duration_ms):
                hits.append(t)
    if not hits:
        return None
    if len(hits) > 1 and track_number:
        numbered = [t for t in hits if int(getattr(t, "track_num", 0) or 0) == int(track_number)]
        if numbered:
            return numbered[0]
    return hits[0]


# ── the quality a track really has ──────────────────────────────────────────

TIER_ORDER = ("low", "high", "lossless", "hires")


def advertised_tier(track: Any) -> Optional[str]:
    """the best tier tidal says this track has, or None when it doesn't say"""
    tags = {str(t).upper() for t in (getattr(track, "media_metadata_tags", None) or [])}
    if "HIRES_LOSSLESS" in tags:
        return "hires"
    q = str(getattr(track, "audio_quality", "") or "").upper()
    if q in ("HI_RES_LOSSLESS", "HI_RES"):
        return "hires"
    if q == "LOSSLESS" or "LOSSLESS" in tags:
        return "lossless"
    if q == "HIGH":
        return "high"
    if q == "LOW":
        return "low"
    return None


def effective_tier(configured: str, track: Any) -> str:
    """what a download of this track can really be: the configured tier, or
    less when the track itself isn't offered that high (a 16-bit album
    showed as 24/96 because the configured tier was stamped on it)"""
    have = advertised_tier(track)
    if have is None or configured not in TIER_ORDER:
        return configured
    return TIER_ORDER[min(TIER_ORDER.index(configured), TIER_ORDER.index(have))]


__all__ = ["norm", "album_key", "song_key", "artist_matches", "pick_album", "pick_track",
           "advertised_tier", "effective_tier", "TIER_ORDER"]
