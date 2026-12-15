"""An artist's provider id belongs to the name the provider gives it (#2762).

Deezer's "Mulan - Cast" (159582732) is the album credit of the Mulan
soundtrack. A download paired that id with the song's singer, Lea Salonga,
and the library stored it on her. From then on every download credited to
the cast was found by that id: filed under her, and renamed after her in its
tags and folder, Donny Osmond's song included. Her real Deezer id sat on a
second "Lea Salonga" row the merge refused, "deezer differs".

#2229 kept a fixed list of "Various Artists" ids off artist rows. That can't
cover this: every film and musical has its own cast entity and id. So the
rule is about names:

  * an id goes with its own name. When the download itself pairs the id with
    another name too (the album credit "Mulan - Cast"), it is not this
    artist's id to keep (``id_fits_name``).
  * a group credit (``is_ensemble_credit``: "<film> - Cast", "Original
    Broadway Cast", "Cast of <X>", "Chorus - <film>", "<X> Ensemble") never
    goes on, or renames to, an artist that isn't that credit.
  * the heal (``heal_misnamed_artist_ids``) takes such an id back off a
    library artist, only on proof: the provider's own name for the id, read
    from what the library stored alongside it (the provider credit snapshots
    and the metadata cache), or asked of the provider for a same-named pair
    the merge refused. An id nothing names is never touched: "mgk" holding
    Machine Gun Kelly's id is a library spelling (#2165), not a wrong id.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

from utils.logging_config import get_logger

logger = get_logger("library2.artist_id_names")

# a whole credit that names a production's cast, chorus or ensemble rather
# than a person or a band. anchored on the separators and words sources use;
# "Cast" alone (the britpop band) and "Outcast" are not one
_ENSEMBLE_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    # "Mulan - Cast", "Hamilton - Original Broadway Cast", "Frozen: Cast"
    r"^.+?\s*[-‐-―:]\s*(?:the\s+)?(?:[\w'’.&]+\s+){0,4}cast(?:\s+recording)?$",
    # "Original Broadway Cast", "Original London Cast of Les Mis"
    r"^(?:the\s+)?original\b.*\bcast\b",
    # "Cast of Glee", "The Cast of Rent"
    r"^(?:the\s+)?cast\s+of\b",
    # "Glee Cast", "Mamma Mia! The Movie Cast", "Hamilton Cast Recording"
    r"^.+\s(?:the\s+)?(?:[\w'’.&]+\s+){0,3}cast(?:\s+recording)?$",
    # "Chorus - Mulan", "Chorus of the Royal Opera"
    r"^(?:the\s+)?chorus\s*(?:[-‐-―:]|\bof\b)",
    # "Mulan - Chorus", "Mulan Chorus"
    r"^.+?(?:\s*[-‐-―:]\s*|\s)(?:the\s+)?chorus$",
    # "Mulan - Ensemble", "Hamilton Ensemble"
    r"^.+?(?:\s*[-‐-―:]\s*|\s)(?:the\s+)?ensemble$",
))


def is_ensemble_credit(name: Any) -> bool:
    """True for a group credit of a production: "Mulan - Cast", "Original
    Broadway Cast", "Cast of Glee", "Chorus - Mulan", "Hamilton Ensemble".
    Never a single person, so never stored on, or renamed to, one."""
    text = " ".join(str(name or "").split())
    if not text or len(text) > 200:
        return False
    # one word ("Cast", "The Chorus") is a band's name, not a group credit
    if re.fullmatch(r"(?:the\s+)?\S+", text, re.IGNORECASE):
        return False
    return any(p.search(text) for p in _ENSEMBLE_PATTERNS)


def _fold(name: Any) -> str:
    from core.text.normalize import artist_name_key
    return artist_name_key(str(name or ""))


def _aliases_named(conn, name: Any) -> Set[str]:
    """the folded musicbrainz aliases the library artists called ``name``
    carry (an indexed name_key seek)"""
    key = _fold(name)
    if conn is None or not key:
        return set()
    out: Set[str] = set()
    try:
        for (raw,) in conn.execute(
                "SELECT aliases FROM lib2_artists WHERE name_key = ? LIMIT 8", (key,)):
            try:
                parsed = json.loads(raw) if isinstance(raw, str) else raw
            except (TypeError, ValueError):
                continue
            if isinstance(parsed, list):
                out.update(_fold(a) for a in parsed if isinstance(a, str) and a.strip())
    except Exception as exc:  # noqa: BLE001 - no aliases column, no aliases
        logger.debug("aliases for %r not read: %s", name, exc)
    out.discard("")
    return out


def names_agree(provider_name: Any, artist_name: Any, conn=None) -> bool:
    """Do the two names stand for one artist: the same folded name, the same
    credit spelling aside ("The X" / accents), a latin spelling of a greek or
    cyrillic name, or a musicbrainz alias the library stored for either."""
    a, b = _fold(provider_name), _fold(artist_name)
    if not a or not b:
        return False
    if a == b:
        return True
    from core.text.normalize import credit_name_key
    if credit_name_key(str(provider_name)) == credit_name_key(str(artist_name)):
        return True
    try:
        from core.text.cross_script import romanized_forms
        if any(_fold(f) == b for f in romanized_forms(str(provider_name))) or \
                any(_fold(f) == a for f in romanized_forms(str(artist_name))):
            return True
    except Exception:  # noqa: BLE001,S110 - no romanizer, no cross-script match
        pass
    if conn is not None:
        if a in _aliases_named(conn, artist_name) or b in _aliases_named(conn, provider_name):
            return True
    return False


def stored_id_names(conn, provider: Any, provider_id: Any, *, limit: int = 20) -> List[str]:
    """The names the library stored next to a provider's artist id: the
    provider credit snapshots (``lib2_provider_credits``, indexed on source
    and id) and the provider's own artist record in the metadata cache
    (indexed on source, type and id). No network. Empty when nothing names
    it, and on any error."""
    provider = str(provider or "").strip().lower()
    provider_id = str(provider_id or "").strip()
    if conn is None or not provider or not provider_id:
        return []
    names: List[str] = []
    try:
        names += [str(r[0]) for r in conn.execute(
            "SELECT DISTINCT name FROM lib2_provider_credits "
            "WHERE source = ? AND source_artist_id = ? LIMIT ?",
            (provider, provider_id, int(limit))) if r[0]]
    except Exception as exc:  # noqa: BLE001 - an install without the snapshot table
        logger.debug("credit names for %s:%s not read: %s", provider, provider_id, exc)
    try:
        row = conn.execute(
            "SELECT name FROM metadata_cache_entities "
            "WHERE source = ? AND entity_type = 'artist' AND entity_id = ?",
            (provider, provider_id)).fetchone()
        if row and row[0]:
            names.append(str(row[0]))
    except Exception as exc:  # noqa: BLE001 - no cache table, no cached name
        logger.debug("cached name for %s:%s not read: %s", provider, provider_id, exc)
    return [n for n in dict.fromkeys(n.strip() for n in names) if n]


def id_fits_name(conn, name: Any, provider: Any, provider_id: Any,
                 id_names: Iterable[Any] = (), *, strict_stored: bool = False) -> bool:
    """May ``provider_id`` be stored on (or find) the artist called ``name``?

    ``id_names`` are the names the same download pairs that id with: one of
    them that is someone else means the download paired the id with the
    wrong credit, and none of its pairings is trusted. The names the library
    stored for the id count only for a group credit: a provider renames
    artists, so an old spelling alone proves nothing, but a cast is never a
    person. ``strict_stored``: for a gap-fill from a file's tags, where
    leaving an id out only means a worker matches the artist by name later,
    a stored name that is someone else's is enough."""
    if not provider_id or not _fold(name):
        return True
    for other in id_names or ():
        if _fold(other) and not names_agree(other, name, conn):
            logger.info("[Artist Id] %s id %s is %r in this download, not %r: not kept",
                        provider or "provider", provider_id, str(other), str(name))
            return False
    if strict_stored:
        stored = stored_id_names(conn, provider, provider_id)
        if stored and not any(names_agree(other, name, conn) for other in stored):
            logger.info("[Artist Id] %s id %s is %r to the provider, not %r: not kept",
                        provider or "provider", provider_id, stored[0], str(name))
            return False
    if not is_ensemble_credit(name):
        for other in stored_id_names(conn, provider, provider_id):
            if is_ensemble_credit(other) and not names_agree(other, name, conn):
                logger.info("[Artist Id] %s id %s is the group credit %r, not %r: not kept",
                            provider or "provider", provider_id, other, str(name))
                return False
    return True


