"""An artist's provider id belongs to the name the provider gives it (#2762).

Deezer's "Mulan - Cast" (159582732) is the album credit of the Mulan
soundtrack. A download paired that id with the song's singer, Lea Salonga,
and the library stored it on her. From then on every download credited to
the cast was found by that id: filed under her, and renamed after her in its
tags and folder, Donny Osmond's song included. Her real Deezer id sat on a
second "Lea Salonga" row the merge refused, "deezer differs".

#2229 kept a fixed list of "Various Artists" ids off artist rows. That can't
cover this: every film and musical has its own cast entity and id. So the
rule is about names, and about proof:

  * a spelling difference is never proof. Providers rename artists, discogs
    numbers its namesakes ("Adam Klein (3)"), one source writes "P!nk" and
    another "Pink", a library keeps "mgk" or a kanji name. Those are
    "unknown", and unknown leaves an id where it is.
  * proof that an id is someone else's (``belongs_elsewhere``): the
    provider's name for it is a production's group credit ("Mulan - Cast",
    ``is_ensemble_credit``) and the artist isn't one; another library artist
    called what the provider calls the id holds the same id; or one of the
    provider's own credit lists names the id and this artist apart, each
    with their own id.
  * writers keep an id off an artist on that proof (``id_fits_name``), the
    library-name step never renames a group credit to a person, and the heal
    (``heal_misnamed_artist_ids``) takes such an id back off.
"""

from __future__ import annotations

import json
import re
import time
from functools import lru_cache
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Set

from core.library2.sql_util import is_lock_error, one_change
from utils.logging_config import get_logger

logger = get_logger("library2.artist_id_names")

_DASH = r"[-\u2010-\u2015:]"
_GROUP = r"(?:chorus|choir|coro|ensemble)"
# a whole credit naming a production's cast, chorus or ensemble, never a
# person or a band of its own: "<X> - Cast", "Cast - <X>", "Chorus - <X>",
# "Original ... Cast", "Cast of <X>", "<X> Broadway Cast". a bare "<X>
# Ensemble" or "<X> Chorus" is usually a band ("Philip Glass Ensemble",
# "Dawn Chorus"), so the separator or a production word has to say it
_ENSEMBLE_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    rf"^.+?\s*{_DASH}\s*(?:the\s+)?(?:original\s+)?(?:[\w'\u2019.]+\s+){{0,3}}cast(?:\s+recording)?$",
    rf"^cast\s*{_DASH}\s*.+",
    rf"^(?:the\s+)?{_GROUP}\s*{_DASH}\s*.+",
    r"^(?:the\s+)?(?:chorus|choir|coro)\s+(?:of|de|del|di)\b",
    rf"^.+?\s*{_DASH}\s*(?:the\s+)?{_GROUP}$",
    r"\boriginal\s+(?:[\w'\u2019.]+\s+){0,3}cast\b",
    r"^(?:the\s+)?cast\s+of\b",
    r"\b(?:broadway|west\s+end|london|movie|film|motion\s+picture|musical|television|tv|"
    r"series|stage|studio|touring|revival|ensemble)\s+cast\b",
    r"\bcast\s+recording$",
    r"^.+\s(?:children'?s\s+)?choir$",
))


def is_ensemble_credit(name: Any) -> bool:
    """True for a production's group credit: "Mulan - Cast", "Cast - Mulan",
    "Original Broadway Cast", "Cast of Glee", "Chorus - Mulan", "Coro - X",
    "Mulan Choir". Never a single person."""
    text = " ".join(str(name or "").split())
    if not text or len(text) > 200:
        return False
    if re.fullmatch(r"(?:the\s+)?\S+", text, re.IGNORECASE):
        return False            # one word ("Cast", "The Chorus") is a band
    return any(p.search(text) for p in _ENSEMBLE_PATTERNS)


def _fold(name: Any) -> str:
    from core.text.normalize import artist_name_key
    return artist_name_key(str(name or ""))


_DISCOGS_NUMBER = re.compile(r"\s\(\d+\)$")
_AND = re.compile(r"\s*(?:&|\+|\band\b|\bet\b|\bund\b)\s*")


def _keys(name: Any) -> FrozenSet[str]:
    return _spellings(str(name or ""))


