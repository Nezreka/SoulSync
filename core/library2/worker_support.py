"""The shared reads an enrichment worker makes around a provider call.

Companion to :mod:`core.library2.worker_queue` (what to look at next) and
:mod:`core.library2.provider_writes` (where the answer goes). This module holds
the three things in between, lifted off legacy for docs §32.3.1 stage 2:

* the artist-match acceptance gate, and the owned-catalog titles it leans on;
* the expected-track-count cache the Album Completeness repair job reads;
* the stored-id fast path that stops a manual match from being searched over.

They were in ``core/worker_utils.py`` and
``core/enrichment/manual_match_honoring.py``, reached by twelve workers, so the
legacy SQL here is the shared half of twelve conversions.

The gate is the part with teeth. It exists because one provider id smeared across
unrelated artists is a bug that actually happened, and lib2 keeps provider ids in
two places — a promoted column for Spotify and MusicBrainz, ``external_ids`` for
the rest — so a check that read only one of them would let the smear through
exactly where it hurts most. Both are searched, and only within the one service:
numeric ids repeat across catalogues, and treating Deezer 12345 as Discogs 12345
would reject good matches for a collision that is not one.

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

from contextlib import closing
from functools import cache
from typing import Any, Callable, List, Optional, Tuple

from core.library2.provider_ids import (
    external_id_sql, normalize_provider_name, parse_external_ids,
)
from utils.logging_config import get_logger

logger = get_logger("library2.worker_support")

_TABLES = {"artist": "lib2_artists", "album": "lib2_albums", "track": "lib2_tracks"}
_NORMALIZE = {
    "artist": "artist", "artists": "artist",
    "album": "album", "albums": "album",
    "track": "track", "tracks": "track",
}
# Services lib2 promotes to a real column as well as external_ids.
_PROMOTED = {"spotify": "spotify_id", "musicbrainz": "musicbrainz_id"}


def _entity(entity_type: Any) -> Optional[str]:
    return _NORMALIZE.get(str(entity_type or "").strip().lower())


def _ids(row: Any, service: str) -> Optional[str]:
    """The id this row carries for one service, column or JSON."""
    keys = row.keys()
    column = _PROMOTED.get(service)
    if column and column in keys and row[column]:
        return str(row[column]).strip()
    if "external_ids" in keys:
        value = parse_external_ids(row["external_ids"]).get(service)
        if value:
            return str(value).strip()
    return None


def held_by_another(conn, service: str, provider_id: Any, artist_id: Any,
                    artist_name: str) -> Optional[Tuple[int, str]]:
    """(id, name) of a differently-named lib2 artist already holding ``provider_id``.

    A same-named holder is not a conflict: the same artist reached through two
    provider identities legitimately shares an id, and rejecting that would block
    ordinary re-matching. Only a different artist holding it is the corruption
    this guards against.

    Narrowed in SQL, and indexed. Twelve workers call this on every artist
    match; reading the whole table to filter in Python made each match cost a
    scan plus a materialized ``external_ids`` per artist. The predicate is a
    superset of what ``_ids`` accepts — a promoted column and the JSON both
    count as a hit — so ``_ids`` still decides, over the handful of rows the
    two indexes return.
    """
    service = normalize_provider_name(service)
    if not service:
        return None
    wanted = str(provider_id or "").strip()
    if not wanted:
        return None
    try:
        json_id = external_id_sql("external_ids", service)
    except ValueError:
        return None
    column = _PROMOTED.get(service)
    holds = f"{json_id} = ?"
    params: List[Any] = [artist_id, wanted]
    if column:
        # Both halves are indexed (`idx_lib2_artists_<service>` and the matching
        # `idx_lib2_artists_ext_<service>`), so SQLite resolves this as a
        # MULTI-INDEX OR rather than scanning.
        holds = f"{column} = ? OR {holds}"
        params.insert(1, wanted)
    try:
        rows = conn.execute(
            "SELECT id, name, spotify_id, musicbrainz_id, external_ids "
            f"FROM lib2_artists WHERE id <> ? AND ({holds})", params).fetchall()
    except Exception as exc:
        logger.debug("held_by_another(%s=%s) failed: %s", service, wanted, exc)
        return None
    from core.library2.artist_id_names import names_agree
    return next(((int(row["id"]), row["name"]) for row in rows if _ids(row, service) == wanted
                 and not names_agree(row["name"], artist_name, conn)), None)


def owned_album_titles(conn, artist_id: Any, *, guest: bool = True) -> List[str]:
    """Album titles the library actually has for this artist.

    The ground truth that separates two artists sharing a name. Two differences
    from the legacy read it replaces, both forced by lib2 holding more than legacy
    did: provider-only discography rows are excluded, because an album the user has
    no files for is not evidence of anything; and featured credits count, because
    lib2 records a compilation appearance through ``lib2_album_artists`` rather
    than ``primary_artist_id``. ``guest`` False leaves those out.
    """
    featured = "UNION SELECT album_id FROM lib2_album_artists WHERE artist_id = ?" if guest else ""
    try:
        rows = conn.execute(
            f"""
            SELECT DISTINCT al.title
              FROM lib2_albums al
             -- the artist's albums as two indexed lookups: an OR across the
             -- LEFT JOIN walked every album (1.6s per artist, per worker)
             WHERE al.id IN (SELECT id FROM lib2_albums WHERE primary_artist_id = ? {featured})
               AND EXISTS (SELECT 1 FROM lib2_tracks t
                            JOIN lib2_track_files f ON f.track_id=t.id
                           WHERE t.album_id=al.id AND f.path IS NOT NULL
                             AND TRIM(f.path)<>''
                             AND COALESCE(f.file_state,'active')='active')
            """,
            (artist_id, artist_id) if guest else (artist_id,),
        ).fetchall()
    except Exception as exc:
        logger.debug("owned_album_titles(%s) failed: %s", artist_id, exc)
        return []
    return [row[0] for row in rows if row and row[0]]


def set_expected_track_count(
    conn, album_id: Any, count: Any, *,
    source: Optional[str] = None,
    provider_id: Any = None,
) -> None:
    """Cache a metadata source's total for an album.

    lib2's ``expected_track_count`` is what legacy called ``api_track_count``: the
    total a provider reports, as opposed to the count already indexed. The Album
    Completeness repair job reads it, so populating it during enrichment saves a
    second round of API calls during the scan.

    Non-positive and non-numeric counts are skipped rather than written, so a
    source carrying no track info cannot blank a good value another source gave.
    For unlocked albums, last write wins as before. For a locked canonical
    release, only a count from the exact pinned provider and release may update
    the expected total. Counts without release identity cannot override a pin.

    An accepted canonical count also updates canonical_track_count, which
    edition consumers prefer over the general expected count.

    The caller owns the transaction; this does not commit.
    """
    try:
        count = int(count or 0)
    except (TypeError, ValueError):
        return
    if count <= 0:
        return
    try:
        source = str(source or "").strip().lower()
        provider_id = str(provider_id or "").strip()

        conn.execute(
            """UPDATE lib2_albums
                  SET expected_track_count=?,
                      canonical_track_count=CASE
                          WHEN COALESCE(canonical_locked,0)=1
                          THEN ?
                          ELSE canonical_track_count
                      END,
                      updated_at=CURRENT_TIMESTAMP
                WHERE id=?
                  AND (
                      COALESCE(canonical_locked,0)=0
                      OR (
                          ? <> '' AND ? <> ''
                          AND LOWER(COALESCE(canonical_source,''))=?
                          AND COALESCE(canonical_album_id,'')=?
                      )
                  )""",
            (count, count, album_id,
             source, provider_id, source, provider_id),
        )
    except Exception as exc:
        # A worker batches several album writes into one transaction; a failure
        # here must not roll back the provider data it just fetched.
        logger.warning("Failed to cache expected_track_count for album %s: %s",
                       album_id, exc)


def stored_provider_ids(conn, entity_type: str, entity_id: Any) -> Callable[[str], Optional[str]]:
    """``stored_provider_id`` for a caller that asks about several services of
    one entity: its row is read once, with the first question."""
    entity = _entity(entity_type)

    @cache
    def row() -> Any:
        try:
            return conn.execute(
                f"SELECT * FROM {_TABLES[entity]} WHERE id=?", (entity_id,)).fetchone()
        except Exception as exc:
            logger.debug("stored_provider_id(%s #%s) failed: %s", entity, entity_id, exc)
            return None

    def stored(service: str) -> Optional[str]:
        key = normalize_provider_name(service)
        return _ids(row(), key) if entity and key and row() is not None else None

    return stored


def stored_provider_id(conn, entity_type: str, entity_id: Any,
                       service: str) -> Optional[str]:
    """The id already stored for this entity and service, or None."""
    return stored_provider_ids(conn, entity_type, entity_id)(service)


MATCHED = "matched"
UNAVAILABLE = "error"
NO_STORED_ID = ""


def _record_unavailable(db, entity_type: str, entity_id: Any, service: str,
                        detail: str) -> None:
    """Persist a failed stored-id refresh in the attempt ledger.

    Without it the failure leaves no trace at all, and ``next_pending()`` hands
    the same entity straight back on the following tick — a tight provider loop
    with no backoff. ``record_attempt`` increments the consecutive-failure count
    for a non-settled status, which is exactly the backoff this needs.
    """
    try:
        from core.library2 import provider_attempts

        with closing(db._get_connection()) as conn:
            if not provider_attempts._table_exists(conn, "lib2_provider_attempts"):
                return
            provider_attempts.record_attempt(
                conn, entity_type=entity_type, entity_id=entity_id,
                service=service, status="error", detail=detail[:500])
            conn.commit()
    except Exception as exc:  # noqa: BLE001 - bookkeeping must not break the run
        logger.debug("could not record failed stored-id refresh for %s #%s: %s",
                     entity_type, entity_id, exc)


def is_a_strangers(db, entity: str, entity_id: Any, service: str, ours: Any, data: Any = None) -> bool:
    """is the release or song the row is matched to somebody else's
    (``core.library2.ours``)? One chosen by hand is never doubted"""
    from core.library2.hand_back import chosen_by_hand
    with closing(db._get_connection()) as conn:
        if chosen_by_hand(conn, entity, entity_id, service):
            return False
    return ours.refuses(data if data is not None else {})


def song_on_its_album(db, ours: Any, title: str, fits: Callable[[str], bool]) -> Any:
    """the song on the release its album is matched to (``ours.on_its_album``).
    When it isn't on it the release is doubted too: somebody else's is handed
    back, and the queue asks for the album again before the rest of its songs"""
    song = ours.on_its_album(title, fits)
    if song is None:
        album_id, release = ours.its_album()
        if release is not None and is_a_strangers(db, "album", album_id, ours.service, release):
            from core.library2.hand_back import hand_back
            hand_back(db, "album", album_id, ours.service)
    return song


def look_again(worker: Any, service: str, *, not_found: bool = False) -> None:
    """a new key was saved: what a missing or refused one left is asked now, not
    in a month (#3185, ``provider_attempts.ask_again``)"""
    from core.library2.provider_attempts import ask_again
    from core.library2.worker_queue import invalidate_pending_cache
    with closing(worker.db._get_connection()) as conn:
        released = ask_again(conn, service, not_found=not_found)
    if released:
        invalidate_pending_cache()
        logger.info("[%s] a new key: %d items are looked up again", service, released)


def match_artist(worker: Any, service: str, artist_id: Any, name: str, *, read: Callable[[str], Any],
                 search: Callable[[str], Any], client: Any = None, whole: bool = False,
                 answers: Optional[Callable[[str, Any], str]] = None) -> None:
    """The artist step of every worker: find the page that is theirs
    (``artist_page_search.settle``) and store what is on it.

    ``read(id)``: a page the way ``worker._update_artist`` takes it, ``whole``
    says a search hit is one already. The rest is ``settle``'s."""
    from core.library2.artist_page_search import settle
    with closing(worker.db._get_connection()) as conn:
        found = settle(conn, artist_id, service, client, search, answers)
    if found.id:
        _store_artist(worker, service, artist_id, name, found.id, read, hit=found.hit, whole=whole,
                      known=found.known)
        return
    worker._mark_status("artist", artist_id, "not_found")
    worker.stats["not_found"] += 1
    logger.debug("[%s] no page of '%s' is theirs for sure", service, name)


def _store_artist(worker: Any, service: str, artist_id: Any, name: str, page_id: str, read: Callable[[str], Any], *,
                  hit: Any = None, whole: bool = False, known: bool = False) -> None:
    """what the source says on the artist's page. an id that was there already
    stays whether the source answers or not: the albums of an artist wait for
    them to be matched (#3027). a page that couldn't be read is asked for again
    later (``artist_page_reads``)"""
    try:
        data = hit if whole and hit is not None else read(page_id)
    except Exception as exc:  # noqa: BLE001 - the id is all it needs
        if not known:
            raise
        logger.debug("artist '%s' not read by the stored id %s: %s", name, page_id, exc)
        data = None
    if data is None and isinstance(hit, dict):
        data = hit
    if data:
        # a source can answer with another id for the same artist
        worker._update_artist(artist_id, {**data, "id": page_id} if isinstance(data, dict) else data)
        worker.stats["matched"] += 1
        _note_page(worker, service, artist_id, page_id, True)
    elif known:
        worker._mark_status("artist", artist_id, "matched")
        _note_page(worker, service, artist_id, page_id, False)
    else:
        worker._mark_status("artist", artist_id, "error")
        worker.stats["errors"] += 1


def _note_page(worker: Any, service: str, artist_id: Any, page_id: str, read: bool) -> None:
    from core.library2.artist_page_reads import note
    try:
        with closing(worker.db._get_connection()) as conn:
            note(conn, artist_id, service, page_id, read)
            conn.commit()
    except Exception as exc:  # noqa: BLE001 - the artist is stored, this is for the next time
        logger.debug("[%s] not noted that the page of artist #%s was asked for: %s", service, artist_id, exc)


#: all songs of an artist are read to weigh a page, 2.5 s for 2600 of them, and
#: that is while a worker writes. an artist with more than this many waits for
#: Metadata Check, which does the same without holding anybody up
WEIGHED_AT_ONCE = 300


def heard_of_artist(conn, track_id: Any, service: str, artists: Any) -> None:
    """A song of ours was matched, and the source says by whom it is. One song
    doesn't decide which page is an artist's, the last one matched used to: when
    all of them together say something new, the artist is asked for again."""
    from core.library2 import whose_artist
    from core.library2.artist_id_names import names_agree
    for artist_id, name in conn.execute(
            "SELECT ar.id, ar.name FROM lib2_artists ar WHERE ar.id IN ("
            "  SELECT artist_id FROM lib2_track_artists WHERE track_id=? UNION SELECT al.primary_artist_id"
            "    FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id WHERE t.id=?)",
            (track_id, track_id)).fetchall():
        stored = stored_provider_id(conn, "artist", artist_id, service)
        if any(str(one["id"]) != stored and names_agree(one["name"], name) for one in artists):
            if conn.execute("SELECT 1 FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id"
                            " WHERE al.primary_artist_id=? LIMIT 1 OFFSET ?", (artist_id, WEIGHED_AT_ONCE)).fetchone():
                continue
            held = whose_artist.held_artist(conn, artist_id, service)
            if held is not None and whose_artist.rivals(held):
                ask_again(conn, "artist", artist_id, service)


def ask_again(conn, entity_type: str, entity_id: Any, service: str) -> None:
    """back into the worker's queue, as if it had never been asked. does not commit"""
    conn.execute("DELETE FROM lib2_provider_attempts WHERE entity_type=? AND entity_id=? AND service=?",
                 (_entity(entity_type), int(entity_id), normalize_provider_name(service)))


def honor_stored_match(db, *, entity_type: str, entity_id: Any, service: str,
                       fetch: Callable[[str], Any],
                       on_match: Callable[[Any, str, Any], None],
                       log_prefix: str = "", ours: Any = None) -> str:
    """Refresh from an id already stored, instead of searching by name.

    Issue #501: without this, every enrichment pass ran a fuzzy name search and
    overwrote the stored id with whatever came back — so a manual match got
    replaced by a wrong result, or reverted to ``not_found``.

    Takes the database rather than a connection, unlike its neighbours here, and
    that is deliberate: the id read is closed before ``fetch`` runs. Holding a
    connection open across a provider call is how this project's worst production
    bug worked, and ``on_match`` opens its own connection to write.

    Returns one of three states (L2-005):

    ``MATCHED``     — an id was stored, the fetch returned data and ``on_match``
        ran. The caller skips its search and counts a match.
    ``UNAVAILABLE`` — an id IS stored but the provider could not confirm it. The
        caller must NOT search by name: a transient provider failure is not
        evidence that the id is wrong, and searching would overwrite a
        deliberately chosen id with whatever a fuzzy name match returns. The
        failure is written to the attempt ledger so the retry gets a backoff
        instead of coming straight back round. An id is released only by an
        explicit re-match, never by a timeout.
    ``NO_STORED_ID`` (falsy) — nothing stored; the caller searches as before.

    ``ours`` (``core.library2.ours``) says whether the stored release or song is
    the library's at all. One a title search put there can be another artist's
    of the same name (#2974): it is taken off again with what it brought along,
    and the caller searches. A match somebody made by hand is never doubted.

    A fetch error is caught (transient rate limits are normal); an ``on_match``
    error is not — a failed write is something the worker has to hear about
    rather than report as a match that never landed.
    """
    with closing(db._get_connection()) as conn:
        stored = stored_provider_id(conn, entity_type, entity_id, service)
    if not stored:
        return NO_STORED_ID

    entity = _entity(entity_type) or str(entity_type)

    def _unavailable(reason: str) -> str:
        _record_unavailable(db, entity_type, entity_id, service, reason)
        logger.warning(
            "[%s] Stored id %s for %s #%s could not be confirmed (%s) — keeping "
            "it rather than searching by name",
            log_prefix or service, stored, entity, entity_id, reason)
        return UNAVAILABLE

    try:
        data = fetch(stored)
        foreign = bool(data) and ours is not None and is_a_strangers(
            db, entity, entity_id, service, ours, data)
    except Exception as exc:
        return _unavailable(str(exc))

    if not data:
        return _unavailable("the provider returned nothing")

    if foreign:
        from core.library2.hand_back import hand_back
        hand_back(db, entity, entity_id, service, data)
        return NO_STORED_ID

    on_match(entity_id, stored, data)
    logger.info("[%s] Honored stored match: %s #%s → %s=%s",
                log_prefix or service, entity, entity_id, service, stored)
    return MATCHED


__all__ = [
    "MATCHED",
    "NO_STORED_ID",
    "UNAVAILABLE",
    "ask_again",
    "heard_of_artist",
    "honor_stored_match",
    "match_artist",
    "owned_album_titles",
    "held_by_another",
    "set_expected_track_count",
    "stored_provider_id",
]