# where a track-like dict keeps its artist's provider id, beside its "artist"
_ARTIST_ID_KEYS = ("artist_id", "source_artist_id", "spotify_artist_id", "deezer_artist_id",
                   "itunes_artist_id", "tidal_artist_id")


def download_id_names(context: Any, provider_id: Optional[str], *,
                       source: Optional[str] = None, limit: int = 4000) -> list:
    """Every name a download context pairs ``provider_id`` with: artist dicts
    (``{"name", "id"}`` and their provider_ids/external_ids), a track's own
    ``artist`` with its ``artist_id``, and a download source's
    ``_source_metadata`` artist id with the result's ``artist``. The Mulan
    soundtrack's download carries the cast's Deezer id with "Mulan - Cast"
    (the album credit and the Deezer result), so the same id on "Lea Salonga"
    is the wrong pairing (#2762). Bounded walk, never raises."""
    pid = str(provider_id or "").strip()
    if not pid or not isinstance(context, dict):
        return []
    want_source = str(source or "").strip().lower()
    names: list = []
    seen = set()
    stack: list = [(context, 0)]
    visited = 0

    def _held(value: Any) -> bool:
        return value not in (None, "") and str(value).strip() == pid

    while stack and visited < limit:
        node, depth = stack.pop()
        visited += 1
        if isinstance(node, list):
            if depth < 6:
                stack.extend((item, depth + 1) for item in node[:200])
            continue
        if not isinstance(node, dict) or id(node) in seen:
            continue
        seen.add(id(node))
        name = node.get("name")
        if isinstance(name, str) and name.strip():
            ids = [node.get("id")]
            for bucket in ("provider_ids", "external_ids"):
                held = node.get(bucket)
                if isinstance(held, dict):
                    ids += list(held.values())
            if any(_held(v) for v in ids):
                names.append(name.strip())
        artist = next((node.get(k) for k in ("artist", "artist_name")
                       if isinstance(node.get(k), str) and node.get(k).strip()), None)
        if artist:
            ids = [node.get(k) for k in _ARTIST_ID_KEYS]
            meta = node.get("_source_metadata")
            if isinstance(meta, dict):
                meta_source = str(meta.get("source") or "").strip().lower()
                if not want_source or not meta_source or meta_source == want_source:
                    ids.append(meta.get("artist_id"))
            if any(_held(v) for v in ids):
                names.append(artist.strip())
        if depth < 6:
            for value in node.values():
                if isinstance(value, (dict, list)):
                    stack.append((value, depth + 1))
    return list(dict.fromkeys(names))


