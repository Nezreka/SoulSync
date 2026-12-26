"""Resolve an album's canonical tracklist so missing tracks show real titles.

Lidarr shows the full tracklist of an album (from metadata) and marks which tracks
are present vs missing. We fetch the canonical tracklist from a metadata provider
(Spotify by id, else Deezer by search — both reusing SoulSync's existing clients)
and cache it on ``lib2_albums.tracklist_json``. The read path (``queries.get_album``)
then fills missing-track placeholders with the real title instead of "Track N".

Resolution is best-effort and never raises — when no provider yields a tracklist,
the UI falls back to numbered missing slots.
"""

from __future__ import annotations

import re

import json
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Mapping, Optional, Tuple

from core.library2 import field_history
from core.library2.provider_ids import parse_external_ids, provider_only
from utils.logging_config import get_logger

logger = get_logger("library2.completeness")


def _json_object(raw: Any) -> Dict[str, str]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {
        str(key).strip().lower(): str(item).strip()
        for key, item in value.items()
        if str(key).strip() and str(item).strip()
    }


def _track_artist_credits(raw: Any) -> List[Tuple[str, Optional[str]]]:
    """``(name, provider_id)`` per credit, in the order the provider credited.

    ``provider_id`` is ``None`` for caches written by an earlier parser, which
    stored names only. That is exactly the state this function exists to stop
    producing: an id-less credit becomes an id-less artist row, and the
    unmapped-artist reconciler then infers one from the album anchor — which
    resolves to the album's PRIMARY artist, not to the guest.
    """
    if not raw:
        return []
    if isinstance(raw, (str, bytes, Mapping)):
        raw = [raw]
    try:
        entries = list(raw)
    except TypeError:
        entries = [raw]

    credits: List[Tuple[str, Optional[str]]] = []
    seen = set()
    for entry in entries:
        provider_id = None
        if isinstance(entry, Mapping):
            nested = entry.get("artist")
            if isinstance(nested, Mapping):
                entry = nested
            name = entry.get("name") or entry.get("artist_name")
            provider_id = entry.get("id") or entry.get("artist_id")
        else:
            name = entry
        text = str(name or "").strip()
        key = text.casefold()
        if text and key != "unknown artist" and key not in seen:
            seen.add(key)
            identifier = str(provider_id).strip() if provider_id else None
            credits.append((text, identifier or None))
    return credits


def _credits_may_mint_artists(album_row: Any) -> bool:
    """May this release's credits create artists the library does not have yet?

    Only for a release the user owns or has asked for. A discography sync pulls
    an artist's entire back catalogue purely so it can be browsed, and
    resolving those tracklists used to mint a full artist row for every name
    credited on every one of them: on the production library 82 of 380 artists
    (22%) existed for no other reason, each listed as a library artist whose
    "My Library" is necessarily empty. Credits to artists the library already
    knows are still recorded either way — this governs creation, not linking.
    """
    try:
        origin = str(album_row["origin"] or "library")
    except (IndexError, KeyError, TypeError):
        origin = "library"
    if origin != "discography":
        return True
    try:
        return bool(album_row["monitored"])
    except (IndexError, KeyError, TypeError):
        return True


def _entry_credit_source(entry: Mapping[str, Any]) -> Optional[str]:
    """Which provider namespace this entry's credit ids belong to.

    The parser stamps ``provider`` onto every entry it writes; older cached
    entries only carry ``external_ids``, whose single provider key says the
    same thing.
    """
    provider = str(entry.get("provider") or "").strip().lower()
    if provider:
        return provider
    for source in provider_only(parse_external_ids(entry.get("external_ids"))):
        return source
    return None


_CREDIT_SPLIT = re.compile(r"\s*,\s*|\s+&\s+")


def _split_placeholder_credit(conn, names, album_primary_artist_id):
    """Deezer sometimes credits one placeholder "artist" named after the whole
    credit line ("MSR, KOTONOHOUSE, RANASOL & Machico", #2420). split it into
    its names, without the placeholder's provider id, when it's clearly that:
    one credit, its first name is the album's own artist, and the line is
    more than that name. a real band named with commas or "&" (Crosby, Stills,
    Nash & Young; Earth, Wind & Fire) is its album's artist or doesn't start
    with it, so it never splits. the same list comes back when nothing splits"""
    if len(names) != 1:
        return names
    name, _provider_id = names[0]
    parts = [p.strip() for p in _CREDIT_SPLIT.split(str(name or "")) if p.strip()]
    if len(parts) < 2:
        return names
    row = conn.execute("SELECT name FROM lib2_artists WHERE id=?", (album_primary_artist_id,)).fetchone()
    primary = str((row[0] if row else "") or "").strip().casefold()
    if not primary or primary == str(name).strip().casefold() or parts[0].casefold() != primary:
        return names
    return [(part, None) for part in dict.fromkeys(parts)]


def _persist_track_artist_credits(
    conn, track_id: int, album_id: int, album_primary_artist_id: int,
    raw_artists: Any, *, credit_source: Optional[str] = None,
    may_create_artists: bool = True,
) -> None:
    """Persist per-track credits and make their album appearance reachable.

    ``may_create_artists=False`` records the credits of artists the library
    already knows but mints no new rows — see :func:`_credits_may_mint_artists`.
    """
    names = _track_artist_credits(raw_artists)
    split = _split_placeholder_credit(conn, names, album_primary_artist_id)
    if split is not names:
        # names without an id mint no rows: only artists the library knows link
        names, may_create_artists = split, False
    if not names:
        conn.execute(
            "INSERT OR IGNORE INTO lib2_track_artists"
            "(track_id, artist_id, role, position) VALUES(?,?, 'primary', 0)",
            (track_id, album_primary_artist_id),
        )
        return

    # Provider-only positions have no more authoritative local tag credit to
    # preserve. Replace the old album-primary fallback so a refreshed cache
    # heals rows created by earlier parser versions. Owned files remain
    # additive: their imported/tag-derived credit must not be discarded.
    owns_file = conn.execute(
        "SELECT 1 FROM lib2_track_files WHERE track_id=? "
        "AND COALESCE(file_state, 'active')<>'deleted' LIMIT 1",
        (track_id,),
    ).fetchone()
    if owns_file is None:
        conn.execute("DELETE FROM lib2_track_artists WHERE track_id=?", (track_id,))

    from core.library2.autolink import find_or_create_artist
    for position, (name, provider_id) in enumerate(names):
        artist_id = find_or_create_artist(
            conn, name, spotify_id=provider_id, source=credit_source,
            create=may_create_artists,
        )
        if artist_id is None:
            continue
        conn.execute(
            "INSERT INTO lib2_track_artists(track_id, artist_id, role, position) "
            "VALUES(?,?,?,?) ON CONFLICT(track_id, artist_id) DO UPDATE SET "
            "role=excluded.role, position=excluded.position",
            (track_id, artist_id, "primary" if position == 0 else "featured", position),
        )
        conn.execute(
            "INSERT INTO lib2_album_artists(album_id, artist_id, role) "
            "VALUES(?,?,?) ON CONFLICT(album_id, artist_id) DO NOTHING",
            (
                album_id,
                artist_id,
                "primary" if int(artist_id) == int(album_primary_artist_id) else "featured",
            ),
        )


