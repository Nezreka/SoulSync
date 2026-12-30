"""Which page of a source is the library's artist?

A name says little. Deezer has a dozen artists called "Justice", and for many a
famous one a second page of the same name with nothing on it. The first hit of
the search was taken, or whichever page the last matched song named, and the
picture, the genres and the discography came from there.

A page is the artist's because of the releases that speak for it:

- the library's own songs name it. a song whose match is the recording on disk
  (``whose.its_recording``) is credited to an artist by id, so each release of
  ours with such a song speaks for that page,
- a release known of the artist is on it: one the library has, or one that
  another source lists for them, where that source's page is theirs beyond
  doubt. two namesakes nobody confirmed would only confirm each other.

The page with the most of them is the artist's (``which_page``). When as much
speaks for one as for another none is guessed. Where nothing speaks for any page
a name has to do: the only page of that name is taken, as long as it has
something of what the library has. An id that is left empty is asked for again,
one that is there stays until something speaks against it. A page somebody chose
by hand is never doubted.

Nobody is asked anything here, ``artist_page_search`` does that.

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional, Set, Tuple

from core.library2.musicbrainz_identity import LISTED, NAME
from core.library2.whose import answers, cached, cached_answer, held_song, its_recording
from utils.logging_config import get_logger

logger = get_logger("library2.whose_artist")

#: so many releases make another source's page the artist's beyond doubt, when
#: no song of ours names it
SURE = 2
#: a page with none of so many releases on disk is somebody else's, or with
#: none of so many another source lists. sources list different remixes and
#: singles, so that takes more. measured on pages the songs prove: 0 of 102 had
#: none of three on disk, 0 of 363 none of ten listed (2 of 477 with two)
AGAINST, LISTED_AGAINST = 3, 10
#: the sources that list an artist's releases, the quickest to ask first
CAN_LIST = ("deezer", "spotify", "musicbrainz", "itunes", "qobuz", "discogs")

LIB2_ARTIST_PAGES_DDL = """
CREATE TABLE IF NOT EXISTS lib2_artist_pages (
    artist_id INTEGER NOT NULL,
    service TEXT NOT NULL,
    page_id TEXT NOT NULL,                            -- the artist's id there
    releases INTEGER NOT NULL,                        -- how many releases spoke for it
    named INTEGER NOT NULL,                           -- on how many our songs name it
    size INTEGER,                                     -- how many are on it, NULL: the source can't say
    weighed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (artist_id, service, page_id)
) WITHOUT ROWID
"""


class Page(NamedTuple):
    """an artist's page at a source"""
    id: str
    #: how it answers to the artist's name (``musicbrainz_identity``)
    called: str = NAME
    #: the titles of the releases on it, None when nobody looked
    titles: Optional[FrozenSet[str]] = None
    #: False when the source gave only some of them
    whole: bool = True


class HeldArtist(NamedTuple):
    """what the library knows of an artist, and what of it bears on one source"""
    id: int
    name: str
    service: str
    #: the page it is matched to, and whether somebody chose it
    stored: str
    by_hand: bool
    #: page -> the releases of ours with a song that names it
    named: Mapping[str, FrozenSet[str]]
    #: the titles of the artist's own releases on disk
    own: FrozenSet[str]
    #: those and what other sources list: what their page has to have
    theirs: FrozenSet[str]
    #: those and the ones they are a guest on: what a page of theirs can have
    known: FrozenSet[str]
    #: page -> on how many releases our songs named it when it was weighed
    weighed: Mapping[str, int]
    #: source -> their page there, for the ones where it is beyond doubt and
    #: that can list what is on it
    proven: Mapping[str, str]


def ensure_artist_pages_schema(cursor: Any) -> None:
    cursor.execute(LIB2_ARTIST_PAGES_DDL)
    cursor.execute("CREATE TRIGGER IF NOT EXISTS trg_lib2_artist_pages_gone AFTER DELETE ON lib2_artists"
                   " BEGIN DELETE FROM lib2_artist_pages WHERE artist_id = OLD.id; END")


# ── what the library knows ───────────────────────────────────────────────────