def id_names_fit_credits(id_names: Iterable[Any], credits: Iterable[Any], *,
                         library_names: Optional[Dict[str, str]] = None) -> bool:
    """Is every name an artist id goes by one of ``credits`` (the names in
    the tag it sits beside)? ``library_names`` ({folded source name: library
    name}) counts the library's spelling of a credit as that credit: a tag
    that says "mgk" keeps Machine Gun Kelly's id (#2165). No names: True,
    nothing says otherwise."""
    from core.imports.collab_artist import credit_segments
    pool: List[str] = []
    for credit in credits or ():
        if isinstance(credit, str) and credit.strip():
            pool.append(credit)
            pool += [seg for seg in credit_segments(credit) if seg and seg != credit]
    names = [str(n) for n in id_names or () if str(n or "").strip()]
    if not names:
        return True
    swap = library_names or {}
    def fits(name: str) -> bool:
        spellings = [name] + ([swap[_fold(name)]] if swap.get(_fold(name)) else [])
        return any(names_agree(s, c) for s in spellings for c in pool)

    for name in names:
        if fits(name):
            continue
        # a duo the provider lists as one artist ("A & B") beside a tag
        # that credits each of them
        parts = [seg for seg in credit_segments(name) if seg]
        if len(parts) > 1 and all(fits(part) for part in parts):
            continue
        return False
    return True


