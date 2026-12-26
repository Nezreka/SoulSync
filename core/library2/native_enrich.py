"""Resolve + enrich native Library-v2 entities.

Artists born inside lib2 — featured credits (``_featured_names_for_import``),
wishlist rows and discography discoveries — may have no legacy back-reference.
Provider enrichment therefore resolves and updates their native catalogue row
directly.

This module gives native artists the missing path. It resolves the provider
identity *by name* through SoulSync's existing source-priority search
(``core.metadata.album_tracks``), then writes the resolved id + artwork/genres
STRAIGHT onto the lib2 row — no legacy row required. Once the id is stored the
match-status chips flip to ``matched`` (``match_status`` synthesizes them from
the row's own ``spotify_id``/``external_ids``) and the artist becomes eligible
for the normal discography/artwork pipeline.

P3 always writes the Library-v2 row. Legacy back-references may still exist
during the rollback window, but they are not an enrichment authority.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.native_enrich")

# resolver(name) -> {"source", "artist_id", "name", "image_url"?, "genres"?} | None
ArtistResolver = Callable[[str], Optional[Dict[str, Any]]]
# anchor_resolver(source, kind ['album'|'track'], provider_id) -> identity dict | None
AnchorResolver = Callable[[str, str, str], Optional[Dict[str, Any]]]
ENRICH_AMBIGUITY_MARGIN = 0.08


def _context_text(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or value.get("title") or "").strip()
    if isinstance(value, (list, tuple)):
        return ", ".join(filter(None, (_context_text(item) for item in value)))
    return str(value or "").strip()


def _candidate_context(candidate: Dict[str, Any], entity_type: str) -> tuple[str, str]:
    artist = _context_text(
        candidate.get("artist_name")
        or candidate.get("artist")
        or candidate.get("artists")
    )
    album = _context_text(
        candidate.get("album_title")
        or candidate.get("album_name")
        or candidate.get("album")
    )
    parts = [part.strip() for part in str(candidate.get("extra") or "").split("·")]
    parts = [part for part in parts if part]
    if not artist and parts:
        artist = parts[0]
    if entity_type == "track" and not album and len(parts) > 1:
        possible_album = parts[1]
        if not re.match(
            r"^(?:score|listeners?|fans?|popularity|\d{4}(?:-\d{2})?)\b",
            possible_album,
            re.IGNORECASE,
        ):
            album = possible_album
    return artist, album


def _artist_context_matches(wanted: str, candidate: str) -> bool:
    from core.worker_utils import artist_name_matches

    if artist_name_matches(wanted, candidate):
        return True
    components = re.split(
        r"\s*(?:,|;|&|/|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b)\s*",
        candidate,
        flags=re.IGNORECASE,
    )
    return any(artist_name_matches(wanted, component) for component in components)


# Words that mark a genuinely DIFFERENT recording, not another edition of the
# same one. `normalize_artist_name` deletes parentheticals and " - ..." tails
# before comparing, which is what lets a fuzzy title match work at all — but it
# also erases exactly these words, so "Memory Reboot (Slowed)" normalized to
# "memory reboot" and scored 1.00 against the ORIGINAL "Memory Reboot". A
# production report found 20 album provider-id groups shared between originals
# and their slowed/sped-up editions for precisely this reason.
#
# Edition words (remastered, deluxe, expanded, anniversary, mono …) are
# deliberately NOT here: those describe the same recordings, folding them is
# what makes provider matching useful, and treating them as variants would cost
# real coverage.
_RECORDING_VARIANT_WORDS = frozenset({
    "slowed", "sped", "speed", "spedup", "reverb", "nightcore", "daycore",
    "remix", "remixed", "rmx", "bootleg", "mashup", "flip", "vip", "edit",
    "instrumental", "instrumentals", "acapella", "acappella", "acoustic",
    "unplugged", "live", "demo", "karaoke", "cover", "rerecorded",
    "reimagined", "orchestral", "piano", "8d", "reverbed",
})

_SEQUENCE_SUFFIX_RE = re.compile(r"(\d+)\s*$")


def _plain_title_tokens(title: Any) -> list:
    """Every word in a title, with punctuation and case removed and NOTHING
    dropped — the counterpart to ``normalize_artist_name``'s lossy fold."""
    text = re.sub(r"[^\w\s]", " ", str(title or "").lower())
    return [token for token in text.split() if token]


def _title_variant_signature(title: Any) -> tuple:
    """What distinguishes this title from its fuzzy-matched base form.

    Returns ``(variant words, trailing sequence number)``. Two titles may only
    be treated as the same release when their signatures agree:

    * ``"Memory Reboot (Slowed)"`` -> ``({"slowed"}, None)`` vs
      ``"Memory Reboot"`` -> ``(frozenset(), None)``  → different.
    * ``"NEON BLADE 2"`` -> ``(frozenset(), "2")`` vs
      ``"NEON BLADE"`` -> ``(frozenset(), None)``     → different.
    * ``"Abbey Road (Remastered)"`` and ``"Abbey Road"`` both ->
      ``(frozenset(), None)``                          → same (edition, not variant).
    """
    full = _plain_title_tokens(title)
    # Scanned over the FULL token list, not only over what the fuzzy fold
    # discards: `normalize_artist_name` strips `(...)` but not `[...]`, so
    # "GigaChad Theme (Phonk House Version) [Slowed]" keeps its "slowed" and
    # would otherwise look identical to the non-slowed release.
    variants = frozenset(token for token in full if token in _RECORDING_VARIANT_WORDS)
    match = _SEQUENCE_SUFFIX_RE.search(" ".join(full))
    return variants, (match.group(1) if match else None)


def titles_are_same_release(wanted: Any, candidate: Any) -> bool:
    """False when two titles differ by a recording variant or a sequence number.

    Applied on top of the existing fuzzy score, never instead of it: the score
    still decides whether the titles are *close*, this decides whether the
    thing that makes them differ is allowed to be folded away.
    """
    from core.text.title_match import numbers_conflict

    # the signature only reads a number at the very end, and 'Group Therapy
    # 701 (DJ Mix)' ends in 'mix', so 702 passed as the same release (#2134)
    if numbers_conflict(str(wanted or ""), str(candidate or "")):
        return False
    return _title_variant_signature(wanted) == _title_variant_signature(candidate)


def _title_context_matches(wanted: str, candidate: str) -> bool:
    from difflib import SequenceMatcher
    from core.worker_utils import normalize_artist_name

    left = normalize_artist_name(wanted)
    right = normalize_artist_name(candidate)
    return bool(left and right) and SequenceMatcher(None, left, right).ratio() >= 0.85


def _normalize_genres(raw: Any) -> Optional[str]:
    """Coerce a genre list/string into lib2's JSON-array storage, or None."""
    if not raw:
        return None
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",") if p.strip()]
    else:
        parts = [str(g).strip() for g in raw if str(g).strip()]
    return json.dumps(parts) if parts else None


def _takes_artist_picture(conn: Any, artist_id: int, source: Any) -> bool:
    """the order of the picture sources, when one is set (#3027)"""
    from core.library2.artist_pictures import takes_picture
    row = conn.execute("SELECT image_url FROM lib2_artists WHERE id=?", (int(artist_id),)).fetchone()
    return row is None or takes_picture(row[0], source)


def _persist_identity(
    conn,
    artist_id: int,
    *,
    source: str,
    provider_id: str,
    image_url: Optional[str],
    genres: Optional[str],
    existing_external_ids: Any,
) -> None:
    """Write the resolved provider id (namespace-correct) + artwork onto the row.

    Spotify/MusicBrainz ids live in their dedicated columns (the chip synth and
    the rest of lib2 read them there); every other provider id is merged into
    ``external_ids`` without disturbing ids other providers already left.
    """
    assignments = ["updated_at=CURRENT_TIMESTAMP"]
    params: List[Any] = []

    if source == "spotify":
        assignments.append("spotify_id=?")
        params.append(provider_id)
    elif source == "musicbrainz":
        assignments.append("musicbrainz_id=?")
        params.append(provider_id)
    else:
        try:
            ids = json.loads(existing_external_ids or "{}")
        except (TypeError, ValueError):
            ids = {}
        if not isinstance(ids, dict):
            ids = {}
        ids[source] = provider_id
        assignments.append("external_ids=?")
        params.append(json.dumps(ids, sort_keys=True, separators=(",", ":")))

    if image_url and _takes_artist_picture(conn, artist_id, source):
        assignments.append(
            "image_url=CASE WHEN COALESCE(art_locked,0)=1 THEN image_url ELSE ? END"
        )
        params.append(str(image_url))
    if genres:
        assignments.append("genres=CASE WHEN COALESCE(genres_locked,0)=1 THEN genres ELSE ? END")
        params.append(genres)

    params.append(int(artist_id))
    conn.execute(
        f"UPDATE lib2_artists SET {', '.join(assignments)} WHERE id=?", params
    )


def identity_is_free(conn, artist_id: int, source: str, provider_id: str) -> bool:
    """Is ``provider_id`` unclaimed by any artist outside this alias group?

    Two catalogue rows are two artists. Whatever a resolver claims, one
    provider identity may not end up on both — that fan-out is what put one
    artist's photo, genres and whole discography on a dozen unrelated pages.
    Alias members legitimately share their canonical row's identity (§40), so
    the group is resolved before the test.
    """
    namespace = str(source or "").strip().lower()
    identifier = str(provider_id or "").strip()
    if not namespace or not identifier:
        return False
    from core.library2.artist_aliases import resolve_alias_group
    group = resolve_alias_group(conn, int(artist_id)) or [int(artist_id)]
    group = set(group) | {int(artist_id)}
    if namespace == "spotify":
        where = "spotify_id = ?"
    elif namespace == "musicbrainz":
        where = "musicbrainz_id = ?"
    else:
        where = f"TRIM(CAST(json_extract(external_ids, '$.{namespace}') AS TEXT)) = ?"
    placeholders = ",".join("?" for _ in group)
    row = conn.execute(
        f"SELECT 1 FROM lib2_artists WHERE {where} "
        f"  AND id NOT IN ({placeholders}) LIMIT 1",
        (identifier, *sorted(group)),
    ).fetchone()
    return row is None


def _artist_catalog_anchors(conn, artist_id: int) -> Dict[str, tuple]:
    """``source -> ('album'|'track', provider_id)`` for every strong provider
    id already confirmed on a catalog row this artist is the PRIMARY of.

    These ids came from a real album/track match, not a name guess, so they
    are strong anchors (Guide §2.5, issues.md §16 Finding 1). Album anchors
    win over track anchors for the same source when both exist —
    ``get_album_for_source`` is supported uniformly across every registered
    provider, while single-track fetch isn't (album rows are checked first
    and a source is never overwritten once found).

    A FEATURED credit is deliberately not an anchor. The resolvers behind
    these ids (``get_album_artist_identity_for_source`` /
    ``get_track_artist_identity_for_source``) answer with the release's
    *primary* artist — that is their contract — so anchoring a guest on a
    release they merely appear on resolves to somebody else every time. On the
    production library that handed twelve guests of one Major Lazer release
    his Spotify id, artwork, genres and discography, and ten more Sawano
    Hiroyuki's. A guest has no anchor; the name search is the honest answer.
    """
    anchors: Dict[str, tuple] = {}

    def _consume(row, kind: str) -> None:
        if row["spotify_id"] and "spotify" not in anchors:
            anchors["spotify"] = (kind, str(row["spotify_id"]))
        if row["musicbrainz_id"] and "musicbrainz" not in anchors:
            anchors["musicbrainz"] = (kind, str(row["musicbrainz_id"]))
        try:
            ext = json.loads(row["external_ids"] or "{}")
        except (TypeError, ValueError):
            ext = {}
        if isinstance(ext, dict):
            for source, value in ext.items():
                if value and source not in anchors:
                    anchors[str(source)] = (kind, str(value))

    album_rows = conn.execute(
        "SELECT DISTINCT al.spotify_id, al.musicbrainz_id, al.external_ids "
        "FROM lib2_albums al WHERE al.primary_artist_id=? "
        "   OR al.id IN (SELECT album_id FROM lib2_album_artists "
        "                 WHERE artist_id=? AND role='primary')",
        (artist_id, artist_id),
    ).fetchall()
    for row in album_rows:
        _consume(row, "album")

    track_rows = conn.execute(
        "SELECT DISTINCT t.spotify_id, t.musicbrainz_id, t.external_ids "
        "FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
        "WHERE al.primary_artist_id=? "
        "   OR t.id IN (SELECT track_id FROM lib2_track_artists "
        "                WHERE artist_id=? AND role='primary')",
        (artist_id, artist_id),
    ).fetchall()
    for row in track_rows:
        _consume(row, "track")

    return anchors


def default_anchor_resolver(source: str, kind: str, provider_id: str) -> Optional[Dict[str, Any]]:
    """Production adapter over ``core.metadata.album_tracks`` — imported
    lazily so tests (which inject a fake anchor_resolver) never pull the
    metadata stack, same seam as :func:`default_artist_resolver`."""
    from core.metadata.album_tracks import (
        get_album_artist_identity_for_source,
        get_track_artist_identity_for_source,
    )

    if kind == "album":
        return get_album_artist_identity_for_source(source, provider_id)
    return get_track_artist_identity_for_source(source, provider_id)


