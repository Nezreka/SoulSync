"""the 'first listed artist' rule for collab album artists.

a source can name a collab as one string ("grandson & K.Flay") while its
artist list holds only the primary ("grandson"). the old rule only split
when the list had 2+ entries, so that single landed in a combined folder
(discord, SeadogsBooty). the list's one name counts when the combined
string starts with it and a separator follows, so "Simon & Garfunkel"
listed as itself stays whole.
"""

from __future__ import annotations

import re

from utils.logging_config import get_logger

logger = get_logger("imports.collab_artist")

_SEPARATOR_RE = re.compile(
    r"^\s*(?:,|&|\+|/|;|×|x\s|and\s|with\s|vs\.?\s|feat\.?\s|ft\.?\s|featuring\s)",
    re.IGNORECASE,
)


def _name(entry) -> str:
    if isinstance(entry, dict):
        return str(entry.get("name") or "").strip()
    return str(entry or "").strip()


def listed_primary_of(combined: str, listed) -> str:
    """the listed name when ``combined`` is that name plus more artists, else ''."""
    combined = (combined or "").strip()
    name = _name(listed)
    if not combined or not name or len(combined) <= len(name):
        return ""
    if not combined.casefold().startswith(name.casefold()):
        return ""
    rest = combined[len(name):]
    if not _SEPARATOR_RE.match(rest):
        return ""
    return name


def first_listed_artist(album_artist: str, artists_list) -> str:
    """the album artist under 'first listed': the list's first entry when it
    names several, or its one entry when the album artist is that entry plus
    collaborators. '' when the list can't tell (the caller keeps what it had)."""
    if not artists_list:
        return ""
    if len(artists_list) > 1:
        return _name(artists_list[0])
    return listed_primary_of(album_artist, artists_list[0])


def credit_segments(name: str) -> list:
    """each artist a credit string could name, in order: split at every
    separator except a slash inside a word ("AC/DC" stays one). For reading
    a credit, not for deciding it (split_credit_primary does that)."""
    from core.matching.artist_credit import tokens

    names, seps = tokens(name)
    out = names[:1]
    for (kind, raw), piece in zip(seps, names[1:], strict=True):
        if kind == "slash":
            out[-1] = out[-1] + raw + piece
        else:
            out.append(piece)
    return out


def split_credit_primary(album_artist: str, known_names=(), library_has=None,
                         library_knows=None, library_names=None) -> str:
    """the first artist of a credit the source gave as one string, '' when
    it can't tell the string is a list.

    "Creed, 3 Doors Down & Finger Eleven" came with no artist list at all,
    so the list rules above had nothing to split and the release got its
    own combined folder (#2028). The answer comes from the one credit kernel
    (core/matching/artist_credit.decide_credit): a ";" or " / " proves a
    list; a name this download vouches for (the track's artist, the watched
    artist) standing in the credit splits it around that name, so
    "Axwell & Sebastian Ingrosso, X" keeps the duo; two parts the library
    holds as artists make a list.

    The kernel's two library questions stay apart: ``library_knows(name)``
    is "is this whole name one act" (a provider identified it, or the user
    keeps it whole), ``library_has(name)`` is "is this part an artist" (one
    with a release of its own on disk; an id alone answers neither). A
    row named after the whole credit answers the second, never the first:
    3.6.8 made such rows out of credit lines (#2240), so "12th Planet,
    BARELY ALIVE & PhaseOne" next to "12th Planet" and "PhaseOne" is a
    list, while an identified "Above & Beyond" next to ghost "Above" and
    "Beyond" rows stays whole (#2131).
    """
    from core.matching.artist_credit import decide_credit, name_key

    combined = str(album_artist or "").strip()
    whole = name_key(combined)
    # a name equal to the whole credit says nothing about splitting it: an
    # album list naming "Creed, 3 Doors Down & Finger Eleven" as one entry is
    # the very case of #2028. A band stays whole because only a sure
    # separator cuts without evidence ("MAN WITH A MISSION", "Bear vs. Shark")
    known = [n for n in (_name(e) for e in known_names or ()) if n and name_key(n) != whole]

    def is_act(name):
        return _safe_lookup(library_knows, name)

    def is_artist(name):
        # an artist with a release of its own on disk; an id alone proves
        # no part (a match by name gave old split leftovers ids)
        return library_has is not None and _safe_lookup(library_has, name)

    decision = decide_credit(combined, known=known,
                             is_act=is_act if library_knows is not None else None,
                             is_artist=is_artist if library_has is not None else None,
                             is_named=library_names, min_runs=2)
    return decision.primary if decision.split else ""


def _safe_lookup(lookup, name) -> bool:
    try:
        return bool(lookup(name))
    except Exception as exc:  # noqa: BLE001 - naming never fails over a lookup
        logger.debug("artist lookup failed for %r: %s", name, exc)
        return False


def library_has_artist(name: str, conn=None) -> bool:
    """does the library hold an artist by this name: one with a release of
    its own on disk (``owned_sql('release_artist')``, the rule the Artists
    list and the ghost heal use), in any profile's library: who an artist is
    does not depend on who asks. Nothing a fetch or a match can make counts:
    not a row that only exists as a credit, not an id on it (old splits left
    rows like "Penny" and "Sparrow", a match by name gave some ids), not a
    catalogue fetched for it. False on any doubt."""
    name = str(name or "").strip()
    if not name:
        return False
    own = conn is None
    try:
        if own:
            from database.music_database import get_database
            conn = get_database()._get_connection()
        from core.library2.sql_util import ANY_OWNER, owned_sql
        # LOWER(name) has its own index; the lowering goes on the value side
        row = conn.execute(
            "SELECT 1 FROM lib2_artists a WHERE LOWER(a.name) = LOWER(?) "
            f"AND {owned_sql('release_artist', 'a', scope=ANY_OWNER)} LIMIT 1",
            (name,)).fetchone()
        return row is not None
    except Exception:  # noqa: BLE001 - naming never fails over a lookup
        return False
    finally:
        if own and conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: S110 - cleanup only
                pass