def _album_tracklist_context(
    conn: Any, album_id: int,
) -> Optional[Tuple[Any, Dict[str, Any], Dict[str, str]]]:
    """Return album row, edition reference and provider IDs for cache binding."""
    row = conn.execute(
        """SELECT al.title, al.primary_artist_id, al.tracklist_json,
                  al.canonical_source, al.canonical_album_id, al.canonical_locked,
                  al.year AS album_year,
                  al.release_date AS album_release_date,
                  al.track_count AS album_track_count,
                  al.expected_track_count AS album_expected_track_count,
                  al.spotify_id AS album_spotify_id,
                  al.musicbrainz_id AS album_musicbrainz_id,
                  al.musicbrainz_release_group_id AS album_release_group_mbid,
                  al.external_ids AS album_external_ids,
                  ed.id AS release_edition_id,
                  ed.release_date AS edition_release_date,
                  ed.track_count AS edition_track_count,
                  ed.spotify_id AS edition_spotify_id,
                  ed.musicbrainz_id AS edition_musicbrainz_id,
                  ed.external_ids AS edition_external_ids
             FROM lib2_albums al
             LEFT JOIN lib2_release_editions ed
                    ON ed.release_group_id=al.id AND ed.is_default=1
            WHERE al.id=?""",
        (album_id,),
    ).fetchone()
    if row is None:
        return None

    source_ids = _json_object(row["album_external_ids"])
    source_ids.update(_json_object(row["edition_external_ids"]))
    spotify_id = row["edition_spotify_id"] or row["album_spotify_id"]
    musicbrainz_id = row["edition_musicbrainz_id"] or row["album_musicbrainz_id"]
    if spotify_id:
        source_ids["spotify"] = str(spotify_id)
    if musicbrainz_id:
        source_ids["musicbrainz"] = str(musicbrainz_id)
    elif row["album_release_group_mbid"]:
        # No concrete release is known for this row — a discography row never
        # has one. MusicBrainz's ``get_album_tracks`` resolves a release GROUP
        # too (it picks a release from the group), so the group id is a usable
        # tracklist key and the only one these rows have. It is deliberately
        # NOT stored under this key in the database: there it would be read as
        # a release id by the tag writer and the /release/ link.
        source_ids["musicbrainz"] = str(row["album_release_group_mbid"])
    release_date = (
        row["edition_release_date"]
        or row["album_release_date"]
        or (str(row["album_year"]) if row["album_year"] else None)
    )
    track_count = (
        row["edition_track_count"]
        or row["album_expected_track_count"]
        or row["album_track_count"]
    )
    reference = {
        "release_edition_id": row["release_edition_id"],
        "spotify_id": source_ids.get("spotify"),
        "musicbrainz_id": source_ids.get("musicbrainz"),
        "external_ids": dict(sorted(source_ids.items())),
        "release_date": release_date,
        "track_count": track_count,
    }
    # Only a manual pin decides which release is fetched (see resolve_tracklist);
    # an automatic one leaves the lookup alone and must not void its snapshots.
    if row['canonical_locked'] and row['canonical_source'] and row['canonical_album_id']:
        reference['canonical_release'] = {
            'source': str(row['canonical_source']).lower(),
            'id': str(row['canonical_album_id']),
        }
    return row, reference, source_ids


def _snapshot_tracks(snapshot: Any, reference: Mapping[str, Any]) -> Optional[List[dict]]:
    from core.library2.provider_adapters import TRACKLIST_PARSER_VERSION

    if snapshot is None or not snapshot.is_complete:
        return None
    if snapshot.parser_version != TRACKLIST_PARSER_VERSION:
        return None
    payload = snapshot.payload
    if not isinstance(payload, dict) or payload.get("reference") != dict(reference):
        return None
    tracks = payload.get("tracks")
    if not isinstance(tracks, list) or not tracks:
        return None
    return [track for track in tracks if isinstance(track, dict)] or None


def _delete_track_row(conn, track_id: int) -> None:
    """Remove one track row and its dependent rows, its edition shadow rows
    included (only its own: see ``prune_edition_rows_for_track``)."""
    from core.library2.editions import prune_edition_rows_for_track
    prune_edition_rows_for_track(conn.cursor(), track_id)
    conn.execute(
        "DELETE FROM lib2_monitor_rules WHERE entity_type='track' AND entity_id=?",
        (track_id,),
    )
    conn.execute("DELETE FROM lib2_wanted_tracks WHERE track_id=?", (track_id,))
    conn.execute("DELETE FROM lib2_track_artists WHERE track_id=?", (track_id,))
    conn.execute("DELETE FROM lib2_tracks WHERE id=?", (track_id,))


_STRAY_SQL = """
    SELECT t.id, t.title, t.track_number, COALESCE(t.disc_number, 1) AS disc_number
      FROM lib2_tracks t
      JOIN lib2_albums al ON al.id = t.album_id
     WHERE t.album_id = ?
       AND TRIM(COALESCE(al.musicbrainz_id, '')) <> ''
       AND TRIM(COALESCE(t.musicbrainz_id, '')) = ''
       AND NOT EXISTS (SELECT 1 FROM lib2_track_files f
                        WHERE f.track_id = t.id AND COALESCE(f.file_state, 'active') <> 'deleted')
       AND NOT EXISTS (SELECT 1 FROM lib2_monitor_rules r
                        WHERE r.entity_type = 'track' AND r.entity_id = t.id
                          AND r.monitored = 1 AND r.provenance = 'user_explicit')
     ORDER BY COALESCE(t.disc_number, 1), t.track_number, t.id"""


def stray_tracks(conn, album_id: int) -> List[dict]:
    """songs an album holds that its release doesn't (#2569 follow-up, Storm's
    compilation): rows left from earlier matches and downloads, sitting beside
    the matched release's own tracks as a second track 1, a second track 2.
    only on an album matched to a MusicBrainz release: a song with no
    MusicBrainz id of its own, no file, and that you didn't heart yourself.
    a song with a file or one you asked for is never one"""
    return [dict(r) for r in conn.execute(_STRAY_SQL, (int(album_id),)).fetchall()]