def resolve_and_enrich_native_artist(
    conn,
    artist_id: int,
    *,
    resolver: Optional[ArtistResolver] = None,
    anchor_resolver: Optional[AnchorResolver] = None,
) -> Dict[str, Any]:
    """Resolve one native artist and persist id + artwork onto its row.

    Tries every strong catalog anchor first (an already-confirmed provider id
    sitting on one of this artist's own albums/tracks) — one lookup per
    anchored source, all of them persisted, not just the first (issues.md §16
    Finding 1). Only when the artist has no anchor anywhere does this fall
    back to the original single-source name search.

    Returns ``{"success": True, "source", "provider_id", "image_url"}`` on a
    match — with an additional ``"anchor_sources"`` list when the match came
    from catalog anchors — or ``{"success": False, "attempted": True,
    "reason": "not_found"}`` when nothing resolved (the expected outcome for
    genuine collaboration names like "Ian Asher & Galantis").
    """
    from core.library2 import locks
    if locks.blocks("artist", artist_id, "match", "Artist matching", conn=conn):
        # #2046: reviewed and locked, its ids and art stay as they are
        return {"success": False, "attempted": False, "reason": "locked"}
    if resolver is None:
        resolver = default_artist_resolver
    if anchor_resolver is None:
        anchor_resolver = default_anchor_resolver

    row = conn.execute(
        "SELECT id, name, spotify_id, musicbrainz_id, external_ids "
        "FROM lib2_artists WHERE id=?",
        (int(artist_id),),
    ).fetchone()
    if row is None:
        raise LookupError(f"Library artist {artist_id} not found")

    anchors = _artist_catalog_anchors(conn, int(artist_id))
    if anchors:
        matched_sources: List[str] = []
        first_match: Optional[Dict[str, Any]] = None

        # iss29-D01: resolve EVERY anchor before persisting any of them.
        #
        # `_persist_identity` is a bare UPDATE and `isolation_level=""` opens an
        # implicit transaction on DML, so writing anchor n and then resolving
        # anchor n+1 held the SQLite writer across a blocking provider call.
        # That is the self-deadlock this file describes for
        # `enrich_native_entity_for_service` below: the provider clients cache
        # their responses in the same database through their own connection, so
        # the held writer waits on itself for the full busy timeout and every
        # other writer in the process queues behind it.
        #
        # Splitting the loop keeps the network phase entirely free of DML — the
        # reads above start no write transaction — and the write phase entirely
        # free of I/O. Same shape as `enrich_native_entity_for_service`.
        resolved_anchors: List[tuple] = []
        for source, (kind, provider_id) in anchors.items():
            try:
                identity = anchor_resolver(source, kind, provider_id)
            except Exception as exc:  # noqa: BLE001 — one bad source must not abort the rest
                logger.debug(
                    "anchor resolve failed for artist %s source %s: %s",
                    artist_id, source, exc,
                )
                continue
            resolved_id = str((identity or {}).get("artist_id") or "").strip()
            if not identity or not resolved_id:
                continue
            if not identity_is_free(conn, int(artist_id), source, resolved_id):
                logger.debug(
                    "artist %s: anchor %s/%s is already another artist's identity",
                    artist_id, source, resolved_id,
                )
                continue
            resolved_anchors.append((source, resolved_id, identity))

        # Re-read rather than reusing the row fetched before the provider walk:
        # another writer may have merged into the same blob while we were on the
        # network, and that walk is the long part of this function.
        existing_external_ids = conn.execute(
            "SELECT external_ids FROM lib2_artists WHERE id=?", (int(artist_id),)
        ).fetchone()["external_ids"]
        for source, resolved_id, identity in resolved_anchors:
            _persist_identity(
                conn, int(artist_id),
                source=source,
                provider_id=resolved_id,
                image_url=identity.get("image_url"),
                genres=_normalize_genres(identity.get("genres")),
                existing_external_ids=existing_external_ids,
            )
            # Re-read so the next anchor's merge sees this write — several
            # non-dedicated-column sources share the same external_ids blob.
            existing_external_ids = conn.execute(
                "SELECT external_ids FROM lib2_artists WHERE id=?", (int(artist_id),)
            ).fetchone()["external_ids"]
            matched_sources.append(source)
            if first_match is None:
                first_match = {
                    "source": source, "provider_id": resolved_id,
                    "image_url": identity.get("image_url"),
                }

        if matched_sources:
            return {
                "success": True, "artist_id": int(artist_id),
                "source": first_match["source"],
                "provider_id": first_match["provider_id"],
                "image_url": first_match.get("image_url"),
                "anchor_sources": matched_sources,
            }
        # Anchors existed but none resolved (album delisted upstream, network
        # hiccup, ...) — fall through to the name-based path below.

    name = str(row["name"] or "").strip()
    identity = resolver(name) if name else None
    source = str((identity or {}).get("source") or "").strip().lower()
    provider_id = str((identity or {}).get("artist_id") or "").strip()
    if not identity or not source or not provider_id:
        return {
            "success": False, "attempted": True, "artist_id": int(artist_id),
            "reason": "not_found",
        }
    if not identity_is_free(conn, int(artist_id), source, provider_id):
        return {
            "success": False, "attempted": True, "artist_id": int(artist_id),
            "reason": "identity_taken", "source": source,
            "provider_id": provider_id,
        }

    _persist_identity(
        conn, int(artist_id),
        source=source,
        provider_id=provider_id,
        image_url=identity.get("image_url"),
        genres=_normalize_genres(identity.get("genres")),
        existing_external_ids=row["external_ids"],
    )
    return {
        "success": True, "artist_id": int(artist_id), "source": source,
        "provider_id": provider_id, "image_url": identity.get("image_url"),
    }


ArtworkFetcher = Callable[[str, Dict[str, str]], Optional[str]]


def _stored_source_ids(row: Any) -> Dict[str, str]:
    ids: Dict[str, str] = {}
    if row["spotify_id"]:
        ids["spotify"] = str(row["spotify_id"])
    if row["musicbrainz_id"]:
        ids["musicbrainz"] = str(row["musicbrainz_id"])
    try:
        extra = json.loads(row["external_ids"] or "{}")
        if isinstance(extra, dict):
            for source, value in extra.items():
                if source and value:
                    ids[str(source)] = str(value)
    except (TypeError, ValueError):
        pass
    return ids


def enrich_native_artist_artwork(
    conn,
    artist_id: int,
    *,
    artwork_fetcher: Optional[ArtworkFetcher] = None,
) -> bool:
    """Pull artwork for a native artist that already has provider id(s).

    Setting an id (e.g. via a manual match) flips the chip but does not fetch a
    cover — this closes that gap: it reads the row's stored provider ids and
    asks the artwork engine for an image, writing it onto the row. No-op (returns
    False) when the row has no provider id or the engine finds nothing.
    """
    from core.library2 import locks
    if locks.blocks("artist", artist_id, "artwork", "Artist artwork", conn=conn):
        return False
    row = conn.execute(
        "SELECT id, name, image_url, spotify_id, musicbrainz_id, external_ids "
        "FROM lib2_artists WHERE id=?",
        (int(artist_id),),
    ).fetchone()
    if row is None:
        return False
    source_ids = _stored_source_ids(row)
    if not source_ids:
        return False
    fetch = artwork_fetcher or default_artwork_fetcher
    url = fetch(str(row["name"] or ""), source_ids)
    if not url:
        return False
    conn.execute(
        "UPDATE lib2_artists SET "
        "image_url=CASE WHEN COALESCE(art_locked,0)=1 THEN image_url ELSE ? END, "
        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (str(url), int(artist_id)),
    )
    return True


def schedule_native_artist_artwork(database: Any, artist_id: int):
    """Run :func:`enrich_native_artist_artwork` off the caller's thread.

    manualmatch25-01: the artwork walk is a chain of *blocking* provider HTTP
    calls over every id stored on the row (same sequential shape as
    perf25-02, but on a request-critical path).  Running it inside
    ``PUT /manual-match`` — and, worse, before that route's ``conn.commit()`` —
    pushed the response past the web client's 10s default timeout for every
    artist and every source, so a match that had in fact succeeded looked
    like "Request timed out".

    Callers commit their own transaction first and then schedule here; the
    worker opens its own connection, so it sees the committed identity and
    cannot hold the caller's write lock.  Returns the :class:`threading.Thread`
    (tests join it); never raises — artwork is presentation data.
    """
    import threading

    from core.library2 import locks
    thread = threading.Thread(
        target=locks.carry(_run_native_artist_artwork),
        args=(database, int(artist_id)),
        name="lib2-native-artist-artwork",
        daemon=True,
    )
    thread.start()
    return thread


def _run_native_artist_artwork(database: Any, artist_id: int) -> None:
    conn = None
    try:
        try:
            conn = database._get_connection()
        except Exception as exc:  # noqa: BLE001
            logger.debug("native artist artwork connection failed: %s", exc)
            return
        # Module-level lookup on purpose: keeps the seam patchable and picks up
        # the same function the synchronous callers use.
        if enrich_native_artist_artwork(conn, int(artist_id)):
            conn.commit()
    except Exception as exc:  # noqa: BLE001
        logger.debug("native artist artwork fetch failed (%s): %s", artist_id, exc)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as exc:  # noqa: BLE001
                logger.debug("native artist artwork close failed: %s", exc)


def default_artwork_fetcher(name: str, source_ids: Dict[str, str]) -> Optional[str]:
    """Resolve an artist image URL from stored provider ids (production adapter)."""
    from core.library2.provider_adapters import fetch_artwork_url

    result = fetch_artwork_url("artist", artist_name=name, source_ids=source_ids)
    return result.url if result is not None else None


#: several providers have a say in these, and a rule of their own says whose
#: counts (genre_source once an order is set, artist_pictures, album_facts).
#: the others are the first provider's that knows them
_HAS_A_RULE = frozenset({"genres", "image_url", "year", "release_date"})


def names_another_version(has: Any, title: Any) -> bool:
    """``title`` is another recording's or edition's than ``has``: "Song" for
    "Song (Instrumental)" (a playlist wanting the instrumental lost it, #2549),
    "Song (X Remix)" for "Song". a provider may spell a title another way, it
    never makes another thing of the row"""
    from core.library2.version_words import versions_differ
    from core.text.title_match import another_version
    has, title = str(has or ""), str(title or "")
    return bool(has and title) and (versions_differ(has, title) or another_version(has, title))


def _title_of(conn: Any, entity_type: str, entity_id: int) -> Any:
    row = conn.execute(f"SELECT title FROM lib2_{entity_type}s WHERE id=?", (int(entity_id),)).fetchone()
    return row[0] if row else None


def _apply_descriptive_metadata(
    conn: Any, entity_type: str, entity_id: int, metadata: Any,
    *, fill_identity_only: bool = False, provider: Optional[str] = None,
    fill_only: bool = False, taken: Optional[set] = None,
) -> Optional[str]:
    """Persist only normalized, non-null provider fields onto one native row.

    ``fill_identity_only``: the title only fills an empty row. 3.6.1's
    enrichment workers never renamed a track or an album, and with the title
    written on every enrich the provider's spelling replaced the file's ("Come
    Together" became "Come Together - Remastered 2009") and could flip between
    providers run to run. A length only ever fills an empty one (#2465): the
    song on disk is as long as it is, whatever a provider says.

    ``fill_only``: nothing says whether this is the row's recording, so what
    the row has stays. ``taken``: the columns a better provider has written in
    this refresh; what is written now is added. A value somebody took back
    (``field_history``) is not written again."""
    from core.library2 import locks
    from core.library2.field_history import note_source, refused
    from core.library2.genre_source import source_order as genres_ranked
    if locks.blocks_entity(entity_type, entity_id, "metadata", "Metadata refresh", conn=conn):
        return None

    columns = {
        "artist": {
            "image_url": "image_url", "genres": "genres", "summary": "summary",
            "style": "style", "mood": "mood", "label": "label",
            "banner_url": "banner_url",
        },
        "album": {
            "title": "title",
            "image_url": "image_url", "genres": "genres", "year": "year",
            "release_date": "release_date", "label": "label", "upc": "upc",
            "style": "style", "mood": "mood", "explicit": "explicit",
        },
        "track": {
            "title": "title",
            "duration_ms": "duration", "bpm": "bpm", "explicit": "explicit",
            "lyrics": "genius_lyrics", "copyright": "copyright",
            "style": "style", "mood": "mood",
        },
    }[entity_type]
    assignments = []
    values: List[Any] = []
    wrote_genres = False
    for attribute, column in columns.items():
        value = getattr(metadata, attribute, None)
        if value is None or taken is not None and column in taken:
            continue
        if column == "title" and names_another_version(_title_of(conn, entity_type, entity_id), value):
            continue
        if attribute == "genres":
            if entity_type in ("artist", "album"):
                # #2487: the genre source order, and one spelling per genre
                from core.library2.genre_source import genres_for_write
                value = genres_for_write(conn, f"lib2_{entity_type}s", entity_id, provider, value)
                if value is None:
                    continue
                wrote_genres = bool(provider)
            else:
                value = json.dumps(list(value))
        if (column == "image_url" and entity_type == "artist"
                and not _takes_artist_picture(conn, entity_id, provider)):
            continue
        if refused(conn, entity_type, entity_id, column, value):
            continue
        if taken is not None and (column not in _HAS_A_RULE or attribute == "genres" and not genres_ranked()):
            taken.add(column)
        if column == "image_url" and entity_type in {"artist", "album"}:
            assignments.append(
                "image_url=CASE WHEN COALESCE(art_locked,0)=1 THEN image_url ELSE ? END"
            )
        elif column == "genres":
            # the genre cleanup locked these; enrich and full retag must not
            # put back what it removed (review 5 W2-WF-1)
            assignments.append(
                "genres=CASE WHEN COALESCE(genres_locked,0)=1 THEN genres ELSE ? END"
            )
        elif column == "duration":
            assignments.append("duration=CASE WHEN COALESCE(duration,0)=0 THEN ? ELSE duration END")
        elif fill_only or fill_identity_only and column == "title":
            assignments.append(f"{column}=CASE WHEN COALESCE({column},'')='' THEN ? ELSE {column} END")
        else:
            assignments.append(f"{column}=?")
        values.append(value)
    if assignments:
        values.append(int(entity_id))
        conn.execute(
            f"UPDATE lib2_{entity_type}s SET {', '.join(assignments)}, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            values,
        )
        if wrote_genres:
            from core.library2.genre_source import record_source
            record_source(conn, f"lib2_{entity_type}s", entity_id, provider)
        if entity_type == "album" and (getattr(metadata, "release_date", None) or getattr(metadata, "year", None)):
            from core.library2.album_facts import record_date_source
            record_date_source(conn, entity_id, provider)
        note_source(conn, provider)
    return getattr(metadata, "image_url", None)