@lru_cache(maxsize=4096)
def _spellings(name: str) -> FrozenSet[str]:
    """every comparison spelling of a name: folded, accents and a leading
    "The" off, discogs' namesake number off, quotes and punctuation out,
    "&"/"and" one, spacing aside, "!" and "$" as themselves and as "i"/"s"
    (P!nk, Ke$ha), a latin letter with a stroke as the plain one (Equinøx)"""
    import unicodedata

    from core.matching.script_compat import has_strong_nonlatin
    from core.text.normalize import artist_name_key, normalize_for_comparison
    text = _DISCOGS_NUMBER.sub("", name.strip())
    text = re.sub(r"^(.+), (the)$", r"\2 \1", text, flags=re.I)  # "Beatles, The"
    decomposed = unicodedata.normalize("NFKD", artist_name_key(text))
    base = " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())
    variants = [base]
    if re.search(r"[^\W\d_]", base):
        # "!" and "$" read as letters only beside letters: "!!!" is not "III"
        variants.append(base.replace("!", "i").replace("$", "s"))
    if not has_strong_nonlatin(base):
        # "ø", "ł" and "ß" are letters of their own, no accent to take off. a
        # keyboard without them types "o", "l" and "ss"
        variants += [normalize_for_comparison(v) for v in list(variants)]
    out: Set[str] = set()
    for variant in variants:
        v = _AND.sub(" and ", variant)
        v = re.sub(r"[^\w\s]", " ", v)
        v = " ".join(v.split())
        # a leading article off only when a name is left that isn't one:
        # "The The" is not "The". an "a" only when it is a word: "A.G." is
        # not "G", and "A-ha" not "Ha"
        m = re.match(r"(the|a)\s+(.+)$", v)
        if m and m.group(2) not in ("the", "a") and (
                m.group(1) == "the" or re.match(r"\s*a\s", variant)):
            if m.group(1) == "a":
                out |= {v, v.replace(" ", "")}
            v = m.group(2)
        if v:
            out.add(v)
            out.add(v.replace(" ", ""))
    return frozenset(out)


# words that make a name another artist's, however close the rest:
# "Hank Williams Jr.", "Lea Salonga Tribute"
_MARKERS = frozenset({"jr", "sr", "junior", "senior", "ii", "iii", "iv", "tribute", "karaoke",
                      "cover", "covers", "instrumental"})


def distinct_markers(name: Any) -> Set[str]:
    words = re.findall(r"[a-z]+", _fold(name))
    return {w for w in words if w in _MARKERS}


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
    """Do the two names stand for one artist, spelling aside (``_keys``), in
    latin and greek/cyrillic, or by a musicbrainz alias the library stored.
    False is "not shown to agree", never "different"."""
    a, b = _fold(provider_name), _fold(artist_name)
    if not a or not b:
        return False
    if a == b or _keys(provider_name) & _keys(artist_name):
        return True
    try:
        from core.text.cross_script import romanized_forms
        if any(_keys(f) & _keys(artist_name) for f in romanized_forms(str(provider_name))) or \
                any(_keys(f) & _keys(provider_name) for f in romanized_forms(str(artist_name))):
            return True
    except Exception:  # noqa: BLE001,S110 - no romanizer, no cross-script match
        pass
    if conn is not None:
        if a in _aliases_named(conn, artist_name) or b in _aliases_named(conn, provider_name):
            return True
    return False


def _leading_part(a: Any, b: Any) -> bool:
    """one name is the other's start: "Percy Faith & His Orchestra" and
    "Percy Faith & His Orchestra and Chorus". the same act, billed longer"""
    for short in _keys(a):
        for long_ in _keys(b):
            if " " in short and long_.startswith(short + " "):
                return True
    for short in _keys(b):
        for long_ in _keys(a):
            if " " in short and long_.startswith(short + " "):
                return True
    return False


def _segments(name: Any) -> List[str]:
    from core.imports.collab_artist import credit_segments
    text = str(name or "")
    return [seg for seg in credit_segments(text) if seg and seg != text]


def could_be(provider_name: Any, artist_name: Any, conn=None) -> bool:
    """``names_agree``, or one billed inside the other: a collab string
    ("Drake feat. Rihanna" for Drake), or a longer billing of the same act"""
    if names_agree(provider_name, artist_name, conn):
        return True
    if any(names_agree(seg, artist_name, conn) for seg in _segments(provider_name)):
        return True
    if any(names_agree(provider_name, seg, conn) for seg in _segments(artist_name)):
        return True
    # the same artists joined another way: "Kick Bong, Squazoid" and
    # "Kick Bong & Squazoid"
    a_parts, b_parts = _segments(provider_name), _segments(artist_name)
    if len(a_parts) > 1 and len(b_parts) > 1 and \
            all(any(names_agree(x, y, conn) for y in b_parts) for x in a_parts) and \
            all(any(names_agree(y, x, conn) for x in a_parts) for y in b_parts):
        return True
    return _leading_part(provider_name, artist_name)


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