def remove_stray_tracks(conn, album_id: int, track_ids) -> int:
    """remove the songs asked for that are still strays (checked again here,
    so a row that got a file since the preview stays). does not commit"""
    still = {int(r["id"]) for r in stray_tracks(conn, album_id)}
    removed = 0
    for tid in sorted({int(t) for t in track_ids or ()} & still):
        _delete_track_row(conn, tid)
        removed += 1
    return removed


def _trim_excess_fileless_tracks(conn, album_id: int, expected: int,
                                  protect_ids: Optional[set] = None) -> int:
    """Drop surplus provider-only rows when an old import over-materialized them.

    ``protect_ids`` (rows the current call's entries matched or inserted) are
    never dropped — the tracklist just reaffirmed those positions are real,
    even when the album's stored ``expected_track_count`` predates that
    knowledge and is now an undercount.
    """
    if expected <= 0:
        return 0
    protect_ids = protect_ids or set()
    rows = conn.execute(
        """SELECT t.id, t.legacy_track_id, t.monitored,
                  EXISTS(SELECT 1 FROM lib2_track_files f
                          WHERE f.track_id = t.id
                            AND COALESCE(f.file_state,'active')<>'deleted') AS has_file,
                  EXISTS(
                      SELECT 1 FROM lib2_monitor_rules r
                       WHERE r.entity_type='track' AND r.entity_id=t.id
                         AND r.monitored=1
                  ) AS has_positive_rule,
                  EXISTS(
                      SELECT 1 FROM lib2_wanted_tracks w
                       WHERE w.track_id=t.id AND w.wanted=1
                  ) AS is_wanted
             FROM lib2_tracks t
            WHERE t.album_id=?
            ORDER BY COALESCE(t.disc_number, 1), t.track_number, t.id""",
        (album_id,),
    ).fetchall()
    if len(rows) <= expected:
        return 0

    deleted = 0
    for idx, row in enumerate(rows):
        if idx < expected:
            continue
        if row["id"] in protect_ids:
            continue
        if (
            row["legacy_track_id"] is not None
            or row["has_file"]
            or row["monitored"]
            or row["has_positive_rule"]
            or row["is_wanted"]
        ):
            continue
        _delete_track_row(conn, row["id"])
        deleted += 1
    return deleted


def _unique_untouched_title_match(conn, album_id: int, title: str,
                                  touched_ids: set, *, any_guest: bool = False) -> Optional[int]:
    """A single not-yet-touched local track of this album with the same title.

    Returns its id only when the title unambiguously identifies ONE track to
    heal, so a duplicate title (remix/intro/outro name reused) never triggers
    a wrong heal. Used to repair corrupted track NUMBERS (§16.3): the title is
    the stable identity, the number is the field that got collapsed/
    duplicated, so matching on it re-keys the right row instead of confirming
    the corruption or inserting a duplicate.

    A title can also collide between a real (has-file) row and one or more
    fileless placeholders: an earlier resolve created the placeholder at the
    correct number before the file existed, then the file's own row got its
    number corrupted into colliding with something else (§17.2 — "DAISIES at
    number 1 AND 2"). Plain uniqueness would refuse to heal here (ambiguous),
    leaving the real row corrupted and the placeholder as a visible duplicate.
    When exactly one candidate has a file and the rest are safe-to-drop
    placeholders (no legacy link, not monitored, no positive monitor rule, not
    wanted), the real row is the one to heal and the redundant placeholder(s)
    are removed.

    ``any_guest``: the list has this song once, so "METALI!!" and "METALI!!
    (feat. Tom Morello)" are one song in two spellings (#2960). An album whose
    stored tracklists name both keeps both.
    """
    # punctuation-blind: "X - 2012 Remaster" and "X (2012 Remaster)" are one
    # title in two providers' spelling; a missed match inserted a second row
    from core.library2.importer import dedup_title_key, release_title_key
    if any_guest:
        from core.library2.guest_versions import stored_lists_name_both

        def title_key(value):
            return release_title_key(dedup_title_key(value))
    else:
        title_key = release_title_key
    norm = title_key(title)
    if not norm:
        return None
    rows = [
        r for r in conn.execute(
            """SELECT t.id, t.title, t.legacy_track_id, t.monitored,
                      EXISTS(SELECT 1 FROM lib2_track_files f
                              WHERE f.track_id=t.id
                                AND COALESCE(f.file_state,'active')<>'deleted') AS has_file,
                      EXISTS(
                          SELECT 1 FROM lib2_monitor_rules r
                           WHERE r.entity_type='track' AND r.entity_id=t.id
                             AND r.monitored=1
                      ) AS has_positive_rule,
                      EXISTS(
                          SELECT 1 FROM lib2_wanted_tracks w
                           WHERE w.track_id=t.id AND w.wanted=1
                      ) AS is_wanted
                 FROM lib2_tracks t WHERE t.album_id=?""",
            (album_id,),
        ).fetchall()
        if title_key(r["title"]) == norm and r["id"] not in touched_ids
    ]
    if any_guest and any(stored_lists_name_both(conn, album_id, title, r["title"]) for r in rows):
        return None
    if len(rows) == 1:
        return rows[0]["id"]
    if len(rows) < 2:
        return None
    with_file = [r for r in rows if r["has_file"]]
    without_file = [r for r in rows if not r["has_file"]]
    if len(with_file) != 1 or not without_file:
        return None
    if any(
        r["legacy_track_id"] is not None or r["monitored"]
        or r["has_positive_rule"] or r["is_wanted"]
        for r in without_file
    ):
        return None
    for r in without_file:
        _delete_track_row(conn, r["id"])
    return with_file[0]["id"]


def _from_a_known_release_id(
    source_ids: Any, provider: Any, provider_entity_id: Any,
) -> bool:
    """Did this tracklist come from a release id the album already carried?

    Only then may a shorter list shrink ``expected_track_count``. The provider
    walk falls back to a Deezer NAME search for rows without release ids, and a
    title search can land on the wrong release — an EP's suite matching a
    one-track single would otherwise "correct" a 31-track expectation down to
    1 and hide thirty genuinely missing tracks. A direct id is a statement
    about THIS release; a search result is a guess about which release it is.
    """
    if not provider or not provider_entity_id:
        return False
    try:
        known = (source_ids or {}).get(str(provider))
    except AttributeError:
        return False
    return bool(known) and str(known) == str(provider_entity_id)