def _musicbrainz_artist_identity(conn, artist_id: int, artist_name: str) -> Optional[str]:
    """MusicBrainz's own answer for an artist, instead of a name-similarity guess.

    The generic path below ranks a provider's search results by normalised-name
    similarity. For an artist whose MusicBrainz name is written in another
    script that similarity is 0.0, so the RIGHT entity is discarded — while a
    same-script near-namesake sails through: "SawanoHiroyuki[nZk]" against
    "Sawano Hiroyuki" normalises to 0.88, comfortably over the 0.85 gate. The
    Enrich button and the provider backfill that shares this function therefore
    could not match a cross-script artist at all, and could confidently match
    the wrong one — writing that id onto the row, where the AcoustID alias
    bridge then reads it.

    ``match_artist`` already decides this properly, including the owned-catalogue
    evidence that survives a script difference. Returns None to fall through to
    the generic path.
    """
    try:
        from core.musicbrainz_service import get_musicbrainz_service
        from core.library2.worker_support import owned_album_titles
    except Exception as exc:  # noqa: BLE001 — optional dependency, never fatal
        logger.debug("musicbrainz artist match unavailable: %s", exc)
        return None
    try:
        owned = owned_album_titles(conn, int(artist_id))
    except Exception:  # noqa: BLE001 — no catalogue is not an error
        owned = []
    try:
        result = get_musicbrainz_service().match_artist(
            artist_name, owned_titles=owned) or {}
    except Exception as exc:  # noqa: BLE001 — one provider, not the run
        logger.debug("musicbrainz artist match failed for %r: %s", artist_name, exc)
        return None
    return str(result.get("mbid") or "").strip() or None


