"""#2978: the release the picker looks for may be somebody else's.

cremonies: Other versions lists the album artist's own releases and drops every
search result by another artist. So when that artist is what is wrong, the
right release never shows: a soundtrack filed under whoever sings first, a
shared release under half its credit. Only a pasted link found it.

Here "Frozen II" sits under one of its singers. Its release belongs to the two
who wrote it, and the library may hold a piece of it under them already.
"""

from __future__ import annotations

import json

import pytest

from core.library2 import album_versions as V, locks
from core.library2 import release_credit
from core.library2.release_artist_repair import plan_rehomes
from tests.library2.test_api_routes import api  # noqa: F401 - fixture
from tests.library2.test_release_artists_2142 import _artist
from tests.library2.test_release_credit import _owner, _tracklist

SINGER, OTHER_SINGER = "Evan Rachel Wood", "Idina Menzel"
WRITERS = [{"id": "11", "name": "Kristen Anderson-Lopez"}, {"id": "22", "name": "Robert Lopez"}]
FIRST = WRITERS[0]["name"]
NAMES = [a["name"] for a in WRITERS]
CODES = ["USWD11993501", "USWD11993502", "USWD11993503"]
SONGS = ["All Is Found", "Into the Unknown", "Show Yourself"]
RELEASE, DELUXE = "121100152", "121100999"


def _release(rid=RELEASE, name="Frozen II (Original Motion Picture Soundtrack)", artists=NAMES, **more):
    return {"id": rid, "name": name, "artists": list(artists), "total_tracks": 11,
            "release_date": "2019-11-15", "album_type": "album", **more}


FACTS = {"title": "Frozen II", "date": "2019-11-15", "album_type": "album", "track_count": 11, "artists": WRITERS}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    V.clear_cache()
    locks.reset_for_tests()
    for call in ("fetch_release_group_editions", "fetch_release_group_id", "fetch_artist_albums",
                 "search_source_albums", "fetch_song_releases", "fetch_release_facts"):
        monkeypatch.setattr(V, call, lambda *a, call=call: pytest.fail(f"{call}{a} went out"))
    yield
    V.clear_cache()
    locks.reset_for_tests()


def _frozen(conn, artist=SINGER, *, title="Frozen II", songs=SONGS, codes=CODES, first=1, **cols):
    """the album under ``artist``, its songs with a file and a code"""
    found = conn.execute("SELECT id FROM lib2_artists WHERE name=?", (artist,)).fetchone()
    owner = found[0] if found else _artist(conn, artist)
    keys = ["primary_artist_id", "title", "origin", *cols]
    album = conn.execute(f"INSERT INTO lib2_albums({', '.join(keys)}) VALUES({', '.join('?' * len(keys))})",
                         (owner, title, "library", *cols.values())).lastrowid
    conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id, role) VALUES(?,?,'primary')", (album, owner))
    for number, song in enumerate(songs, first):
        code = codes[number - 1] if number <= len(codes) else None
        track = conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number, isrc) VALUES(?,?,?,?)",
                             (album, song, number, code)).lastrowid
        conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position)"
                     " VALUES(?,?,'primary',0)", (track, owner))
        conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(?,?,1)",
                     (track, f"/music/{album}/{number:02d} {song}.flac"))
    conn.commit()
    return album


def _list(db, album, *, own=(), songs=None, search=None, editions=None, source="deezer"):
    asked = []

    def song_releases(name, code):
        asked.append((name, "song", code))
        return (songs or {}).get((name, code), [])

    def by_title(name, artist, text):
        asked.append((name, "title", artist, text))
        return (search or {}).get(name, [])

    out = V.list_versions(db, album, source=source, editions=lambda *_a: editions or [], group_of=lambda _r: None,
                          artist_albums=lambda *_a: list(own), song_releases=song_releases, search=by_title)
    return {g["source"]: g for g in out["groups"]}, asked


def _seen(group):
    return [(v["id"], v["by"], v["songs"]) for v in group["versions"]]


BY = ", ".join(NAMES)


# --- the list ---------------------------------------------------------------