def _another_song_at_slot(row: Any, title: str, duration: Any, elsewhere: Any = ()) -> bool:
    """a file-backed row at an entry's position that is clearly another song:
    the titles name different songs and the lengths say so too. either alone
    is not enough here (a translated title, a provider's odd length), and a
    row with no file is the tracklist's own placeholder.

    A list with no lengths (Discogs) can never say so. There the proof is the
    list itself: ``elsewhere``, the title keys of its other entries, has the
    row's own song at another position (#2960)."""
    from core.imports.reassign_album import durations_disagree, titles_conflict
    from core.library2.importer import dedup_title_key
    if not row["has_file"] or not titles_conflict(row["title"], title):
        return False
    return durations_disagree(row["duration"], duration) or dedup_title_key(row["title"]) in elsewhere


def _persist_tracklist_tracks(
    conn, album_id: int, tracks: List[dict], *, complete: bool = False, inherit_monitoring: bool = True,
) -> int:
    """Persist provider tracklist entries as fileless lib2 track rows.

    Missing rows must have real DB ids so they can be monitored individually,
    just like Lidarr's wanted track rows. Existing local/downloaded tracks are
    matched by disc+track number and left in place.

    ``complete`` says the provider answered for the WHOLE release. Only then may
    the stored expectation come down: an old, too-high count (a different
    edition, a deluxe total, a provider that has since corrected itself) would
    otherwise survive every refresh and leave the album permanently one track
    short — of a track that exists in no tracklist and no row. A truncated page
    is not evidence of a shorter album, and neither is an empty answer.
    """
    al = conn.execute(
        "SELECT primary_artist_id, monitored, quality_profile_id, "
        "       expected_track_count, origin FROM lib2_albums WHERE id=?",
        (album_id,),
    ).fetchone()
    if not al:
        return 0

    entries = [t for t in tracks if isinstance(t, dict)]
    try:
        expected = int(al["expected_track_count"] or 0)
    except (TypeError, ValueError):
        expected = 0
    # A provider-confirmed complete list wins over an old undercount. Never
    # slice real entries to a stale expected_track_count (P1-26).
    if len(entries) > expected:
        expected = len(entries)
        conn.execute(
            """UPDATE lib2_albums
                  SET expected_track_count=?, updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",
            (expected, album_id),
        )
    elif complete and entries and len(entries) < expected:
        # …and over an old OVERcount, which had no way to be corrected before:
        # the album kept reporting a missing track that no tracklist entry and
        # no row could account for. The convergence below still raises it back
        # if local rows outnumber the provider's list.
        expected = len(entries)
        conn.execute(
            """UPDATE lib2_albums
                  SET expected_track_count=?, updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",
            (expected, album_id),
        )
    has_explicit_disc = any(e.get("disc_number") not in (None, "", 1, "1") for e in entries)
    inferred_disc = 1
    previous_number: Optional[int] = None

    # Reserve every exact title match BEFORE any positional claim (§16.3 heal,
    # hoisted out of the loop below).
    #
    # A title match is the stronger claim on a local row, but it used to be
    # evaluated per entry, so an earlier entry's (disc, number) fallback could
    # take a row a later entry would have matched exactly. Production case: the
    # one owned file of "Peace Is The Mission (Extended)" was `04 - Lean On`,
    # while slot 4 of that edition is "Blaze Up the Fire (feat. Chronixx)".
    # The positional claim consumed the row, so the file got that other song's
    # provider ids and artist credits (Chronixx landed on "Lean On"), the real
    # slot 5 had to insert a duplicate "Lean On", and "Blaze Up the Fire" never
    # became a missing row at all. Reserving up front removes the ordering.
    from core.library2.importer import dedup_title_key
    listed = Counter(dedup_title_key(str(entry.get("title") or "")) for entry in entries)
    reserved: Dict[int, int] = {}
    # a title the list has twice (two bands' covers on one compilation): the
    # row's id or its singer says which entry it is. the first entry used to
    # take the album's one row, its number and singer with it
    placed: set = set()
    if any(count > 1 for key, count in listed.items() if key):
        from core.library2.guest_versions import album_songs, entry_of
        songs = album_songs(conn, album_id)
        for row_id in sorted(songs, key=lambda i: (not songs[i].on_disk, i)):
            if listed[dedup_title_key(songs[row_id].title)] > 1:
                idx = entry_of(songs[row_id], entries)
                if idx is not None:
                    reserved.setdefault(idx, row_id)
                    placed.add(row_id)
    for idx, entry in enumerate(entries):
        entry_title = str(entry.get("title") or "").strip()
        if not entry_title or idx in reserved:
            continue
        reservation = None
        if listed[dedup_title_key(entry_title)] == 1:
            reservation = _unique_untouched_title_match(
                conn, album_id, entry_title, placed | set(reserved.values()), any_guest=True)
        if reservation is None:
            reservation = _unique_untouched_title_match(
                conn, album_id, entry_title, placed | set(reserved.values()))
        if reservation is not None:
            reserved[idx] = reservation

    created = 0
    touched_ids: set = set()
    created_ids: set = set()
    for idx, entry in enumerate(entries):
        title = str(entry.get("title") or "").strip()
        if not title:
            continue
        try:
            number = int(entry.get("track_number") or idx + 1)
        except (TypeError, ValueError):
            number = idx + 1
        if has_explicit_disc:
            try:
                disc = int(entry.get("disc_number") or 1)
            except (TypeError, ValueError):
                disc = 1
        else:
            if previous_number is not None and number <= previous_number:
                inferred_disc += 1
            disc = inferred_disc
            previous_number = number
        duration = entry.get("duration_ms") or None  # 0 = unknown
        incoming_ids = parse_external_ids(entry.get("external_ids"))
        if entry.get("spotify_id"):
            incoming_ids.setdefault("spotify", str(entry["spotify_id"]))
        if entry.get("musicbrainz_id"):
            incoming_ids.setdefault("musicbrainz", str(entry["musicbrainz_id"]))
        if entry.get("isrc"):
            incoming_ids.setdefault("isrc", str(entry["isrc"]))
        spotify_id = incoming_ids.get("spotify")

        # §16.3 heal: prefer a unique, not-yet-touched local row with the SAME
        # title over the (disc, number) key. When track numbers got corrupted
        # (e.g. a whole album collapsed onto number 1, or duplicated), that key
        # IS the corrupt field, so it could only re-confirm the collapse or add
        # duplicate rows — which is exactly why "Update Discography" never
        # repaired it. Matching on the stable title lets a correctly-fetched
        # tracklist rewrite the numbers IN PLACE.
        heal_id = reserved.get(idx)
        existing = None if heal_id is not None else conn.execute(
            """SELECT id, title, duration,
                      EXISTS(SELECT 1 FROM lib2_track_files f
                              WHERE f.track_id=lib2_tracks.id
                                AND COALESCE(f.file_state,'active')='active') AS has_file
                 FROM lib2_tracks
               WHERE album_id=? AND COALESCE(disc_number, 1)=? AND track_number=?
                 AND id NOT IN (SELECT value FROM json_each(?))""",
            (album_id, disc, number, json.dumps(sorted(placed | set(reserved.values())))),
        ).fetchone()
        if existing is not None and _another_song_at_slot(
                existing, title, duration,
                {key for key in listed if key and key != dedup_title_key(title)}):
            # wolf39us: the file of "Lost Stars" carried number 1 from a single
            # and claimed the slot of "Maps": the song kept its own title and
            # Maps never became a row. A file whose title AND length are
            # another song's is not this entry; the entry gets its own row and
            # the file is renumbered by heal_colliding_numbers below.
            existing = None
        if heal_id is not None:
            conn.execute(
                """UPDATE lib2_tracks
                      SET track_number=?, disc_number=?,
                          spotify_id=COALESCE(NULLIF(spotify_id, ''), ?),
                          duration=COALESCE(duration, ?),
                          updated_at=CURRENT_TIMESTAMP
                    WHERE id=?""",
                (number, disc, spotify_id, duration, heal_id),
            )
            track_id = heal_id
            touched_ids.add(track_id)
        elif existing:
            conn.execute(
                """UPDATE lib2_tracks
                      SET title=COALESCE(NULLIF(title, ''), ?),
                          spotify_id=COALESCE(NULLIF(spotify_id, ''), ?),
                          duration=COALESCE(duration, ?),
                          updated_at=CURRENT_TIMESTAMP
                    WHERE id=?""",
                (title, spotify_id, duration, existing["id"]),
            )
            track_id = existing["id"]
            touched_ids.add(track_id)
        else:
            from core.library2.profile_lookup import default_quality_profile_id
            conn.execute(
                """INSERT INTO lib2_tracks(album_id, title, track_number, disc_number,
                          duration, spotify_id, monitored, quality_profile_id)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (album_id, title, number, disc, duration, spotify_id,
                 1 if inherit_monitoring and al["monitored"] else 0,
                 al["quality_profile_id"] or default_quality_profile_id(conn)),
            )
            track_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            created += 1
            touched_ids.add(track_id)
            created_ids.add(track_id)

        if incoming_ids:
            identity_row = conn.execute(
                "SELECT spotify_id, musicbrainz_id, isrc, external_ids "
                "FROM lib2_tracks WHERE id=?",
                (track_id,),
            ).fetchone()
            stored_ids = parse_external_ids(identity_row["external_ids"])
            for source, value in incoming_ids.items():
                stored_ids.setdefault(source, value)
            conn.execute(
                """UPDATE lib2_tracks
                      SET spotify_id=COALESCE(NULLIF(spotify_id,''), ?),
                          musicbrainz_id=COALESCE(NULLIF(musicbrainz_id,''), ?),
                          isrc=COALESCE(NULLIF(isrc,''), ?),
                          external_ids=?, updated_at=CURRENT_TIMESTAMP
                    WHERE id=?""",
                (
                    incoming_ids.get("spotify"),
                    incoming_ids.get("musicbrainz"),
                    incoming_ids.get("isrc"),
                    json.dumps(stored_ids, sort_keys=True, separators=(",", ":")),
                    track_id,
                ),
            )

        _persist_track_artist_credits(
            conn,
            track_id,
            album_id,
            al["primary_artist_id"],
            entry.get("artist_credits") or entry.get("artists"),
            credit_source=_entry_credit_source(entry),
            may_create_artists=_credits_may_mint_artists(al),
        )
    if placed:
        # the empty row a wrong fetch once made at the place the file has now
        from core.library2.dedup_repair import fold_leftover_rows
        fold_leftover_rows(conn, [album_id])
    changed = created + _trim_excess_fileless_tracks(
        conn, album_id, expected, protect_ids=touched_ids
    )
    # a row on another song's number (one the list doesn't carry) goes to the
    # number its own file gives it
    from core.library2.track_numbers import heal_colliding_numbers
    heal_colliding_numbers(conn, [album_id], tracklist=entries)
    # Protected local/wanted rows can legitimately extend beyond the provider
    # count. Converge the stored expectation so precache does not retry the
    # same intentional mismatch forever.
    remaining_count = conn.execute(
        "SELECT COUNT(*) FROM lib2_tracks WHERE album_id=?", (album_id,)
    ).fetchone()[0]
    if remaining_count > expected:
        conn.execute(
            """UPDATE lib2_albums
                  SET expected_track_count=?, updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",
            (remaining_count, album_id),
        )
    # The count and positions just became known: the edition every total and
    # number check reads has to know them too.
    from core.library2.editions import sync_edition_facts
    sync_edition_facts(conn.cursor(), [album_id])
    # Canonical materialization can be the moment an imported release becomes
    # provably complete (every track covered by a file or Wishlist rule).  Keep
    # the derived parent state and every child's wanted projection coherent.
    from core.library2.importer import reconcile_import_monitoring
    from core.library2.wanted import recompute_wanted_for_entity
    from core.library_scope import own_library_ids
    # each library judges completeness by its own files (#1199)
    reconciled = (1, *sorted(own_library_ids()))
    for profile_id in reconciled:
        reconcile_import_monitoring(conn.cursor(), profile_id=profile_id, album_ids=[album_id])
        recompute_wanted_for_entity(conn, "album", album_id, profile_id=profile_id)
    _project_for_rule_holders(conn, album_id, al["primary_artist_id"],
                              created_ids, skip=reconciled)
    return changed


