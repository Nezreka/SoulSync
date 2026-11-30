"""Album Release Year Alignment: when a release first came out, in the catalogue.

Reissues, remasters and modern digital drops carry their reissue year (2011
for Queen's "Jazz" instead of 1978), which scatters albums across the
chronology. This job asks MusicBrainz when the album first came out, once per
album (the answer is stored as a provider snapshot and reused), and heals the
catalogue:

- the album's original release date (``lib2_albums.original_release_date``),
  which Re-tag projects into the ORIGINALDATE / ORIGINALYEAR tags;
- with "Update the album's year" on, the album's year and date, as a value
  the job sets on the album the way a person would (an override with its own
  reason): the library page, the DATE tag and the folder's year all read it,
  and a provider refresh does not put the reissue year back. A year a person
  set by hand is never touched;
- with Compilation Track Years on, each song's own first release on a
  compilation (#2053, ``lib2_tracks.original_release_date``), while the
  album keeps its year.

The files follow the catalogue and never through a codec or a mover of this
job's: an approved finding, or a run with Dry Run off, hands the album's files
to Re-tag's writer for the date tags and, with Rename Folders on, the album
to the Reorganize queue, which names the folder after your template.
"""

from __future__ import annotations

import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from core.library2.maintenance_subjects import (
    active_album_subjects, active_file_subjects, subject_details,
)
from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob, drop_hand_tagged
from utils.logging_config import get_logger

logger = get_logger("repair_job.album_release_year_repair")

_YEAR_RE = re.compile(r'\b(19\d\d|20\d\d)\b')

#: the stored answer: a provider snapshot of the album
EVIDENCE_SCOPE = 'release_year'
EVIDENCE_PARSER = 'release-year/1'
#: an answer is asked again after this long; "nothing found" sooner
RECHECK_DAYS, RECHECK_EMPTY_DAYS = 180, 14
#: the reason the album's year carries when this job set it
YEAR_REASON = 'Album Release Year'
#: the tag fields the album's files get from Re-tag
DATE_FIELDS = ('year', 'original_date')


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
                # several albums answer to this title. the first hit is a
                # coin toss, let the tracks decide or don't guess
                found = release_group_holding_tracks(mb_client, album_title, artist_name, track_titles)
                return _cache_and_return(_from_track_group(found) if found else None)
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


def stored_evidence(conn, album_id: int, *, prefer_original_year: bool,
                    per_track: bool) -> Optional[Dict[str, Any]]:
    """the stored answer for this album, asked with these settings, while it
    is fresh. None: ask again."""
    from core.library2.provider_snapshots import get_provider_snapshot
    snapshot = get_provider_snapshot(conn, provider='musicbrainz', entity_type='album',
                                     entity_id=int(album_id), scope=EVIDENCE_SCOPE)
    if snapshot is None or snapshot.parser_version != EVIDENCE_PARSER:
        return None
    payload = snapshot.payload if isinstance(snapshot.payload, dict) else {}
    if (payload.get('prefer') is not bool(prefer_original_year)
            or (per_track and not payload.get('per_track'))):
        return None
    days = RECHECK_DAYS if payload.get('year') else RECHECK_EMPTY_DAYS
    return payload if _fresh(snapshot.fetched_at, days) else None