def test_the_albums_own_songs_find_its_release(imported_conn, legacy_db):
    """an isrc needs neither the artist nor the title to be right"""
    album = _frozen(imported_conn, title="Frozen 2 OST")
    hits = "Disney Hits 2020"
    groups, _asked = _list(legacy_db, album, own=[_release("7", "Westworld", [SINGER])], songs={
        ("deezer", CODES[0]): [_release(), _release("5", hits, ["Various Artists"])],
        ("deezer", CODES[1]): [_release()],
        ("deezer", CODES[2]): [_release("6", "Show Yourself", [OTHER_SINGER])]})
    # one song alone is on any compilation, and on its single
    assert _seen(groups["deezer"]) == [(RELEASE, BY, 2)]
    assert groups["deezer"]["hint"] == (
        "Nothing of this title by Evan Rachel Wood. These have your songs on them or the same title.")


def test_the_songs_you_have_are_looked_up_first(imported_conn, legacy_db):
    """three lookups at most, each code once, and a missing song's code came
    from the release the album was wrongly matched to"""
    album = _frozen(imported_conn, codes=[CODES[0], CODES[1], "us-wd1-19-93502"])
    imported_conn.execute("DELETE FROM lib2_track_files WHERE track_id IN"
                          " (SELECT id FROM lib2_tracks WHERE album_id=? AND track_number=1)", (album,))
    for number, code in ((4, "USWD11993504"), (5, "USWD11993505")):
        imported_conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number, isrc) VALUES(?,?,?,?)",
                              (album, f"Song {number}", number, code))
    imported_conn.commit()
    _groups, asked = _list(legacy_db, album)
    assert [code for name, kind, code, *_ in asked if (name, kind) == ("deezer", "song")] == [
        CODES[1], CODES[0], "USWD11993504"]


def test_other_editions_are_those_of_the_same_people(imported_conn, legacy_db):
    album = _frozen(imported_conn)
    groups, _asked = _list(
        legacy_db, album, songs={("deezer", CODES[0]): [_release()]},
        search={"deezer": [_release("8", "Frozen II", ["Reel Karaoke Crew"]), _release(),
                           _release(DELUXE, "Frozen II (Deluxe Edition)"), _release("9", "Frozen Fever")]})
    assert _seen(groups["deezer"]) == [(RELEASE, BY, 1), (DELUXE, BY, 0)]


def test_without_codes_the_title_finds_it(imported_conn, legacy_db):
    album = _frozen(imported_conn, title="Frozen II (Original Motion Picture Soundtrack)", codes=[])
    strangers = [_release(str(n), "Frozen II", [f"Cover Crew {n}"]) for n in range(100, 130)]
    groups, asked = _list(legacy_db, album, search={"deezer": [_release(), *strangers]})
    assert [v["id"] for v in groups["deezer"]["versions"]] == [RELEASE] + [str(n) for n in range(100, 109)]
    # the words in brackets are another source's spelling
    assert asked == [("musicbrainz", "title", "", "Frozen II"), ("deezer", "title", "", "Frozen II")]


def test_nobody_else_is_asked_for_while_the_artist_has_it(imported_conn, legacy_db):
    album = _frozen(imported_conn, musicbrainz_release_group_id="rg")
    groups, asked = _list(legacy_db, album, own=[_release(artists=[SINGER])], editions=[_release("mb")])
    assert _seen(groups["deezer"]) == [(RELEASE, None, 0)] and "hint" not in groups["deezer"]
    assert [v["id"] for v in groups["musicbrainz"]["versions"]] == ["mb"]
    assert asked == []


def test_a_release_past_the_artists_first_ones_is_still_theirs(imported_conn, legacy_db):
    """the artist's list is cut off somewhere: no hint about somebody else then"""
    album = _frozen(imported_conn)
    groups, _asked = _list(legacy_db, album, search={"deezer": [_release(artists=[SINGER]), _release("8")]})
    assert _seen(groups["deezer"]) == [(RELEASE, None, 0), ("8", BY, 0)]
    assert "hint" not in groups["deezer"]


def test_musicbrainz_lists_an_album_it_was_never_matched_to(imported_conn, legacy_db):
    """no release group: that is what a wrong artist leaves behind"""
    album = _frozen(imported_conn, spotify_id="sp")
    groups, asked = _list(legacy_db, album, source="spotify", own=[_release("sp", artists=[SINGER])], songs={
        ("musicbrainz", CODES[1]): [_release("mb-us", country="US"), _release("mb-xw", country="XW")]})
    assert _seen(groups["musicbrainz"]) == [("mb-us", BY, 1), ("mb-xw", BY, 1)]
    assert "note" not in groups["musicbrainz"] and groups["musicbrainz"]["hint"]
    # a call a second: the third song isn't asked for once one found it
    assert [a for a in asked if a[1] == "song"] == [("musicbrainz", "song", CODES[0]),
                                                    ("musicbrainz", "song", CODES[1])]