def _credited(conn: Any, track_id: int, service: str, claim: Mapping[str, Any]) -> List[Tuple[str, str]]:
    """(name, page) of whom a source credits its match for a song to"""
    said = [(one.get("name"), one.get("id")) for one in claim.get("artists") or () if isinstance(one, Mapping)]
    if not said:
        said = [tuple(row) for row in conn.execute(
            "SELECT name, source_artist_id FROM lib2_provider_credits"
            " WHERE entity_type='track' AND entity_id=? AND source=?", (track_id, service))]
    if not said:
        said = [(one["name"], one["id"]) for one in cached_answer(
            conn, service, str(claim.get("provider_entity_id") or "")).get("artists") or ()]
    return [(str(name), str(page)) for name, page in said if name and page]


def songs_name(conn: Any, artist_id: int, name: str) -> Dict[str, Dict[str, Set[str]]]:
    """service -> page -> the releases of ours on which a song names it. only a
    match that is the recording on disk is heard, and only an artist of the
    name: the others on the song are its guests"""
    from core.library2.artist_id_names import names_agree
    from core.library2.worker_support import stored_provider_ids
    from core.worker_utils import normalize_release_title
    said: Dict[str, Dict[str, Set[str]]] = {}
    ours: Dict[str, bool] = {}
    for track_id, album in conn.execute(
            "SELECT t.id, al.title FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id"
            " WHERE t.id IN (SELECT track_id FROM lib2_track_artists WHERE artist_id=?"
            "                UNION SELECT t2.id FROM lib2_tracks t2 JOIN lib2_albums a2 ON a2.id=t2.album_id"
            "                       WHERE a2.primary_artist_id=?)"
            "   AND EXISTS(SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id"
            "               AND COALESCE(f.file_state,'active')='active')", (artist_id, artist_id)).fetchall():
        held, stored = held_song(conn, track_id), stored_provider_ids(conn, "track", track_id)
        for service, claim in answers(conn, track_id).items():
            if not isinstance(claim, dict) or its_recording(
                    held, claim.get("title"), claim.get("isrc"), claim.get("duration_ms")) is not True:
                continue
            if str(claim.get("provider_entity_id") or "") != stored(service):
                continue  # the answer to an older match
            for credit, page in _credited(conn, track_id, service, claim):
                if credit not in ours:
                    ours[credit] = names_agree(credit, name, conn)
                if ours[credit]:
                    said.setdefault(service, {}).setdefault(page, set()).add(
                        normalize_release_title(album) or str(album))
    return said


_EVERYBODYS = frozenset({"live", "demo", "demos", "the demos", "ep", "the ep", "single", "singles", "the singles",
                         "remix", "remixes", "the remixes", "acoustic", "unplugged", "untitled", "mixtape",
                         "instrumentals", "b-sides", "rarities", "covers"})


def _titles(titles: Iterable[Any], name: str) -> FrozenSet[str]:
    """the titles that can say whose they are. every second artist has a
    "Greatest Hits" or a "Live", and every one of the name a release called
    like themselves"""
    from core.library2.artist_id_names import _fold
    from core.library2.musicbrainz_identity import proving_titles
    return frozenset(title for title in proving_titles(titles)
                     if _fold(title) != _fold(name) and _fold(title) not in _EVERYBODYS)


def _listed(conn: Any, artist_id: int, name: str, ids: Mapping[str, str]) -> Dict[str, Set[str]]:
    """service -> the releases it lists on the page the artist is matched to,
    as far as the library has read them"""
    from core.library2.provider_ids import parse_external_ids
    lists: Dict[str, Set[str]] = {service: set() for service in ids}
    for title, raw, spotify_id, musicbrainz_id in conn.execute(
            "SELECT title, external_ids, spotify_id, musicbrainz_id FROM lib2_albums"
            " WHERE primary_artist_id=? AND origin='discography'", (artist_id,)):
        its = {**parse_external_ids(raw), "spotify": spotify_id, "musicbrainz": musicbrainz_id}
        for service in ids:
            if its.get(service):
                lists[service].add(title)
    # by the index over type, source and LOWER(artist_name). asked by the name
    # alone the planner takes that index too, but only its first column, and
    # walks every cached album there is (0.7 s an artist with 8.6 million rows)
    sources = sorted(ids)
    for service, title, page in cached(
            conn, "SELECT source, name, artist_id FROM metadata_cache_entities WHERE entity_type='album'"
                  f" AND source IN ({','.join('?' * len(sources))}) AND LOWER(artist_name)=LOWER(?)",
            (*sources, name)) if sources else ():
        if str(page or "") == ids[service]:
            lists[service].add(title)
    return lists


