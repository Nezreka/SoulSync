"""Look for an artist's page at a source, the asking half of ``whose_artist``.

``settle`` is the one way to an artist's id: every worker's artist step and the
Enrich button come through here, whatever the source. An id that is there and
that nothing speaks against stays without a request. Otherwise the pages our
songs name and the ones a search by the name finds are read, as far as the
source can say what is on them, and ``whose_artist`` picks. When that is a close
call, another source is asked what it lists of the artist, one whose page is
theirs beyond doubt, and the lists are compared.

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from core.library2 import whose_artist
from core.library2.musicbrainz_identity import CLOSE, NAME, STRANGER
from core.library2.ours import field
from utils.logging_config import get_logger

logger = get_logger("library2.artist_page_search")

Releases = Tuple[List[Any], bool]


def _qobuz(client: Any, page: str, _known: Any) -> Releases:
    albums = (client.get_artist(page) or {}).get("albums") or {}
    items = albums.get("items") or []
    return items, int(albums.get("total") or 0) <= len(items)


def _up_to(most: int, albums: Any) -> Releases:
    return list(albums or ()), len(albums or ()) < most


#: how a source lists what is on an artist's page: (releases, were those all).
#: Tidal, AudioDB and Genius have no such list, and JioSaavn's is a search by
#: the name, which is no evidence
_LISTS: Dict[str, Callable[[Any, str, Any], Releases]] = {
    "deezer": lambda client, page, _known: _up_to(200, client.get_artist_albums_list(page)),
    # 200 entries before the clean versions are taken out
    "itunes": lambda client, page, _known: _up_to(100, client.get_artist_albums(page)),
    "spotify": lambda client, page, _known: (client.get_artist_albums(page, allow_fallback=False) or [], True),
    # the newest hundred, of which the features are taken out
    "discogs": lambda client, page, _known: (client.get_artist_albums(page) or [], False),
    "qobuz": _qobuz,
    "musicbrainz": lambda service, page, known: service.releases_of(page, known),
}


def _client(service: str) -> Any:
    if service == "musicbrainz":
        from core.musicbrainz_service import get_musicbrainz_service
        return get_musicbrainz_service()
    from core.metadata.registry import get_client_for_source
    return get_client_for_source(service)


def look(held: Any, client: Any, page_id: str, called: str = NAME) -> Any:
    """a page with what the source has on it"""
    from core.worker_utils import release_titles
    if client is None or held.service not in _LISTS:
        return whose_artist.Page(page_id, called)
    releases, whole = _LISTS[held.service](client, page_id, held.known)
    return whose_artist.Page(page_id, called, frozenset(release_titles(releases)), whole)


def how_called(name: str, called: Any) -> str:
    """how a source's artist answers to ours, by the names alone"""
    from core.library2.artist_id_names import names_agree
    from core.worker_utils import artist_name_matches
    if names_agree(called, name):
        return NAME
    return CLOSE if artist_name_matches(name, str(called or "")) else STRANGER


def _elsewhere(held: Any) -> Any:
    """``held`` with what another source lists of the artist"""
    for service in whose_artist.CAN_LIST:
        if service in held.proven:
            try:
                titles = look(held._replace(service=service), _client(service), held.proven[service]).titles
            except Exception as exc:  # noqa: BLE001 - it only helps
                logger.debug("[%s] releases of '%s' not read: %s", service, held.name, exc)
                continue
            if titles:
                return whose_artist.also_known(held, titles)
    return held


class Found(NamedTuple):
    #: the page that is the artist's, None when nothing tells
    id: Optional[str]
    #: the search hit it came as
    hit: Any = None
    #: how many pages there were to choose from, 0 when nobody had to look
    pages: int = 0
    #: it was there already
    known: bool = False
    #: how many releases speak for it
    releases: int = 0