def _project_for_rule_holders(conn, album_id: int, artist_id, created_ids: set,
                              *, skip) -> None:
    """Carry a wish for this release onto its tracks that just landed.

    review 5 R5-B-1: a member who wishes for a release with no tracks yet only
    gets an album rule. the loop above recomputes the shared library and the
    own libraries, and the hourly reconcile mirrors only those, so the member's
    wanted rows and wishlist stayed empty for good. every other profile with an
    album rule here gets its projection recomputed, and the tracks
    this call created get queued for its wishlist. only the new ones: existing
    tracks were mirrored when the rule was written, and a cached tracklist
    persists again on every resolve.

    ``skip`` holds the profiles the caller recomputed already. they still get
    the new tracks queued when they hearted this release themselves: the admin
    did, the songs landed a second later and sat out of the wishlist until the
    hourly reconcile. an imported rule asked for nothing and stays with that job.
    """
    from core.library2.mirror_outbox import enqueue_projected_tracks, intent_profile_ids
    from core.library2.monitor_rules import PROVENANCE_USER
    from core.library2.wanted import recompute_wanted_for_entity
    # album rules only: a wish names this release. an artist watch alone
    # would queue the artist's whole back catalogue onto the member's
    # wishlist as each tracklist lands (their refresh is catalogue-only)
    holders = intent_profile_ids(conn, album_ids=[album_id])
    recomputed = {int(p) for p in skip}
    hearted = {int(r[0]) for r in conn.execute(
        """SELECT profile_id FROM lib2_monitor_rules
            WHERE entity_type='album' AND entity_id=? AND monitored=1 AND provenance=?""",
        (int(album_id), PROVENANCE_USER))} if created_ids else set()
    for profile_id in sorted((holders - recomputed) | (hearted & recomputed)):
        if profile_id <= 0:
            continue
        if profile_id not in recomputed:
            recompute_wanted_for_entity(conn, "album", album_id, profile_id=profile_id)
        if created_ids:
            enqueue_projected_tracks(conn, sorted(created_ids), profile_id=profile_id)