# providers whose artist id has its own column; every other one lives in
# external_ids under its name
_COLUMN_IDS = {"spotify": "spotify_id", "musicbrainz": "musicbrainz_id"}
# the providers this heal checks: the ones whose credit snapshots and cache
# records name an artist id (each has an index on its id)
_PROVIDERS = ("deezer", "spotify", "tidal", "discogs", "jiosaavn", "itunes", "qobuz", "amazon")


def _holders_sql(provider: str) -> str:
    if provider in _COLUMN_IDS:
        return f"{_COLUMN_IDS[provider]} = ?"
    from core.library2.provider_ids import external_id_sql
    return f"{external_id_sql('external_ids', provider)} = ?"


def _holders(conn, provider: str, provider_id: str) -> List[tuple]:
    try:
        return [(int(r[0]), str(r[1] or "")) for r in conn.execute(
            f"SELECT id, name FROM lib2_artists WHERE {_holders_sql(provider)}",  # noqa: S608 - fixed map
            (str(provider_id),))]
    except Exception as exc:  # noqa: BLE001 - a provider without an index expression
        logger.debug("holders of %s:%s not read: %s", provider, provider_id, exc)
        return []


def _credited_apart(conn, provider: str, provider_id: str, holder_name: str) -> Optional[str]:
    """a provider credit list that names ``provider_id`` and, as another
    entry with its own id, the holder: the provider says they are two"""
    try:
        rows = conn.execute(
            "SELECT entity_type, entity_id, name FROM lib2_provider_credits "
            "WHERE source = ? AND source_artist_id = ? LIMIT 20",
            (provider, str(provider_id))).fetchall()
        for entity_type, entity_id, id_name in rows:
            for name, other_id in conn.execute(
                    "SELECT name, source_artist_id FROM lib2_provider_credits "
                    "WHERE entity_type = ? AND entity_id = ? AND source = ?",
                    (entity_type, entity_id, provider)):
                if other_id and str(other_id) != str(provider_id) and \
                        names_agree(name, holder_name) and not could_be(id_name, holder_name):
                    return str(id_name)
    except Exception as exc:  # noqa: BLE001 - no snapshot table, no proof
        logger.debug("credit lists for %s:%s not read: %s", provider, provider_id, exc)
    return None


def belongs_elsewhere(conn, holder_name: Any, provider: Any, provider_id: Any,
                      names: Iterable[Any] = (), *, holder_id: Optional[int] = None,
                      download_names: Iterable[Any] = ()) -> Optional[str]:
    """The name of whoever ``provider_id`` is, when there is proof it isn't
    the artist called ``holder_name``; None when it is theirs or unknown.

    ``names``: what the provider calls the id (the names the library stored
    or was told). Any of them the holder could be (spelling aside, billed
    inside a collab, a longer billing) settles it as theirs. ``download_names``:
    the names one download pairs the id with, where the wrong pairing is the
    one that agrees. Each is weighed as proof: one that is someone else is
    the download itself saying whose id it is.

    Proof is a name that is a production's group credit while the holder
    isn't one, or one of the provider's credit lists naming the two apart.
    Two library rows sharing one id is no proof (a user's "mgk" beside a
    stray "Machine Gun Kelly", a renamed "Ye"): that is the duplicate merge's
    to settle. An alias row (``canonical_artist_id``) is its group: what
    the group's other names could be counts as the holder's."""
    provider = str(provider or "").strip().lower()
    names = [str(n).strip() for n in names or () if str(n or "").strip()]
    download = [str(n).strip() for n in download_names or () if str(n or "").strip()]
    holder_name = str(holder_name or "")
    if not provider_id or not _fold(holder_name) or not (names or download):
        return None
    holder_names = [holder_name] + _alias_group_names(conn, holder_id)
    if any(could_be(n, h, conn) for n in names for h in holder_names):
        return None
    if is_ensemble_credit(holder_name):
        return None             # a cast row holding a cast id, spelled its own way
    candidates = names + [n for n in download if not could_be(n, holder_name, conn)]
    for n in candidates:
        if is_ensemble_credit(n):
            return n
    # one download pairing the id with someone else is that download's own
    # word: the same provider, at the same moment, naming the id's artist.
    # the album credit "Alan Menken" with 2912 beside the song by "Ship's
    # Chorus" (#2784)
    for n in download:
        if not could_be(n, holder_name, conn) and not any(could_be(n, h, conn) for h in holder_names):
            return n
    if conn is not None and provider and candidates:
        apart = _credited_apart(conn, provider, str(provider_id), holder_name)
        if apart and not any(could_be(apart, h, conn) for h in holder_names):
            return apart
    return None