def _find(conn: Any, held: Any, client: Any, search: Callable[[str], Any], answers: Callable[[str, Any], str]) -> Found:
    pages = [look(held, client, held.stored)] if held.stored else []
    hits: Dict[str, Tuple[Any, str]] = {}
    if not (pages and whose_artist.clearly(held, pages[0])):
        for hit in search(held.name) or ():
            hit_id, called = str(field(hit, "id") or "").strip(), answers(held.name, hit)
            if hit_id and called != STRANGER:
                hits.setdefault(hit_id, (hit, called))
        others = [page for page in dict.fromkeys((*held.named, *hits)) if page != held.stored]
        # the only page there is, and nothing known that could speak against
        # it: what is on it changes nothing
        alone = not pages and len(others) == 1 and (
            others[0] in held.named or hits[others[0]][1] != CLOSE and not held.proven
            and not whose_artist.can_refuse(held))
        for page_id in others:
            called = NAME if page_id in held.named else hits[page_id][1]
            pages.append(whose_artist.Page(page_id, called) if alone else look(held, client, page_id, called))
    if any(page.titles for page in pages) and whose_artist.close_call(held, pages):
        held = _elsewhere(held)
    page_id = whose_artist.which_page(held, pages)
    # nothing on any page can be a source that failed. MusicBrainz raises then
    if held.service not in _LISTS or held.service == "musicbrainz" or any(page.titles for page in pages):
        whose_artist.remember(conn, held, pages)
        conn.commit()
    if page_id != (held.stored or None):
        logger.info("[%s] '%s' is %s (%s), it was %s", held.service, held.name, page_id or "none of the pages",
                    ", ".join(f"{page.id}: {len(whose_artist.speaks_for(held, page))} of ours" for page in pages),
                    held.stored or "not matched")
    speak = next((whose_artist.speaks_for(held, page) for page in pages if page.id == page_id), ())
    return Found(page_id, hits.get(page_id, (None,))[0], len(pages), releases=len(speak))


def _is_free(conn: Any, held: Any, client: Any, found: Found) -> bool:
    """Somebody else in the library can hold the page. It goes to the one more
    releases speak for, the other one is asked for again."""
    from core.library2.hand_back import hand_back_artist
    from core.library2.worker_support import held_by_another
    holder = held_by_another(conn, held.service, found.id, held.id, held.name)
    if holder is None:
        return True
    theirs = whose_artist.held_artist(conn, holder[0], held.service)
    if theirs is None:
        return True
    if theirs.by_hand or found.releases <= len(whose_artist.speaks_for(theirs, look(theirs, client, found.id))):
        logger.debug("[%s] '%s' not matched: %s is '%s'", held.service, held.name, found.id, holder[1])
        return False
    logger.info("[%s] %s is '%s', not '%s'", held.service, found.id, held.name, holder[1])
    hand_back_artist(conn, theirs.id, held.service)
    conn.commit()
    return True


def settle(conn: Any, artist_id: Any, service: str, client: Any, search: Callable[[str], Any],
           answers: Optional[Callable[[str, Any], str]] = None) -> Found:
    """The artist's page at a source, after a look where one is needed. A page
    that isn't theirs is taken off with all it brought; the new id is the
    caller's to write, with what is on the page.

    ``client``: whom to ask what is on a page, None for a source that can't
    say. ``search(name)``: hits with id and name. ``answers(name, hit)``: how a
    hit answers to the name, by its name when not given."""
    held = whose_artist.held_artist(conn, artist_id, service)
    if held is None:
        return Found(None)
    if held.stored and not whose_artist.unsure(held):
        return Found(held.stored, known=True)
    conn.commit()  # nobody waits for a source with the database open
    try:
        found = _find(conn, held, client, search, answers or (lambda name, hit: how_called(name, field(hit, "name"))))
    except Exception as exc:  # noqa: BLE001 - a doubt that can't be settled now changes nothing
        if not held.stored:
            raise
        logger.debug("[%s] pages of '%s' not read: %s", service, held.name, exc)
        return Found(held.stored, known=True)
    if found.id and found.id != held.stored and not _is_free(conn, held, client, found):
        found = found._replace(id=None, hit=None)
    if held.stored and found.id != held.stored:
        from core.library2.hand_back import hand_back_artist
        hand_back_artist(conn, held.id, service)
        conn.commit()
    return found._replace(known=bool(held.stored) and found.id == held.stored)


__all__ = ["Found", "how_called", "look", "settle"]
