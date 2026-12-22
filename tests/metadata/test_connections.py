"""Who is in the band and who made the album (core/metadata/connections.py),
and the two routes the pages ask for it."""

from __future__ import annotations

import pytest

from core.metadata import connections as C
from tests.lib2_seed import row_conn

flask = pytest.importorskip("flask")

BAND = "00000000-0000-4000-8000-000000000001"
SINGER = "00000000-0000-4000-8000-000000000002"
DRUMMER = "00000000-0000-4000-8000-000000000003"
OTHER = "00000000-0000-4000-8000-000000000004"
RELEASE = "00000000-0000-4000-8000-0000000000aa"
GROUP = "00000000-0000-4000-8000-0000000000bb"


def _rel(kind, mbid, name, *, direction="backward", **more):
    return {"type": kind, "direction": direction, "artist": {"id": mbid, "name": name}, **more}


BAND_ANSWER = {"id": BAND, "name": "The Band", "relations": [
    _rel("member of band", DRUMMER, "Dee Drummer", attributes=["drums (drum set)"], begin="1990", end="1994",
         ended=True),
    _rel("member of band", SINGER, "Sue Singer", attributes=["lead vocals", "original"], begin="1990"),
    _rel("member of band", SINGER, "Sue Singer", attributes=["guitar"], begin="1995-02"),
    _rel("founder", SINGER, "Sue Singer"),
    _rel("tribute", OTHER, "The Bandits"),
    _rel("collaboration", OTHER, "Both Of Us", direction="forward"),
    _rel("member of band", "00000000-0000-4000-8000-000000000009", "[unknown]"),
    {"type": "official homepage", "url": {"resource": "https://example.org"}},
]}

RELEASE_ANSWER = {
    "id": RELEASE,
    "relations": [_rel("producer", OTHER, "Pat Producer", attributes=["executive"]),
                  _rel("photography", DRUMMER, "Dee Drummer"),
                  _rel("copyright", OTHER, "Pat Producer")],
    "media": [
        {"position": 1, "tracks": [
            {"position": 1, "recording": {"relations": [
                _rel("instrument", DRUMMER, "Dee Drummer", attributes=["drums (drum set)"]),
                {"type": "performance", "work": {"relations": [_rel("composer", SINGER, "Sue Singer"),
                                                               _rel("lyricist", SINGER, "Sue Singer")]}}]}},
            {"position": 2, "recording": {"relations": [
                _rel("instrument", DRUMMER, "Dee Drummer", attributes=["drums (drum set)"]),
                _rel("vocal", SINGER, "Sue Singer", attributes=["guest", "background vocals"])]}}]},
        {"position": 2, "tracks": [
            {"position": 1, "recording": {"relations": [
                _rel("instrument", DRUMMER, "Dee Drummer", attributes=["drums (drum set)"]),
                _rel("vocal", SINGER, "Sue Singer"),
                _rel("mix", OTHER, "Pat Producer")]}}]},
    ],
}


# ── reading an answer ────────────────────────────────────────────────────────

def test_a_band_lists_its_members_once_with_every_role():
    found = C.parse_connections(BAND_ANSWER)
    # the ones still in it first; "original" is not an instrument
    assert found["members"] == [
        {"mbid": SINGER, "name": "Sue Singer", "roles": ["lead vocals", "guitar"], "current": True,
         "years": [{"from": "1990", "to": None}, {"from": "1995", "to": None}]},
        {"mbid": DRUMMER, "name": "Dee Drummer", "roles": ["drums (drum set)"], "current": False,
         "years": [{"from": "1990", "to": "1994"}]},
    ]
    assert found["member_of"] == []


def test_related_acts_leave_out_tributes_and_people_already_listed():
    # the singer founded the band too, and a tribute act isn't a connection
    assert C.parse_connections(BAND_ANSWER)["related"] == [
        {"mbid": OTHER, "name": "Both Of Us", "how": "collaboration"}]