def _ids(row: Any) -> Dict[str, str]:
    """source -> the page it is matched to"""
    from core.library2.provider_ids import parse_external_ids
    ids = {**parse_external_ids(row[1]), **{key: value for key, value in (("spotify", row[2]), ("musicbrainz", row[3]))
                                            if value}}
    return {key: str(value).strip() for key, value in ids.items() if value}


def held_artist(conn: Any, artist_id: Any, service: str,
                said: Optional[Dict[str, Dict[str, Set[str]]]] = None) -> Optional[HeldArtist]:
    """the library's side of an artist, None when there is no such artist.
    ``said``: what ``songs_name`` answered, for who has asked already"""
    return next(iter(held_artists(conn, artist_id, (service,), said)), None)


def held_artists(conn: Any, artist_id: Any, services: Optional[Iterable[str]] = None,
                 said: Optional[Dict[str, Dict[str, Set[str]]]] = None) -> List[HeldArtist]:
    """``held_artist`` for several sources, all the artist is matched to unless
    told. their songs, their releases and what each source lists are read once"""
    from core.library2.hand_back import chosen_by_hand
    from core.library2.worker_support import owned_album_titles
    from core.worker_utils import shared_releases
    row = conn.execute("SELECT name, external_ids, spotify_id, musicbrainz_id FROM lib2_artists WHERE id=?",
                       (artist_id,)).fetchone()
    if row is None:
        return []
    artist_id, name = int(artist_id), str(row[0] or "")
    ids = _ids(row)
    services = tuple(ids if services is None else services)
    if not services:
        return []
    said = songs_name(conn, artist_id, name) if said is None else said
    known = set(_titles(owned_album_titles(conn, artist_id), name))
    own = _titles(owned_album_titles(conn, artist_id, guest=False), name)
    # source -> what it lists, where their page there is theirs beyond doubt
    lists: Dict[str, FrozenSet[str]] = {}
    for other, titles in _listed(conn, artist_id, name, {k: v for k, v in ids.items() if services != (k,)}).items():
        pages = {page: len(releases) for page, releases in said.get(other, {}).items()}
        mine = pages.get(ids[other], 0)
        if (mine and mine == max(pages.values())) or chosen_by_hand(conn, "artist", artist_id, other) \
                or not pages and len(shared_releases(own, titles)) >= SURE:
            lists[other] = _titles(titles, name)
    held = []
    for service in services:
        others = {other: titles for other, titles in lists.items() if other != service}
        theirs = own.union(*others.values())
        stored = ids.get(service, "")
        held.append(HeldArtist(
            artist_id, name, service, stored,
            bool(stored) and chosen_by_hand(conn, "artist", artist_id, service),
            {page: frozenset(releases) for page, releases in said.get(service, {}).items()},
            own, theirs, frozenset(known | theirs),
            {str(page): int(named) for page, named in conn.execute(
                "SELECT page_id, named FROM lib2_artist_pages WHERE artist_id=? AND service=?", (artist_id, service))},
            {other: ids[other] for other in others if other in CAN_LIST}))
    return held


# ── the answer ───────────────────────────────────────────────────────────────

def of_a_name(name: str, service: str, titles: Iterable[Any] = ()) -> HeldArtist:
    """for a caller that has a name and some titles, and no library row"""
    known = _titles(titles, name)
    return HeldArtist(0, name, service, "", False, {}, known, known, known, {}, {})


def also_known(held: HeldArtist, titles: Iterable[Any]) -> HeldArtist:
    """with the releases another source lists on a page that is theirs"""
    titles = _titles(titles, held.name)
    return held._replace(theirs=held.theirs | titles, known=held.known | titles)


def rivals(held: HeldArtist) -> List[str]:
    """the pages our songs name on as many releases as the stored one, or more.
    empty when somebody chose it, or when nothing new was said since they were
    weighed"""
    if held.by_hand:
        return []
    mine = len(held.named.get(held.stored, ()))
    return [page for page, releases in held.named.items()
            if page != held.stored and len(releases) >= max(mine, 1) and len(releases) > held.weighed.get(page, 0)]


def unsure(held: HeldArtist) -> bool:
    """is the stored page worth a look? something speaks against it, or nothing
    ever spoke for it and the source can say what is on it"""
    if not held.stored or held.by_hand:
        return False
    return bool(rivals(held)) or (bool(held.known) and held.stored not in held.named
                                  and held.stored not in held.weighed and held.service in CAN_LIST)


def doubts(conn: Any, artist_id: Any) -> Dict[str, bool]:
    """the sources whose page of an artist is worth a look -> does a song of
    ours speak against it? otherwise nothing ever spoke for it"""
    return {one.service: bool(rivals(one)) for one in held_artists(conn, artist_id) if unsure(one)}