def _alias_group_names(conn, artist_id: Optional[int]) -> List[str]:
    """the other names of an artist's alias group (``canonical_artist_id``
    either way): the same artist under another row"""
    if conn is None or artist_id is None:
        return []
    try:
        row = conn.execute("SELECT COALESCE(canonical_artist_id, id) FROM lib2_artists WHERE id=?",
                           (int(artist_id),)).fetchone()
        if row is None:
            return []
        root = int(row[0])
        return [str(r[0]) for r in conn.execute(
            "SELECT name FROM lib2_artists WHERE (id = ? OR canonical_artist_id = ?) AND id <> ?",
            (root, root, int(artist_id))) if r[0]]
    except Exception:  # noqa: BLE001 - no alias column, no group
        return []


def id_fits_name(conn, name: Any, provider: Any, provider_id: Any,
                 id_names: Iterable[Any] = ()) -> bool:
    """May ``provider_id`` be stored on (or find) the artist called ``name``?

    ``id_names`` are the names the same download pairs the id with, plus
    the library's stored names for it. Only proof keeps it off
    (``belongs_elsewhere``): a different spelling is no reason."""
    if not provider_id or not _fold(name):
        return True
    if str(provider or "").strip().lower() == "musicbrainz" and conn is not None:
        from core.library2.identity_history import is_a_releases_id
        if is_a_releases_id(conn, provider_id):
            logger.info("[Artist Id] musicbrainz id %s is a release, not %r: not kept", provider_id, str(name))
            return False
    whose = belongs_elsewhere(conn, name, provider, provider_id,
                              stored_id_names(conn, provider, provider_id),
                              download_names=id_names)
    if whose:
        logger.info("[Artist Id] %s id %s is %r, not %r: not kept",
                    provider or "provider", provider_id, whose, str(name))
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
    """Could every name an artist id goes by be one of ``credits`` (the names
    in the tag it sits beside)? ``library_names`` ({folded source name:
    library name}) counts the library's spelling of a credit as that credit:
    a tag that says "mgk" keeps Machine Gun Kelly's id (#2165). No names:
    True, nothing says otherwise."""
    pool: List[str] = []
    for credit in credits or ():
        if isinstance(credit, str) and credit.strip():
            pool.append(credit)
            pool += _segments(credit)
    names = [str(n) for n in id_names or () if str(n or "").strip()]
    if not names:
        return True
    swap = library_names or {}

    def fits(name: str) -> bool:
        spellings = [name] + ([swap[_fold(name)]] if swap.get(_fold(name)) else [])
        # "Hank Williams" is not "Hank Williams Jr.", a tribute act not the act
        return any(could_be(s, c) and distinct_markers(s) == distinct_markers(c)
                   for s in spellings for c in pool)

    for name in names:
        if fits(name):
            continue
        # a duo the provider lists as one artist ("A & B") beside a tag
        # that credits each of them
        parts = _segments(name)
        if len(parts) > 1 and all(fits(part) for part in parts):
            continue
        return False
    return True


def holder_fits_credit(conn, credit: Any, holder_name: Any) -> bool:
    """May a group credit be found as (or renamed to) this library artist? A
    cast or chorus credit is only ever a group credit, however each source
    spells it ("Chorus - Beauty And the Beast" / "The Chorus of Beauty and
    the Beast"); never a person."""
    if not is_ensemble_credit(credit) or is_ensemble_credit(holder_name):
        return True
    return could_be(credit, holder_name, conn)


# ---------------------------------------------------------------------------
# the heal
# ---------------------------------------------------------------------------

# how many provider lookups one run of the sweep may make, and how long an
# answer (or no answer) is remembered in this process
FETCH_LIMIT = 25
_ASKED_TTL = 24 * 3600.0
_asked: Dict[tuple, float] = {}
# the full pass (group credit ids, shared ids) runs at most this often from
# the sweep; the twin check every time
FULL_INTERVAL = 24 * 3600.0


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