def test_nothing_anywhere_says_so_and_is_asked_again(imported_conn, legacy_db):
    album = _frozen(imported_conn)
    groups, first = _list(legacy_db, album)
    assert groups["musicbrainz"]["note"] == "No MusicBrainz release group is known for this album yet"
    assert groups["deezer"]["versions"] == [] and "hint" not in groups["deezer"]
    # a client that is down often answers with nothing
    assert _list(legacy_db, album)[1] == first


def test_a_source_that_fails_is_not_asked_three_ways(imported_conn, legacy_db):
    album = _frozen(imported_conn, musicbrainz_release_group_id="rg")

    def down(*_a):
        raise RuntimeError("down")

    out = V.list_versions(legacy_db, album, source="deezer", editions=lambda *_a: [], artist_albums=down,
                          song_releases=lambda *_a: pytest.fail("asked"), search=lambda *_a: pytest.fail("asked"))
    assert out["groups"][0]["error"]


def test_one_way_of_asking_that_fails_leaves_the_other(imported_conn, legacy_db):
    album = _frozen(imported_conn)

    def down(*_a):
        raise RuntimeError("down")

    out = V.list_versions(legacy_db, album, source="deezer", artist_albums=lambda *_a: [], song_releases=down,
                          search=lambda *_a: [_release()])
    assert [v["id"] for v in out["groups"][0]["versions"]] == [RELEASE]


# --- the search ---------------------------------------------------------------

def test_a_search_lists_everybody_with_their_name(imported_conn, legacy_db):
    album = _frozen(imported_conn)

    def search(name, artist, text):
        if name == "musicbrainz" and artist:
            raise RuntimeError("down")
        mine = [_release("1", "Frozen (Live)", [SINGER])]
        return mine if artist else [_release(), *mine]

    deezer, mb = V.search_versions(legacy_db, album, "frozen 2", source="deezer", search=search)["groups"]
    assert [(v["id"], v["by"]) for v in deezer["versions"]] == [("1", None), (RELEASE, BY)]
    # one half of it answered: that is an answer
    assert "error" not in mb and len(mb["versions"]) == 2


def test_a_search_that_got_no_answer_says_so(imported_conn, legacy_db):
    def down(*_a):
        raise RuntimeError("down")

    groups = V.search_versions(legacy_db, _frozen(imported_conn), "x", source="deezer", search=down)["groups"]
    assert [g["error"] for g in groups] == ["Deezer search failed", "MusicBrainz search failed"]


def test_a_pasted_link_says_whose_it_is(imported_conn, legacy_db):
    link = {"source": "deezer", "message": "", "albums": [_release()]}
    (group,) = V.search_versions(legacy_db, _frozen(imported_conn), "https://deezer.com/album/1",
                                 lookup_link=lambda _t: link)["groups"]
    assert [(v["id"], v["by"]) for v in group["versions"]] == [(RELEASE, BY)]


@pytest.mark.parametrize("filed, credit, same", [
    ("Drake", ["Drake feat. Wizkid"], True),
    ("Drake", ["Drake Bell"], False),
    ("Kristen Anderson-Lopez & Robert Lopez", NAMES, True),      # filed under the whole line
    ("Kristen Anderson-Lopez & Robert Lopez", NAMES[:1], False),
    ("Earth, Wind & Fire", ["Fire"], False),
    ("Earth, Wind & Fire", ["Earth, Wind & Fire"], True),
])
def test_whose_release_it_is(filed, credit, same):
    assert (V.version_row("deezer", _release(artists=credit), {}, artist_name=filed)["by"] is None) is same


# --- what the sources are really asked ------------------------------------------

class _Client:
    def __init__(self, **answers):
        self.calls, self.answers = [], answers

    def __getattr__(self, name):
        if name not in self.answers:
            raise AttributeError(name)

        def call(*args, **kwargs):
            self.calls.append((name, *args, kwargs))
            answer = self.answers[name]
            return answer(*args) if callable(answer) else answer
        return call


@pytest.fixture
def client(monkeypatch):
    held = {}
    monkeypatch.setattr("core.metadata.registry.get_client_for_source", lambda source, **_k: held.get(source))
    return held


