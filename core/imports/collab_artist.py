"""the 'first listed artist' rule for collab album artists: the import's
names for the credit kernel's answer (``core.matching.artist_credit.
release_lead``, where the chain lives) and the library's lookups.

a source can name a collab as one string ("grandson & K.Flay") while its
artist list holds only the primary ("grandson"). the old rule only split
when the list had 2+ entries, so that single landed in a combined folder
(discord, SeadogsBooty). the list's one name counts when the combined
string starts with it and a separator follows, so "Simon & Garfunkel"
listed as itself stays whole.
"""

from __future__ import annotations

# the library's three lookups live with the name lookup (one meaning of
# "act", "artist" and "name" for every caller), the keep-whole names (#2150)
# in the credit kernel; both re-exported here for the callers and tests that
# import them from this module
from core.library2.artist_lookup import (  # noqa: F401
    credit_knowledge,
    library_has_artist,
    library_has_identified_artist,
    library_has_name,
)
from core.matching.artist_credit import (  # noqa: F401
    KEPT_WHOLE_SETTING,
    KEPT_WHOLE_SETTINGS_KEY,
    kept_whole_artist_names,
    kept_whole_keys,
    parse_kept_whole_names,
    remember_kept_whole_names,
)


def _name(entry) -> str:
    if isinstance(entry, dict):
        return str(entry.get("name") or "").strip()
    return str(entry or "").strip()


def listed_primary_of(combined: str, listed) -> str:
    """the listed name when ``combined`` is that name plus more artists, else ''
    (the credit kernel's ``leads_with``)."""
    from core.matching.artist_credit import leads_with
    return leads_with(combined, listed)


def first_listed_artist(album_artist: str, artists_list) -> str:
    """the album artist under 'first listed': the list's first entry when it
    names several, or its one entry when the album artist is that entry plus
    collaborators. '' when the list can't tell (the caller keeps what it had).
    ``release_lead``'s list steps."""
    if not artists_list:
        return ""
    if len(artists_list) > 1:
        return _name(artists_list[0])
    return listed_primary_of(album_artist, artists_list[0])


def credit_segments(name: str) -> list:
    """each artist a credit string could name, in order: split at every
    separator except a slash inside a word ("AC/DC" stays one). For reading
    a credit, not for deciding it (the kernel's ``release_lead`` does that)."""
    from core.matching.artist_credit import tokens

    names, seps = tokens(name)
    out = names[:1]
    for (kind, raw), piece in zip(seps, names[1:], strict=True):
        if kind == "slash":
            out[-1] = out[-1] + raw + piece
        else:
            out.append(piece)
    return out


def split_credit_primary(album_artist: str, known_names=(), is_artist=None,
                         is_act=None, is_named=None) -> str:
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

    The kernel's two library questions stay apart: ``is_act(name)``
    is "is this whole name one act" (a provider identified it, or the user
    keeps it whole), ``is_artist(name)`` is "is this part an artist" (one
    with a release of its own on disk; an id alone answers neither). A
    row named after the whole credit answers the second, never the first:
    3.6.8 made such rows out of credit lines (#2240), so "12th Planet,
    BARELY ALIVE & PhaseOne" next to "12th Planet" and "PhaseOne" is a
    list, while an identified "Above & Beyond" next to ghost "Above" and
    "Beyond" rows stays whole (#2131).
    """
    from core.matching.artist_credit import list_lead
    decision = list_lead(album_artist, known=known_names, is_act=is_act,
                         is_artist=is_artist, is_named=is_named)
    return decision.primary if decision.split else ""


def credit_lead_artist(credit: str, known_names=(), is_artist=None,
                       is_act=None, is_named=None) -> str:
    """the first artist of a credit line given as one name, when it is
    provably a list (#2240). the library files a release under an artist,
    never under a whole credit: "12th Planet, BARELY ALIVE & PhaseOne" made
    an artist of its own. '' when it stays one name: a name the user keeps
    whole (#2150), one a provider identified, or nothing proves its parts
    are artists ("Earth, Wind & Fire"). the folder's first-listed rule
    (collab_primary) for a credit that comes without artist lists."""
    return collab_primary(str(credit or "").strip(), known_names=known_names,
                          is_artist=is_artist, is_act=is_act, is_named=is_named)


def collab_primary(album_artist: str, album_artists=None, track_artists=None,
                   known_names=(), is_artist=None, is_act=None,
                   is_named=None) -> str:
    """the album artist under 'first listed', '' when it stays as it is.

    one rule for the folder ($albumartist, both template builders) and the
    album artist tag, so a release never files under one name and tags
    under another.

    ``is_act(name)``: the library holds an identified artist by that
    exact name. such a name is one artist whatever its words are: a track
    credited to "Above" (or a library holding "Above" and "Beyond") never
    turns "Above & Beyond" into a list (#2131). a sure separator (feat.,
    x, ";", a spaced "|" or "/") still reads as one, those are never part of
    an act's name."""
    from core.matching.artist_credit import LISTED, release_lead
    decision = release_lead(album_artist, album_list=album_artists, track_list=track_artists,
                            known=known_names, is_act=is_act, is_artist=is_artist,
                            is_named=is_named)
    return decision.primary if decision.split or decision.via in LISTED else ""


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