def holder_fits_credit(conn, credit: Any, holder_name: Any) -> bool:
    """May a group credit be found as (or renamed to) this library artist? A
    cast or chorus credit only ever is the artist that is that credit."""
    if not is_ensemble_credit(credit):
        return True
    return names_agree(credit, holder_name, conn)


# ---------------------------------------------------------------------------
# the heal
# ---------------------------------------------------------------------------

# providers whose artist id has its own column; every other one lives in
# external_ids under its name
_COLUMN_IDS = {"spotify": "spotify_id", "musicbrainz": "musicbrainz_id"}
# the providers this heal checks: the ones whose credit snapshots and cache
# records name an artist id
_PROVIDERS = ("deezer", "spotify", "tidal", "discogs", "jiosaavn", "itunes", "qobuz", "amazon")
# how many provider lookups one run of the sweep may make
FETCH_LIMIT = 25


def _row_ids(spotify_id: Any, musicbrainz_id: Any, external_ids: Any) -> Dict[str, str]:
    ids: Dict[str, str] = {}
    try:
        extra = json.loads(external_ids or "{}")
    except (TypeError, ValueError):
        extra = {}
    if isinstance(extra, dict):
        for key, value in extra.items():
            text = str(value or "").strip()
            if text:
                ids[str(key).strip().lower()] = text
    for provider, value in (("spotify", spotify_id), ("musicbrainz", musicbrainz_id)):
        text = str(value or "").strip()
        if text:
            ids[provider] = text
    return {p: v for p, v in ids.items() if p in _PROVIDERS}


def _holders_sql(provider: str) -> str:
    if provider in _COLUMN_IDS:
        return f"{_COLUMN_IDS[provider]} = ?"
    from core.library2.provider_ids import external_id_sql
    return f"{external_id_sql('external_ids', provider)} = ?"


def _strip_id(conn, artist_id: int, provider: str) -> None:
    assignments = ["updated_at=CURRENT_TIMESTAMP",
                   "external_ids=CASE WHEN json_valid(external_ids) "
                   "THEN json_remove(external_ids, ?) ELSE external_ids END"]
    params: List[Any] = [f"$.{provider}"]
    if provider in _COLUMN_IDS:
        assignments.append(f"{_COLUMN_IDS[provider]}=NULL")
    params.append(int(artist_id))
    conn.execute(f"UPDATE lib2_artists SET {', '.join(assignments)} WHERE id=?", params)  # noqa: S608 - fixed columns


def _locked(conn, artist_id: int) -> bool:
    try:
        from core.library2 import locks
        return locks.blocks("artist", artist_id, "metadata", "Artist id name check", conn=conn)
    except Exception:  # noqa: BLE001 - no lock table, nothing locked
        return False


def _ensemble_ids(conn) -> Dict[tuple, str]:
    """``{(provider, id): group credit name}`` the library stored: credit
    snapshots and cached provider artist records named like a cast or chorus.
    One pass over each, filtered on the words in SQL first."""
    words = ("%cast%", "%chorus%", "%ensemble%")
    like = " OR ".join("name LIKE ?" for _ in words)
    out: Dict[tuple, str] = {}
    queries = (
        f"SELECT DISTINCT source, source_artist_id, name FROM lib2_provider_credits "  # noqa: S608 - fixed text
        f"WHERE source_artist_id IS NOT NULL AND ({like})",
        f"SELECT source, entity_id, name FROM metadata_cache_entities "  # noqa: S608 - fixed text
        f"WHERE entity_type = 'artist' AND ({like})",
    )
    for sql in queries:
        try:
            for provider, provider_id, name in conn.execute(sql, words):
                provider = str(provider or "").strip().lower()
                provider_id = str(provider_id or "").strip()
                if provider in _PROVIDERS and provider_id and is_ensemble_credit(name):
                    out.setdefault((provider, provider_id), str(name))
        except Exception as exc:  # noqa: BLE001 - a table this install lacks
            logger.debug("group credit ids not read: %s", exc)
    return out