def fetch_evidence(conn, album: Dict[str, Any], tracks: List[Dict[str, Any]], client: Any, *,
                   prefer_original_year: bool, per_track: bool,
                   memo: Optional[Dict[Any, Any]] = None) -> Dict[str, Any]:
    """the scoped fetch: ask MusicBrainz when the album (and, for a
    compilation, each song) first came out, and store the answer, an empty
    one too. Does not commit."""
    from core.library2.provider_snapshots import record_provider_snapshot
    payload: Dict[str, Any] = {'prefer': bool(prefer_original_year), 'per_track': bool(per_track),
                               'year': None}
    canonical = resolve_canonical_album_year(
        mb_client=client, album_title=album.get('title') or '', artist_name=album.get('artist_name') or '',
        musicbrainz_release_id=(album.get('album_source_ids') or {}).get('musicbrainz'),
        barcode=str(album.get('album_upc') or '').strip() or None, track_count=len(tracks),
        prefer_original_year=prefer_original_year, memo=memo,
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


def _album_year_now(conn, album_id: int) -> Tuple[Optional[str], Optional[str], bool]:
    """(the album's year as the user sees it, its original release date, and
    whether a person set the year by hand)"""
    from core.library2.metadata_overrides import get_field_overrides
    row = conn.execute('SELECT year, release_date, original_release_date FROM lib2_albums WHERE id=?',
                       (int(album_id),)).fetchone()
    if row is None:
        return None, None, False
    edits = get_field_overrides(conn, entity_type='release_group', entity_id=int(album_id))
    held = edits.get('year')
    by_hand = held is not None and (getattr(held, 'reason', None) or '') != YEAR_REASON
    year = extract_year(held.value) if held is not None else (extract_year(row['year'])
                                                             or extract_year(row['release_date']))
    return year, row['original_release_date'], by_hand


def album_plan(conn, album_id: int, tracks: List[Dict[str, Any]], evidence: Dict[str, Any], *,
               update_year: bool, reads: Optional[list] = None) -> Optional[Dict[str, Any]]:
    """what the catalogue and the album's files need, from the stored answer.
    None when nothing does."""
    from core.library2.retag import stored_differences
    from core.library2.tag_cache import stored_snapshot
    canonical_year, canonical_date = evidence.get('year'), evidence.get('date')
    if not canonical_year:
        return None
    current_year, original_date, by_hand = _album_year_now(conn, album_id)
    # a compilation's own first release is no song's: each song has its own
    # (#2053), and one it has none for keeps what its file says
    album_original = None if evidence.get('compilation') else (canonical_date or str(canonical_year))
    plan: Dict[str, Any] = {
        'canonical_year': str(canonical_year), 'canonical_date': canonical_date or str(canonical_year),
        'current_year': current_year, 'original_date': original_date, 'album_original': album_original,
        'set_original': (original_date or '') != (album_original or ''),
        'set_year': bool(update_year and not by_hand and current_year != str(canonical_year)),
        'track_originals': {}, 'behind': [],
    }
    stored_tracks = {int(r[0]): r[1] for r in conn.execute(
        'SELECT id, original_release_date FROM lib2_tracks WHERE album_id=?', (int(album_id),))}
    for track_id, (year, date) in (evidence.get('originals') or {}).items():
        if int(track_id) in stored_tracks and (stored_tracks[int(track_id)] or '') != (date or year):
            plan['track_originals'][int(track_id)] = date or year
    fields = list(DATE_FIELDS) if update_year else ['original_date']
    if not (plan['set_original'] or plan['set_year'] or plan['track_originals']):
        # the library is right: the files that are behind it follow it
        for track in tracks:
            snapshot = stored_snapshot(conn, track['file_id'], track.get('file_path'), track.get('tags_json'),
                                       missing_tags_json=track.get('missing_tags_json'),
                                       need='original_date', budget=reads)
            if snapshot and stored_differences(conn, int(track['id']), snapshot, fields):
                plan['behind'].append(int(track['id']))
        if not plan['behind']:
            return None
    plan['fields'] = fields
    return plan


def plan_changes(plan: Dict[str, Any]) -> List[str]:
    """what a finding says it changes"""
    changes = []
    if plan['set_year']:
        changes.append(f"Album year: {plan['current_year'] or 'unknown'} -> {plan['canonical_year']}")
    if plan['set_original']:
        changes.append(f"Original release date: {plan['original_date'] or 'none'} -> "
                       f"{plan['album_original'] or 'none (a compilation: each song has its own)'}")
    if plan['track_originals']:
        years = sorted(str(v)[:4] for v in plan['track_originals'].values())
        span = years[0] if years[0] == years[-1] else f"{years[0]} to {years[-1]}"
        changes.append(f"{len(years)} song(s) get the year they first came out ({span})")
    if plan['behind']:
        changes.append(f"{len(plan['behind'])} file(s) behind the library's dates")
    changes.append("The files' date tags follow through Library Re-tag, the folder through Library Reorganize")
    return changes


def heal_album(conn, album_id: int, plan: Dict[str, Any]) -> bool:
    """the catalogue half. Does not commit. False when nothing changed."""
    from core.library2.metadata_overrides import set_field_override
    changed = False
    if plan['set_original']:
        conn.execute('UPDATE lib2_albums SET original_release_date=?, updated_at=CURRENT_TIMESTAMP'
                     ' WHERE id=?', (plan['album_original'], int(album_id)))
        changed = True
    if plan['set_year']:
        set_field_override(conn, entity_type='release_group', entity_id=int(album_id), field_name='year',
                           value=int(plan['canonical_year']), reason=YEAR_REASON)
        set_field_override(conn, entity_type='release_group', entity_id=int(album_id),
                           field_name='release_date', value=plan['canonical_date'], reason=YEAR_REASON)
        changed = True
    for track_id, date in plan['track_originals'].items():
        conn.execute('UPDATE lib2_tracks SET original_release_date=?, updated_at=CURRENT_TIMESTAMP'
                     ' WHERE id=? AND album_id=?', (date, int(track_id), int(album_id)))
        changed = True
    return changed


def _album_tracks(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{'id': f['track_id'], 'file_id': f['file_id'], 'file_path': f['path'], 'title': f.get('title'),
             'tags_json': f.get('tags_json'), 'missing_tags_json': f.get('missing_tags_json')}
            for f in files]


@register_job
class AlbumReleaseYearRepairJob(RepairJob):
    job_id = 'album_release_year_repair'
    display_name = 'Album Release Year Alignment'
    description = 'Sets the library\'s release years to when each album first came out; the files and folders follow'
    help_text = (
        'Reissues, remasters, or modern digital drops often carry their reissue year '
        '(e.g. 2011 instead of 1978 for Queen\'s "Jazz"), scattering albums across your chronology.\n\n'
        'This tool asks MusicBrainz when each album first came out (using stored MBIDs, commercial '
        'barcodes, or title matching with shared rate limiting). The answer is kept, so an album is '
        'only looked up again after a while. Where it disagrees with the library, a finding shows '
        'what changes:\n'
        '- the album\'s original release date in the library, written into the files\' '
        'ORIGINALDATE and ORIGINALYEAR tags by Library Re-tag\n'
        '- with Update Date Tag on, the album\'s year and date in the library (a year you set by hand '
        'is kept), which the DATE tag and the folder name follow\n'
        '- with Rename Folders on, Library Reorganize files the album under your folder template, '
        'so "Jazz (2011)" becomes "Jazz (1978)" when the template names the year\n\n'
        'Settings:\n'
        '- Dry Run: When enabled (default), reports proposed corrections without changing anything\n'
        '- Rename Folders: Hand the album to Library Reorganize after the tags\n'
        '- Update Date Tag: Set the album\'s year and date to the original release, not only the '
        'ORIGINALDATE / ORIGINALYEAR tags\n'
        '- Prefer Original Year: When enabled, prefers Release Group original release date over edition date\n'
        '- Compilation Track Years: Off by default. When enabled, each song on a compilation or greatest hits '
        'album gets the year it first came out as its own original release date (Precious on The Best of '
        'Depeche Mode becomes 2005), read from the first release date MusicBrainz keeps for each recording on '
        'the album. The album, its folder and the DATE tag keep the compilation\'s own year, so the album stays '
        'one album. A song MusicBrainz has no date for is left as it is'
    )
    icon = 'repair-icon-consistency'
    default_enabled = False
    default_interval_hours = 168  # Weekly
    default_settings = {
        'dry_run': True,
        'rename_folders': True,
        'update_date_tag': True,
        'prefer_original_year': True,
        'compilation_track_years': False,
    }
    auto_fix = True
    writes_library_files = True

    def _get_setting(self, context: JobContext, key: str, default: Any) -> Any:
        cfg = context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {}) if context.config_manager else {}
        if isinstance(cfg, dict) and key in cfg:
            return cfg[key]
        return self.default_settings.get(key, default)

    def estimate_scope(self, context: JobContext) -> int:
        try:
            return len(active_album_subjects(context.db, context.config_manager))
        except Exception as e:
            logger.debug("estimate_scope query failed: %s", e)
            return 0

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        dry_run = self._get_setting(context, 'dry_run', True)
        settings = {key: self._get_setting(context, key, value) for key, value in self.default_settings.items()}
        prefer = bool(settings['prefer_original_year'])
        per_track = bool(settings['compilation_track_years'])
        client = context.mb_client
        memo: Dict[Any, Any] = {}
        reads = [2000]
        try:
            files_by_album: Dict[int, List[Dict[str, Any]]] = {}
            for subject in drop_hand_tagged(context, active_file_subjects(context.db, context.config_manager)):
                files_by_album.setdefault(int(subject['album_id']), []).append(subject)
            albums = [a for a in active_album_subjects(context.db, context.config_manager)
                      if int(a['album_id']) in files_by_album]
            albums.sort(key=lambda a: (str(a.get('artist_name') or '').casefold(),
                                       str(a.get('title') or '').casefold()))
        except Exception as e:  # noqa: BLE001
            logger.error("Release year subjects not read: %s", e, exc_info=True)
            result.errors += 1
            return result
        total = len(albums)
        if context.report_progress:
            mode = 'DRY RUN' if dry_run else 'LIVE'
            context.report_progress(phase=f'Auditing release years for {total} albums ({mode})...',
                                    log_line=f'Starting scan in {mode} mode ({total} albums)',
                                    log_type='info', scanned=0, total=total)
        for idx, album in enumerate(albums):
            if context.check_stop() or (idx % 10 == 0 and context.wait_if_paused()):
                break
            result.scanned += 1
            album_id = int(album['album_id'])
            tracks = _album_tracks(files_by_album[album_id])
            try:
                with closing(context.db._get_connection()) as conn:
                    from core.library2 import locks
                    if locks.blocks('album', album_id, 'metadata', 'Release year', conn=conn):
                        continue
                    evidence = stored_evidence(conn, album_id, prefer_original_year=prefer,
                                               per_track=per_track)
                    if evidence is None:
                        if client is None:
                            client = self._client()
                        if client is None:
                            result.stopped_early = 'MusicBrainz is not available; retry this scan.'
                            break
                        evidence = fetch_evidence(conn, album, tracks, client, prefer_original_year=prefer,
                                                  per_track=per_track, memo=memo)
                    plan = album_plan(conn, album_id, tracks, evidence,
                                      update_year=bool(settings['update_date_tag']), reads=reads)
                    conn.commit()
                if plan is None:
                    continue
                if dry_run:
                    self._file_finding(context, result, album, tracks, plan, evidence)
                else:
                    outcome = apply_release_year(context, album_id, tracks, plan, settings)
                    if outcome.get('success'):
                        result.auto_fixed += 1
                    else:
                        result.errors += 1
            except Exception as e:  # noqa: BLE001
                logger.warning("Release year of album %s not checked: %s", album_id, e)
                result.errors += 1
            if context.report_progress and (idx + 1) % 15 == 0:
                context.report_progress(scanned=idx + 1, total=total,
                                        phase=f"Auditing release years ({idx + 1}/{total})...")
        return result

    @staticmethod
    def _client():
        try:
            from core.musicbrainz_client import MusicBrainzClient
            return MusicBrainzClient()
        except Exception as e:  # noqa: BLE001
            logger.warning("No MusicBrainzClient available for release year alignment: %s", e)
            return None

    def _file_finding(self, context, result, album, tracks, plan, evidence):
        if not context.create_finding:
            return
        album_id = int(album['album_id'])
        changes = plan_changes(plan)
        inserted = context.create_finding(
            job_id=self.job_id, finding_type='album_release_year_mismatch', severity='info',
            entity_type='album', entity_id=f'lib2:{album_id}',
            file_path=str(tracks[0]['file_path']) if tracks else None,
            title=f"Release year mismatch: {album.get('title')} by {album.get('artist_name')}",
            description=f"{len(tracks)} track(s) affected. " + '; '.join(changes),
            details={
                **subject_details({'album_id': album_id, 'artist_id': album.get('artist_id')}),
                'album_id': album_id, 'album_title': album.get('title'), 'artist_name': album.get('artist_name'),
                'current_year': plan['current_year'] or 'unknown', 'canonical_year': plan['canonical_year'],
                'canonical_date': plan['canonical_date'], 'release_mbid': evidence.get('release_mbid'),
                'release_group_mbid': evidence.get('rg_mbid'), 'changes': changes,
                'tracks': [{'id': t['id'], 'file_id': t['file_id'], 'file_path': t['file_path'],
                            'title': t['title']} for t in tracks],
            })
        if inserted:
            result.findings_created += 1
        else:
            result.findings_skipped_dedup += 1
        if context.report_progress:
            context.report_progress(
                log_line=f"Found: {album.get('title')} ({plan['current_year']} -> {plan['canonical_year']})",
                log_type='warning')