def _ensemble_ids(conn) -> Set[tuple]:
    """``{(provider, id)}`` the library stored a production group credit's
    name for: credit snapshots and cached provider artist records. One pass
    over each, filtered on the words in SQL first."""
    words = ("%cast%", "%chorus%", "%choir%", "%coro%", "%ensemble%")
    like = " OR ".join("name LIKE ?" for _ in words)
    out: Set[tuple] = set()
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
                    out.add((provider, provider_id))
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
                             fetch_limit: int = FETCH_LIMIT, full: bool = True,
                             should_stop: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    """Take a provider id back off a library artist on proof that it is
    someone else's (``belongs_elsewhere``), never on a spelling difference.

      1. same-named twins the merge refuses over one provider's ids: each id
         checked against what the provider calls it. ``fetch_name(provider,
         id)`` asks Deezer about a deezer id the library stored no name for
         (at most ``fetch_limit`` asks a run, each remembered for a day).
      2. ``full`` only: every id the library knows as a production's group
         credit, on whichever artist holds it.
    Two rows sharing one id are left to the duplicate merge: that is no
    proof either way.

    Everything is read first; the strips are written at the end in one go,
    so the write lock is never held through the reads. A track the stripped
    id had filed under the artist, whose own provider credits name the id's
    artist and not them, goes back to that artist and its file is queued for
    a findings-only Re-tag and Reorganize. ``should_stop`` is polled between
    steps; a stopped run writes nothing. Returns ``{"stripped",
    "artist_ids", "tracks", "files", "tracks_left", "stopped"}``; the caller
    commits, and the next duplicate merge folds the twins."""
    stats: Dict[str, Any] = {"stripped": 0, "artist_ids": [], "tracks": 0, "files": 0,
                             "tracks_left": 0, "albums": 0, "stopped": False}
    fetched = {"n": 0}
    memo: Dict[tuple, List[str]] = {}
    pending: Dict[tuple, tuple] = {}

    def stop() -> bool:
        if should_stop is not None and should_stop():
            stats["stopped"] = True
            return True
        return False

    def names_for(provider: str, provider_id: str, *, ask: bool) -> List[str]:
        key = (provider, provider_id)
        if key not in memo:
            memo[key] = stored_id_names(conn, provider, provider_id)
        if (not memo[key] and ask and fetch_name is not None and provider == "deezer"
                and fetched["n"] < fetch_limit
                and time.monotonic() - _asked.get(key, -_ASKED_TTL) >= _ASKED_TTL):
            fetched["n"] += 1
            _asked[key] = time.monotonic()
            try:
                got = fetch_name(provider, provider_id)
            except Exception as exc:  # noqa: BLE001 - an unanswered ask proves nothing
                logger.debug("provider name for %s:%s not fetched: %s", provider, provider_id, exc)
                got = None
            memo[key] = [str(got).strip()] if got and str(got).strip() else []
        return memo[key]

    def judge(holder_id: int, holder_name: str, provider: str, provider_id: str, *, ask: bool) -> None:
        if (holder_id, provider) in pending:
            return
        whose = belongs_elsewhere(conn, holder_name, provider, provider_id,
                                  names_for(provider, provider_id, ask=ask), holder_id=holder_id)
        if whose:
            pending[(holder_id, provider)] = (holder_name, provider_id, whose)

    # 1. same-named twins the merge refuses over one provider's ids
    for rows in _twin_groups(conn):
        held = {int(r[0]): (str(r[1] or ""), _row_ids(r[2], r[3], r[4])) for r in rows}
        for provider in _PROVIDERS:
            values = {aid: ids[provider] for aid, (_n, ids) in held.items() if ids.get(provider)}
            if len(set(values.values())) < 2:
                continue
            for aid, provider_id in values.items():
                judge(aid, held[aid][0], provider, provider_id, ask=True)
    if stop():
        return stats

    if full:
        # 2. a group credit's id, wherever it is held
        for provider, provider_id in _ensemble_ids(conn):
            for holder_id, holder_name in _holders(conn, provider, provider_id):
                judge(holder_id, holder_name, provider, provider_id, ask=False)
        if stop():
            return stats

    # every read done: the writes. each strip and its relink are one unit,
    # so a failure can't leave an id gone with its tracks still misfiled
    moved: List[int] = []
    for (holder_id, provider), (holder_name, provider_id, whose) in pending.items():
        if _locked(conn, holder_id):
            continue
        try:
            with one_change(conn):
                _strip_id(conn, holder_id, provider)
                got, left, albums = [], 0, 0
                if is_ensemble_credit(whose):
                    # only a group credit's id says whose the tracks are; two rows
                    # sharing an id say nothing about any one track
                    got, left = _relink_tracks(conn, holder_id, holder_name, provider, provider_id, whose)
                    albums = _relink_albums(conn, holder_id, holder_name, provider, provider_id, whose)
        except Exception as exc:  # noqa: BLE001 - this one stays as it was, the rest go on
            if is_lock_error(exc):
                raise   # nothing is wrong with this one: the whole check goes again
            logger.warning("[Artist Id] %s id %s on #%s left as it was: %s",
                           provider, provider_id, holder_id, exc)
            continue
        stats["stripped"] += 1
        if holder_id not in stats["artist_ids"]:
            stats["artist_ids"].append(holder_id)
        stats["albums"] = stats.get("albums", 0) + albums
        stats["tracks_left"] += left
        moved += got
        logger.info("[Artist Id] took %s id %s off %r (#%s): it is %r", provider, provider_id,
                    holder_name, holder_id, whose)
    stats["tracks"] = len(moved)
    if moved:
        from core.library2.various_artists_guard import queue_findings_followup
        stats["files"] = queue_findings_followup(conn, moved, reason="misnamed_artist_id")
    if full:
        _mark_full_pass(conn)
    if stats["stripped"]:
        logger.info("[Artist Id] took %d provider ids off artists they aren't; %d tracks back "
                    "to their own artist, %d left as they are", stats["stripped"],
                    stats["tracks"], stats["tracks_left"])
    return stats