def resolve_tracklist(config_manager, conn, album_id: int, *,
                      inherit_monitoring: bool = True, provider_result=None) -> Optional[List[dict]]:
    """Return + cache the album's canonical tracklist. None when unavailable.

    **Commits ``conn``.** iss29-D05: this function calls ``conn.commit()``
    several times, and ``conn`` belongs to the CALLER. That is deliberate and
    necessary — it makes provider calls, and holding SQLite's single writer
    across one of those is the deadlock this project has already taken an
    outage on — but it means any uncommitted work the caller was carrying is
    committed here, at a point the caller does not choose.

    All four call sites are safe today only by position: two committed in the
    previous loop iteration, one has written nothing yet, and one owns a
    private connection. A refactor as small as hoisting a monitor UPDATE above
    the resolve call would silently commit a half-applied mutation. Pass a
    connection you are willing to have committed, or use your own.
    ``mirror_tracks_wishlist`` documents the same property for itself.
    """
    context = _album_tracklist_context(conn, album_id)
    if context is None:
        return None
    al, reference, source_ids = context

    from core.library2.provider_snapshots import (
        get_latest_provider_snapshot, record_provider_snapshot)
    snapshot = get_latest_provider_snapshot(
        conn, entity_type="album", entity_id=album_id, scope="tracklist")
    durable_tracks = _snapshot_tracks(snapshot, reference)
    cached: Optional[List[dict]] = None
    if al["tracklist_json"]:
        try:
            parsed = json.loads(al["tracklist_json"])
            if isinstance(parsed, list) and parsed:
                cached = [track for track in parsed if isinstance(track, dict)]
        except (ValueError, TypeError):
            pass
    if cached and snapshot is None:
        # Upgrade path: preserve an existing cache once, but bind it to the
        # current edition reference so a later edition switch invalidates it.
        from core.library2.provider_adapters import TRACKLIST_PARSER_VERSION
        snapshot = record_provider_snapshot(
            conn,
            provider="legacy-cache",
            entity_type="album",
            entity_id=album_id,
            scope="tracklist",
            parser_version=TRACKLIST_PARSER_VERSION,
            payload={"reference": reference, "tracks": cached},
            is_complete=True,
        ).snapshot
        durable_tracks = cached
    elif snapshot is not None and durable_tracks is None and cached:
        logger.info(
            "Invalidating tracklist cache for album %s after edition/provider change",
            album_id,
        )
        cached = None
        conn.execute(
            """UPDATE lib2_albums
                  SET tracklist_json=NULL, tracklist_status='idle',
                      tracklist_error=NULL, tracklist_retry_at=NULL
                WHERE id=?""",
            (album_id,),
        )
        conn.commit()

    reusable = durable_tracks or cached
    if reusable:
        # A durable snapshot carries whether the provider answered for the whole
        # release; the legacy-cache upgrade above records itself as complete.
        # Passing it through is what lets an album with a stale, too-high
        # expectation heal on the next reconcile without a provider call.
        reusable_complete = (
            bool(snapshot.is_complete)
            and _from_a_known_release_id(
                source_ids, snapshot.provider, snapshot.provider_entity_id)
            if durable_tracks and snapshot is not None else False
        )
        _persist_tracklist_tracks(
            conn, album_id, reusable, complete=reusable_complete,
            inherit_monitoring=inherit_monitoring,
        )
        # Materialization may establish/correct the release's track count.
        # Rebind the same snapshot after those corrections, just as on the
        # cold-provider path, otherwise the next consumer discards this cache.
        _, corrected_reference, _ = _album_tracklist_context(conn, album_id)
        if snapshot is not None and corrected_reference != reference:
            payload = dict(snapshot.payload)
            payload['reference'] = corrected_reference
            record_provider_snapshot(
                conn, provider=snapshot.provider, entity_type='album',
                entity_id=album_id, scope='tracklist',
                provider_entity_id=snapshot.provider_entity_id,
                parser_version=snapshot.parser_version, payload=payload,
                is_complete=snapshot.is_complete, etag=snapshot.etag,
                provider_version=snapshot.provider_version,
                cursor=snapshot.cursor, page_count=snapshot.page_count,
            )
        conn.execute(
            """UPDATE lib2_albums
                  SET tracklist_json=?, tracklist_status='ready',
                      tracklist_attempts=0, tracklist_error=NULL,
                      tracklist_retry_at=NULL
                WHERE id=?""",
            (json.dumps(reusable), album_id),
        )
        conn.commit()
        return reusable

    artist = conn.execute(
        "SELECT name FROM lib2_artists WHERE id=?", (al["primary_artist_id"],)
    ).fetchone()
    artist_name = artist["name"] if artist else ""
    # Release the writer before the provider walk. The snapshot bookkeeping
    # above writes without committing, and the walk below is a chain of
    # blocking HTTP calls — holding SQLite's single write lock across them
    # stalled every other request until the 30s busy timeout fired.
    conn.commit()
    from core.library2.provider_adapters import fetch_album_tracklist, fetch_matched_album_tracklists
    if al['canonical_locked'] and al['canonical_source'] and al['canonical_album_id']:
        pinned_source = str(al['canonical_source']).lower()
        pinned_id = str(al['canonical_album_id'])
        if (provider_result is None or provider_result.provider != pinned_source
                or str(provider_result.provider_entity_id) != pinned_id):
            # A manual edition decision is exact. Searching by title or falling
            # back to a higher-priority provider could reintroduce the Deluxe
            # that the user just replaced with Standard.
            exact = fetch_matched_album_tracklists({pinned_source: pinned_id}, source_order=(pinned_source,))
            provider_result = next((result for result in exact
                                    if result.provider == pinned_source
                                    and str(result.provider_entity_id) == pinned_id), None)
    else:
        # an id may have come from a title search, as somebody else's release
        # of this name (#2974): its songs would become the album's
        from core.library2.hand_back import OTHER, hand_back_album, whose_list
        strangers = []

        def whose(result):
            said = whose_list(conn, album_id, result.provider, result.track_payloads())
            if said == OTHER and result.provider in source_ids:
                strangers.append(result.provider)
            return said

        provider_result = provider_result or fetch_album_tracklist(
            al["title"], artist_name, source_album_ids=source_ids,
            release_date=reference["release_date"],
            expected_track_count=reference["track_count"], whose=whose,
        )
        if strangers:
            logger.info("Album %s was matched to somebody else's release on %s", album_id, ", ".join(strangers))
            hand_back_album(conn, album_id, strangers)
            conn.commit()
    if provider_result:
        tracks = provider_result.track_payloads()
        try:
            _persist_tracklist_tracks(
                conn, album_id, tracks,
                complete=bool(provider_result.is_complete) and _from_a_known_release_id(
                    source_ids, provider_result.provider, provider_result.provider_entity_id),
                inherit_monitoring=inherit_monitoring,
            )
            # Bind after count corrections, so the next caller can reuse this
            # very snapshot instead of fetching the album a second time.
            _, reference, _ = _album_tracklist_context(conn, album_id)
            record_provider_snapshot(
                conn,
                provider=provider_result.provider,
                entity_type="album",
                entity_id=album_id,
                scope="tracklist",
                provider_entity_id=provider_result.provider_entity_id,
                parser_version=provider_result.parser_version,
                payload=provider_result.snapshot_payload(reference),
                is_complete=provider_result.is_complete,
            )
            conn.execute(
                """UPDATE lib2_albums
                      SET tracklist_json=?, tracklist_status=?,
                          tracklist_attempts=0, tracklist_error=NULL,
                          tracklist_retry_at=NULL
                    WHERE id=?""",
                (json.dumps(tracks), 'ready' if provider_result.is_complete else 'idle', album_id),
            )
            conn.commit()
        except Exception as e:  # noqa: BLE001
            # undo the half: without this the caller's connection kept the
            # partial track rows and the write lock, and its next commit (an
            # auto-monitor marking the album ready) made them stick with no
            # tracklist or snapshot behind them
            try:
                conn.rollback()
            except Exception as rollback_error:  # noqa: BLE001
                logger.debug("tracklist rollback failed (%s): %s", album_id, rollback_error)
            logger.debug("tracklist cache write failed (%s): %s", album_id, e)
        return tracks
    return None