def speaks_for(held: HeldArtist, page: Page) -> Set[str]:
    """the releases that say this page is the artist's"""
    from core.worker_utils import shared_releases
    return {*held.named.get(page.id, ()), *shared_releases(held.known, page.titles)}


def clearly(held: HeldArtist, page: Page) -> bool:
    """half of what the library has of them speaks for the page, and no song of
    ours for another: nobody has to look any further"""
    speak = len(speaks_for(held, page))
    return bool(speak) and speak * 2 >= len(held.own) and not rivals(held)


def can_refuse(held: HeldArtist) -> bool:
    """is enough known of the artist to tell that a page isn't theirs"""
    return len(held.own) >= AGAINST or len(held.theirs) >= LISTED_AGAINST


def _has_nothing_of_theirs(held: HeldArtist, page: Page) -> bool:
    return bool(page.titles) and can_refuse(held) and not speaks_for(held, page)


def _leftovers_out(held: HeldArtist, pages: List[Page]) -> List[Page]:
    """of several pages one with nothing on it is a leftover. a source makes
    those for a song on a compilation, so one song that names it says nothing.
    MusicBrainz' are made by people"""
    enough = 1 if held.service == "musicbrainz" else SURE
    return [page for page in pages if page.titles is None or page.titles
            or len(held.named.get(page.id, ())) >= enough] or pages


def _weight(held: HeldArtist, page: Page) -> Tuple[int, int]:
    """(the releases that speak for it, on how many of them our songs name it)"""
    return len(speaks_for(held, page)), len(held.named.get(page.id, ()))


def close_call(held: HeldArtist, pages: Iterable[Page]) -> bool:
    """is it one release, or none, that tells the pages apart? what another
    source lists of the artist would say more"""
    first, second = [*sorted((_weight(held, page)[0] for page in _leftovers_out(held, list(pages))),
                             reverse=True), 0, 0][:2]
    return first < SURE or first == second


def which_page(held: HeldArtist, pages: Iterable[Page]) -> Optional[str]:
    """the id of the page that is the artist's, None when nothing tells"""
    if held.by_hand:
        return held.stored
    pages = _leftovers_out(held, list({page.id: page for page in pages}.values()))
    # a near miss of the name is somebody else while there is one of the name
    pages = [page for page in pages if page.called in (NAME, LISTED) or page.id == held.stored
             or page.id in held.named] or pages
    told = sorted((page for page in pages if _weight(held, page)[0]), reverse=True,
                  key=lambda page: (*_weight(held, page), page.id == held.stored))
    if told:
        first = told[0]
        if held.stored and first.id != held.stored and first.id not in held.named and _weight(held, first)[0] < SURE:
            return held.stored  # one title in common takes nobody's place
        tied = len(told) > 1 and _weight(held, told[1]) == _weight(held, first)
        return None if tied and first.id != held.stored else first.id
    stored = next((page for page in pages if page.id == held.stored), None)
    if held.stored:
        return None if stored and stored.whole and _has_nothing_of_theirs(held, stored) else held.stored
    # its own name goes before one of its other names
    of_the_name = ([page for page in pages if page.called == NAME]
                   or [page for page in pages if page.called == LISTED])
    if len(of_the_name) != 1 or _has_nothing_of_theirs(held, of_the_name[0]):
        return None
    return of_the_name[0].id


def remember(conn: Any, held: HeldArtist, pages: Iterable[Page]) -> None:
    """what was weighed, so the same doubt isn't raised again. does not commit"""
    conn.executemany(
        "INSERT INTO lib2_artist_pages(artist_id, service, page_id, releases, named, size) VALUES(?,?,?,?,?,?)"
        " ON CONFLICT(artist_id, service, page_id) DO UPDATE SET releases=excluded.releases, named=excluded.named,"
        "  size=excluded.size, weighed_at=CURRENT_TIMESTAMP",
        [(held.id, held.service, page.id, len(speaks_for(held, page)), len(held.named.get(page.id, ())),
          None if page.titles is None else len(page.titles)) for page in pages])


__all__ = ["CAN_LIST", "HeldArtist", "Page", "also_known", "can_refuse", "clearly", "close_call", "doubts",
           "held_artist", "held_artists", "of_a_name", "remember", "rivals", "songs_name", "speaks_for", "unsure",
           "which_page"]