def library_has_name(name: str, conn=None) -> bool:
    """does the library hold any artist row by this name (a guest, a credit
    line's part): the kernel's ``is_named``, proof for a part only where
    commas alone bound it ("Eminem, Ed Sheeran" with Ed Sheeran a guest).
    False on any doubt."""
    name = str(name or "").strip()
    if not name:
        return False
    own = conn is None
    try:
        if own:
            from database.music_database import get_database
            conn = get_database()._get_connection()
        # LOWER(name) has its own index; the lowering goes on the value side
        return conn.execute("SELECT 1 FROM lib2_artists WHERE LOWER(name) = LOWER(?) LIMIT 1",
                            (name,)).fetchone() is not None
    except Exception:  # noqa: BLE001 - naming never fails over a lookup
        return False
    finally:
        if own and conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: S110 - cleanup only
                pass


# the keep-whole names (#2150) live in the credit kernel; re-exported here
# for the callers and tests that import them from this module
from core.matching.artist_credit import (  # noqa: E402,F401
    KEPT_WHOLE_SETTING,
    KEPT_WHOLE_SETTINGS_KEY,
    kept_whole_artist_names,
    kept_whole_keys,
    parse_kept_whole_names,
    remember_kept_whole_names,
)


def credit_lead_artist(credit: str, known_names=(), library_has=None,
                       library_knows=None, library_names=None) -> str:
    """the first artist of a credit line given as one name, when it is
    provably a list (#2240). the library files a release under an artist,
    never under a whole credit: "12th Planet, BARELY ALIVE & PhaseOne" made
    an artist of its own. '' when it stays one name: a name the user keeps
    whole (#2150), one a provider identified, or nothing proves its parts
    are artists ("Earth, Wind & Fire"). the folder's first-listed rule
    (collab_primary) for a credit that comes without artist lists."""
    return collab_primary(str(credit or "").strip(), known_names=known_names,
                          library_has=library_has, library_knows=library_knows,
                          library_names=library_names)


def library_has_identified_artist(name: str, conn=None) -> bool:
    """does the library hold an artist by exactly this name that a provider
    identified, or one the user said is one artist. False on any doubt."""
    name = str(name or "").strip()
    if not name:
        return False
    from core.matching.artist_credit import name_key
    if name_key(name) in kept_whole_keys():
        return True
    own = conn is None
    try:
        if own:
            from database.music_database import get_database
            conn = get_database()._get_connection()
        row = conn.execute(
            "SELECT 1 FROM lib2_artists WHERE LOWER(name) = LOWER(?) "
            "AND (COALESCE(spotify_id,'') <> '' OR COALESCE(musicbrainz_id,'') <> '' "
            "OR COALESCE(external_ids,'{}') NOT IN ('','{}')) LIMIT 1", (name,)).fetchone()
        return row is not None
    except Exception:  # noqa: BLE001 - naming never fails over a lookup
        return False
    finally:
        if own and conn is not None:
            try:
                conn.close()
            except Exception as exc:  # noqa: BLE001 - cleanup only
                logger.debug("library lookup close failed: %s", exc)


def _has_sure_separator(name) -> bool:
    """a guest marker, ";" or a spaced "|" or "/" in the name: never part of
    an act's name, whatever row the library holds by it (the kernel's
    ``sure_parts``)"""
    from core.matching.artist_credit import sure_parts
    return len(sure_parts(name)) > 1


def collab_primary(album_artist: str, album_artists=None, track_artists=None,
                   known_names=(), library_has=None, library_knows=None,
                   library_names=None) -> str:
    """the album artist under 'first listed', '' when it stays as it is.

    one rule for the folder ($albumartist, both template builders) and the
    album artist tag, so a release never files under one name and tags
    under another.

    ``library_knows(name)``: the library holds an identified artist by that
    exact name. such a name is one artist whatever its words are: a track
    credited to "Above" (or a library holding "Above" and "Beyond") never
    turns "Above & Beyond" into a list (#2131). a sure separator (feat.,
    x, ";", a spaced "|" or "/") still reads as one, those are never part of
    an act's name."""
    primary = first_listed_artist(album_artist, album_artists)
    if primary:
        return primary
    if (library_knows is not None and not _has_sure_separator(album_artist)
            and _safe_lookup(library_knows, album_artist)):
        return ""
    if not primary and track_artists:
        primary = listed_primary_of(album_artist, track_artists[0])
    if not primary:
        names = list(known_names or ())
        names.extend(album_artists or ())
        names.extend(track_artists or ())
        primary = split_credit_primary(album_artist, names, library_has, library_knows,
                                       library_names)
    return primary


def album_lead_artist(album_ctx, download_artist: str) -> str:
    """the album's first credited artist, when the download was for one of
    its other credited artists. '' otherwise (the caller keeps its artist).

    a split single "3OH!3 versus Innerpartysystem" has side B by
    Innerpartysystem. downloading it for them filed the album under them
    while the folder went under 3OH!3, so one release became two albums
    (#2003). the library row follows the folder: the release's lead.
    """
    if not isinstance(album_ctx, dict):
        return ""
    artists = album_ctx.get("artists")
    if not isinstance(artists, list) or len(artists) < 2:
        return ""
    names = [_name(entry) for entry in artists]
    lead = names[0]
    wanted = (download_artist or "").strip().casefold()
    if not lead or not wanted or lead.casefold() == wanted:
        return ""
    if wanted not in {name.casefold() for name in names[1:]}:
        return ""
    return lead