def load_album_catalogue(database, config_manager, conn, album_id, *, services=None,
                         inherit_monitoring=True, provider_result=None, enrich=True,
                         tracklist_first=False, on_tracklist=None):
    """The shared album-page/download loader: enrich, resolve and reconcile.

    Existing complete, edition-bound snapshots skip the provider walk. A
    prefetched result enters the same persistence boundary; it is never saved
    by a parallel download-specific catalogue writer.

    ``tracklist_first`` (someone is looking at the album): resolve the
    tracklist from the ids the release already has -- one provider call --
    before the all-services enrichment, which walks every configured source
    and took ~10 s; then enrich and resolve once more, so the cache binds the
    enriched edition reference just as the default order does.
    ``on_tracklist()`` is called in between, with the tracks committed.

    Commits the caller's connection, including before waiting for a concurrent
    catalogue load. The same transaction contract as ``resolve_tracklist``
    applies: callers must pass a connection whose work may be committed here.
    """
    from core.library2.catalogue_flight import album_catalogue_flight
    conn.commit()
    with album_catalogue_flight(conn, album_id):
        fetched_first = (tracklist_first and enrich and provider_result is None
                         and not _reusable_tracklist(conn, album_id)[1])
        if fetched_first:
            tracks = _load_album_catalogue(
                database, config_manager, conn, album_id, services=services,
                inherit_monitoring=inherit_monitoring, provider_result=None, enrich=False)
            if not tracks:
                return tracks
            if on_tracklist is not None:
                conn.commit()
                on_tracklist()
        return _load_album_catalogue(
            database, config_manager, conn, album_id, services=services,
            inherit_monitoring=inherit_monitoring, provider_result=provider_result,
            enrich=enrich, force_enrich=fetched_first,
        )


def _reusable_tracklist(conn, album_id):
    """The album's tracklist context, and whether its latest snapshot still
    fits it (then no provider walk and no enrichment is needed)."""
    from core.library2.provider_snapshots import get_latest_provider_snapshot
    context = _album_tracklist_context(conn, album_id)
    snapshot = get_latest_provider_snapshot(conn, entity_type='album', entity_id=album_id, scope='tracklist')
    return context, bool(context and _snapshot_tracks(snapshot, context[1]))


def _load_album_catalogue(database, config_manager, conn, album_id, *, services,
                          inherit_monitoring, provider_result, enrich, force_enrich=False):
    context, reusable = _reusable_tracklist(conn, album_id)
    # force_enrich: the tracklist-first pass just bound a snapshot, which must
    # not count as "already enriched"
    reusable = reusable and not force_enrich
    if context and enrich and not reusable:
        from core.library2.native_enrich import enrich_native_entity_all_services
        if services is None:
            from core.library2.match_status import configured_services
            services = configured_services()
        # Date/ID enrichment changes the edition-bound cache reference. Finish
        # it before resolving, so this caller and the next reuse one snapshot.
        enrich_native_entity_all_services(conn, 'album', album_id, commit=True, services=services)
    if inherit_monitoring and provider_result is None:
        tracks = resolve_tracklist(config_manager, conn, album_id)
    else:
        tracks = resolve_tracklist(config_manager, conn, album_id,
                                   inherit_monitoring=inherit_monitoring, provider_result=provider_result)
    if tracks and enrich and not reusable:
        from core.library2.track_reconcile_trigger import schedule_album_track_reconcile
        schedule_album_track_reconcile(database, album_id, config_manager)
    return tracks