def _real(name):
    """the module's own function, not the fixture's tripwire"""
    import importlib
    import sys
    module = sys.modules["core.library2.album_versions"]
    spec = importlib.util.find_spec("core.library2.album_versions")
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh is not module
    return getattr(fresh, name)


def test_how_each_source_is_searched(client):
    search = _real("search_source_albums")
    client["deezer"] = _Client(search_albums=[1])
    client["spotify"] = _Client(search_albums=[2])
    client["musicbrainz"] = _Client(search_albums=[3], search_releases_by_title=lambda t: [4] if t == "Jazz" else [])
    assert search("deezer", "Queen", "Jazz") == [1] and search("deezer", "", "Jazz") == [1]
    assert client["deezer"].calls == [("search_albums", "Queen Jazz", {"limit": 20}),
                                      ("search_albums", "Jazz", {"limit": 20})]
    # another source's releases under spotify's name would be pinned as its own
    assert search("spotify", "Queen", "Jazz") == [2]
    assert client["spotify"].calls == [("search_albums", "Queen Jazz", {
        "limit": 20, "allow_fallback": False, "artist": "Queen", "album": "Jazz"})]
    assert search("musicbrainz", "Queen", "Jazz") == [3]
    assert search("musicbrainz", "", "Jazz") == [4]
    assert search("musicbrainz", "", "Queen Jazz") == [3]    # an artist in the text: no title is that
    assert client["musicbrainz"].calls[0] == ("search_albums", "Queen - Jazz", {"limit": 20})
    assert [c[:2] for c in client["musicbrainz"].calls[1:]] == [
        ("search_releases_by_title", "Jazz"), ("search_releases_by_title", "Queen Jazz"),
        ("search_albums", "Queen Jazz")]
    assert search("tidal", "Queen", "Jazz") is None


def test_the_releases_of_a_song(client):
    from core.deezer_client import DeezerClient
    from core.discovery.isrc_match import releases_with

    class Deezer(DeezerClient):
        def __init__(self, track):
            self.track = track

        def _api_get(self, path, **_k):
            assert path == f"/track/isrc:{CODES[0]}"
            return self.track

        def get_album(self, album_id):
            return {"id": album_id, "name": "Frozen II"}

    song = {"id": 9, "album": {"id": 121100152}}
    assert releases_with("us-wd1-19-93501", "deezer", Deezer(song)) == [{"id": RELEASE, "name": "Frozen II"}]
    assert releases_with(CODES[0], "deezer", Deezer({"error": {"code": 800}})) == []
    assert releases_with(CODES[0], "deezer", Deezer({"id": 9})) == []
    client["musicbrainz"] = _Client(albums_by_isrc=lambda code: [code])
    assert _real("fetch_song_releases")("musicbrainz", CODES[0]) == [CODES[0]]
    for source, client_, code in (("itunes", object(), CODES[0]), ("musicbrainz", object(), CODES[0]),
                                  ("deezer", None, CODES[0]), ("deezer", Deezer(song), "not a code")):
        assert releases_with(code, source, client_) == []


def test_spotify_needs_an_account_for_it():
    from core.discovery.isrc_match import releases_with

    class Spotify:
        def __init__(self, signed_in):
            self.signed_in, self.sp = signed_in, self

        def is_spotify_authenticated(self):
            return self.signed_in

        def _free_active(self):
            return False

        def search(self, q, type, limit):
            assert (q, type, limit) == (f"isrc:{CODES[0]}", "track", 10)
            album = {"id": "sp-1", "name": "Frozen II", "artists": [{"id": n, "name": n} for n in NAMES],
                     "release_date": "2019-11-15", "total_tracks": 11, "album_type": "album", "images": []}
            return {"tracks": {"items": [{"id": "a", "album": album}, {"id": "b", "album": {}}, None]}}

    (found,) = releases_with(CODES[0], "spotify", Spotify(True))
    assert (found.id, found.artists) == ("sp-1", NAMES)
    assert releases_with(CODES[0], "spotify", Spotify(False)) == []


def test_a_songs_releases_come_with_their_labels():
    from core.musicbrainz_client import MusicBrainzClient
    from types import SimpleNamespace
    client, asked = MusicBrainzClient.__new__(MusicBrainzClient), []

    def _get(path, params):
        asked.append((path, params["recording"], set(params["inc"].split("+"))))
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"releases": [{"id": "a"}]})

    client._get = _get
    assert client.browse_recording_releases("r1") == [{"id": "a"}]
    assert asked == [("/release", "r1", {"release-groups", "artist-credits", "media", "labels"})]


