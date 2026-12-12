"""#2566: stars on an on-the-fly song from a music app count as discovery
feedback on its artist, since there's no library row to rate."""

from __future__ import annotations

from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth


def _rate(tmp_path, stars):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    pid, auth = _make_auth(mdb)
    otf = OTF.register_track(mdb, title="Rec Song", artist="New Artist", album="Rec Album",
                             duration_ms=200000)
    app = _make_app(mdb, {"music_apps.on_the_fly_enabled": True})
    with app.test_client() as c:
        r = c.post("/rest/setRating", data={**auth, "id": "otf-%d" % otf["id"], "rating": stars}).get_json()
    mdb.test_profile = pid
    return mdb, r["subsonic-response"]


def _feedback(mdb):
    # the app's own profile, the one the device belongs to
    return [(f["kind"], f["entity_type"], f["name"])
            for f in mdb.get_discovery_feedback(mdb.test_profile) or []]


def test_low_stars_say_less_like_this(tmp_path):
    mdb, resp = _rate(tmp_path, 1)
    assert resp["status"] == "ok"
    assert _feedback(mdb) == [("less", "artist", "New Artist")]


def test_high_stars_say_more(tmp_path):
    mdb, _ = _rate(tmp_path, 5)
    assert _feedback(mdb) == [("more", "artist", "New Artist")]


def test_three_or_clearing_says_nothing(tmp_path):
    for stars in (0, 3):
        mdb, resp = _rate(tmp_path / str(stars), stars)
        assert resp["status"] == "ok"
        assert _feedback(mdb) == []