def _relink_tracks(conn, holder_id: int, holder_name: str, provider: str, provider_id: str,
                   whose: str) -> tuple:
    """the tracks filed under ``holder_id`` whose own provider credit list
    names the stripped id's artist and not the holder: back to that artist.
    ``(moved track ids, tracks of the holder left as they are)``"""
    from core.library2 import locks
    from core.library2.various_artists_guard import _artist_for
    moved: List[int] = []
    try:
        tracks = [int(r[0]) for r in conn.execute(
            "SELECT track_id FROM lib2_track_artists WHERE artist_id = ? AND role = 'primary'",
            (int(holder_id),))]
    except Exception:  # noqa: BLE001
        return [], 0
    left = 0
    for track_id in tracks:
        try:
            credits = conn.execute(
                "SELECT name, source_artist_id FROM lib2_provider_credits "
                "WHERE entity_type = 'track' AND entity_id = ? AND source = ?",
                (track_id, provider)).fetchall()
        except Exception:  # noqa: BLE001
            credits = []
        names_id = any(str(pid or "") == str(provider_id) for _n, pid in credits)
        names_holder = any(could_be(n, holder_name, conn) for n, _pid in credits)
        if not names_id or names_holder or \
                locks.blocks_track(track_id, "metadata", "Artist id name check", conn=conn):
            left += 1
            continue
        own = _own_credit(conn, track_id, credits, provider_id, holder_name) or whose
        target = _artist_for(conn, own, {int(holder_id)})
        if conn.execute("SELECT 1 FROM lib2_track_artists WHERE track_id=? AND artist_id=?",
                        (track_id, target)).fetchone():
            conn.execute("DELETE FROM lib2_track_artists WHERE track_id=? AND artist_id=?",
                         (track_id, holder_id))
            conn.execute("UPDATE lib2_track_artists SET role='primary' WHERE track_id=? AND artist_id=?",
                         (track_id, target))
        else:
            conn.execute("UPDATE lib2_track_artists SET artist_id=? WHERE track_id=? AND artist_id=?",
                         (target, track_id, holder_id))
        moved.append(track_id)
        logger.info("[Artist Id] track %s was filed under %r by %r's id; back to %r",
                    track_id, holder_name, whose, own)
    return moved, left


def _own_credit(conn, track_id: int, credits: List[tuple], provider_id: str,
                holder_name: str) -> Optional[str]:
    """the artist a track is by: its own track artist, else the first person
    its provider credit list names (a cast's song sung by Donny Osmond is
    his), else None for the group credit itself"""
    try:
        row = conn.execute("SELECT track_artist FROM lib2_tracks WHERE id=?", (int(track_id),)).fetchone()
    except Exception:  # noqa: BLE001 - no track_artist column
        row = None
    credit = str(row[0] or "").strip() if row else ""
    if credit and not could_be(credit, holder_name, conn) and not is_ensemble_credit(credit):
        return credit
    for name, pid in credits:
        if str(pid or "") != str(provider_id) and name and not is_ensemble_credit(name) \
                and not could_be(name, holder_name, conn):
            return str(name)
    return None