def test_musicbrainz_reads_the_releases_of_both_recordings():
    from core.musicbrainz_search import MusicBrainzSearchClient
    release = {"title": "Frozen II", "status": "Official", "media": [{"track-count": 11, "format": "CD"}],
               "artist-credit": [{"name": n, "joinphrase": ""} for n in NAMES], "release-group": {"id": "rg"}}
    client = MusicBrainzSearchClient.__new__(MusicBrainzSearchClient)
    client._client = _Client(
        lookup_recordings_by_isrc=[{"id": "r1"}, {"id": "r2"}, {"id": "r3"}],
        browse_recording_releases=lambda rid: {"r1": [{**release, "id": "b", "date": "2020"}],
                                               "r2": [{**release, "id": "a", "date": "2019"},
                                                      {**release, "id": "b", "date": "2020"}]}[rid],
        search_release=[{**release, "id": "t", "score": 100}, {**release, "id": "junk", "score": 1}])
    client._cached_art = lambda *_a: None
    albums = client.albums_by_isrc(CODES[0])
    assert [(a.id, a.total_tracks) for a in albums] == [("a", 11), ("b", 11)] and albums[0].artists == NAMES
    # silence is not "on no release"
    assert client._client.calls[0] == ("lookup_recordings_by_isrc", CODES[0], {"raise_on_error": True})
    assert [a.id for a in client.search_releases_by_title("Frozen II")] == ["t"]
    assert client._client.calls[-1] == ("search_release", "Frozen II", {"artist_name": None, "limit": 20})


# --- picking one ----------------------------------------------------------------

def _tracks(_source, _release_id):
    return [{"id": str(n), "name": song, "track_number": n, "disc_number": 1} for n, song in enumerate(SONGS, 1)]


def _preview(db, album, facts=FACTS, release=RELEASE):
    return V.preview_version(db, album, "deezer", release, title="Frozen II", tracklist=_tracks,
                             release_facts=lambda *_a: facts)


def _apply(db, album, facts=FACTS, release=RELEASE, **more):
    V.clear_cache()
    return V.apply_version(db, album, "deezer", release, actor="profile:1", release_facts=lambda *_a: facts,
                           version={k: facts.get(k) for k in ("title", "date", "album_type", "track_count")}, **more)


def _guests(conn, album):
    return sorted(r[0] for r in conn.execute(
        "SELECT ar.name FROM lib2_album_artists aa JOIN lib2_artists ar ON ar.id=aa.artist_id"
        " WHERE aa.album_id=? AND aa.role='featured'", (album,)))


def _singers(conn, album):
    return {r[0]: r[1] for r in conn.execute(
        "SELECT t.title, t.track_artist FROM lib2_tracks t WHERE t.album_id=? ORDER BY t.track_number", (album,))}


def test_the_album_goes_to_the_artist_of_the_picked_release(imported_conn, legacy_db):
    album = _frozen(imported_conn)
    imported_conn.execute("INSERT INTO lib2_artist_rollup(artist_id, album_count, track_count, computed_at)"
                          " SELECT primary_artist_id, 1, 3, 99 FROM lib2_albums WHERE id=?", (album,))
    imported_conn.commit()
    shown = _preview(legacy_db, album)
    assert (shown["by"], shown["moves_to"], shown["merge_with"]) == (BY, FIRST, [])

    out = _apply(legacy_db, album)
    assert out["success"] and (out["album_id"], out["filed_under"]) == (album, FIRST), out
    assert _owner(imported_conn, album) == FIRST
    # the singer keeps the songs, and the release under Appears On
    assert _guests(imported_conn, album) == [SINGER]
    assert _singers(imported_conn, album) == dict.fromkeys(SONGS, SINGER)
    assert imported_conn.execute("SELECT json_extract(external_ids,'$.deezer') FROM lib2_artists WHERE name=?",
                                 (FIRST,)).fetchone()[0] == "11"
    # what the files say is offered later, like after the repair's own moves
    waiting = {r[0] for r in imported_conn.execute("SELECT path FROM lib2_findings_followups")}
    assert len(waiting) == 3
    assert imported_conn.execute("SELECT computed_at FROM lib2_artist_rollup").fetchone()[0] == 0
    # a person said so: the files' old tags don't take it back
    assert release_credit.said_by_a_person(imported_conn, album) and plan_rehomes(imported_conn) == []


