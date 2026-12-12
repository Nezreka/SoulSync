"""#2563: a music app shows an album's missing tracks and plays them on the
fly, by the Missing list's own rule (from the reporter's repro and prototype)."""

from __future__ import annotations

from contextlib import closing

from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth


def _album(mdb):
    s = Seed(mdb)
    a = s.artist("Known Artist")
    al = s.album(a, "Known Album", year=2024)
    ids = {
        "owned": s.track(al, "Owned Song", n=1, duration=210000, path="/music/owned.flac"),
        "missing": s.track(al, "Missing Song", n=2, duration=200000, path=False),
        "gone": s.track(al, "Gone Song", n=3, path="/music/gone.mp3", file_state="missing_confirmed"),
        "suspected": s.track(al, "Suspected Song", n=4, path="/music/sus.mp3", file_state="missing_suspected"),
    }
    return al, ids


_auths = {}


def _get(mdb, cfg, method, data):
    if str(mdb.database_path) not in _auths:
        _auths[str(mdb.database_path)] = _make_auth(mdb)[1]
    auth = _auths[str(mdb.database_path)]
    app = _make_app(mdb, cfg)
    with app.test_client() as c:
        return c.post(f"/rest/{method}", data={**auth, **data}).get_json()["subsonic-response"]


def _songs(resp):
    alb = resp["album"]
    return alb["songCount"], [(s.get("track"), s["title"], s["id"][:3]) for s in alb.get("song", [])]


ON = {"music_apps.on_the_fly_enabled": True, "music_apps.show_missing_album_tracks": True}


def test_missing_tracks_show_in_order_as_on_the_fly_songs(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    al, _ids = _album(mdb)
    count, songs = _songs(_get(mdb, ON, "getAlbum", {"id": "al-%d" % al}))
    # a suspected-missing file still counts as a file, like Missing says, so
    # it isn't streamed from elsewhere (and the library holds it back too)
    assert songs == [(1, "Owned Song", "tr-"), (2, "Missing Song", "otf"), (3, "Gone Song", "otf")]
    assert count == 3


def test_off_unless_both_switches_are_on(tmp_path):
    for cfg in ({"music_apps.on_the_fly_enabled": True},
                {"music_apps.on_the_fly_enabled": False, "music_apps.show_missing_album_tracks": True}):
        mdb = MusicDatabase(str(tmp_path / ("a.db" if len(cfg) == 1 else "b.db")))
        al, _ids = _album(mdb)
        count, songs = _songs(_get(mdb, cfg, "getAlbum", {"id": "al-%d" % al}))
        assert [t for t, _n, _k in songs] == [1] and count == 1


def test_a_missing_song_keeps_its_album_link(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    al, _ids = _album(mdb)
    resp = _get(mdb, ON, "getAlbum", {"id": "al-%d" % al})
    missing = next(s for s in resp["album"]["song"] if s["title"] == "Missing Song")
    assert missing["albumId"] == "al-%d" % al and missing["parent"] == "al-%d" % al
    song = _get(mdb, ON, "getSong", {"id": missing["id"]})["song"]
    assert song["title"] == "Missing Song" and song["albumId"] == "al-%d" % al


def test_one_track_row_one_on_the_fly_row(tmp_path):
    """two editions with the same titles don't share one on-the-fly row"""
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    s = Seed(mdb)
    a = s.artist("Known Artist")
    one = s.album(a, "Album")
    two = s.album(a, "Album (Deluxe)")
    s.track(one, "Have", n=1)
    s.track(two, "Have", n=1)
    s.track(one, "Same", n=2, path=False)
    s.track(two, "Same", n=2, path=False)
    ids = set()
    for al in (one, two):
        resp = _get(mdb, ON, "getAlbum", {"id": "al-%d" % al})
        ids.update(x["id"] for x in resp["album"]["song"] if x["title"] == "Same")
    assert len(ids) == 2


def test_starring_a_missing_song_wants_its_track_row(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    al, ids = _album(mdb)
    resp = _get(mdb, {**ON, "music_apps.on_the_fly_promote_wishlist": True}, "getAlbum", {"id": "al-%d" % al})
    missing = next(x for x in resp["album"]["song"] if x["title"] == "Missing Song")
    _get(mdb, {**ON, "music_apps.on_the_fly_promote_wishlist": True}, "star", {"id": missing["id"]})
    with closing(mdb._get_connection()) as conn:
        assert conn.execute("SELECT monitored FROM lib2_tracks WHERE id = ?", (ids["missing"],)).fetchone()[0] == 1
        # wanted on the album that has the slot, not a second wish under its name
        assert conn.execute("SELECT COUNT(*) FROM lib2_albums").fetchone()[0] == 1