def test_a_person_lists_the_bands_they_are_in():
    found = C.parse_connections({"relations": [
        _rel("member of band", BAND, "The Band", direction="forward", begin="1990"),
        _rel("is person", OTHER, "Solo Sue", direction="backward")]})
    assert [(b["name"], b["current"]) for b in found["member_of"]] == [("The Band", True)]
    assert (found["members"], [r["how"] for r in found["related"]]) == ([], ["same person"])


def test_an_albums_credits_by_what_they_did():
    groups = {g["group"]: g["people"] for g in C.parse_credits(RELEASE_ANSWER)}
    assert list(groups) == ["performers", "writers", "production", "engineering", "artwork"]
    # on every track: no list of tracks. two discs: "2-1" is disc 2
    assert groups["performers"] == [
        {"mbid": DRUMMER, "name": "Dee Drummer", "roles": ["drums (drum set)"], "tracks": None},
        {"mbid": SINGER, "name": "Sue Singer", "roles": ["background vocals", "vocals"], "tracks": ["1-2", "2-1"]}]
    # the writers hang off the song the recording plays
    assert groups["writers"] == [
        {"mbid": SINGER, "name": "Sue Singer", "roles": ["composer", "lyrics"], "tracks": ["1-1"]}]
    assert groups["production"][0]["roles"] == ["executive producer"]
    assert groups["engineering"][0]["tracks"] == ["2-1"]


def test_the_pressing_read_for_a_release_group():
    def release(name, status, date, tracks):
        return {"id": name, "status": status, "date": date, "media": [{"track-count": tracks}]}

    rows = [release("bootleg", "Bootleg", "1989", 10), release("deluxe", "Official", "1990", 20),
            release("reissue", "Official", "2001", 10), release("first", "Official", "1991", 10)]
    assert C.pick_release(rows, 10) == "first"
    assert C.pick_release(rows, 0) == "deluxe"
    assert C.pick_release([], 10) is None


# ── the cache ────────────────────────────────────────────────────────────────

class _Db:
    def __init__(self, path):
        self.path = path

    def _get_connection(self):
        return row_conn(self.path)

    def get_blocklist(self, profile_id, entity_type=None):
        return self.blocks

    blocks: list = []


class _Client:
    """MusicBrainz, answering from a dict and counting what it was asked."""

    def __init__(self):
        self.answers, self.asked, self.down = {}, [], False

    @staticmethod
    def _sanitize_mbid(mbid):
        return str(mbid or "").strip().lower() or None

    def _answer(self, kind, mbid):
        self.asked.append((kind, mbid))
        if self.down:
            raise TimeoutError("read timed out")
        return self.answers.get(mbid)

    def get_artist(self, mbid, includes=None, raise_on_error=False):
        assert includes == ["artist-rels"] and raise_on_error
        return self._answer("artist", mbid)

    def get_release(self, mbid, includes=None, raise_on_error=False):
        assert "work-level-rels" in includes and raise_on_error
        return self._answer("release", mbid)

    def browse_release_group_releases(self, mbid):
        self.asked.append(("group", mbid))
        return [] if self.down else self.answers.get(mbid, [])

    def search_artist(self, name, limit=5, strict=True, raise_on_error=False):
        return self._answer("search", name) or []


