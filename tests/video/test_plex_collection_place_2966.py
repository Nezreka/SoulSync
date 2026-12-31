"""#2966, the server's side of it: which library a movie and a collection are
in, and putting a collection in order without moving what's in place."""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace as NS
from xml.etree import ElementTree

import pytest

from core.video import sources
from core.video.sources import JellyfinVideoSource, PlexVideoSource
from database.video_database import VideoDatabase


class Film:
    """A movie as a listing has it: asking for anything it doesn't carry would
    be a request of its own (plexapi reloads a partial item)."""

    def __init__(self, key, title, **known):
        self.__dict__.update(ratingKey=key, title=title, type="movie", media=[], guids=[], guid=None, genres=[],
                             year=1999, summary=None, thumb=None, contentRating=None, studio=None, tagline=None,
                             audienceRating=None, rating=None, viewCount=0, lastViewedAt=None, viewOffset=0,
                             duration=None, addedAt=dt.datetime(2020, 1, 1), **known)

    def __getattr__(self, name):
        if name == "librarySectionTitle":
            raise AssertionError("asked the server for one movie's library")
        raise AttributeError(name)


class Section:
    def __init__(self, key, title, items=(), collections=(), kind="movie"):
        self.key, self.title, self.type = key, title, kind
        self._items, self._collections, self.made = list(items), list(collections), []

    def all(self):
        return self._items

    def collections(self):
        return self._collections

    def createCollection(self, title, items):
        self.made.append((title, [i.ratingKey for i in items]))
        return NS(ratingKey=900)


class Server:
    def __init__(self, sections=(), things=()):
        self.library = NS(sections=lambda: list(sections))
        self.things, self.asked, self.ids = {t.ratingKey: t for t in things}, [], {}

    def fetchItem(self, key):
        if key not in self.things:
            raise LookupError(key)
        return self.things[key]

    def query(self, path, headers=None):
        self.asked.append((path, headers))
        key = int(path.split("/")[3])
        start, size = int(headers["X-Plex-Container-Start"]), int(headers["X-Plex-Container-Size"])
        root = ElementTree.Element("MediaContainer")
        for i in self.ids[key][start:start + size]:
            ElementTree.SubElement(root, "Video", ratingKey=str(i))
        return root


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


# ── a movie's library ────────────────────────────────────────────────────────
def test_a_scan_keeps_which_library_each_movie_is_in(db):
    plex = PlexVideoSource(Server([Section(1, "Movies", [Film(11, "Heat")]),
                                   Section(2, "Stand-Up", [Film(12, "Raw"), Film(13, "Delirious")])]),
                           movies_lib=["Movies", "Stand-Up"])
    for item in plex.iter_movies():
        db.upsert_movie("plex", item)
    assert db.server_library_names("movie") == ["Movies", "Stand-Up"]
    assert not db.library_names_missing("movie", "plex")
    rows = db.items_by_server_ids(["12", "13"], server_source="plex")
    assert sorted(r["title"] for r in rows) == ["Delirious", "Raw"]


def test_one_movie_by_itself_says_its_library_only_if_it_came_with_it(db):
    plex = PlexVideoSource(Server())
    assert plex._movie(Film(11, "Heat"))["library"] is None
    known = plex._movie(Film(11, "Heat", librarySectionTitle="Movies"))
    assert known["library"] == "Movies"
    db.upsert_movie("plex", known)
    # and one that doesn't say never takes away what's known
    db.upsert_movie("plex", {**known, "library": None, "title": "Heat (1995)"})
    assert db.server_library_names("movie") == ["Movies"]


def test_jellyfin_movies_have_their_library_too(db):
    class Jellyfin:
        user_id, base_url, api_key, last_error = "u1", "http://jf", "k", None

        def _make_request(self, path, params=None):
            if path.endswith("/Views"):
                return {"Items": [{"Id": "mv", "Name": "Films", "CollectionType": "movies"}]}
            items = [{"Id": "m1", "Name": "Heat", "Type": "Movie"}]
            return {"Items": [] if (params or {}).get("Limit") == "0" else items, "TotalRecordCount": 1}
    assert [m["library"] for m in JellyfinVideoSource(Jellyfin(), movies_lib="Films").iter_movies()] == ["Films"]


def test_the_ids_of_every_library_come_in_pages(db, monkeypatch):
    monkeypatch.setattr(sources, "_PLEX_ID_PAGE", 2)
    server = Server([Section(1, "Movies"), Section(2, "Stand-Up"), Section(3, "TV", kind="show")])
    server.ids = {1: [11, 12, 13, 14], 2: [21], 3: [31]}
    plex = PlexVideoSource(server)
    assert plex.library_item_ids("movie") == {"Movies": ["11", "12", "13", "14"], "Stand-Up": ["21"]}
    assert plex.library_item_ids("show") == {"TV": ["31"]}
    assert [h["X-Plex-Container-Start"] for p, h in server.asked if "/1/" in p] == ["0", "2", "4"]
    # just the ids: what's heavy in a listing is left out
    assert all("excludeElements=Media" in p and "excludeFields=summary" in p for p, _h in server.asked)

    for n in (11, 21):
        db.upsert_movie("plex", {"server_id": str(n), "title": str(n)})
    db.upsert_movie("jellyfin", {"server_id": "21", "title": "another server's"})
    assert db.library_names_missing("movie", "plex")
    assert db.set_library_names("movie", "plex", plex.library_item_ids("movie")) == 2
    assert not db.library_names_missing("movie", "plex") and db.library_names_missing("movie", "jellyfin")