def enrich_native_entity_for_service(
    conn: Any,
    entity_type: str,
    entity_id: int,
    service: str,
    *,
    searcher: Optional[Callable[[str, str, str], List[Dict[str, Any]]]] = None,
    artist_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Refresh one entity from one requested provider, without a legacy row.

    Search results may explicitly report a different provider when a client
    fell back. That provider namespace is persisted and returned; a Deezer or
    iTunes ID can therefore never enter the Spotify slot merely because the
    Spotify facade initiated the request.

    ``artist_name``: an album or track searched under this artist instead of
    its album's artist. A combined artist ("A; B") matches no provider's
    artist, so its tracks are looked up under each of its parts; the same
    title, album and artist checks decide the hit.
    """

    from difflib import SequenceMatcher

    search_artist = artist_name
    canonical = {
        "artist": "artist", "artists": "artist",
        "album": "album", "albums": "album",
        "track": "track", "tracks": "track",
    }.get(str(entity_type))
    if canonical is None:
        raise ValueError(f"Unsupported entity type: {entity_type}")
    service = str(service or "").strip().lower()
    from core.library2 import locks
    if locks.blocks_entity(canonical, entity_id, "metadata",
                           f"{service.title()} enrichment", conn=conn):
        # #2046: reviewed and locked, so nothing is searched or written
        return {"success": False, "error": "locked", "locked": True}

    if canonical == "artist":
        row = conn.execute(
            "SELECT id, name, spotify_id, musicbrainz_id, external_ids "
            "FROM lib2_artists WHERE id=?", (int(entity_id),),
        ).fetchone()
        artist_name = str(row["name"] or "") if row else ""
        album_title = None
    elif canonical == "album":
        row = conn.execute(
            """SELECT al.id, al.title AS name, al.spotify_id,
                      al.musicbrainz_id, al.external_ids, ar.name AS artist_name
                 FROM lib2_albums al
                 LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id
                WHERE al.id=?""",
            (int(entity_id),),
        ).fetchone()
        artist_name = str(row["artist_name"] or "") if row else ""
        album_title = str(row["name"] or "") if row else ""
    else:
        row = conn.execute(
            """SELECT t.id, t.title AS name, t.spotify_id,
                      t.musicbrainz_id, t.external_ids, ar.name AS artist_name,
                      al.title AS album_title, t.album_id
                 FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id
                 LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id
                WHERE t.id=?""",
            (int(entity_id),),
        ).fetchone()
        artist_name = str(row["artist_name"] or "") if row else ""
        album_title = str(row["album_title"] or "") if row else ""
    if row is None:
        raise LookupError(f"Library {canonical} {entity_id} not found")
    if canonical != "artist" and str(search_artist or "").strip():
        artist_name = str(search_artist).strip()

    source_ids = _stored_source_ids(row)
    provider_id = source_ids.get(service)
    actual_source = service
    hit: Dict[str, Any] = {}
    if not provider_id and canonical == "artist" and service == "musicbrainz":
        provider_id = _musicbrainz_artist_identity(
            conn, int(entity_id), str(row["name"] or ""))
        if provider_id:
            actual_source = service

    if not provider_id:
        if searcher is None:
            from core.library.service_search import _search_service
            searcher = _search_service
        query = str(row["name"] or "")
        if canonical != "artist" and artist_name:
            query = f"{artist_name} - {query}"
        candidates = searcher(service, canonical, query) or []

        # Use the project-wide Unicode-aware normalizer for every entity. The
        # artist threshold remains deliberately stricter to reject
        # "Blance/Blanke"-style near misses, while album/track title matching
        # keeps its existing tolerance without collapsing CJK to an empty key.
        from core.worker_utils import normalize_artist_name
        if canonical == "artist":
            from core.worker_utils import ARTIST_NAME_MATCH_THRESHOLD
            normalize_fn = normalize_artist_name
            threshold = ARTIST_NAME_MATCH_THRESHOLD
        else:
            normalize_fn = normalize_artist_name
            threshold = 0.72

        wanted = normalize_fn(row["name"])
        ranked = []
        seen_candidates = set()
        for candidate in candidates:
            if not isinstance(candidate, dict) or not candidate.get("id"):
                continue
            candidate_key = (
                str(candidate.get("provider") or service).strip().lower(),
                str(candidate.get("id")).strip(),
            )
            if candidate_key in seen_candidates:
                continue
            seen_candidates.add(candidate_key)
            candidate_name = normalize_fn(candidate.get("name"))
            if not wanted or not candidate_name:
                continue
            if canonical == "artist" and candidate_key[0] == "musicbrainz":
                # match_artist asked first and found nobody: a near miss of the
                # name is not the artist without an owned album to say so (#2974)
                from core.library2.musicbrainz_identity import NAME, how_it_answers
                if how_it_answers(row["name"], candidate.get("name")) != NAME:
                    continue
            if canonical != "artist":
                # The fuzzy fold above erased whatever separates a slowed /
                # sped-up / sequel release from its original, so the score alone
                # cannot tell them apart. Reject before scoring.
                if not titles_are_same_release(row["name"], candidate.get("name")):
                    continue
                candidate_artist, candidate_album = _candidate_context(
                    candidate, canonical,
                )
                if not candidate_artist or not _artist_context_matches(
                    artist_name, candidate_artist,
                ):
                    continue
                if canonical == "track" and (
                    not candidate_album
                    or not _title_context_matches(album_title, candidate_album)
                ):
                    continue
            score = SequenceMatcher(None, wanted, candidate_name).ratio()
            if score >= threshold:
                ranked.append((score, candidate))
        if not ranked:
            return {
                "success": False, "attempted": True,
                "entity_type": canonical, "entity_id": int(entity_id),
                "reason": "not_found", "source": service,
                # how many results the provider answered with: none can be
                # an outage (the search helpers fold errors into []), some
                # and none fitting is a real "not there"
                "candidates": len(candidates),
            }
        ranked.sort(key=lambda item: item[0], reverse=True)
        if (
            len(ranked) > 1
            and ranked[0][0] - ranked[1][0] < ENRICH_AMBIGUITY_MARGIN
        ):
            return {
                "success": False, "attempted": True,
                "entity_type": canonical, "entity_id": int(entity_id),
                "reason": "ambiguous", "source": service,
                "candidates": len(candidates),
            }
        hit = ranked[0][1]
        provider_id = str(hit["id"]).strip()
        actual_source = str(hit.get("provider") or service).strip().lower()

    from core.library2.match_status import (
        ProviderIdentityConflict, set_library_v2_match,
    )
    if canonical == "album" and hit:
        # #2110: the search matched by name. when the artist owns several
        # albums of this name, a release of another year than this album's
        # files is another one of them (weezer 1994 is not weezer 2016)
        from core.library2.release_split import refuses_release
        dated = hit.get("release_date") or str(hit.get("extra") or "").rpartition("·")[2]
        if refuses_release(conn, int(entity_id), actual_source, provider_id, dated):
            return {
                "success": False, "attempted": True,
                "entity_type": canonical, "entity_id": int(entity_id),
                "reason": "ambiguous", "source": actual_source,
            }
    try:
        # a search's pick, not the user's: labelled automatic, and never
        # relabels a match the user made by hand
        set_library_v2_match(
            conn, canonical, int(entity_id), actual_source, provider_id,
            actor="native_enrichment", origin="automatic",
        )
    except ProviderIdentityConflict as conflict:
        # Another entity already IS this provider release. Leaving this one
        # unmatched is recoverable (the chip stays pending, a user can match it
        # by hand); writing the id anyway is not — it silently makes two local
        # releases the same release everywhere downstream.
        logger.info(
            "Refusing %s id %s for %s %s: already held by %s %s",
            actual_source, provider_id, canonical, entity_id,
            canonical, conflict.owner_id,
        )
        return {
            "success": False, "attempted": True,
            "entity_type": canonical, "entity_id": int(entity_id),
            "reason": "identity_conflict", "source": actual_source,
            "provider_id": provider_id, "conflicting_entity_id": conflict.owner_id,
        }

    # Release the writer before the provider walk (same rule as
    # completeness.resolve_tracklist). Holding it here deadlocked this thread
    # against itself: the provider clients cache their responses in the SAME
    # database through their own connection, so `fetch_descriptive_metadata`
    # below opens a second connection and writes — which cannot proceed while
    # this one still has an open transaction. It then waited out the full 30s
    # busy timeout, and every other writer in the process waited with it. That
    # is the "database is locked" storm: notifications, automations, repair
    # jobs and UI preferences all failing while one enrichment thread blocked
    # on its own uncommitted match write.
    conn.commit()

    metadata = refresh_native_entity_metadata(conn, canonical, int(entity_id),
                                              {actual_source: provider_id},
                                              fill_identity_only=True)
    metadata_image = getattr(metadata, 'image_url', None)
    image_url = metadata_image or str(hit.get("image") or "").strip() or None
    if canonical == "artist":
        if not image_url:
            conn.commit()  # artwork lookup is another provider call
            image_url = default_artwork_fetcher(
                artist_name, {actual_source: provider_id},
            )
        if image_url and _takes_artist_picture(conn, entity_id, actual_source):
            conn.execute(
                "UPDATE lib2_artists SET "
                "image_url=CASE WHEN COALESCE(art_locked,0)=1 THEN image_url ELSE ? END, "
                "updated_at=CURRENT_TIMESTAMP "
                "WHERE id=?", (image_url, int(entity_id)),
            )
    elif canonical == "album":
        from core.library2.album_facts import takes_cover
        stored = conn.execute("SELECT image_url FROM lib2_albums WHERE id=?", (int(entity_id),)).fetchone()[0]
        if not takes_cover(stored, actual_source):
            image_url = stored
        elif not image_url:
            conn.commit()  # artwork lookup is another provider call
            from core.library2.provider_adapters import fetch_artwork_url
            artwork = fetch_artwork_url(
                "album",
                artist_name=artist_name,
                album_title=album_title,
                source_ids={actual_source: provider_id},
                source_order=(actual_source,),
            )
            image_url = artwork.url if artwork else None
        if image_url:
            conn.execute(
                "UPDATE lib2_albums SET "
                "image_url=CASE WHEN COALESCE(art_locked,0)=1 THEN image_url ELSE ? END, "
                "updated_at=CURRENT_TIMESTAMP "
                "WHERE id=?", (image_url, int(entity_id)),
            )
    else:
        if image_url and row["album_id"]:
            conn.execute(
                "UPDATE lib2_albums SET image_url=COALESCE(image_url, ?), "
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (image_url, int(row["album_id"])),
            )

    return {
        "success": True,
        "entity_type": canonical,
        "entity_id": int(entity_id),
        "requested_source": service,
        "source": actual_source,
        "provider_id": provider_id,
        "image_url": image_url,
    }


def enrich_native_entity_all_services(
    conn, entity_type: str, entity_id: int, *, commit: bool = False,
    services: Optional[set] = None,
) -> Dict[str, str]:
    """Resolve an entity against EVERY provider that supports it.

    A newly created catalogue row starts with at most the one provider id
    whoever created it happened to know. One id is enough to exist and not
    enough to work: tracklist resolution, artwork and matching all walk the
    stored ids in priority order, so an album that only Spotify knows falls
    back to a name search the moment Spotify has nothing. Each service is
    independent and best-effort — one provider being down or having no match
    must not cost the others. Returns ``{service: external_id}`` for what
    resolved.
    """
    from core.library2.match_status import SERVICES

    resolved: Dict[str, str] = {}
    for service, _label, supported in SERVICES:
        if entity_type not in supported:
            continue
        # Only providers this instance has actually configured. Walking an
        # unconfigured one is not merely wasted: Tidal's client starts an
        # interactive login, so a background enrich popped an OAuth tab in the
        # user's browser seconds after they clicked Bookmark.
        if services is not None and service not in services:
            continue
        try:
            result = enrich_native_entity_for_service(conn, entity_type, entity_id, service)
        except Exception as exc:  # noqa: BLE001
            logger.debug("enrich %s %s via %s failed: %s", entity_type, entity_id, service, exc)
            if commit and conn is not None:
                conn.rollback()
            continue
        finally:
            # Commit (or release) between providers, never across them. Each
            # service does a blocking provider call and then writes on this
            # connection; leaving the write transaction open across the NEXT
            # service's network call held SQLite's single writer lock for the
            # whole walk, and every other request — including the monitor POST
            # this walk was started by — died on "database is locked" after
            # the 30s busy timeout.
            if commit and conn is not None:
                conn.commit()
        # iss29-D06: the key is `provider_id`. `enrich_native_entity_for_service`
        # has never returned `external_id`, so this dict was unconditionally
        # empty — contradicting the docstring above. Both of today's callers
        # discard the value, which is why nothing surfaced it.
        if result.get("success") and result.get("provider_id"):
            resolved[str(result.get("source") or service)] = str(result["provider_id"])
    return resolved


def schedule_native_entity_enrich(
    database: Any, targets: List[tuple], *, services: Optional[set] = None,
) -> Any:
    """Run :func:`enrich_native_entity_all_services` off the caller's thread.

    Same contract as :func:`schedule_native_artist_artwork`: the caller
    commits first, the worker opens its own connection, and nothing here can
    fail the request. ``targets`` is a list of ``(entity_type, entity_id)``;
    ``services`` restricts the walk to the providers this instance configured.
    """
    import threading

    def _run() -> None:
        conn = None
        try:
            conn = database._get_connection()
            for entity_type, entity_id in targets:
                enrich_native_entity_all_services(
                    conn, str(entity_type), int(entity_id), commit=True,
                    services=services)
        except Exception as exc:  # noqa: BLE001
            logger.debug("native entity enrich failed (%s): %s", targets, exc)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("native entity enrich close failed: %s", exc)

    from core.library2 import locks
    thread = threading.Thread(target=locks.carry(_run), name="lib2-native-entity-enrich",
                              daemon=True)
    thread.start()
    return thread


def _get_or_create_component_artist(
    conn, name: str, identity: Dict[str, Any], *, monitored: int = 0
) -> int:
    """Resolve a split component to a lib2 artist id, creating + enriching it.

    Reuses an existing row (matched case-insensitively by name) so a split never
    duplicates an artist the library already has. A brand-new component is
    created native and enriched from the resolved identity; an existing *native,
    still-unmapped* row is enriched too. A legacy-backed match is left untouched
    (it keeps the authoritative legacy path).
    """
    from core.library2.importer import normalize_name

    source = str(identity["source"]).strip().lower()
    provider_id = str(identity["artist_id"]).strip()
    columns = "id, legacy_artist_id, spotify_id, musicbrainz_id, external_ids"
    # third #1062 review P2B-7: the name the way autolink keys it (name_key,
    # through its index), then whoever already holds the resolver's id ("Ian
    # Asher & Beyonce" splits to "Beyonce"; the library's "Beyoncé" holds the
    # spotify id). a NOCASE name match missed the accent and minted a second
    # row carrying the same id
    from core.library2.artist_lookup import artist_ids_named
    named = artist_ids_named(conn, name)
    existing = conn.execute(f"SELECT {columns} FROM lib2_artists WHERE id=?",
                            (named[0],)).fetchone() if named else None
    if existing is None and source and provider_id:
        from core.library2.match_status import provider_id_owner
        try:
            holder = provider_id_owner(conn, "artist", source, provider_id)
        except Exception:  # noqa: BLE001 - a provider the owner check doesn't know
            holder = None
        if holder is not None:
            existing = conn.execute(f"SELECT {columns} FROM lib2_artists WHERE id=?",
                                    (holder,)).fetchone()
    if existing is not None:
        cid = int(existing["id"])
        unmapped = (
            existing["legacy_artist_id"] is None
            and not existing["spotify_id"]
            and not existing["musicbrainz_id"]
            and (existing["external_ids"] or "{}") in ("", "{}")
        )
        if unmapped and identity_is_free(conn, cid, source, provider_id):
            _persist_identity(
                conn, cid,
                source=str(identity["source"]).strip().lower(),
                provider_id=str(identity["artist_id"]).strip(),
                image_url=identity.get("image_url"),
                genres=_normalize_genres(identity.get("genres")),
                existing_external_ids=existing["external_ids"],
            )
        return cid

    cur = conn.execute(
        "INSERT INTO lib2_artists(name, name_key, sort_name, monitored) VALUES(?, ?, ?, ?)",
        (name, normalize_name(name), name, monitored),
    )
    cid = int(cur.lastrowid)
    if not identity_is_free(conn, cid, source, provider_id):
        # never a second holder of one provider identity (the single-artist
        # path's rule); the component stays a plain name row
        return cid
    _persist_identity(
        conn, cid,
        source=str(identity["source"]).strip().lower(),
        provider_id=str(identity["artist_id"]).strip(),
        image_url=identity.get("image_url"),
        genres=_normalize_genres(identity.get("genres")),
        existing_external_ids="{}",
    )
    return cid


def _rehome_and_delete_combined(
    conn, combined_id: int, primary_id: int, component_ids: List[int]
) -> None:
    """Move every reference off the ghost combined artist, then delete/alias it.

    ORDER IS SAFETY-CRITICAL: ``lib2_albums.primary_artist_id`` is
    ``ON DELETE CASCADE``, so the ghost's primary albums (and their tracks/files)
    would be destroyed if it were deleted while still their primary. We reassign
    primaries and rewrite junctions FIRST; the final action then finds nothing
    depending on the ghost.
    """
    # 1) Reassign albums where the ghost is primary → the first component.
    primary_album_ids = [
        int(r["id"]) for r in conn.execute(
            "SELECT id FROM lib2_albums WHERE primary_artist_id=?", (combined_id,)
        )
    ]
    for album_id in primary_album_ids:
        conn.execute(
            "UPDATE lib2_albums SET primary_artist_id=?, updated_at=CURRENT_TIMESTAMP "
            "WHERE id=?",
            (primary_id, album_id),
        )

    # 2) Credit every component on every album the ghost was on (incl. reassigned).
    album_ids = set(primary_album_ids)
    for r in conn.execute(
        "SELECT album_id FROM lib2_album_artists WHERE artist_id=?", (combined_id,)
    ):
        album_ids.add(int(r["album_id"]))
    for album_id in album_ids:
        for cid in component_ids:
            role = "primary" if cid == primary_id else "featured"
            conn.execute(
                "INSERT OR IGNORE INTO lib2_album_artists(album_id, artist_id, role) "
                "VALUES(?, ?, ?)",
                (album_id, cid, role),
            )
    conn.execute("DELETE FROM lib2_album_artists WHERE artist_id=?", (combined_id,))

    # 3) Same for track credits — preserve the ghost's role, fan out to components.
    track_rows = conn.execute(
        "SELECT track_id, role, position FROM lib2_track_artists WHERE artist_id=?",
        (combined_id,),
    ).fetchall()
    for tr in track_rows:
        base_pos = int(tr["position"] or 0)
        for offset, cid in enumerate(component_ids):
            conn.execute(
                "INSERT OR IGNORE INTO lib2_track_artists(track_id, artist_id, role, position) "
                "VALUES(?, ?, ?, ?)",
                (int(tr["track_id"]), cid, tr["role"], base_pos + offset),
            )
    conn.execute("DELETE FROM lib2_track_artists WHERE artist_id=?", (combined_id,))

    # 4) Every profile's watch on the ghost goes to the artist it became
    #    (3.6.1's watchlist rows survived an artist merge or split; dropping
    #    them showed the artist unwatched and recomputed its wants away). A
    #    component's own rule for that profile wins. Then the ghost's go.
    #    review 4 R4-B-5: only the primary component. a watch on "Ian Asher
    #    & Beyonce" put every component's whole discography on the wanted
    #    list (an artist rule wants all of it); nobody chose Beyonce.
    watch_targets = [int(primary_id)]
    try:
        ghost = conn.execute("SELECT COALESCE(monitored,0) FROM lib2_artists WHERE id=?",
                             (combined_id,)).fetchone()
        if ghost and int(ghost[0]) == 1:
            for cid in watch_targets:
                conn.execute("UPDATE lib2_artists SET monitored=1, updated_at=CURRENT_TIMESTAMP "
                             "WHERE id=?", (cid,))
        rules = conn.execute(
            "SELECT profile_id, monitored, provenance FROM lib2_monitor_rules "
            "WHERE entity_type='artist' AND entity_id=?", (combined_id,)).fetchall()
        for profile_id, monitored, provenance in rules:
            for cid in watch_targets:
                if conn.execute("SELECT 1 FROM lib2_monitor_rules WHERE entity_type='artist' "
                                "AND entity_id=? AND profile_id=?", (cid, profile_id)).fetchone():
                    continue
                conn.execute(
                    "INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id, "
                    "monitored, provenance) VALUES('artist', ?, ?, ?, ?)",
                    (cid, profile_id, monitored, provenance))
        conn.execute(
            "DELETE FROM lib2_monitor_rules WHERE entity_type='artist' AND entity_id=?",
            (combined_id,),
        )
    except Exception as exc:  # noqa: BLE001 — table optional/absent on minimal DBs
        logger.debug("ghost monitor-rule carry skipped (%s): %s", combined_id, exc)

    # 5) The ghost is now unreferenced by any primary or junction.
    # If it is legacy-backed, keep it as an alias so future legacy imports
    # don't recreate it; otherwise delete it.
    row = conn.execute(
        "SELECT legacy_artist_id FROM lib2_artists WHERE id=?", (combined_id,)
    ).fetchone()
    is_legacy = row and row["legacy_artist_id"] is not None

    if is_legacy:
        conn.execute(
            "UPDATE lib2_artists SET canonical_artist_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (primary_id, combined_id),
        )
    else:
        conn.execute("DELETE FROM lib2_artists WHERE id=?", (combined_id,))


def _component_artist_id(conn, name: str) -> Optional[int]:
    """the library's artist for a split component, by its name key: an
    identified row first, an alias resolved to its canonical row"""
    from core.library2.importer import normalize_name

    row = conn.execute(
        f"SELECT COALESCE(a.canonical_artist_id, a.id) FROM lib2_artists a "
        f"WHERE a.name_key=? ORDER BY {_IDENTIFIED_SQL} DESC, "
        f"a.canonical_artist_id IS NOT NULL, a.id LIMIT 1",
        (normalize_name(name),)).fetchone() or conn.execute(
        # a row written without a name_key
        "SELECT COALESCE(canonical_artist_id, id) FROM lib2_artists "
        "WHERE name=? COLLATE NOCASE ORDER BY id LIMIT 1", (name,)).fetchone()
    return int(row[0]) if row else None


def combined_artist_scope(conn, artist_id: int) -> Dict[str, List[int]]:
    """the tracks and albums a combined artist's split touches: the tracks
    credited to it, the albums it is credited on, and the tracks of the
    albums it is the artist of (``primary_album_ids``: those albums move to
    the lead)"""
    primary_album_ids = sorted(int(r[0]) for r in conn.execute(
        "SELECT id FROM lib2_albums WHERE primary_artist_id=?", (int(artist_id),)))
    album_ids = sorted({int(r[0]) for r in conn.execute(
        "SELECT id FROM lib2_albums WHERE primary_artist_id=? "
        "UNION SELECT album_id FROM lib2_album_artists WHERE artist_id=?",
        (int(artist_id), int(artist_id)))})
    track_ids = {int(r[0]) for r in conn.execute(
        "SELECT track_id FROM lib2_track_artists WHERE artist_id=?", (int(artist_id),))}
    if album_ids:
        marks = ",".join("?" for _ in album_ids)
        track_ids |= {int(r[0]) for r in conn.execute(
            f"SELECT t.id FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id "
            f"WHERE al.id IN ({marks}) AND al.primary_artist_id=?", (*album_ids, int(artist_id)))}
    return {"track_ids": sorted(track_ids), "album_ids": album_ids,
            "primary_album_ids": primary_album_ids}


def heal_combined_artist(
    conn, artist_id: int, names: List[str], *,
    lead: Optional[str] = None,
    identities: Optional[Dict[str, Dict[str, Any]]] = None,
    reason: str = "Artist credit repair",
) -> Optional[Dict[str, Any]]:
    """Split one combined-credit artist into ``names``, in the catalogue only.

    The one heal every combined-credit healer uses (the local and the
    provider split, the Split Artists job, the settle after an import): each
    name becomes its library artist (an existing one by its name key, one a
    provider identity resolved through ``identities``, else a plain new row
    the enrichment identifies later), and :func:`_rehome_and_delete_combined`
    moves every album, credit and watch off the combined row in its
    cascade-safe order. ``lead`` names the artist the albums go to (default
    the first name).

    Never touches a file. A metadata lock on the artist or on one of its
    tracks, or a name the user set by hand, refuses the whole heal, so no
    album is left half split. Returns ``None`` when there is nothing to do,
    ``{"refused": ..., ...}`` when a lock or hand-set name forbids it, else
    the summary with the ``track_ids`` and ``album_ids`` it changed, for the
    caller to hand to Retag / Reorganize. The caller owns the transaction.
    """
    from core.library2 import locks
    from core.library2.importer import normalize_name
    from core.library2.metadata_overrides import get_field_overrides

    row = conn.execute("SELECT id, name FROM lib2_artists WHERE id=?",
                       (int(artist_id),)).fetchone()
    if row is None:
        return None
    wanted: List[str] = []
    for name in names or ():
        name = " ".join(str(name or "").split())
        if name and normalize_name(name) not in {normalize_name(n) for n in wanted}:
            wanted.append(name)
    if len(wanted) < 2:
        return None
    scope = combined_artist_scope(conn, int(artist_id))
    if locks.blocks_entity("artist", int(artist_id), "metadata", reason, conn=conn):
        return {"refused": "locked", "artist_id": int(artist_id), **scope}
    if "name" in get_field_overrides(conn, entity_type="artist", entity_id=int(artist_id)):
        return {"refused": "manual", "artist_id": int(artist_id), **scope}
    locked = [t for t in scope["track_ids"]
              if locks.blocks_entity("track", t, "metadata", reason, conn=conn)]
    if locked:
        return {"refused": "locked", "artist_id": int(artist_id), "locked_track_ids": locked,
                **scope}

    component_ids: List[int] = []
    created = 0
    for name in wanted:
        identity = (identities or {}).get(name)
        if identity:
            cid = _get_or_create_component_artist(conn, name, identity, monitored=0)
        else:
            cid = _component_artist_id(conn, name)
            if cid is None or cid == int(artist_id):
                # born unwatched, the rehome watches the lead only (review 5 W2-WF-4)
                cid = int(conn.execute(
                    "INSERT INTO lib2_artists(name, name_key, sort_name, monitored) "
                    "VALUES(?, ?, ?, 0)", (name, normalize_name(name), name)).lastrowid)
                created += 1
        if cid not in component_ids:
            component_ids.append(int(cid))
    if len(component_ids) < 2 or int(artist_id) in component_ids:
        return None
    # a track with no credit row of its own is its album artist's: say so
    # first, so the rehome hands it to every part like any other credit
    if scope["track_ids"]:
        marks = ",".join("?" for _ in scope["track_ids"])
        for (track_id,) in conn.execute(
                f"SELECT t.id FROM lib2_tracks t WHERE t.id IN ({marks}) AND NOT EXISTS "
                f"(SELECT 1 FROM lib2_track_artists ta WHERE ta.track_id=t.id)",
                scope["track_ids"]).fetchall():
            conn.execute("INSERT OR IGNORE INTO lib2_track_artists(track_id, artist_id, role, "
                         "position) VALUES(?, ?, 'primary', 0)", (int(track_id), int(artist_id)))
    lead_key = normalize_name(lead) if lead else None
    primary_id = component_ids[0]
    if lead_key:
        for name, cid in zip(wanted, component_ids, strict=False):
            if normalize_name(name) == lead_key:
                primary_id = cid
                break
    _rehome_and_delete_combined(conn, int(artist_id), primary_id, component_ids)
    return {"combined_id": int(artist_id), "combined_name": row["name"],
            "primary_id": primary_id, "component_ids": component_ids,
            "created": created, **scope}


def _identified_name_keys(conn, *, exclude_id: Optional[int] = None) -> set:
    """normalized names of every artist a provider identified, the row
    ``exclude_id`` aside."""
    from core.library2.importer import normalize_name

    keys = set()
    for aid, name in conn.execute(
            f"SELECT a.id, a.name FROM lib2_artists a WHERE a.canonical_artist_id IS NULL "
            f"AND {_IDENTIFIED_SQL}"):
        if exclude_id is not None and int(aid) == int(exclude_id):
            continue
        key = normalize_name(name or "")
        if key:
            keys.add(key)
    # a name the user said is one artist counts as identified (#2150)
    from core.imports.collab_artist import kept_whole_keys
    keys.update(kept_whole_keys())
    return keys


def _ghost_credit_evidence(conn, artist_id: int, limit: int = 25):
    """The provider credit lists the library holds for tracks credited to
    this artist, for ``decide_credit``: a provider that lists "Above &
    Beyond" as one artist keeps the name whole whatever its parts are, one
    that lists its parts is the split. Lazy and read-only."""
    from core.matching.artist_credit import stored_track_credits

    try:
        # credited on the track, or the artist of its album
        track_ids = [int(r[0]) for r in conn.execute(
            "SELECT track_id FROM lib2_track_artists WHERE artist_id=? "
            "UNION SELECT t.id FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id "
            "WHERE al.primary_artist_id=? LIMIT ?",
            (int(artist_id), int(artist_id), int(limit))).fetchall()]
    except Exception as exc:  # noqa: BLE001 - no credits read, names decide
        logger.debug("credits of artist %s not read: %s", artist_id, exc)
        return
    for track_id in track_ids:
        for via, names in stored_track_credits(conn, track_id):
            if not via.startswith("catalogue"):
                yield via, names


def split_confirmed(conn, artist_id: int, parts: Iterable[str]) -> bool:
    """Whether the providers confirm splitting a combined artist into
    ``parts``: every part is credited on one of its tracks by a stored
    provider list, so the track exists under each of them there.

    Names alone (a ";", the album's artist inside the name, parts the
    library knows) only propose a split. Nothing splits a combined artist on
    its own without this; Split Artists files a finding the user confirms.

    One name says it itself: "A • B" is how Navidrome writes a song's artists
    (#3038). With an A and a B of their own in the library, and no provider
    that knows the whole as an act, that is a list.
    """
    from core.matching.artist_credit import credits_confirm

    parts = list(parts)
    return (credits_confirm(parts, _ghost_credit_evidence(conn, artist_id))
            or _bulleted_list(conn, artist_id, parts))


def _bulleted_list(conn, artist_id: int, parts: List[str]) -> bool:
    from core.matching.artist_credit import tokens

    row = conn.execute(f"SELECT a.name, {_IDENTIFIED_SQL} FROM lib2_artists a WHERE a.id=?",
                       (int(artist_id),)).fetchone()
    if row is None or row[1]:
        return False
    names, seps = tokens(row[0])
    if len(names) < 2 or list(names) != parts or any(raw.strip() != "•" for _kind, raw in seps):
        return False
    return all(_component_artist_id(conn, name) not in (None, int(artist_id)) for name in names)


def settle_new_album_artist(database: Any, album_id: int, **_ignored: Any) -> bool:
    """After a download filed an album whose artist reads as a list
    ("Camellia & Toby Fox") and no provider knows as one artist: hand it to
    Split Artists, the one job that splits an artist. It asks the credit
    fetcher for the tracks' lists (looking them up under the proposed names
    too), splits what the providers confirm, files the rest for the user and
    requests Re-tag / Reorganize, by its own settings. Returns whether it was
    handed over. Never raises."""
    from core.matching.artist_credit import tokens

    conn = None
    try:
        conn = database._get_connection()
        row = conn.execute(
            f"SELECT a.id, a.name, {_IDENTIFIED_SQL} AS identified FROM lib2_albums al "
            "JOIN lib2_artists a ON a.id = al.primary_artist_id WHERE al.id=?",
            (int(album_id),)).fetchone()
    except Exception as exc:  # noqa: BLE001
        logger.debug("album %s artist not read: %s", album_id, exc)
        return False
    finally:
        if conn is not None:
            conn.close()
    if row is None or row[2] or len(tokens(row[1] or "")[0]) < 2:
        return False
    from core.repair_worker import request_artist_split
    return request_artist_split([int(row[0])], reason=f"New album artist {row[1]!r}")


def _has_attempt_column(conn) -> bool:
    """``lib2_artists.unmapped_last_attempted_at`` present? (pre-migration DBs)."""
    try:
        return any(
            str(row[1]) == "unmapped_last_attempted_at"
            for row in conn.execute("PRAGMA table_info(lib2_artists)").fetchall()
        )
    except Exception as exc:  # noqa: BLE001 — a missing column only costs backoff
        logger.debug("attempt-column probe failed: %s", exc)
        return False


def _mark_reconcile_attempted(conn, artist_id: int) -> None:
    """Stamp the backoff marker for one artist (issues.md §16 Finding 2).

    Written for *every* attempt, matched or not: a matched artist drops out of
    the pending query anyway, while an unmatched or erroring one must not be
    re-asked at every automated trigger. A row deleted meanwhile (smart split)
    simply updates nothing.
    """
    try:
        conn.execute(
            "UPDATE lib2_artists SET unmapped_last_attempted_at=CURRENT_TIMESTAMP "
            "WHERE id=?",
            (int(artist_id),),
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("could not mark reconcile attempt for artist %s: %s", artist_id, exc)


def _pending_unmapped_artists(
    conn, limit: Optional[int], *, cooldown_hours: Optional[float] = None,
    combined_only: bool = False, oldest_attempt_first: bool = False,
) -> List[Dict[str, Any]]:
    """Artists (both native and legacy) that still carry no catalog provider id.

    ``oldest_attempt_first`` puts never-tried artists first, then the ones
    tried longest ago, so a capped batch rotates instead of retrying the same
    unresolvable names forever (review 5 R5-I-7).

    ``cooldown_hours`` skips rows attempted inside that window — the backoff an
    automated (post-import) run needs so a permanently unresolvable name does
    not re-hit every configured provider on every trigger. A manual run passes
    ``None`` and gets the full backlog.
    """
    sql = (
        "SELECT id, legacy_artist_id, external_ids FROM lib2_artists "
        "WHERE (spotify_id IS NULL OR spotify_id='') "
        "  AND (musicbrainz_id IS NULL OR musicbrainz_id='') "
    )
    params: List[Any] = []
    if cooldown_hours is not None and _has_attempt_column(conn):
        # Compared inside SQLite so both sides are the same UTC clock the
        # CURRENT_TIMESTAMP marker is written with.
        sql += (
            "  AND (unmapped_last_attempted_at IS NULL "
            "       OR unmapped_last_attempted_at < datetime('now', ?)) "
        )
        params.append(f"-{float(cooldown_hours)} hours")
    if combined_only:
        # only the names the enrichment workers won't take. a plain single
        # name is theirs: every worker matches it by name on its own cadence
        from core.library2.artist_credit_gate import unresolved_credit_sql
        sql += f"  AND {unresolved_credit_sql('lib2_artists')} "
    if oldest_attempt_first and _has_attempt_column(conn):
        sql += ("ORDER BY unmapped_last_attempted_at IS NOT NULL, "
                "unmapped_last_attempted_at, id")
    else:
        sql += "ORDER BY id"
    rows = conn.execute(sql, params).fetchall()

    from core.library2.artist_credit_gate import CATALOG_PROVIDERS
    from core.library2.provider_ids import parse_external_ids

    pending = []
    for r in rows:
        row_dict = dict(r)
        ext_ids = parse_external_ids(row_dict.get('external_ids'))
        # If they are matched on any catalog provider, they are not pending.
        has_catalog_id = any(p in ext_ids for p in CATALOG_PROVIDERS)
        if not has_catalog_id:
            pending.append(row_dict)

    if limit is not None:
        pending = pending[:limit]
    return pending


def _artist_is_a_release_primary(conn, artist_id: int) -> bool:
    """Does this artist front at least one release in the catalogue?

    That is the evidence that an anchor could legitimately have produced its
    identity. A row that only ever appears as a guest never had a claim to one.
    """
    row = conn.execute(
        "SELECT 1 FROM lib2_albums WHERE primary_artist_id=? "
        " UNION ALL "
        "SELECT 1 FROM lib2_album_artists WHERE artist_id=? AND role='primary' "
        "LIMIT 1",
        (int(artist_id), int(artist_id)),
    ).fetchone()
    return row is not None


def _clear_borrowed_identity(conn, artist_id: int, namespace: str,
                             owner_row: Any) -> None:
    """Drop one borrowed provider id, and the artwork/genres that came with it.

    ``_persist_identity`` writes the id, the image and the genres of the same
    provider answer in one statement, so a borrowed row whose image and genres
    are byte-identical to the owner's got them from that same wrong answer.
    Anything that differs was written by something else and is left alone.
    """
    assignments = ["updated_at=CURRENT_TIMESTAMP"]
    params: List[Any] = []
    if namespace == "spotify":
        assignments.append("spotify_id=NULL")
    elif namespace == "musicbrainz":
        assignments.append("musicbrainz_id=NULL")
    # every namespace, the two with a column of their own included: the same id
    # is also kept in external_ids, and the pass reads it from there when the
    # column is empty. Clearing only the column left the artist holding the
    # id, so it was "taken back" again on every start and never was (30 rows
    # on one library, Nov 13 2026).
    assignments.append(
        "external_ids=CASE WHEN json_valid(external_ids) "
        "THEN json_remove(external_ids, ?) ELSE external_ids END")
    params.append(f"$.{namespace}")
    row = conn.execute(
        "SELECT image_url, genres, art_locked, genres_locked FROM lib2_artists WHERE id=?",
        (int(artist_id),),
    ).fetchone()
    if row is not None:
        if (not row["art_locked"] and row["image_url"]
                and row["image_url"] == owner_row["image_url"]):
            assignments.append("image_url=NULL")
        # the genre cleanup settled locked genres (review 5 W2-WF-1)
        if (not row["genres_locked"] and row["genres"]
                and row["genres"] == owner_row["genres"]):
            assignments.append("genres='[]'")
    params.append(int(artist_id))
    conn.execute(
        f"UPDATE lib2_artists SET {', '.join(assignments)} WHERE id=?", params
    )


def _artist_identity_rows(conn, page: int = 5000):
    """every artist's provider ids, a page at a time: as one statement it took
    45 s on a big library behind a slow disk, every artist's picture and
    genres read along (#2649)"""
    after = 0
    while True:
        rows = conn.execute(
            "SELECT id, spotify_id, musicbrainz_id, external_ids FROM lib2_artists "
            "WHERE id > ? ORDER BY id LIMIT ?", (after, page)).fetchall()
        if not rows:
            return
        yield from rows
        after = int(rows[-1]["id"])


def release_borrowed_artist_identities(conn) -> Dict[str, Any]:
    """Take back provider identities that ended up on more than one artist.

    The backlog healer for the featured-credit anchor defect: whichever member
    of a sharing group actually fronts a release keeps the id; every guest that
    merely inherited it is cleared, so the next reconcile pass resolves it by
    name instead. A group where nothing in the catalogue names an owner (two
    co-composers of one soundtrack, neither the primary of any release) is
    reported and left untouched — guessing there would only move the error.

    Returns ``{"released", "ambiguous", "artist_ids"}``; ``artist_ids`` are the
    rows whose identity was taken back, so the caller can drop their cached
    artwork.
    """
    from core.library2.artist_aliases import resolve_alias_group

    holders: Dict[tuple, List[int]] = {}
    for row in _artist_identity_rows(conn):
        identity: Dict[str, str] = {}
        if row["spotify_id"]:
            identity["spotify"] = str(row["spotify_id"]).strip()
        if row["musicbrainz_id"]:
            identity["musicbrainz"] = str(row["musicbrainz_id"]).strip()
        try:
            extra = json.loads(row["external_ids"] or "{}")
        except (TypeError, ValueError):
            extra = {}
        if isinstance(extra, dict):
            for namespace, value in extra.items():
                key = str(namespace).strip().lower()
                text = str(value or "").strip()
                if key and text:
                    identity.setdefault(key, text)
        for namespace, value in identity.items():
            if value:
                holders.setdefault((namespace, value), []).append(int(row["id"]))

    stats: Dict[str, Any] = {"released": 0, "ambiguous": 0, "artist_ids": []}
    for (namespace, value), artist_ids in holders.items():
        if len(artist_ids) < 2:
            continue
        # §40 alias members legitimately share their canonical row's identity.
        groups = {frozenset(resolve_alias_group(conn, aid) or [aid]) | {aid}
                  for aid in artist_ids}
        if len(groups) < 2:
            continue
        owners = [aid for aid in artist_ids
                  if _artist_is_a_release_primary(conn, aid)]
        if len(owners) != 1:
            stats["ambiguous"] += 1
            # one line each at debug: these groups are left as they are, so the
            # same ones came back on every pass (304 info lines per start on
            # one library). the pass says how many in one line below
            logger.debug(
                "borrowed identity %s/%s shared by %s and no catalogue owner",
                namespace, value, artist_ids,
            )
            continue
        owner_row = conn.execute(
            "SELECT id, image_url, genres FROM lib2_artists WHERE id=?", (owners[0],)).fetchone()
        for aid in artist_ids:
            if aid == owners[0]:
                continue
            _clear_borrowed_identity(conn, aid, namespace, owner_row)
            stats["released"] += 1
            if aid not in stats["artist_ids"]:
                stats["artist_ids"].append(aid)
    if stats["ambiguous"] or stats["released"]:
        logger.info(
            "borrowed identities: %d taken back, %d shared with no catalogue owner and left alone",
            stats["released"], stats["ambiguous"])
    return stats


def clear_placeholder_artist_images(conn) -> Dict[str, Any]:
    """Drop stored artist photos that are really a provider's "no photo" asset.

    Last.fm hands out one generic grey star for every artist it cannot picture,
    and it is a perfectly valid image URL — so it was stored, cached and served
    as a portrait for seven different artists. Clearing it lets the next lookup
    try again and, failing that, show the placeholder the UI has for exactly
    this. An artwork lock means the user chose the picture; that is never
    touched.
    """
    from core.metadata.artist_image import checked_photo_urls, is_placeholder_artist_image

    rows = conn.execute(
        "SELECT id, image_url FROM lib2_artists "
        " WHERE image_url IS NOT NULL AND image_url <> '' "
        "   AND COALESCE(art_locked, 0) = 0"
    ).fetchall()
    # and deezer's stand-in behind a redirect, as the photo scan found it (#2888)
    checked = checked_photo_urls(conn)
    artist_ids = [int(row["id"]) for row in rows
                  if is_placeholder_artist_image(row["image_url"])
                  or checked.get(str(row["image_url"])) is True]
    for artist_id in artist_ids:
        conn.execute(
            "UPDATE lib2_artists SET image_url=NULL, updated_at=CURRENT_TIMESTAMP "
            "WHERE id=?",
            (artist_id,),
        )
    return {"cleared": len(artist_ids), "artist_ids": artist_ids}


def prune_browse_only_artists(conn) -> Dict[str, Any]:
    """Remove artists that only ever existed because a browse-only release
    credited them.

    A discography sync pulls an artist's whole back catalogue so it can be
    browsed; resolving those tracklists minted a full artist row for every name
    credited on every one of them. On the production library that was 82 of 380
    artists (22%), each listed as a library artist whose "My Library" is
    necessarily empty — there is nothing of theirs to show, and never was.

    Only rows with nothing but a name and browse-only credits go: not
    monitored, never fronting a RELEASE, no link to anything the user owns or
    wants, no file anywhere, no artwork lock and no metadata override. A row
    with NO credits at all is left alone — a watchlisted or hand-created artist
    has an empty page too, but somebody asked for it.

    Fronting a *track* deliberately does not count. Position 0 of every credit
    list is written as ``role='primary'``, so the lead of any browse-only
    single would qualify — and that is the same ghost: three such rows survived
    an earlier cut of this query on the production library purely because the
    single they lead happens to be filed under the guest whose discography
    surfaced it.
    """
    rows = conn.execute(
        """
        SELECT a.id
          FROM lib2_artists a
         WHERE COALESCE(a.monitored, 0) = 0
           AND COALESCE(a.art_locked, 0) = 0
           AND a.canonical_artist_id IS NULL
           AND NOT EXISTS (SELECT 1 FROM lib2_artists m
                            WHERE m.canonical_artist_id = a.id)
           AND NOT EXISTS (SELECT 1 FROM lib2_albums al
                            WHERE al.primary_artist_id = a.id)
           AND NOT EXISTS (SELECT 1 FROM lib2_album_artists aa
                            WHERE aa.artist_id = a.id AND aa.role = 'primary')
           AND NOT EXISTS (SELECT 1 FROM lib2_metadata_overrides o
                            WHERE o.entity_type = 'artist' AND o.entity_id = a.id)
           AND NOT EXISTS (
                 SELECT 1 FROM lib2_track_artists ta
                   JOIN lib2_track_files f ON f.track_id = ta.track_id
                  WHERE ta.artist_id = a.id
                    AND COALESCE(f.file_state, 'active') <> 'deleted')
           AND NOT EXISTS (
                 SELECT 1 FROM lib2_album_artists aa2
                   JOIN lib2_albums al2 ON al2.id = aa2.album_id
                  WHERE aa2.artist_id = a.id
                    AND (al2.origin <> 'discography' OR al2.monitored = 1))
           AND NOT EXISTS (
                 SELECT 1 FROM lib2_track_artists ta2
                   JOIN lib2_tracks t2 ON t2.id = ta2.track_id
                   JOIN lib2_albums al3 ON al3.id = t2.album_id
                  WHERE ta2.artist_id = a.id
                    AND (al3.origin <> 'discography' OR al3.monitored = 1
                         OR COALESCE(t2.monitored, 0) = 1))
           -- every profile's intent, not only the admin's columns: a
           -- household member's watch (a rule; the column stays 0) or their
           -- wanted tracks keep the artist, or the prune took their wishes
           AND NOT EXISTS (
                 SELECT 1 FROM lib2_monitor_rules r
                  WHERE r.entity_type = 'artist' AND r.entity_id = a.id AND r.monitored = 1)
           -- review 4 R4-B-6: two lookups, no OR, the artist's tracks
           -- first (CROSS JOIN keeps that order). otherwise SQLite walked
           -- every track rule per artist when it had no stats
           AND NOT EXISTS (
                 SELECT 1 FROM lib2_track_artists ta4
                   CROSS JOIN lib2_monitor_rules r2 ON r2.entity_type = 'track'
                        AND r2.entity_id = ta4.track_id AND r2.monitored = 1
                  WHERE ta4.artist_id = a.id)
           AND NOT EXISTS (
                 SELECT 1 FROM lib2_track_artists ta6
                   CROSS JOIN lib2_tracks t6 ON t6.id = ta6.track_id
                   CROSS JOIN lib2_monitor_rules r4 ON r4.entity_type = 'album'
                        AND r4.entity_id = t6.album_id AND r4.monitored = 1
                  WHERE ta6.artist_id = a.id)
           AND NOT EXISTS (
                 SELECT 1 FROM lib2_track_artists ta5
                   CROSS JOIN lib2_wanted_tracks w ON w.track_id = ta5.track_id AND w.wanted = 1
                  WHERE ta5.artist_id = a.id)
           AND NOT EXISTS (
                 SELECT 1 FROM lib2_album_artists aa5
                   CROSS JOIN lib2_monitor_rules r3 ON r3.entity_type = 'album'
                        AND r3.entity_id = aa5.album_id AND r3.monitored = 1
                  WHERE aa5.artist_id = a.id)
           AND NOT EXISTS (
                 SELECT 1 FROM lib2_album_artists aa6
                   CROSS JOIN lib2_tracks t6 ON t6.album_id = aa6.album_id
                   CROSS JOIN lib2_wanted_tracks w2 ON w2.track_id = t6.id AND w2.wanted = 1
                  WHERE aa6.artist_id = a.id)
           AND (
                 EXISTS (SELECT 1 FROM lib2_album_artists aa3 WHERE aa3.artist_id = a.id)
              OR EXISTS (SELECT 1 FROM lib2_track_artists ta3 WHERE ta3.artist_id = a.id)
           )
         ORDER BY a.id
        """
    ).fetchall()
    artist_ids = [int(row["id"]) for row in rows]
    for artist_id in artist_ids:
        conn.execute("DELETE FROM lib2_artists WHERE id=?", (artist_id,))
    if artist_ids:
        logger.info("pruned %d browse-only artist rows", len(artist_ids))
    return {"pruned": len(artist_ids), "artist_ids": artist_ids}


# a provider identified the row: the one definition (artist_lookup)
from core.library2.artist_lookup import identified_sql as _identified_sql  # noqa: E402

_IDENTIFIED_SQL = _identified_sql("a")


def _clear_wrong_id_collab_artists(conn, split_artist_credits, normalize_name) -> int:
    """A collaboration name that owns nothing but provider catalogue rows.

    "Nelly & Florida Georgia Line" picked up Nelly's iTunes id somewhere
    (legacy data stored it under spotify), and its discography fetch hung
    Nelly's 22 albums on it: an artist with albums and tracks but not one
    file, no watch and no wish. The local split only took ghosts that own no
    album, so these stayed in the library for good.

    Only when every part of the name is an artist with files here, the
    collaboration itself is unwatched, and each of its albums is provider
    catalogue nobody touched (no file, not monitored, no one's rule, nothing
    wanted): those albums are dropped (the real artists keep their own
    discography) and the name goes the way of any ghost, its credits moved
    to the parts. Returns how many were cleared.
    """
    from core.library2.sql_util import ANY_OWNER, owned_sql

    owners: Dict[str, int] = {}
    for aid, name in conn.execute(
            "SELECT a.id, a.name FROM lib2_artists a WHERE a.canonical_artist_id IS NULL "
            f"AND {owned_sql('release_artist', 'a', scope=ANY_OWNER)}"):
        key = normalize_name(name or "")
        if key:
            owners.setdefault(key, int(aid))
    candidates = conn.execute(
        """SELECT a.id, a.name FROM lib2_artists a
            WHERE a.canonical_artist_id IS NULL AND COALESCE(a.monitored, 0) = 0
              AND EXISTS (SELECT 1 FROM lib2_albums al WHERE al.primary_artist_id = a.id)
              AND NOT EXISTS (SELECT 1 FROM lib2_albums al JOIN lib2_tracks t ON t.album_id = al.id
                               JOIN lib2_track_files f ON f.track_id = t.id
                              WHERE al.primary_artist_id = a.id)
              AND NOT EXISTS (SELECT 1 FROM lib2_monitor_rules r
                               WHERE r.entity_type = 'artist' AND r.entity_id = a.id
                                 AND (r.monitored = 1 OR r.provenance IN ('user_explicit', 'wishlist_import')))"""
    ).fetchall()
    cleared = 0
    split_requests: List[int] = []
    for gid, name in candidates:
        gid = int(gid)
        from core.matching.artist_credit import decide_credit, leads_a_band
        decision = decide_credit(
            name or "", evidence=_ghost_credit_evidence(conn, gid),
            # the credit's own row never vouches for itself
            is_artist=lambda n, gid=gid: owners.get(normalize_name(n)) not in (None, gid))
        keys = [normalize_name(piece) for piece in decision.names]
        if not decision.split or not all(key in owners for key in keys):
            continue
        if leads_a_band(name or "", {keys[0]}):
            # "Bob Marley & The Wailers" is a band with its own catalogue,
            # even with Bob Marley and The Wailers both in the library
            continue
        components = []
        for key in keys:
            if owners[key] != gid and owners[key] not in components:
                components.append(owners[key])
        if len(components) < 2:
            continue
        albums = [int(r[0]) for r in conn.execute(
            "SELECT id FROM lib2_albums WHERE primary_artist_id=?", (gid,))]
        marks = ",".join("?" for _ in albums)
        untouched = conn.execute(
            f"""SELECT NOT EXISTS (SELECT 1 FROM lib2_albums al WHERE al.id IN ({marks})
                         AND (COALESCE(al.monitored, 0) = 1 OR COALESCE(al.origin, '') <> 'discography'
                              OR COALESCE(al.canonical_locked, 0) = 1))
                   AND NOT EXISTS (SELECT 1 FROM lib2_monitor_rules r
                         WHERE (r.entity_type = 'album' AND r.entity_id IN ({marks}))
                            OR (r.entity_type = 'track' AND r.entity_id IN
                                (SELECT id FROM lib2_tracks WHERE album_id IN ({marks}))))
                   AND NOT EXISTS (SELECT 1 FROM lib2_wanted_tracks w
                         JOIN lib2_tracks t ON t.id = w.track_id
                        WHERE t.album_id IN ({marks}) AND w.wanted = 1)
                   AND NOT EXISTS (SELECT 1 FROM lib2_tracks t
                        WHERE t.album_id IN ({marks}) AND COALESCE(t.monitored, 0) = 1)""",
            (*albums, *albums, *albums, *albums, *albums)).fetchone()[0]
        if untouched:
            # a hand edit, or the media server listing one of them, is a touch
            track_ids = [int(r[0]) for r in conn.execute(
                f"SELECT id FROM lib2_tracks WHERE album_id IN ({marks})", albums)]
            for table, album_kinds, track_kinds in (
                    # an album's hand edits are stored as 'release_group'
                    ("lib2_metadata_overrides", ("release_group", "album"), ("track", "tracks")),
                    ("lib2_media_server_mappings", ("album", "album"), ("track", "track"))):
                try:
                    hit = conn.execute(
                        f"SELECT 1 FROM {table} WHERE (entity_type IN (?, ?) AND entity_id IN "
                        "(SELECT value FROM json_each(?))) OR (entity_type IN (?, ?) AND entity_id IN "
                        "(SELECT value FROM json_each(?))) LIMIT 1",
                        (*album_kinds, json.dumps(albums), *track_kinds, json.dumps(track_ids)),
                    ).fetchone()
                except Exception:  # noqa: BLE001 - table not there yet: nothing recorded
                    hit = None
                if hit:
                    untouched = False
        if not untouched:
            continue
        conn.execute(
            f"DELETE FROM lib2_wanted_tracks WHERE track_id IN "
            f"(SELECT id FROM lib2_tracks WHERE album_id IN ({marks}))", albums)
        conn.execute(
            f"DELETE FROM lib2_track_artists WHERE track_id IN "
            f"(SELECT id FROM lib2_tracks WHERE album_id IN ({marks}))", albums)
        conn.execute(f"DELETE FROM lib2_tracks WHERE album_id IN ({marks})", albums)
        conn.execute(f"DELETE FROM lib2_album_artists WHERE album_id IN ({marks})", albums)
        conn.execute(f"DELETE FROM lib2_albums WHERE id IN ({marks})", albums)
        # what is left is the name. Still credited somewhere: Split Artists
        # splits it (the one job that does). Credited nowhere: an empty row,
        # gone the way of any ghost
        if conn.execute("SELECT 1 FROM lib2_track_artists WHERE artist_id=? UNION ALL "
                        "SELECT 1 FROM lib2_album_artists WHERE artist_id=? LIMIT 1",
                        (gid, gid)).fetchone():
            split_requests.append(gid)
        else:
            _rehome_and_delete_combined(conn, gid, components[0], components)
        # one ghost, one transaction: this runs on every start (the short
        # credit pass) and committing once at the end held the write lock
        # across every candidate's checks
        conn.commit()
        logger.info("cleared collaboration ghost %r: %d untouched catalogue album(s) dropped",
                    name, len(albums))
        cleared += 1
    if split_requests:
        from core.repair_worker import request_artist_split
        request_artist_split(split_requests, reason="Collaboration ghosts")
    return cleared


def drop_band_fragment_credits(conn) -> int:
    """Take back the credits a blind split carved out of a band's name.

    "Above & Beyond & Mat Zo" split on every "&" credited "Above" and
    "Beyond" next to "Above & Beyond" on the same track, and those two
    phantoms then named the reorganize folder ("Above") and the tags
    ("Above (feat. Beyond)") (#2131, #2136). Only a track (or album) that
    credits the whole band and every one of its parts loses the parts: a
    real guest credit is never spelled exactly like that.

    The band has to be a provider-identified artist: "bbno$, So Loki" with
    no id is itself a split-able credit, not a band, and bbno$ keeps his.
    The album's own primary artist is never left without its credit: an
    unidentified part ("Foam" on Foam and Sand's album) hands the album to
    the band, an identified one (a real solo name) keeps the album and its
    credits, nothing guessed. Returns how many credit rows went.
    """
    from core.library2.importer import normalize_name, split_artist_credits

    ids_by_key: Dict[str, List[int]] = {}
    identified: set = set()
    wholes = []
    for aid, name, has_id in conn.execute(
            f"SELECT a.id, a.name, {_IDENTIFIED_SQL} FROM lib2_artists a "
            "WHERE a.canonical_artist_id IS NULL"):
        key = normalize_name(name or "")
        if not key:
            continue
        ids_by_key.setdefault(key, []).append(int(aid))
        if has_id:
            identified.add(int(aid))
        if has_id and _BAND_SEPARATOR_RE.search(name or ""):
            wholes.append((int(aid), name))
    dropped = 0
    rehomed = 0
    for whole_id, name in wholes:
        pieces = split_artist_credits(name)
        keys = [normalize_name(piece) for piece in pieces]
        if len(keys) < 2 or normalize_name(name) in keys or not all(k in ids_by_key for k in keys):
            continue
        part_ids = [[i for i in ids_by_key[k] if i != whole_id] for k in keys]
        if not all(part_ids):
            continue
        every_part = [i for ids in part_ids for i in ids]
        marks = ",".join("?" for _ in every_part)
        # albums first, so a track of a re-homed album sees the band as primary
        for table, column in (("lib2_album_artists", "album_id"),
                              ("lib2_track_artists", "track_id")):
            owners = {int(r[0]) for r in conn.execute(
                f"SELECT {column} FROM {table} WHERE artist_id=?", (whole_id,))}
            for ids in part_ids:
                if not owners:
                    break
                id_marks = ",".join("?" for _ in ids)
                owners &= {int(r[0]) for r in conn.execute(
                    f"SELECT {column} FROM {table} WHERE artist_id IN ({id_marks})", ids)}
            done = 0
            for owner in sorted(owners):
                if column == "album_id":
                    primary = conn.execute(
                        "SELECT primary_artist_id FROM lib2_albums WHERE id=?", (owner,)).fetchone()
                else:
                    primary = conn.execute(
                        "SELECT al.primary_artist_id FROM lib2_tracks t "
                        "JOIN lib2_albums al ON al.id=t.album_id WHERE t.id=?", (owner,)).fetchone()
                primary_id = int(primary[0]) if primary and primary[0] is not None else None
                if primary_id in every_part:
                    if column == "track_id" or primary_id in identified:
                        # a real artist (or an album not re-homed above) keeps it
                        continue
                    conn.execute("UPDATE lib2_albums SET primary_artist_id=?, "
                                 "updated_at=CURRENT_TIMESTAMP WHERE id=?", (whole_id, owner))
                    conn.execute("UPDATE lib2_album_artists SET role='primary' "
                                 "WHERE album_id=? AND artist_id=?", (owner, whole_id))
                    rehomed += 1
                dropped += conn.execute(
                    f"DELETE FROM {table} WHERE {column}=? AND artist_id IN ({marks})",
                    (owner, *every_part)).rowcount or 0
                done += 1
            if done:
                logger.info("dropped the parts of %r from %d %s", name, done,
                            "track(s)" if column == "track_id" else "album(s)")
    if dropped or rehomed:
        logger.info("band fragments: %d credit row(s) dropped, %d album(s) back on their band",
                    dropped, rehomed)
        conn.commit()
    return dropped


# a name a blind split would cut: the separators split_artist_credits uses
_BAND_SEPARATOR_RE = re.compile(r"[,;/&×+]|\b(?:and|x|vs\.?)\b", re.IGNORECASE)


def split_combined_credits_locally(conn, *, progress: Optional[Callable[[int, int], None]] = None,
                                   batch: int = 500) -> Dict[str, int]:
    """Settle guest-credit ghosts that own no album, from the library's own
    knowledge, no network.

    An imported credit like "1788-L, Deathpact" is one artist with no
    provider id. A ghost whose whole name is already an identified artist
    merges into it. A ghost whose name reads as a list goes to Split Artists,
    the one job that splits an artist: it reads the providers' lists for the
    tracks, splits what they confirm and asks the user about the rest. A
    ghost that owns an album is left for the online pass. Commits per batch.
    """
    from core.library2.importer import normalize_name, split_artist_credits

    identified: Dict[str, int] = {}
    anyone: Dict[str, int] = {}
    for aid, name, has_id in conn.execute(
            f"SELECT a.id, a.name, {_IDENTIFIED_SQL} FROM lib2_artists a "
            "WHERE a.canonical_artist_id IS NULL ORDER BY a.id"):
        key = normalize_name(name or "")
        if not key:
            continue
        anyone.setdefault(key, int(aid))
        if has_id:
            identified.setdefault(key, int(aid))

    unghosted = _clear_wrong_id_collab_artists(conn, split_artist_credits, normalize_name)
    fragments = drop_band_fragment_credits(conn)

    # every combined-looking credit that owns no album. One with an id or a
    # legacy id only qualifies for the anchored split below: a credit carrying
    # the album's own artist as one of its parts is a list whatever id it
    # picked up ("Øneheart, Malek" on Øneheart's album got a provider id by
    # name, and 258 of 289 left-over ghosts on a big library looked like that,
    # each a fileless "artist" in the Library list)
    ghosts = conn.execute(
        f"SELECT a.id, a.name, a.monitored, "
        f"(a.legacy_artist_id IS NOT NULL OR {_IDENTIFIED_SQL}) AS settled "
        "FROM lib2_artists a "
        "WHERE a.canonical_artist_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM lib2_albums al WHERE al.primary_artist_id=a.id) "
        "ORDER BY a.id").fetchall()
    ghosts = [g for g in ghosts if not g[3] or len(split_artist_credits(g[1] or "")) >= 2]
    stats = {"considered": len(ghosts), "merged": 0, "left": 0, "handed_to_split_artists": 0,
             "collab_ghosts_cleared": unghosted, "band_fragments_dropped": fragments}
    from core.matching.artist_credit import tokens
    candidates: List[int] = []
    total = len(ghosts)
    for index, (gid, name, _monitored, settled) in enumerate(ghosts, start=1):
        gid = int(gid)
        key = normalize_name(name or "")
        target = None if settled else identified.get(key)
        if target and target != gid:
            _rehome_and_delete_combined(conn, gid, target, [target])
            stats["merged"] += 1
        elif len(tokens(name or "")[0]) >= 2:
            # a name reading as a list is Split Artists' to decide: the one
            # job that splits, with the provider evidence and the user's say
            candidates.append(gid)
        else:
            stats["left"] += 1
        if index % batch == 0:
            conn.commit()
            if progress is not None:
                progress(index, total)
    conn.commit()
    if progress is not None:
        progress(total, total)
    if candidates:
        # what Split Artists already decided waits for the user, or was
        # dismissed: asked about once, not on every reconcile
        decided = {int(r[0]) for r in conn.execute(
            "SELECT CAST(SUBSTR(entity_id, 6) AS INTEGER) FROM repair_findings "
            "WHERE job_id='comma_artist_splitter' AND entity_type='artist' "
            "AND entity_id LIKE 'lib2:%' AND status IN ('pending', 'dismissed')")} \
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='repair_findings'").fetchone() \
            else set()
        stats["left"] += len([c for c in candidates if c in decided])
        candidates = [c for c in candidates if c not in decided]
    if candidates:
        # what Split Artists just looked at and left whole is not asked about
        # again on every reconcile (a few minutes apart, all night long); a
        # rename, or a week, asks again
        from core.library2.split_checks import recently_left_whole
        names = {int(g[0]): g[1] for g in ghosts}
        checked = recently_left_whole(conn, [(c, names.get(c, "")) for c in candidates])
        stats["left"] += len(checked)
        candidates = [c for c in candidates if c not in checked]
    if candidates:
        from core.repair_worker import request_artist_split
        if request_artist_split(candidates, reason="Credit ghosts"):
            stats["handed_to_split_artists"] = len(candidates)
        else:
            stats["left"] += len(candidates)
    logger.info("Local credit split: %s", stats)
    return stats


def reconcile_unmapped_native_artists(
    conn,
    *,
    resolver: Optional[ArtistResolver] = None,
    limit: Optional[int] = None,
    progress: Optional[Callable[[int, int], None]] = None,
    cooldown_hours: Optional[float] = None,
    combined_only: bool = False,
    sweep: bool = True,
    should_stop: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """Resolve every still-unmapped artist by name (the backlog healer).

    This is the on-demand maintenance pass behind the "Reconcile unmapped
    artists" action: it walks artists with no provider id and tries to
    resolve+enrich (for native) or split them. Collaboration names that no provider
    models as one entity simply stay unmatched — counted, never fabricated.

    ``cooldown_hours`` is the automated caller's backoff (issues.md §16
    Finding 2): rows attempted inside the window are left alone. Every attempt
    is stamped regardless of outcome, so the window also covers rows whose
    provider call errored.
    """
    if resolver is None:
        resolver = default_artist_resolver

    # Take back borrowed identities FIRST: a row cleared here has no provider
    # id any more, so it joins this same run's pending set and gets resolved by
    # name instead of keeping the guest-anchor answer forever.
    #
    # ``sweep=False`` skips the four library-wide passes (borrowed identities,
    # browse-only prune, placeholder images, the local credit split) and only
    # resolves the pending artists. The post-import trigger fires every couple
    # of minutes while downloads run, and those passes read the whole library
    # each time (a 24 s cold prune query alone on a 155k-artist library); it
    # runs them on its own, less often (unmapped_trigger.SWEEP_INTERVAL_SECONDS).
    if sweep:
        # each pass saved before the next one reads: the prune's whole-library
        # query (10 s on a big library) and the placeholder scan (8 s) ran
        # with the previous pass's writes still open, every other writer
        # queued behind them (dec 11)
        released = release_borrowed_artist_identities(conn)
        conn.commit()
        # a provider id the provider names as someone else (#2762): off the
        # artist, so this run resolves them by name and the merge folds twins
        try:
            from core.library2.artist_id_names import deezer_artist_name, sweep_heal
            # the twin check each sweep, the full pass once a day
            misnamed = sweep_heal(conn, fetch_name=deezer_artist_name, should_stop=should_stop)
            conn.commit()
            released["artist_ids"] = list(dict.fromkeys(
                list(released.get("artist_ids") or []) + misnamed["artist_ids"]))
        except Exception as exc:  # noqa: BLE001 - the next sweep tries again
            logger.warning("artist id name check failed: %s", exc)
        pruned = prune_browse_only_artists(conn)
        conn.commit()
        placeholders = clear_placeholder_artist_images(conn)
        conn.commit()
        # what the library already knows settles most guest credits in seconds;
        # only what it can't goes to the providers below
        local = split_combined_credits_locally(conn)
        conn.commit()
    else:
        released = {"released": 0, "ambiguous": 0, "artist_ids": []}
        pruned = {"pruned": 0, "artist_ids": []}
        placeholders = {"cleared": 0, "artist_ids": []}
        local = {"merged": 0}

    artists = _pending_unmapped_artists(conn, limit, cooldown_hours=cooldown_hours,
                                        combined_only=combined_only)
    total = len(artists)
    if progress is not None and total:
        # the count as soon as it is known: the first artist is a network
        # lookup, and until it answered the banner showed a stage with no numbers
        try:
            progress(0, total)
        except Exception as progress_exc:  # noqa: BLE001
            logger.debug("reconcile progress callback failed: %s", progress_exc)
    stats = {
        "scanned": 0, "matched": 0, "unmatched": 0, "errors": 0,
        "identities_released": released["released"],
        "identities_ambiguous": released["ambiguous"],
        "released_artist_ids": released["artist_ids"] + placeholders["artist_ids"],
        "browse_only_pruned": pruned["pruned"],
        "placeholder_images_cleared": placeholders["cleared"],
        "local_merged": local["merged"],
        "split_requested": local.get("handed_to_split_artists", 0),
    }
    from core.matching.artist_credit import tokens
    split_candidates: List[int] = []
    for index, art in enumerate(artists):
        artist_id = art["id"]
        try:
            stats["scanned"] += 1
            # the lookup below goes to the network: nothing may be left open
            # on this connection while it does. what the sweep wrote (the
            # local split records what it checked) stayed open through the
            # pending-artist query and the first provider call, 141 s on
            # dec 11 with every other writer queued behind it
            if getattr(conn, "in_transaction", False):
                conn.commit()
            result = resolve_and_enrich_native_artist(conn, artist_id, resolver=resolver)
            if result.get("success"):
                stats["matched"] += 1
                _mark_reconcile_attempted(conn, artist_id)
                if progress is not None:
                    progress(index + 1, total)
                else:
                    conn.commit()
                continue

            # No provider resolves it as one artist: a name reading as a list
            # is Split Artists' to decide (the one job that splits)
            name_row = conn.execute("SELECT name FROM lib2_artists WHERE id=?",
                                    (artist_id,)).fetchone()
            if name_row and len(tokens(name_row[0] or "")[0]) >= 2:
                split_candidates.append(int(artist_id))
            stats["unmatched"] += 1

            _mark_reconcile_attempted(conn, artist_id)
            if progress is not None:
                progress(index + 1, total)
            else:
                conn.commit()
        except Exception as exc:  # noqa: BLE001 — one bad row must not abort the pass
            stats["errors"] += 1
            logger.debug("reconcile failed for artist %s: %s", artist_id, exc)
            try:
                conn.rollback()
            except Exception as rollback_err:
                logger.debug("reconcile rollback failed: %s", rollback_err)
            # After the rollback, never inside it: a failing provider must
            # still earn its backoff, otherwise an automated trigger retries
            # the same broken row at full frequency.
            _mark_reconcile_attempted(conn, artist_id)
            try:
                conn.commit()
            except Exception as commit_err:  # noqa: BLE001
                logger.debug("reconcile attempt-marker commit failed: %s", commit_err)
            if progress is not None:
                try:
                    progress(index + 1, total)
                except Exception as progress_exc:
                    logger.debug("reconcile progress callback failed: %s", progress_exc)
    if split_candidates:
        from core.repair_worker import request_artist_split
        if request_artist_split(split_candidates, reason="Artist reconcile"):
            stats["split_requested"] += len(split_candidates)
    return stats


def default_artist_resolver(name: str) -> Optional[Dict[str, Any]]:
    """Resolve an artist name to a provider identity via source-priority search.

    Thin production adapter over ``core.metadata.album_tracks`` — imported lazily
    so tests (which inject a fake resolver) never pull the metadata stack.
    """
    from core.metadata.album_tracks import resolve_artist_identity

    return resolve_artist_identity(name)



def backfill_missing_provider_ids(
    conn,
    *,
    services: Any,
    limit: int,
    enricher: Optional[Callable[..., Dict[str, Any]]] = None,
    next_item: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """Fill in per-provider gaps across owned artists, albums and tracks.

    ``reconcile_unmapped_native_artists`` asks "does this artist have ANY
    catalog id", which is the right question for an artist nothing has ever
    resolved and the wrong one for an artist that Spotify matched and
    MusicBrainz did not — the shape behind the user's `Sawano Hiroyuki`, whose
    missing MBID left the AcoustID verifier without the alias bridge that makes
    a romaji name comparable to a kanji one. The gap is per-provider, so the
    backlog query has to be too.

    Work comes from ``lib2_provider_attempts`` — the same ledger the twelve
    enrichment workers drain — via :func:`core.library2.worker_queue.next_pending`,
    which already knows the owned-library predicate, the artist→album→track
    order and the retry window for a previous miss. That shared ledger is also
    what makes this safe to run alongside those workers: whoever reaches a row
    first records the attempt, and the other one is handed the next row instead.

    ``should_stop`` is consulted between items. Without it a full budget against
    MusicBrainz's one-request-per-second limiter was minutes of work that a stop
    could not interrupt, because the job only checked before the phase began.

    ``limit`` is a whole-run budget spent round-robin over ``services``, so one
    provider's backlog cannot starve the rest. Every outcome is recorded,
    including a failure, because a row whose attempt went unrecorded is handed
    straight back on the next iteration.
    """
    from core.library2.match_status import SERVICES
    from core.library2.provider_attempts import record_attempt
    from core.library2.worker_queue import ENTITY_ORDER, next_pending

    # Only the types a provider can hold an id for, as its worker asks: Discogs
    # has no tracks, so every track it was handed missed or raised.
    supported = {name: tuple(t for t in ENTITY_ORDER if t in types)
                 for name, _label, types in SERVICES}
    if enricher is None:
        enricher = enrich_native_entity_for_service
    if next_item is None:
        next_item = next_pending

    queue = [str(s).strip().lower() for s in (services or []) if str(s).strip()]
    stats: Dict[str, Any] = {
        "scanned": 0, "matched": 0, "not_found": 0, "errors": 0,
        "by_service": {},
    }
    budget = max(0, int(limit))
    exhausted: set = set()

    while budget > 0 and len(exhausted) < len(queue):
        progressed = False
        for service in queue:
            if budget <= 0:
                break
            # A 100-item budget against MusicBrainz's one-request-per-second
            # limiter is minutes of work; checking only before the phase made
            # "stop" mean "stop eventually".
            if callable(should_stop) and should_stop():
                budget = 0
                break
            if service in exhausted:
                continue
            try:
                item = next_item(conn, service, entity_types=supported.get(service, ()))
            except Exception as exc:  # noqa: BLE001 — one provider, not the run
                logger.debug("provider backfill: queue read for %s failed: %s",
                             service, exc)
                exhausted.add(service)
                continue
            if not item:
                exhausted.add(service)
                continue
            progressed = True
            budget -= 1
            stats["scanned"] += 1
            entity_type = str(item.get("type") or "")
            entity_id = int(item.get("id"))
            try:
                result = enricher(conn, entity_type, entity_id, service) or {}
                answered = str(result.get("source") or service).strip().lower()
                if result.get("success") and answered != service:
                    # the service fell back to another provider (Spotify
                    # Free / rate-limited -> iTunes): that one's id is stored,
                    # but this service never answered. 'matched' settled the
                    # pair for good; an error is asked again
                    status = "error"
                else:
                    status = "matched" if result.get("success") else "not_found"
            except Exception as exc:  # noqa: BLE001 — one entity, not the run
                logger.debug("provider backfill: %s %s via %s failed: %s",
                             entity_type, entity_id, service, exc)
                status = "error"
            stats["errors" if status == "error" else status] += 1
            stats["by_service"].setdefault(service, {"matched": 0, "not_found": 0,
                                                     "errors": 0})
            stats["by_service"][service][
                "errors" if status == "error" else status] += 1
            try:
                record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                               service=service, status=status)
                conn.commit()
            except Exception as exc:  # noqa: BLE001
                # An unrecorded attempt means the queue hands this row straight
                # back, so the run would spin on it. Drop the provider instead.
                logger.debug("provider backfill: could not record %s attempt for "
                             "%s %s: %s", service, entity_type, entity_id, exc)
                exhausted.add(service)
        if not progressed:
            break
    return stats


__all__ = [
    "backfill_missing_provider_ids",
    "enrich_native_entity_all_services",
    "schedule_native_entity_enrich",
    "enrich_native_entity_for_service",
    "resolve_and_enrich_native_artist",
    "reconcile_unmapped_native_artists",
    "release_borrowed_artist_identities",
    "prune_browse_only_artists",
    "clear_placeholder_artist_images",
    "identity_is_free",
    "split_confirmed",
    "heal_combined_artist",
    "combined_artist_scope",
    "drop_band_fragment_credits",
    "enrich_native_artist_artwork",
    "default_artist_resolver",
    "default_artwork_fetcher",
]


def _not_on_disk(conn, track_id, metadata) -> Optional[bool]:
    """is the song a track is matched to another recording than its file
    (``whose.its_recording``)? then the match is taken off again and nothing
    of it is written. None when that can't be told"""
    from core.library2.hand_back import chosen_by_hand, hand_back_song
    from core.library2.whose import held_song, its_recording
    held = held_song(conn, track_id)
    if held is None or not held.title:
        return False  # nothing on disk to contradict it
    ours = its_recording(held, metadata.title, metadata.isrc, metadata.duration_ms)
    if ours is not False:
        return False if ours else None
    if chosen_by_hand(conn, "track", track_id, metadata.provider):
        return None  # the person says it is this one, the file keeps its name
    logger.info("Took the %s match %s off track %s: %r (%s ms) is not the recording on disk, %r (%s ms)",
                metadata.provider, metadata.provider_entity_id, track_id, metadata.title, metadata.duration_ms,
                held.title, held.length)
    hand_back_song(conn, int(track_id), metadata.provider, metadata)
    return True


def refresh_native_entity_metadata(conn, entity_type, entity_id, source_ids,
                                   *, fill_identity_only: bool = False, taken: Optional[set] = None,
                                   asked_for: bool = False):
    """The common exact-ID provider refresh used by Enrich and Full Retag.

    Identity resolution stays with the existing match engine. Refreshing facts
    never searches for or substitutes a different edition, and a stored match
    is held to what a new one is picked by: the song has to be the recording on
    disk. Enrich passes ``fill_identity_only``, a refresh from several
    providers ``taken`` (see _apply_descriptive_metadata). ``asked_for``: this
    provider and no other, its cover then goes before the cover order.
    """
    from dataclasses import asdict, replace
    from core.library2 import locks
    from core.library2.provider_adapters import fetch_descriptive_metadata
    from core.library2.provider_writes import write_provider_enrichment
    # #2046: a reviewed and locked row is not refreshed, and no provider is
    # asked about it
    if locks.blocks_entity(entity_type, entity_id, "metadata", "Metadata refresh", conn=conn):
        return None
    conn.commit()  # provider caches may write through their own connection
    metadata = fetch_descriptive_metadata(entity_type, source_ids,
                                          source_order=tuple(source_ids))
    if metadata is None or str(metadata.provider_entity_id) != str(source_ids.get(metadata.provider)):
        return None
    unsure = None
    if entity_type == 'track':
        another = _not_on_disk(conn, entity_id, metadata)
        if another:
            return None
        unsure = another is None
    if entity_type == 'album' and metadata.release_date:
        old = conn.execute('SELECT release_date FROM lib2_albums WHERE id=?', (entity_id,)).fetchone()[0]
        from core.metadata.source import _more_precise_date
        metadata = replace(metadata, release_date=_more_precise_date(old, metadata.release_date))
    kept = metadata
    if entity_type == 'album':
        # every provider is asked in turn: the last one must not win (#2951)
        from core.library2.album_facts import keep_better
        kept = keep_better(conn, entity_id, metadata, metadata.provider, any_cover=asked_for)
    _apply_descriptive_metadata(conn, entity_type, entity_id, kept,
                                fill_identity_only=fill_identity_only,
                                provider=metadata.provider, fill_only=bool(unsure), taken=taken)
    if entity_type == 'track' and metadata.isrc:
        conn.execute("UPDATE lib2_tracks SET isrc=COALESCE(NULLIF(isrc,''), ?) WHERE id=?", (metadata.isrc, entity_id))
    if entity_type == 'album':
        from core.library2.release_kind import confirm_release_kind
        confirm_release_kind(conn, entity_id, metadata.album_type)
    write_provider_enrichment(conn, entity_type=entity_type, entity_id=entity_id,
                              service=metadata.provider, payload=asdict(metadata))
    return metadata


def refresh_native_metadata(database, track_ids, *, config_manager=None, check_stop=None):
    from contextlib import closing
    from core.library2 import retag
    from core.library2.completeness import _album_tracklist_context
    from core.library2.provider_adapters import _configured_source_order
    from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
    from core.library2.paths import resolve_lib2_path
    keys = hand_tagged_path_keys(database)
    targets = {}
    with closing(database._get_connection()) as conn:
        rows = [r for r in retag.track_contexts(conn, track_ids) if r.get('file_path')
                and not is_hand_tagged_path(r['file_path'], keys)
                and not is_hand_tagged_path(resolve_lib2_path(r['file_path'], config_manager), keys)]
        for row in rows:
            for kind, entity_id in [('track', row['id']), ('album', row['album_id']), ('artist', row['album_artist_id'])]:
                if entity_id is None or (kind, entity_id) in targets:
                    continue
                entity = conn.execute(f'SELECT * FROM lib2_{kind}s WHERE id=?', (entity_id,)).fetchone()
                ids = _stored_source_ids(entity)
                if kind == 'album':
                    _, _, ids = _album_tracklist_context(conn, entity_id)
                    if entity['canonical_locked'] and entity['canonical_source'] and entity['canonical_album_id']:
                        ids[entity['canonical_source']] = str(entity['canonical_album_id'])
                targets[(kind, entity_id)] = ids
    result = {'refreshed': 0, 'unavailable': 0, 'errors': []}
    order = tuple(_configured_source_order())
    from core.library2.match_status import configured_services
    available = configured_services()
    for (kind, entity_id), ids in targets.items():
        # the preferred provider first. each of the others only adds what
        # nobody before it knew, so a field is written once and by one of them
        taken = set()
        for source in dict.fromkeys([*order, *ids]):
            if source not in ids or (available is not None and source not in available):
                continue
            if check_stop and check_stop():
                return result
            try:
                from core.metadata.cache import refresh_cached_entity
                with closing(database._get_connection()) as conn:
                    with refresh_cached_entity(source, kind, ids[source]):
                        metadata = refresh_native_entity_metadata(conn, kind, entity_id,
                                                                  {source: ids[source]}, taken=taken)
                    conn.commit()
                if metadata is None:
                    result['unavailable'] += 1
                    continue
                result['refreshed'] += 1
            except Exception as exc:
                result['errors'].append({'entity_type': kind, 'entity_id': entity_id, 'source': source, 'error': str(exc)})
    return result