@pytest.fixture
def world(tmp_path, monkeypatch):
    """(client, MusicBrainz, db path) with The Band in the library."""
    import api.artist_detail as ad
    import core.musicbrainz_service as mbs
    from api.library_v2 import register_library_v2_routes
    from core.library2.schema import ensure_library_v2_schema

    path = str(tmp_path / "lib2.db")
    conn = row_conn(path)
    ensure_library_v2_schema(conn)
    conn.execute("""CREATE TABLE musicbrainz_cache (
        id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, entity_name TEXT NOT NULL, artist_name TEXT,
        musicbrainz_id TEXT, metadata_json TEXT, match_confidence INTEGER, last_updated TIMESTAMP,
        UNIQUE(entity_type, entity_name, artist_name))""")
    conn.execute("INSERT INTO lib2_artists(id, name, name_key, musicbrainz_id, monitored) "
                 "VALUES(1, 'The Band', 'the band', ?, 1)", (BAND,))
    conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title, musicbrainz_id) VALUES(10, 1, 'First', ?)",
                 (RELEASE,))
    conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title, musicbrainz_release_group_id, "
                 "expected_track_count) VALUES(11, 1, 'Second', ?, 3)", (GROUP,))
    conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title) VALUES(12, 1, 'Third')")
    conn.commit()
    conn.close()
    db = _Db(path)
    service = mbs.MusicBrainzService(db)
    service.mb_client = brainz = _Client()
    brainz.answers = {BAND: BAND_ANSWER, RELEASE: RELEASE_ANSWER}
    monkeypatch.setattr(mbs, "get_musicbrainz_service", lambda: service)
    monkeypatch.setattr(ad, "get_database", lambda: db)
    app = flask.Flask(__name__)
    app.register_blueprint(ad.bp)
    register_library_v2_routes(app, get_database=lambda: db, config_get=lambda key, default=None: default,
                               config_manager=None, profile_id_getter=lambda: 1,
                               profile_page_allowed_getter=lambda page: True)
    return app.test_client(), brainz, path


def _connections(client, **query):
    answer = client.get("/api/artist/x/connections", query_string=query)
    assert answer.status_code == 200
    return answer.get_json()


def _edit(path, sql, *args):
    conn = row_conn(path)
    conn.execute(sql, args)
    conn.commit()
    conn.close()


def test_connections_are_asked_once_and_kept(world):
    client, brainz, _path = world
    first = _connections(client, mbid=BAND)
    assert (first["success"], first["mbid"]) == (True, BAND)
    assert [m["name"] for m in first["members"]] == ["Sue Singer", "Dee Drummer"]
    assert _connections(client, mbid=BAND) == first
    assert brainz.asked == [("artist", BAND)]


def test_an_artist_with_none_is_kept_too_but_an_outage_is_not(world):
    client, brainz, _path = world
    brainz.down = True
    away = _connections(client, mbid=BAND)
    assert (away["success"], away["members"]) == (False, [])
    brainz.down = False
    assert len(_connections(client, mbid=BAND)["members"]) == 2
    brainz.answers[OTHER] = {"id": OTHER, "relations": []}
    for _ in range(2):
        assert _connections(client, mbid=OTHER)["success"] is True
    assert brainz.asked.count(("artist", OTHER)) == 1


def test_an_answer_in_an_older_shape_is_read_again(world, monkeypatch):
    client, brainz, _path = world
    _connections(client, mbid=BAND)
    monkeypatch.setattr(C, "_VERSION", C._VERSION + 1)
    _connections(client, mbid=BAND)
    assert brainz.asked == [("artist", BAND)] * 2


def test_a_page_with_only_a_name_finds_the_id(world):
    client, brainz, _path = world
    # the library's own id: MusicBrainz isn't searched
    assert _connections(client, name="the band")["mbid"] == BAND
    assert brainz.asked == [("artist", BAND)]
    # two artists of that name: no guess
    brainz.answers["Twins"] = [{"id": OTHER, "name": "Twins", "score": 100}, {"id": SINGER, "name": "Twins", "score": 99}]
    assert _connections(client, name="Twins") == {
        "success": True, "mbid": None, "members": [], "member_of": [], "related": []}