# ── a collection's library ───────────────────────────────────────────────────
def test_what_a_collection_is():
    movies, standup = Section(1, "Movies"), Section(2, "Stand-Up")
    server = Server([movies, standup], [
        NS(ratingKey=5, title="Laughs", childCount=3, smart=False, subtype="movie", librarySectionTitle="Stand-Up"),
        NS(ratingKey=6, title="Best", childCount=None, smart=True, subtype="episode", librarySectionID=1)])
    plex = PlexVideoSource(server, movies_lib="Movies")
    assert plex.collection_info("5") == {"server_id": "5", "name": "Laughs", "count": 3, "smart": False,
                                         "holds": "movie", "section": "Stand-Up"}
    assert plex.collection_info("6") == {"server_id": "6", "name": "Best", "count": 0, "smart": True,
                                         "holds": "episode", "section": "Movies"}
    assert plex.collection_info("7") is None and plex.collection_info("not a number") is None


def test_one_for_a_single_library_is_looked_for_and_made_there():
    movies = Section(1, "Movies", collections=[NS(ratingKey=50, title="Comedy")])
    standup = Section(2, "Stand-Up")
    plex = PlexVideoSource(Server([movies, standup], [Film(12, "Raw")]), movies_lib="Movies")
    assert plex.find_collection("movie", "Comedy") == "50"
    assert plex.find_collection("movie", "Comedy", library="Stand-Up") is None
    assert plex.create_collection("movie", "Comedy", ["12"], library="Stand-Up") == {"ok": True, "server_id": "900"}
    assert standup.made == [("Comedy", [12])] and movies.made == []
    # a library that isn't there: never in another one instead
    assert not plex.create_collection("movie", "Comedy", ["12"], library="Gone")["ok"]
    plex.create_collection("movie", "Comedy", ["12"])
    assert movies.made == [("Comedy", [12])]


class Shelf(NS):
    def addItems(self, items):
        # plex answers 400 to all of it when one is from another library
        assert all(i.librarySectionID == self.librarySectionID for i in items), "400 bad_request"
        self.has.extend(i.ratingKey for i in items)


def test_a_film_in_two_libraries_does_not_keep_the_new_ones_out():
    """The Matrix is in Movies and in Movies 4K. the 4K one can't be in a collection of
    Movies, and plex refused the whole batch because of it."""
    films = [Film(11, "The Matrix", librarySectionID=1), Film(21, "The Matrix", librarySectionID=2),
             Film(12, "The Matrix Resurrections", librarySectionID=1)]
    shelf = Shelf(ratingKey=5, title="The Matrix", librarySectionID=1, has=[11])
    movies = Section(1, "Movies")
    plex = PlexVideoSource(Server([movies, Section(2, "Movies 4K")], [*films, shelf]), movies_lib="Movies")
    assert plex.collection_add("5", ["21", "12"]) == {"ok": True, "added": 1}
    assert shelf.has == [11, 12]
    assert plex.collection_add("5", ["21"]) == {"ok": True, "added": 0}

    assert plex.create_collection("movie", "The Matrix", ["11", "21"])["ok"]
    assert movies.made == [("The Matrix", [11])]
    assert plex.create_collection("movie", "Only in 4K", ["21"]) == {
        "ok": False, "error": "none of its titles are in the Movies library on Plex"}


# ── order ────────────────────────────────────────────────────────────────────
class Ordered:
    def __init__(self, keys, sort=2):
        self.ratingKey, self.collectionSort = 5, sort
        self.line, self.moves = [NS(ratingKey=k) for k in keys], 0

    def items(self):
        return list(self.line)

    def moveItem(self, item, after=None):
        self.moves += 1
        self.line.remove(item)
        self.line.insert(self.line.index(after) + 1 if after else 0, item)

    @property
    def keys(self):
        return [i.ratingKey for i in self.line]


@pytest.mark.parametrize("held, wanted, after, moves", [
    ([1, 2, 3, 4], [1, 2, 3, 4], [1, 2, 3, 4], 0),
    ([1, 2, 3, 4], [4, 1, 2, 3], [4, 1, 2, 3], 1),          # one that climbed to the top
    ([1, 2, 3, 9], [1, 9, 2], [1, 9, 2, 3], 1),             # a new one goes to its place, the rest stays last
    ([3, 2, 1], [1, 2, 3], [1, 2, 3], 2),
    ([1, 2], [7, 2, 2, 1], [2, 1], 1),                      # one it doesn't hold, one named twice
])
def test_only_what_is_out_of_place_is_moved(held, wanted, after, moves):
    col = Ordered(held)
    assert PlexVideoSource(Server(things=[col])).collection_reorder("5", wanted) == {"ok": True}
    assert (col.keys, col.moves) == (after, moves)


def test_a_collection_shown_in_another_order_is_put_in_place_one_by_one():
    """Its listing is by release date then, and says nothing about the order kept behind it."""
    col = Ordered([1, 2, 3], sort=0)
    PlexVideoSource(Server(things=[col])).collection_reorder("5", [1, 2, 3])
    assert (col.keys, col.moves) == ([1, 2, 3], 3)