def _partial_album_rows(conn, *, cached: Optional[bool] = None,
                        interested_only: bool = False) -> List[Any]:
    """Albums whose expected provider track count is larger than known track rows,
    plus the ones whose size nothing has ever established.

    ``expected_track_count > known`` cannot select a row where the expectation
    is NULL — ``NULL > n`` is NULL — so a release nobody ever asked the provider
    about could never enter the precache. It sat at ``tracklist_status='idle'``
    indefinitely and only revealed its real tracklist when a user opened it,
    which is why a single that turned out to have two tracks looked like a
    one-track single until the click. An unknown size is not completeness; it is
    the thing this pass exists to resolve.

    Scoped to library releases: a discography row exists to be browsed, its size
    being unknown is not a gap in anyone's library, and resolving every one of
    them is a provider-call storm for nothing.
    """
    count_sql = "(SELECT COUNT(*) FROM lib2_tracks t WHERE t.album_id = al.id)"
    unverified_sql = (
        "(COALESCE(al.origin, 'library') = 'library' "
        " AND al.expected_track_count IS NULL)"
    )
    clauses = []
    if interested_only:
        # Scheduled verification is driven by actual ownership/monitoring,
        # not by an artist's whole browsable discography. A one-track import
        # with a server-derived count still needs its provider catalogue.
        unverified_sql = (
            "(al.expected_track_count IS NULL "
            " OR COALESCE(al.tracklist_status, 'idle') <> 'ready' "
            " OR COALESCE(al.tracklist_json, '') = '')"
        )
        clauses.append(
            "EXISTS (SELECT 1 FROM lib2_tracks t WHERE t.album_id=al.id AND ("
            " t.id IN (SELECT w.track_id FROM lib2_wanted_tracks w WHERE w.wanted=1) OR"
            " EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id"
            "         AND COALESCE(f.file_state, 'active')='active'"
            "         AND TRIM(COALESCE(f.path, ''))<>''"
            "         AND COALESCE(f.import_status, 'imported')='imported')))"
        )
    if cached is True:
        clauses.append(f"al.expected_track_count IS NOT NULL AND al.expected_track_count <> {count_sql}")
        clauses.append("al.tracklist_json IS NOT NULL AND al.tracklist_json <> ''")
    else:
        clauses.append(f"(al.expected_track_count > {count_sql} OR {unverified_sql})")
    if cached is False:
        clauses.append("(al.tracklist_json IS NULL OR al.tracklist_json = '')")
    return conn.execute(
        "SELECT al.id FROM lib2_albums al WHERE " + " AND ".join(clauses) + " ORDER BY al.id"
    ).fetchall()


def pending_album_catalogues(conn) -> List[int]:
    """Unverified/partial releases with an owned or effectively monitored track.

    Uses the precache's completeness selection. Monitoring is checked across
    all library profiles through the authoritative wanted projection; a stale
    compatibility flag cannot opt another artist's discography into the job.
    """
    return [int(row[0]) for row in _partial_album_rows(conn, interested_only=True)]


def _precache_max_workers(config_manager, default: int = 8) -> int:
    """Pool size for the metadata precache stages.

    This used to read ``auto_import.max_workers`` -- the knob that also governs
    DOWNLOAD concurrency -- with a default of 3. That conflation is why nobody
    ever raised it: three workers making one provider call per uncached album
    is `26,310 x 0.5 s / 3` = ~73 minutes on a large migrated library, which is
    the reported "grinds for 30+ minutes", and it was the DEFAULT rather than a
    pathological case (perf-audit PERF-12). Raising it meant also raising how
    many songs download at once, which is a different resource entirely.

    So it gets its own key. ``library_v2.precache_workers`` wins if set;
    otherwise the shared download knob is honoured only when the user raised it
    above this default, so an explicit high setting is never quietly lowered.
    """
    if config_manager is None:
        return default
    try:
        explicit = config_manager.get("library_v2.precache_workers", None)
        if explicit is not None:
            return max(1, int(explicit))
    except Exception as exc:  # noqa: BLE001 - a bad knob must not stop a precache
        logger.debug("precache_workers read failed, using default: %s", exc)
    try:
        shared = int(config_manager.get("auto_import.max_workers", default))
    except Exception:  # noqa: BLE001
        return default
    return max(1, default, shared)


def _resolve_stage(database, config_manager, album_ids: List[int], *,
                    stage: str, progress=None, progress_offset: int = 0,
                    progress_total: Optional[int] = None) -> int:
    """Resolve one precache stage's albums via a bounded ThreadPoolExecutor,
    each worker opening its own connection. Returns count resolved."""
    if not album_ids:
        return 0
    resolved = 0
    done = 0
    lock = threading.Lock()

    def _resolve_one(album_id: int) -> bool:
        try:
            thread_conn = database._get_connection()
        except Exception:  # noqa: BLE001
            return False
        try:
            # The shared loader serializes with album pages and downloads (R07).
            return bool(load_album_catalogue(database, config_manager, thread_conn, album_id, enrich=False))
        except Exception as e:  # noqa: BLE001
            logger.debug("tracklist precache resolve failed (%s): %s", album_id, e)
            return False
        finally:
            thread_conn.close()

    max_workers = _precache_max_workers(config_manager)
    with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="Lib2Tracklist") as executor:
        resolve = field_history.carry(_resolve_one)
        futures = [executor.submit(resolve, album_id) for album_id in album_ids]
        for future in as_completed(futures):
            if future.result():
                resolved += 1
            with lock:
                done += 1
                if progress and (done % 20 == 0 or done == len(album_ids)):
                    progress(
                        stage,
                        progress_offset + done,
                        progress_total if progress_total is not None else len(album_ids),
                    )
    return resolved


def precache_tracklists(database, config_manager, *, progress=None) -> int:
    """Resolve tracklists for every partial album (expected > present). Background.

    Cached tracklists are materialized first and without provider calls, so rows
    that already have canonical titles immediately become real, monitorable
    missing tracks in Library v2. Each stage's albums resolve through a bounded
    ThreadPoolExecutor (same pattern/config key as ``core.auto_import_worker``)
    instead of one album at a time — the provider-lookup stage in particular
    makes one network call per uncached album.
    """
    resolved = 0
    try:
        conn = database._get_connection()
    except Exception:  # noqa: BLE001
        return 0
    try:
        cached_ids = [r[0] for r in _partial_album_rows(conn, cached=True)]
        uncached_ids = [r[0] for r in _partial_album_rows(conn, cached=False)]
    except Exception as e:  # noqa: BLE001
        logger.debug("tracklist precache error: %s", e)
        return 0
    finally:
        conn.close()

    total = len(cached_ids) + len(uncached_ids)
    if progress:
        progress("tracklists", 0, total)

    try:
        resolved += _resolve_stage(database, config_manager, cached_ids,
                                    stage="tracklists", progress=progress,
                                    progress_offset=0, progress_total=total)
        resolved += _resolve_stage(database, config_manager, uncached_ids,
                                    stage="tracklists", progress=progress,
                                    progress_offset=len(cached_ids), progress_total=total)
    except Exception as e:  # noqa: BLE001
        logger.debug("tracklist precache error: %s", e)
    if progress:
        progress("tracklists", total, total)
    logger.info("Library tracklist precache: %d resolved", resolved)
    return resolved


__all__ = ["load_album_catalogue", "pending_album_catalogues", "resolve_tracklist", "precache_tracklists"]