@pytest.mark.parametrize("filed, artists", [
    (SINGER, [{"id": "7", "name": SINGER}]),
    ("Robert Lopez", WRITERS),                     # one of them already
    ("Various Artists", [{"name": "Various"}]),
    (SINGER, []),                                  # the source names nobody
    (SINGER, [{"name": "Unknown Artist"}]),
])
def test_an_album_with_the_right_artist_stays(imported_conn, legacy_db, filed, artists):
    album = _frozen(imported_conn, filed)
    facts = {**FACTS, "artists": artists}
    assert _preview(legacy_db, album, facts)["moves_to"] is None
    out = _apply(legacy_db, album, facts)
    assert out["success"] and out["filed_under"] is None
    assert _owner(imported_conn, album) == filed and not release_credit.said_by_a_person(imported_conn, album)


def test_an_album_under_the_whole_credit_goes_to_its_first_artist(imported_conn, legacy_db):
    album = _frozen(imported_conn, " & ".join(NAMES))
    assert (_preview(legacy_db, album)["by"], _preview(legacy_db, album)["moves_to"]) == (BY, FIRST)


def test_a_locked_album_takes_the_release_and_stays(imported_conn, legacy_db):
    album = _frozen(imported_conn)
    locks.set_lock(imported_conn, "album", album, ["match"])
    imported_conn.commit()
    locks.invalidate()
    assert _preview(legacy_db, album)["moves_to"] is None
    assert _apply(legacy_db, album)["filed_under"] is None
    assert _owner(imported_conn, album) == SINGER


def test_a_source_that_says_nothing_moves_nothing(imported_conn, legacy_db):
    album = _frozen(imported_conn)

    def down(*_a):
        raise RuntimeError("down")

    out = V.apply_version(legacy_db, album, "deezer", RELEASE, actor="profile:1", version={"title": "Frozen II"},
                          release_facts=down)
    assert out["success"] and out["filed_under"] is None and _owner(imported_conn, album) == SINGER


def test_a_move_that_fails_changes_nothing(imported_conn, legacy_db, monkeypatch):
    album = _frozen(imported_conn)

    def broken(*_a, **_k):
        raise RuntimeError("no")

    monkeypatch.setattr("core.library2.release_artist_repair._rehome", broken)
    out = _apply(legacy_db, album)
    assert out == {"success": False, "error": f"The album couldn't be filed under {FIRST}"}
    row = imported_conn.execute("SELECT external_ids, canonical_locked FROM lib2_albums WHERE id=?",
                                (album,)).fetchone()
    assert RELEASE not in (row[0] or "") and not row[1]
    assert not release_credit.said_by_a_person(imported_conn, album)


# --- one release under two artists ------------------------------------------------

HERE = {"external_ids": json.dumps({"deezer": RELEASE})}


@pytest.mark.parametrize("ids", [HERE, {}])
def test_the_pieces_of_one_release_become_one_album(imported_conn, legacy_db, ids):
    """the piece under the release's own artist stays, matched to it or not"""
    theirs = _frozen(imported_conn, FIRST, songs=SONGS[1:], first=2, **ids)
    album = _frozen(imported_conn, songs=SONGS[:2])
    shown = _preview(legacy_db, album)
    assert [(c["id"], c["artist"], c["holds"]) for c in shown["merge_with"]] == [(theirs, FIRST, bool(ids))]
    assert shown["moves_to"] is None       # the merge says it

    out = _apply(legacy_db, album, merge_album_id=theirs)
    assert (out["album_id"], out["merged_album_id"], out["filed_under"]) == (theirs, album, None), out
    assert _owner(imported_conn, theirs) == FIRST and _guests(imported_conn, theirs) == [SINGER]
    assert _singers(imported_conn, theirs)["All Is Found"] == SINGER
    assert imported_conn.execute("SELECT 1 FROM lib2_albums WHERE id=?", (album,)).fetchone() is None
    assert imported_conn.execute("SELECT COUNT(*) FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
                                 " WHERE t.album_id=?", (theirs,)).fetchone()[0] == 4


def test_a_switch_past_their_album_leaves_both(imported_conn, legacy_db):
    """moving would make them one, and that was not what was pressed"""
    theirs = _frozen(imported_conn, FIRST, **HERE)
    album = _frozen(imported_conn)
    assert _preview(legacy_db, album)["held_by"]["id"] == theirs
    out = _apply(legacy_db, album)
    assert out["success"] and out["filed_under"] is None and out["merged_album_id"] is None
    assert (_owner(imported_conn, album), _owner(imported_conn, theirs)) == (SINGER, FIRST)


