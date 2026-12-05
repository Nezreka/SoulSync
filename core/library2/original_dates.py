"""When a release first came out: the original release dates in the catalogue.

The fetcher half of #2053 and the Album Release Year job. MusicBrainz knows
when a release group first came out and, for a compilation, when each of its
recordings did. This asks it for one album at a time and stores the answer
twice: as a provider snapshot (asked again after ``RECHECK_DAYS``, sooner when
nothing was found) and in the catalogue's own fields,
``lib2_albums.original_release_date`` and ``lib2_tracks.original_release_date``,
which Re-tag writes as ORIGINALDATE / ORIGINALYEAR. ``mb_reconcile`` fills the
album's date too when it matches the album to its release group. A date the
library already holds is kept.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("library2.original_dates")

_YEAR_RE = re.compile(r'\b(19\d\d|20\d\d)\b')

#: the stored answer: a provider snapshot of the album
EVIDENCE_SCOPE = 'release_year'
EVIDENCE_PARSER = 'release-year/2'
#: an answer is asked again after this long; "nothing found" sooner
RECHECK_DAYS, RECHECK_EMPTY_DAYS = 180, 14


def extract_year(val: Any) -> Optional[str]:
    """Extract a 4-digit year (1900-2099) from a string or number."""
    if val is None:
        return None
    s = str(val).strip()
    m = _YEAR_RE.search(s)
    return m.group(1) if m else None


def _fold_title(value: Any) -> str:
    # musicbrainz writes the typographic apostrophe, files mostly do not
    return str(value or '').replace('\u2019', "'").replace('\u2018', "'").strip().casefold()


def _same_title(a: Any, b: Any) -> bool:
    return _fold_title(a) == _fold_title(b)


_SAME_SONG_SUFFIX_RE = re.compile(
    r'\s*(?:[-\u2013]\s*|[(\[])\s*(?:\d{4}\s+)?'
    r'(?:digital(?:ly)?\s+)?(?:remaster(?:ed)?|mono|stereo|album version|single version)'
    r'(?:\s+(?:version|\d{4}))?\s*[)\]]?\s*$',
    re.IGNORECASE,
)


def song_title(title: Any) -> str:
    """a track title without the words that only name a pressing of the same
    song ("Hotel California - 2013 Remaster"). a remix or a live cut is its
    own recording and keeps its words."""
    text = str(title or '').strip()
    cleaned = _SAME_SONG_SUFFIX_RE.sub('', text).strip()
    return cleaned or text


def release_track_original_dates(
    mb_client: Any,
    release_id: Optional[str],
    memo: Optional[Dict[Any, Any]] = None,
    not_after: Optional[str] = None,
) -> Dict[str, Tuple[str, str]]:
    """when each song on a release first came out: folded title -> (year, date).

    a greatest hits album has one year and its songs have a dozen (#2053).
    musicbrainz keeps the first release date of every recording, and the
    release's own track list names the exact recordings on it, so one lookup
    answers for the whole album. searching for a song by name instead was
    tried against the live service and was wrong more often than right: it
    returns the 25 best-ranked of a hit's hundreds of recordings, and the
    earliest of those is rarely the original.

    a title on the release twice with two different years (the song and its
    re-recording) is left out: nothing here says which one a file is.
    ``not_after`` is the album's own year. a song cannot be newer than the
    collection it is on, so a later date is bad data and is dropped.
    """
    if mb_client is None or not release_id:
        return {}
    key = ('track_originals', release_id)
    if memo is not None and key in memo:
        release = memo[key]
    else:
        try:
            release = mb_client.get_release(release_id, includes=['recordings'])
        except Exception as e:
            logger.debug("track list lookup for release %s failed: %s", release_id, e)
            release = None
        if memo is not None:
            memo[key] = release
    limit = extract_year(not_after)
    found: Dict[str, Tuple[str, str]] = {}
    clash: set = set()
    for medium in ((release or {}).get('media') or []) if isinstance(release, dict) else []:
        for track in (medium.get('tracks') or []) if isinstance(medium, dict) else []:
            if not isinstance(track, dict):
                continue
            recording = track.get('recording') or {}
            date = str(recording.get('first-release-date') or '')
            year = extract_year(date[:4])
            title = _fold_title(song_title(track.get('title') or recording.get('title')))
            if not title or not year or (limit and int(year) > int(limit)):
                continue
            if title in found and found[title][0] != year:
                clash.add(title)
            found.setdefault(title, (year, date))
    return {title: when for title, when in found.items() if title not in clash}


def release_group_holding_tracks(
    mb_client: Any,
    album_title: str,
    artist_name: str,
    track_titles: Optional[List[str]],
    max_titles: int = 2,
    prefer_plain: bool = False,
) -> Optional[Tuple[str, Optional[str]]]:
    """the one release group, titled like the album, whose releases carry the
    library's tracks. (rg_mbid, a release mbid in it) or None when the tracks
    don't settle it.

    weezer has eight albums called "Weezer". the title alone picked the red
    album (2008) for buddy holly, which is on the blue album (1994) (#1609).

    ``prefer_plain`` is for an album whose stored id was just shown to be some
    other release: every title is asked (a search answer lists only some of a
    recording's releases, and which ones changes from call to call), and when
    exactly one of the groups holding the tracks is a plain studio album with
    an official release, it is the answer over any compilation, live set or
    bootleg of the same name, however many of them there are.
    """
    hits: Dict[str, int] = {}
    a_release: Dict[str, Optional[str]] = {}
    plain: set = set()
    if prefer_plain:
        max_titles = max(max_titles, 3)
    for title in [t for t in (track_titles or []) if t][:max_titles]:
        try:
            recordings = mb_client.search_recording(title, artist_name, limit=25)
        except Exception as e:
            logger.debug("recording search for '%s' failed: %s", title, e)
            continue
        if not isinstance(recordings, list):
            continue
        groups = set()
        for rec in recordings:
            if not isinstance(rec, dict) or not _same_title(rec.get('title'), title):
                continue
            for rel in rec.get('releases') or []:
                if not isinstance(rel, dict) or not _same_title(rel.get('title'), album_title):
                    continue
                rg_id = (rel.get('release-group') or {}).get('id')
                if rg_id:
                    groups.add(rg_id)
                    a_release.setdefault(rg_id, rel.get('id'))
                    if (not (rel.get('release-group') or {}).get('secondary-types')
                            and str(rel.get('status') or '').lower() == 'official'):
                        plain.add(rg_id)
        for rg_id in groups:
            hits[rg_id] = hits.get(rg_id, 0) + 1
        ranked = sorted(hits.items(), key=lambda kv: -kv[1])
        # one clear winner, else let the next track break the tie
        if not prefer_plain and ranked and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
            return ranked[0][0], a_release.get(ranked[0][0])
    if prefer_plain and hits:
        studio = [rg_id for rg_id in hits if rg_id in plain]
        if len(studio) == 1:
            return studio[0], a_release.get(studio[0])
        ranked = sorted(hits.items(), key=lambda kv: -kv[1])
        if len(ranked) == 1 or ranked[0][1] > ranked[1][1]:
            return ranked[0][0], a_release.get(ranked[0][0])
    return None


def _release_track_titles(release: Any) -> List[str]:
    return [
        _fold_title(song_title(track.get('title') or (track.get('recording') or {}).get('title')))
        for medium in ((release or {}).get('media') or []) if isinstance(medium, dict)
        for track in (medium.get('tracks') or []) if isinstance(track, dict)
    ]


def stored_release_is_refuted(mb_client: Any, release_id: str,
                              track_titles: Optional[List[str]]) -> bool:
    """True when the release an album's stored id names does not carry the
    album's tracks: fewer than half of them are on its track list.

    a stored id can come from a title-only match. the eagles' first album
    (1972), held as three tracks, carried the id of a 1996 live bootleg also
    called "Eagles", and the job wanted the folder renamed to 1996 (#2053).
    one song in common is what a live set and a studio album always share.
    unknown (no track list, one track) is not refuted.
    """
    titles = {_fold_title(song_title(t)) for t in (track_titles or []) if t}
    if len(titles) < 2:
        return False
    try:
        release = mb_client.get_release(release_id, includes=['recordings'])
    except Exception as e:
        logger.debug("track list lookup for release %s failed: %s", release_id, e)
        return False
    on_release = set(_release_track_titles(release)) if isinstance(release, dict) else set()
    if not on_release:
        return False
    return len(titles & on_release) * 2 < len(titles)


def resolve_canonical_album_year(
    mb_client: Any,
    album_title: str,
    artist_name: str,
    musicbrainz_release_id: Optional[str] = None,
    barcode: Optional[str] = None,
    track_count: int = 0,
    prefer_original_year: bool = True,
    memo: Optional[Dict[str, Any]] = None,
    track_titles: Optional[List[str]] = None,
) -> Optional[Tuple[str, Optional[str], Optional[str], Optional[str]]]:
    """Resolve the canonical release year from MusicBrainz.

    ``track_titles`` (the library's tracks on this album) settle which album
    is meant when the artist has several with the same title (#1609).

    Returns:
        (canonical_year, canonical_date, release_mbid, release_group_mbid) or None.
    """
    if mb_client is None:
        return None

    memo_key = (
        (musicbrainz_release_id or '').strip(),
        (barcode or '').strip(),
        (album_title or '').strip().lower(),
        (artist_name or '').strip().lower(),
        # two same-titled albums in one library are different answers
        tuple(sorted(str(t).casefold() for t in (track_titles or []))),
    )
    if memo is not None and memo_key in memo:
        return memo[memo_key]

    def _cache_and_return(val):
        if memo is not None:
            memo[memo_key] = val
        return val

    def _note_group_types(rg):
        """remember what kind of release group this is (album, compilation,
        live) for the caller, who asks with `release_group_is_compilation`."""
        if memo is not None and isinstance(rg, dict) and rg.get('id') and 'secondary-types' in rg:
            memo[('rg_types', rg['id'])] = list(rg.get('secondary-types') or [])

    def _from_track_group(found):
        """the year of the release group the tracks are on."""
        rg_id, rel_id = found
        try:
            rg = mb_client.get_release_group(rg_id) or {}
        except Exception as e:
            logger.debug("release group %s lookup failed: %s", rg_id, e)
            return None
        _note_group_types(rg)
        rg_date = rg.get('first-release-date')
        year = extract_year(rg_date)
        if not year:
            return None
        return (year, rg_date, rel_id, rg_id)

    def _tracks_say_otherwise(rg_id, prefer_plain=False):
        """a release group picked by title alone, checked against the tracks.
        a better answer when the tracks sit on a different same-titled album,
        else None."""
        if not track_titles:
            return None
        found = release_group_holding_tracks(
            mb_client, album_title, artist_name, track_titles, prefer_plain=prefer_plain)
        if not found or found[0] == rg_id:
            return None
        return _from_track_group(found)

    # 1. Pinned or known MusicBrainz release ID
    if musicbrainz_release_id:
        try:
            rel = mb_client.get_release(musicbrainz_release_id, includes=['release-groups'])
            if rel:
                rg = rel.get('release-group') or {}
                _note_group_types(rg)
                # a stored id can come from a title-only match too. a
                # disambiguated group ("Red Album") means same-titled albums
                # exist, so check the tracks really are on it
                # a bootleg, a live set or a compilation is what a title-only
                # match lands on when the studio album shares its name. its
                # track list says whether this album is really it
                odd_one = bool(rg.get('secondary-types')) or (
                    str(rel.get('status') or 'official').lower() != 'official')
                refuted = bool(
                    odd_one and prefer_original_year and track_titles
                    and stored_release_is_refuted(mb_client, musicbrainz_release_id, track_titles))
                if rg.get('disambiguation') and prefer_original_year and not refuted:
                    better = _tracks_say_otherwise(rg.get('id'))
                    if better:
                        return _cache_and_return(better)
                if refuted:
                    found = release_group_holding_tracks(
                        mb_client, album_title, artist_name, track_titles, prefer_plain=True)
                    if found and found[0] != rg.get('id'):
                        return _cache_and_return(_from_track_group(found))
                    # the id is wrong and nothing says what is right: no guess
                    return _cache_and_return(None)
                rg_date = rg.get('first-release-date')
                rel_date = rel.get('date')
                chosen_date = (rg_date if prefer_original_year and rg_date else (rel_date or rg_date))
                year = extract_year(chosen_date)
                if year:
                    return _cache_and_return((year, chosen_date, musicbrainz_release_id, rg.get('id')))
        except Exception as e:
            logger.debug("MusicBrainz lookup by release ID failed: %s", e)

    # 2. Barcode search
    if barcode:
        try:
            barcode_results = mb_client.search_release_by_barcode(barcode, limit=5)
            if barcode_results:
                best = barcode_results[0]
                rg = best.get('release-group') or {}
                rg_date = rg.get('first-release-date')
                rel_date = best.get('date')
                # If first-release-date is missing on search hit, fetch full release details
                if prefer_original_year and not rg_date and best.get('id'):
                    try:
                        full_rel = mb_client.get_release(best['id'], includes=['release-groups'])
                        if full_rel:
                            rg = full_rel.get('release-group') or rg
                            rg_date = rg.get('first-release-date')
                            rel_date = full_rel.get('date') or rel_date
                    except Exception as e:
                        logger.debug("Failed fetching full release details for barcode hit: %s", e)
                chosen_date = (rg_date if prefer_original_year and rg_date else (rel_date or rg_date))
                year = extract_year(chosen_date)
                _note_group_types(rg)
                if year:
                    return _cache_and_return((year, chosen_date, best.get('id'), rg.get('id')))
        except Exception as e:
            logger.debug("MusicBrainz lookup by barcode failed: %s", e)

    # 3. Search by title and artist
    if album_title and artist_name:
        try:
            search_results = mb_client.search_release(album_title, artist_name, limit=5)
            same_titled_groups = {
                (r.get('release-group') or {}).get('id')
                for r in (search_results or []) if isinstance(r, dict)
            } - {None}
            if len(same_titled_groups) > 1 and prefer_original_year:
                # several releases answer to this title. let the tracks decide first.
                found = release_group_holding_tracks(mb_client, album_title, artist_name, track_titles)
                if found:
                    return _cache_and_return(_from_track_group(found))
                # For 1-track singles sharing a title with an album (#2426), disambiguate
                # when exactly one matching release group has primary-type 'Single'.
                if track_count == 1:
                    single_hits = [
                        r for r in (search_results or [])
                        if isinstance(r, dict)
                        and str((r.get('release-group') or {}).get('primary-type') or '').lower() == 'single'
                    ]
                    single_groups = {
                        (r.get('release-group') or {}).get('id') for r in single_hits
                    } - {None}
                    if len(single_groups) == 1:
                        best = single_hits[0]
                        rg = best.get('release-group') or {}
                        rg_date = rg.get('first-release-date')
                        rel_date = best.get('date')
                        if prefer_original_year and not rg_date and best.get('id'):
                            try:
                                full_rel = mb_client.get_release(best['id'], includes=['release-groups'])
                                if full_rel:
                                    rg = full_rel.get('release-group') or rg
                                    rg_date = rg.get('first-release-date')
                                    rel_date = full_rel.get('date') or rel_date
                            except Exception as e:
                                logger.debug("Failed fetching full release details for single hit: %s", e)
                        chosen_date = (rg_date if prefer_original_year and rg_date else (rel_date or rg_date))
                        year = extract_year(chosen_date)
                        _note_group_types(rg)
                        if year:
                            return _cache_and_return((year, chosen_date, best.get('id'), rg.get('id')))
                return _cache_and_return(None)
            if search_results:
                best = search_results[0]
                rg = best.get('release-group') or {}
                rg_date = rg.get('first-release-date')
                rel_date = best.get('date')
                if prefer_original_year and not rg_date and best.get('id'):
                    try:
                        full_rel = mb_client.get_release(best['id'], includes=['release-groups'])
                        if full_rel:
                            rg = full_rel.get('release-group') or rg
                            rg_date = rg.get('first-release-date')
                            rel_date = full_rel.get('date') or rel_date
                    except Exception as e:
                        logger.debug("Failed fetching full release details for search hit: %s", e)
                chosen_date = (rg_date if prefer_original_year and rg_date else (rel_date or rg_date))
                year = extract_year(chosen_date)
                _note_group_types(rg)
                if year:
                    return _cache_and_return((year, chosen_date, best.get('id'), rg.get('id')))
        except Exception as e:
            logger.debug("MusicBrainz lookup by release search failed: %s", e)

    return _cache_and_return(None)


def release_group_is_compilation(mb_client: Any, rg_mbid: Optional[str],
                                 memo: Optional[Dict[Any, Any]] = None) -> bool:
    """True when musicbrainz files this release group as a compilation."""
    if not rg_mbid or mb_client is None:
        return False
    key = ('rg_types', rg_mbid)
    if memo is None or key not in memo:
        try:
            rg = mb_client.get_release_group(rg_mbid) or {}
        except Exception as e:
            logger.debug("release group %s lookup failed: %s", rg_mbid, e)
            return False
        types = list(rg.get('secondary-types') or []) if isinstance(rg, dict) else []
        if memo is None:
            return any(str(t).lower() == 'compilation' for t in types)
        memo[key] = types
    return any(str(t).lower() == 'compilation' for t in (memo[key] or []))


def _fresh(fetched_at: Any, days: int) -> bool:
    try:
        when = datetime.fromisoformat(str(fetched_at).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - when < timedelta(days=days)


def stored_answer(conn, album_id: int, *, per_track: bool = False) -> Optional[Dict[str, Any]]:
    """the stored answer for this album while it is fresh (and, ``per_track``,
    one that asked about the songs too). None: ask again."""
    from core.library2.provider_snapshots import get_provider_snapshot
    snapshot = get_provider_snapshot(conn, provider='musicbrainz', entity_type='album',
                                     entity_id=int(album_id), scope=EVIDENCE_SCOPE)
    if snapshot is None or snapshot.parser_version != EVIDENCE_PARSER:
        return None
    payload = snapshot.payload if isinstance(snapshot.payload, dict) else {}
    if per_track and not payload.get('per_track'):
        return None
    days = RECHECK_DAYS if payload.get('year') else RECHECK_EMPTY_DAYS
    return payload if _fresh(snapshot.fetched_at, days) else None


def _ask(conn, album: Dict[str, Any], tracks: List[Dict[str, Any]], client: Any, *,
         per_track: bool, memo: Optional[Dict[Any, Any]]) -> Dict[str, Any]:
    from core.library2.provider_snapshots import record_provider_snapshot
    payload: Dict[str, Any] = {'per_track': bool(per_track), 'year': None}
    canonical = resolve_canonical_album_year(
        mb_client=client, album_title=album.get('title') or '', artist_name=album.get('artist_name') or '',
        musicbrainz_release_id=(album.get('album_source_ids') or {}).get('musicbrainz'),
        barcode=str(album.get('album_upc') or '').strip() or None, track_count=len(tracks),
        prefer_original_year=True, memo=memo,
        track_titles=[t['title'] for t in tracks if t.get('title')])
    if canonical:
        year, date, release_mbid, rg_mbid = canonical
        payload.update(year=year, date=date or year, release_mbid=release_mbid, rg_mbid=rg_mbid)
        if per_track and release_group_is_compilation(client, rg_mbid, memo):
            payload['compilation'] = True
            originals = release_track_original_dates(client, release_mbid, memo=memo, not_after=year)
            payload['originals'] = {
                str(t['id']): list(found) for t in tracks
                if (found := originals.get(_fold_title(song_title(t.get('title')))))}
    record_provider_snapshot(conn, provider='musicbrainz', entity_type='album',
                             entity_id=int(album['album_id']), scope=EVIDENCE_SCOPE,
                             parser_version=EVIDENCE_PARSER, payload=payload, is_complete=True,
                             provider_entity_id=payload.get('rg_mbid') or payload.get('release_mbid'))
    return payload


def ensure_original_dates(conn, album: Dict[str, Any], tracks: List[Dict[str, Any]], client: Any, *,
                          per_track: bool = False,
                          memo: Optional[Dict[Any, Any]] = None) -> Optional[Dict[str, Any]]:
    """the scoped fetch: the album's original release date (and, ``per_track``,
    each song's on a compilation) in the catalogue. Asks MusicBrainz only
    when there is no fresh stored answer, and fills only dates the library
    does not hold yet. ``tracks`` are ``{'id', 'title'}``. Answers what
    MusicBrainz said, None when it could not be asked. Does not commit."""
    album_id = int(album['album_id'])
    answer = stored_answer(conn, album_id, per_track=per_track)
    if answer is None:
        if client is None:
            return None
        answer = _ask(conn, album, tracks, client, per_track=per_track, memo=memo)
    if answer.get('compilation'):
        # what MusicBrainz says the release is, for a kind nobody knew yet:
        # Re-tag gives a compilation's songs their own dates, never its own
        from core.library2.release_kind import confirm_release_kind
        confirm_release_kind(conn, album_id, 'compilation')
    if answer.get('year'):
        conn.execute("UPDATE lib2_albums SET original_release_date=?, updated_at=CURRENT_TIMESTAMP"
                     " WHERE id=? AND COALESCE(original_release_date,'')=''",
                     (answer.get('date') or answer['year'], album_id))
    for track_id, (year, date) in (answer.get('originals') or {}).items():
        conn.execute("UPDATE lib2_tracks SET original_release_date=?, updated_at=CURRENT_TIMESTAMP"
                     " WHERE id=? AND album_id=? AND COALESCE(original_release_date,'')=''",
                     (date or year, int(track_id), album_id))
    return answer


__all__ = [
    "ensure_original_dates", "extract_year", "release_group_is_compilation",
    "release_track_original_dates", "resolve_canonical_album_year", "song_title", "stored_answer",
]