def test_a_member_in_the_library_opens_there(world):
    client, _brainz, path = world
    # by id; by name when that row was never matched; not a namesake with another id
    _edit(path, "INSERT INTO lib2_artists(id, name, name_key, musicbrainz_id, monitored) "
                "VALUES(2, 'S. Singer', 's. singer', ?, 1)", SINGER)
    _edit(path, "INSERT INTO lib2_artists(id, name, name_key, monitored) VALUES(3, 'Dee Drummer', 'dee drummer', 1)")
    _edit(path, "INSERT INTO lib2_artists(id, name, name_key, musicbrainz_id, monitored) "
                "VALUES(4, 'Both Of Us', 'both of us', ?, 1)", GROUP)
    found = _connections(client, mbid=BAND)
    assert {m["name"]: m["library_id"] for m in found["members"]} == {"Sue Singer": 2, "Dee Drummer": 3}
    assert found["related"][0]["library_id"] is None


def test_a_catalogue_row_nobody_has_is_not_the_library(world):
    client, _brainz, path = world
    _edit(path, "INSERT INTO lib2_artists(id, name, name_key, musicbrainz_id, monitored) "
                "VALUES(2, 'Sue Singer', 'sue singer', ?, 0)", SINGER)
    assert _connections(client, mbid=BAND)["members"][0]["library_id"] is None


def test_a_blocked_artist_is_left_out(world, monkeypatch):
    client, _brainz, _path = world
    monkeypatch.setattr(_Db, "blocks", [{"name": "Someone", "musicbrainz_id": SINGER}])
    assert [m["name"] for m in _connections(client, mbid=BAND)["members"]] == ["Dee Drummer"]


# ── an album's credits ───────────────────────────────────────────────────────

def _credits(client, album):
    answer = client.get(f"/api/library/v2/albums/{album}/credits")
    return answer.status_code, answer.get_json()


def test_an_albums_credits_are_asked_once(world):
    client, brainz, _path = world
    status, body = _credits(client, 10)
    assert (status, body["success"], body["release"]) == (200, True, RELEASE)
    writers = next(g for g in body["groups"] if g["group"] == "writers")
    assert writers["people"] == [{"mbid": SINGER, "name": "Sue Singer", "roles": ["composer", "lyrics"],
                                  "tracks": ["1-1"], "library_id": None}]
    assert _credits(client, 10)[1] == body
    assert brainz.asked == [("release", RELEASE)]


def test_an_album_known_by_its_group_reads_a_pressing_of_the_same_length(world):
    client, brainz, _path = world
    brainz.answers[GROUP] = [{"id": OTHER, "status": "Official", "date": "1990", "media": [{"track-count": 9}]},
                             {"id": RELEASE, "status": "Official", "date": "1995", "media": [{"track-count": 3}]}]
    assert _credits(client, 11)[1]["release"] == RELEASE
    assert brainz.asked == [("group", GROUP), ("release", RELEASE)]


def test_a_group_outage_is_asked_again(world):
    client, brainz, _path = world
    brainz.down = True
    assert _credits(client, 11)[1]["success"] is False
    brainz.down = False
    brainz.answers[GROUP] = [{"id": RELEASE, "status": "Official", "media": [{"track-count": 3}]}]
    assert _credits(client, 11)[1]["success"] is True


def test_an_album_musicbrainz_doesnt_know_asks_nothing(world):
    client, brainz, _path = world
    assert _credits(client, 12) == (200, {"success": True, "release": None, "groups": []})
    assert brainz.asked == []
    assert _credits(client, 999)[0] == 404


def test_the_real_client_tells_an_outage_from_a_missing_release(monkeypatch):
    import requests

    import core.musicbrainz_client as mbc

    monkeypatch.setattr(mbc, "_wait_for_musicbrainz_slot", lambda *args: None)
    client = mbc.MusicBrainzClient()

    def answers(status):
        response = requests.Response()
        response.status_code = status

        def _get(path, *, params=None):
            if status is None:
                raise requests.Timeout("read timed out")
            return response
        return _get

    monkeypatch.setattr(client, "_get", answers(404))
    assert client.get_release(RELEASE, raise_on_error=True) is None
    monkeypatch.setattr(client, "_get", answers(500))
    assert client.get_release(RELEASE) is None
    with pytest.raises(requests.HTTPError):
        client.get_release(RELEASE, raise_on_error=True)