def _twin_groups(conn) -> List[List[Any]]:
    """same-named library artists (the rows the duplicate merge groups)"""
    keys = [r[0] for r in conn.execute(
        "SELECT name_key FROM lib2_artists WHERE canonical_artist_id IS NULL "
        "AND name_key IS NOT NULL AND name_key <> '' "
        "GROUP BY name_key, server_source HAVING COUNT(*) > 1")]
    groups = []
    for key in keys:
        rows = conn.execute(
            "SELECT id, name, spotify_id, musicbrainz_id, external_ids FROM lib2_artists "
            "WHERE name_key = ? AND canonical_artist_id IS NULL ORDER BY id", (key,)).fetchall()
        if len(rows) > 1:
            groups.append(rows)
    return groups


def heal_misnamed_artist_ids(conn, *, fetch_name: Optional[Callable[[str, str], Optional[str]]] = None,
                             fetch_limit: int = FETCH_LIMIT) -> Dict[str, Any]:
    """Take a provider id back off a library artist the provider names as
    someone else, on proof only.

      * a group credit's id ("Mulan - Cast") on an artist that isn't that
        credit: the name comes from the library's own credit snapshots or the
        provider's cached record, or another library artist that is that
        credit holds the same id.
      * of two same-named artists the merge refuses ("deezer differs"), the
        one whose id the provider calls something else, when the other's id
        is the provider's name for them. ``fetch_name(provider, id)`` asks the
        provider for an id the library stored no name for (at most
        ``fetch_limit`` asks); without it only stored names count.

    An id nothing names, or one a lock holds, is left alone. Returns
    ``{"stripped", "artist_ids"}``. The caller commits; the next duplicate
    merge folds the twins."""
    stats: Dict[str, Any] = {"stripped": 0, "artist_ids": []}
    fetched = {"n": 0}
    cache: Dict[tuple, List[str]] = {}

    def names_for(provider: str, provider_id: str, *, ask: bool) -> List[str]:
        key = (provider, provider_id)
        if key not in cache:
            cache[key] = stored_id_names(conn, provider, provider_id)
        if not cache[key] and ask and fetch_name is not None and fetched["n"] < fetch_limit:
            fetched["n"] += 1
            try:
                got = fetch_name(provider, provider_id)
            except Exception as exc:  # noqa: BLE001 - an unanswered ask proves nothing
                logger.debug("provider name for %s:%s not fetched: %s", provider, provider_id, exc)
                got = None
            cache[key] = [str(got).strip()] if got and str(got).strip() else []
        return cache[key]

    done: Set[tuple] = set()

    def strip(artist_id: int, name: str, provider: str, provider_id: str, why: str) -> None:
        if (artist_id, provider) in done or _locked(conn, artist_id):
            return
        done.add((artist_id, provider))
        _strip_id(conn, artist_id, provider)
        stats["stripped"] += 1
        if artist_id not in stats["artist_ids"]:
            stats["artist_ids"].append(artist_id)
        logger.info("[Artist Id] took %s id %s off %r (#%s): %s", provider, provider_id,
                    name, artist_id, why)

    # 1. same-named twins the merge refuses over one provider's ids
    pending: List[tuple] = []
    for rows in _twin_groups(conn):
        held = {int(r[0]): (str(r[1] or ""), _row_ids(r[2], r[3], r[4])) for r in rows}
        for provider in _PROVIDERS:
            values = {aid: ids[provider] for aid, (_n, ids) in held.items() if ids.get(provider)}
            if len(set(values.values())) < 2:
                continue
            verdict: Dict[int, Optional[bool]] = {}
            for aid, provider_id in values.items():
                name = held[aid][0]
                found = names_for(provider, provider_id, ask=True)
                if not found:
                    verdict[aid] = None          # nothing names it: unknown
                elif any(names_agree(n, name, conn) for n in found):
                    verdict[aid] = True
                else:
                    verdict[aid] = False
            if not any(v is True for v in verdict.values()):
                continue                         # no id is proven theirs
            for aid, ok in verdict.items():
                if ok is False:
                    names = names_for(provider, values[aid], ask=False)
                    pending.append((aid, held[aid][0], provider, values[aid],
                                    f"the provider calls it {names[0]!r}; a same-named "
                                    f"artist holds their own {provider} id"))

    # 2. a group credit's id on an artist that isn't that credit
    for (provider, provider_id), credit in _ensemble_ids(conn).items():
        try:
            holders = conn.execute(
                f"SELECT id, name FROM lib2_artists WHERE {_holders_sql(provider)}",  # noqa: S608 - fixed map
                (provider_id,)).fetchall()
        except Exception as exc:  # noqa: BLE001 - a provider without an index expression
            logger.debug("holders of %s:%s not read: %s", provider, provider_id, exc)
            continue
        for holder_id, holder_name in holders:
            name = str(holder_name or "")
            if is_ensemble_credit(name) or names_agree(credit, name, conn):
                continue
            strip(int(holder_id), name, provider, provider_id,
                  f"the provider calls it {credit!r}")

    # 3. a group credit row in the library sharing its id with a person
    for provider in _PROVIDERS:
        try:
            sql = _holders_sql(provider).replace(" = ?", "")
            shared = conn.execute(
                f"SELECT {sql} AS pid FROM lib2_artists WHERE {sql} IS NOT NULL AND {sql} <> '' "  # noqa: S608 - fixed map
                f"GROUP BY {sql} HAVING COUNT(*) > 1").fetchall()
        except Exception as exc:  # noqa: BLE001
            logger.debug("shared %s ids not read: %s", provider, exc)
            continue
        for (provider_id,) in shared:
            rows = conn.execute(
                f"SELECT id, name FROM lib2_artists WHERE {_holders_sql(provider)}",  # noqa: S608 - fixed map
                (provider_id,)).fetchall()
            credits = [str(r[1]) for r in rows if is_ensemble_credit(r[1])]
            if not credits:
                continue
            for holder_id, holder_name in rows:
                name = str(holder_name or "")
                if is_ensemble_credit(name) or any(names_agree(c, name, conn) for c in credits):
                    continue
                strip(int(holder_id), name, provider, str(provider_id),
                      f"the library's {credits[0]!r} holds it")

    # the twins' verdicts first, applied at the end: the provider asks
    # happen before this pass writes anything, so no write waits on them
    for aid, name, provider, provider_id, why in pending:
        strip(aid, name, provider, provider_id, why)
    if stats["stripped"]:
        logger.info("[Artist Id] took %d provider ids off artists the provider names "
                    "as someone else", stats["stripped"])
    return stats


def deezer_artist_name(provider: str, provider_id: str) -> Optional[str]:
    """The provider's name for an artist id, for the sweep's lazy check.
    Deezer only: its public api needs no account, and its client caches the
    answer. None for every other provider, or when it can't be read."""
    if provider != "deezer" or not str(provider_id or "").isdigit():
        return None
    from core.metadata import get_deezer_client
    client = get_deezer_client()
    if client is None:
        return None
    info = client.get_artist_info(str(provider_id))
    if not isinstance(info, dict):
        return None
    return str(info.get("name") or "").strip() or None


__all__ = ["FETCH_LIMIT", "deezer_artist_name", "download_id_names", "heal_misnamed_artist_ids", "holder_fits_credit",
           "id_fits_name", "id_names_fit_credits", "is_ensemble_credit", "names_agree", "stored_id_names"]