@pytest.mark.parametrize("theirs", [
    dict(title="Songs of the North"),                          # another album
    dict(title="Songs of the North", external_ids=json.dumps({"deezer": RELEASE})),    # with its id by mistake
    dict(external_ids=json.dumps({"deezer": DELUXE})),         # another edition, kept apart
])
def test_another_album_of_theirs_is_no_piece_of_it(imported_conn, legacy_db, theirs):
    _frozen(imported_conn, FIRST, **theirs)
    shown = _preview(legacy_db, _frozen(imported_conn))
    assert shown["merge_with"] == [] and shown["moves_to"] == FIRST


def test_a_strangers_album_with_the_id_is_not_offered(imported_conn, legacy_db):
    """a search by title once gave a cover crew's album the original's id"""
    covers = _frozen(imported_conn, "Reel Karaoke Crew", **HERE)
    shown = _preview(legacy_db, _frozen(imported_conn))
    assert shown["merge_with"] == [] and shown["held_by"]["id"] == covers


def _under_other_singer(conn):
    """a piece under a singer the release isn't credited to, matched for sure:
    its tracklist came from the release and has the song as hers"""
    piece = _frozen(conn, OTHER_SINGER, songs=[SONGS[1]], first=2, **HERE)
    _tracklist(conn, piece, RELEASE, [(SONGS[0], [SINGER]), (SONGS[1], [OTHER_SINGER])])
    conn.commit()
    return piece


def test_a_piece_under_another_singer_joins_and_goes_with_it(imported_conn, legacy_db):
    piece, album = _under_other_singer(imported_conn), _frozen(imported_conn, songs=SONGS[:1])
    assert [(c["id"], c["artist"]) for c in _preview(legacy_db, album)["merge_with"]] == [(piece, OTHER_SINGER)]
    out = _apply(legacy_db, album, merge_album_id=piece)
    assert (out["album_id"], out["filed_under"]) == (piece, FIRST), out
    assert _owner(imported_conn, piece) == FIRST
    assert _guests(imported_conn, piece) == [SINGER, OTHER_SINGER]
    assert _singers(imported_conn, piece) == {SONGS[0]: SINGER, SONGS[1]: OTHER_SINGER}


def test_the_answer_names_the_album_that_is_left(imported_conn, legacy_db):
    """merged into one piece, and that one had a third to join under its artist"""
    piece = _under_other_singer(imported_conn)
    theirs = _frozen(imported_conn, FIRST, songs=SONGS[2:], first=3)
    album = _frozen(imported_conn, songs=SONGS[:1])
    out = _apply(legacy_db, album, merge_album_id=piece)
    assert (out["album_id"], out["merged_album_id"], out["filed_under"]) == (theirs, album, FIRST), out
    assert _singers(imported_conn, theirs) == {SONGS[0]: SINGER, SONGS[1]: OTHER_SINGER, SONGS[2]: None}


def test_the_routes_carry_it(api, monkeypatch):  # noqa: F811
    client, db, _ids = api
    monkeypatch.setattr(V, "primary_source", lambda: "deezer")
    monkeypatch.setattr(V, "search_source_albums", lambda name, artist, _t: [] if artist else [_release()])
    monkeypatch.setattr(V, "fetch_release_facts", lambda *_a: FACTS)
    monkeypatch.setattr("core.imports.reassign_service.target_tracks", _tracks)
    monkeypatch.setattr("core.library2.provider_credits.schedule_match_credits", lambda *a, **k: None)
    monkeypatch.setattr("core.imports.album_link.lookup_album_link", lambda _t: None)
    conn = db._get_connection()
    album = _frozen(conn)
    conn.close()
    base = f"/api/library/v2/albums/{album}/versions"
    (deezer, _mb) = client.get(base, query_string={"q": "frozen"}).get_json()["groups"]
    assert deezer["versions"][0]["by"] == BY
    pick = {"source": "deezer", "release_id": RELEASE, "title": "Frozen II"}
    assert client.post(f"{base}/preview", json=pick).get_json()["moves_to"] == FIRST
    done = client.post(f"{base}/apply", json={**pick, "version": {"title": "Frozen II"}})
    assert done.status_code == 200 and done.get_json()["filed_under"] == FIRST