def _relink_albums(conn, holder_id: int, holder_name: str, provider: str, provider_id: str,
                   whose: str) -> int:
    """albums filed under ``holder_id`` whose own provider credit list names
    the stripped id's group credit and not the holder: filed under it"""
    from core.library2 import locks
    from core.library2.various_artists_guard import _artist_for
    count = 0
    try:
        albums = [int(r[0]) for r in conn.execute(
            "SELECT id FROM lib2_albums WHERE primary_artist_id = ?", (int(holder_id),))]
    except Exception:  # noqa: BLE001
        return 0
    for album_id in albums:
        credits = conn.execute(
            "SELECT name, source_artist_id FROM lib2_provider_credits "
            "WHERE entity_type = 'album' AND entity_id = ? AND source = ?",
            (album_id, provider)).fetchall()
        if not any(str(pid or "") == str(provider_id) for _n, pid in credits) or \
                any(could_be(n, holder_name, conn) for n, _pid in credits) or \
                locks.blocks("album", album_id, "metadata", "Artist id name check", conn=conn):
            continue
        target = _artist_for(conn, whose, {int(holder_id)})
        conn.execute("UPDATE lib2_albums SET primary_artist_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                     (target, album_id))
        try:
            conn.execute("UPDATE lib2_album_artists SET artist_id=? WHERE album_id=? AND artist_id=? "
                         "AND NOT EXISTS (SELECT 1 FROM lib2_album_artists WHERE album_id=? AND artist_id=?)",
                         (target, album_id, holder_id, album_id, target))
        except Exception:  # noqa: BLE001,S110 - no album credit junction
            pass
        count += 1
        logger.info("[Artist Id] album %s was filed under %r by %r's id; back to %r",
                    album_id, holder_name, whose, whose)
    return count


_FULL_MARK = "misnamed_artist_ids_full_pass"


def _mark_full_pass(conn) -> None:
    """when the full pass last ran, kept in the database so a restart's
    startup pass and the sweep don't both run it"""
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS lib2_upgrade_repairs "
                     "(name TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
        conn.execute("INSERT OR REPLACE INTO lib2_upgrade_repairs(name, applied_at) "
                     "VALUES(?, CURRENT_TIMESTAMP)", (_FULL_MARK,))
    except Exception as exc:  # noqa: BLE001 - the next sweep just runs it again
        logger.debug("full pass time not kept: %s", exc)


def _full_pass_due(conn) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM lib2_upgrade_repairs WHERE name=? AND applied_at > datetime('now', ?)",
            (_FULL_MARK, f"-{int(FULL_INTERVAL)} seconds")).fetchone()
        return row is None
    except Exception:  # noqa: BLE001 - no table yet: never ran
        return True


def sweep_heal(conn, *, fetch_name=None, should_stop=None) -> Dict[str, Any]:
    """the library sweep's run: the twin check every time, the full pass at
    most once a day per database (the time is kept in the database)"""
    return heal_misnamed_artist_ids(conn, fetch_name=fetch_name, full=_full_pass_due(conn),
                                    should_stop=should_stop)


# ---------------------------------------------------------------------------
# the Provider ID Check repair job (#2786): findings a person decides
# ---------------------------------------------------------------------------