def apply_release_year(roots_context: Any, album_id: int, tracks: List[Dict[str, Any]],
                       plan: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    """heal the catalogue, commit, then the files follow by the approved road"""
    from core.repair_jobs.follow import follow_approved, follow_note
    with closing(roots_context.db._get_connection()) as conn:
        healed = heal_album(conn, album_id, plan)
        conn.commit()
    track_ids = sorted({int(t['id']) for t in tracks})
    followed = follow_approved(roots_context, track_ids, plan['fields'],
                               reorganize=bool(settings.get('rename_folders', True)),
                               config_manager=getattr(roots_context, 'config_manager', None)
                               or getattr(roots_context, '_config_manager', None))
    stats = followed.get('tags') or {}
    if stats.get('failed'):
        return {'success': False, 'retryable': True,
                'error': f"{stats['failed']} file(s) not written: "
                         + '; '.join(str(e.get('error')) for e in stats.get('errors') or [])[:300]}
    message = '; '.join(plan_changes(plan)[:-1]) or f"Aligned year to {plan['canonical_year']}"
    return {'success': True, 'action': 'aligned_release_year', 'healed': healed,
            'fixed_files': int(stats.get('written') or 0),
            'message': message + follow_note(followed)}


def apply_release_year_fix(worker: Any, album_id: int, details: Dict[str, Any],
                           settings: Dict[str, Any]) -> Dict[str, Any]:
    """An approved finding: the stored answer must still say what the finding
    showed; nothing is asked of MusicBrainz here."""
    prefer = bool(settings.get('prefer_original_year', True))
    per_track = bool(settings.get('compilation_track_years', False))
    with closing(worker.db._get_connection()) as conn:
        evidence = stored_evidence(conn, album_id, prefer_original_year=prefer, per_track=per_track)
        if not evidence or str(evidence.get('year')) != str(details.get('canonical_year')):
            return {'success': False, 'retryable': True,
                    'error': 'The release year answer changed or expired; rerun Album Release Year Alignment.'}
        files = [dict(r) for r in conn.execute(
            "SELECT f.id AS file_id, f.track_id, f.path, f.tags_json, f.missing_tags_json, t.title"
            " FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
            " WHERE t.album_id=? AND COALESCE(f.file_state,'active')='active'", (int(album_id),))]
        if not files:
            return {'success': False, 'error': 'The album has no files left'}
        tracks = _album_tracks(files)
        plan = album_plan(conn, album_id, tracks, evidence,
                          update_year=bool(settings.get('update_date_tag', True)), reads=[0])
    if plan is None:
        return {'success': True, 'action': 'already_aligned',
                'message': f"The library and the files already say {details.get('canonical_year')}"}
    return apply_release_year(worker, album_id, tracks, plan, settings)


__all__ = [
    "AlbumReleaseYearRepairJob", "album_plan", "apply_release_year", "apply_release_year_fix",
    "extract_year", "fetch_evidence", "heal_album", "release_track_original_dates",
    "resolve_canonical_album_year", "song_title", "stored_evidence",
]