def provider_id_findings(conn, *, fetch_name: Optional[Callable[[str, str], Optional[str]]] = None,
                         fetch_limit: int = 50,
                         should_stop: Optional[Callable[[], bool]] = None,
                         artist_ids: Optional[Iterable[int]] = None) -> List[Dict[str, Any]]:
    """Every stored artist id the provider calls by a name the artist could
    not be (spelling, an alias, its alias group, a collab or longer billing
    all count as theirs). The provider's name comes from what the library
    stored with the id; ``fetch_name`` asks Deezer about a deezer id with
    none (at most ``fetch_limit`` asks, each remembered for a day, and the
    answer kept in the metadata cache by the client).

    Unlike the heal this is for a person to judge, so a plain mismatch is a
    finding ("Alan Menken"'s 2912 on "Ship's Chorus"); ``proof`` says when
    the library can prove it too. A renamed artist or a library spelling
    ("mgk") is dismissed as theirs. Nothing is changed here."""
    out: List[Dict[str, Any]] = []
    asked = {"n": 0}
    sql = ("SELECT id, name, spotify_id, musicbrainz_id, external_ids FROM lib2_artists "
           "WHERE (spotify_id IS NOT NULL AND spotify_id <> '') "
           "OR (external_ids IS NOT NULL AND external_ids NOT IN ('', '{}'))")
    params: List[Any] = []
    if artist_ids is not None:
        wanted = sorted({int(i) for i in artist_ids})
        if not wanted:
            return out
        sql = ("SELECT id, name, spotify_id, musicbrainz_id, external_ids FROM lib2_artists "
               f"WHERE id IN ({','.join('?' for _ in wanted)})")  # noqa: S608 - placeholders only
        params = wanted
    for artist_id, name, spotify_id, mbid, external in conn.execute(sql, params).fetchall():
        if should_stop is not None and should_stop():
            break
        name = str(name or "")
        if not _fold(name):
            continue
        group = [name] + _alias_group_names(conn, int(artist_id))
        for provider, provider_id in _row_ids(spotify_id, mbid, external).items():
            names = stored_id_names(conn, provider, provider_id)
            key = (provider, provider_id)
            if (not names and fetch_name is not None and provider == "deezer"
                    and asked["n"] < fetch_limit
                    and time.monotonic() - _asked.get(key, -_ASKED_TTL) >= _ASKED_TTL):
                asked["n"] += 1
                _asked[key] = time.monotonic()
                try:
                    got = fetch_name(provider, provider_id)
                except Exception as exc:  # noqa: BLE001 - unanswered: nothing to say
                    logger.debug("provider name for %s:%s not fetched: %s", provider, provider_id, exc)
                    got = None
                names = [str(got).strip()] if got and str(got).strip() else []
            if not names or any(could_be(n, h, conn) for n in names for h in group):
                continue
            proof = belongs_elsewhere(conn, name, provider, provider_id, names,
                                      holder_id=int(artist_id))
            other = None
            try:
                key_name = _fold(names[0])
                row = conn.execute(
                    "SELECT id, name FROM lib2_artists WHERE name_key = ? AND id <> ? "
                    "AND canonical_artist_id IS NULL ORDER BY id LIMIT 1",
                    (key_name, int(artist_id))).fetchone()
                other = (int(row[0]), str(row[1])) if row else None
            except Exception:  # noqa: BLE001
                other = None
            out.append({"artist_id": int(artist_id), "artist_name": name, "provider": provider,
                        "provider_id": provider_id, "provider_name": names[0],
                        "proof": proof, "other_artist_id": other[0] if other else None,
                        "other_artist_name": other[1] if other else None})
    return out


def remove_provider_id(conn, artist_id: int, provider: str, provider_id: str, *,
                       move_to: Optional[int] = None, actor: str = "repair:provider_id_check") -> Dict[str, Any]:
    """The fix a person applies: take ``provider_id`` off the artist (the
    same clear as Unmatch, recorded in the id history, and the artist looked
    up again by name), and give it to ``move_to`` when that artist holds no
    id from this provider. Only while the artist still holds that id."""
    from core.library2.match_status import set_library_v2_match
    row = conn.execute("SELECT spotify_id, musicbrainz_id, external_ids FROM lib2_artists WHERE id=?",
                       (int(artist_id),)).fetchone()
    if row is None:
        raise LookupError("The artist no longer exists")
    if _row_ids(row[0], row[1], row[2]).get(provider) != str(provider_id):
        raise LookupError("The artist no longer holds that id")
    set_library_v2_match(conn, "artist", int(artist_id), provider, None, actor=actor, ask_again=True)
    moved = None
    if move_to:
        other = conn.execute("SELECT spotify_id, musicbrainz_id, external_ids FROM lib2_artists WHERE id=?",
                             (int(move_to),)).fetchone()
        if other is not None and not _row_ids(other[0], other[1], other[2]).get(provider):
            set_library_v2_match(conn, "artist", int(move_to), provider, str(provider_id),
                                 actor=actor, steal=True)
            moved = int(move_to)
    return {"removed": True, "moved_to": moved}


def deezer_artist_name(provider: str, provider_id: str) -> Optional[str]:
    """The provider's name for an artist id, for the sweep's lazy check.
    Deezer only: its public api needs no account, and its client keeps the
    answer in the metadata cache, where the next sweep reads it without
    asking. None for every other provider, or when it can't be read."""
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


__all__ = ["FETCH_LIMIT", "belongs_elsewhere", "could_be", "deezer_artist_name", "distinct_markers", "download_id_names",
           "heal_misnamed_artist_ids", "holder_fits_credit", "id_fits_name", "id_names_fit_credits",
           "is_ensemble_credit", "names_agree", "provider_id_findings", "remove_provider_id",
           "stored_id_names", "sweep_heal"]
