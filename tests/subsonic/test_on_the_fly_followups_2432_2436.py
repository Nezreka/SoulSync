"""follow-ups to the on-the-fly songs (#2422 to #2425): a listed song isn't
pruned (#2432), one listen is one play (#2433), the fast start checks its
match (#2434), deezer / itunes songs keep their id (#2435), and an album
links only through its artist, with restricted profiles left out (#2436)."""
from __future__ import annotations

import time
from types import SimpleNamespace

from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase


def _db(tmp_path):
    return MusicDatabase(str(tmp_path / "m.db"))


def test_a_song_listed_again_is_not_pruned_2432(tmp_path):
    mdb = _db(tmp_path)
    row = OTF.register_track(mdb, title="Old Song", artist="Someone")
    with mdb._get_connection() as conn:
        conn.execute("UPDATE subsonic_otf_tracks SET created_at = ? WHERE id = ?",
                     (time.time() - 8 * 86400, row["id"]))
        conn.commit()
    again = OTF.register_track(mdb, title="Old Song", artist="Someone")   # listed today
    assert again["id"] == row["id"]
    OTF.prune_expired(mdb, ttl=7)
    assert OTF.get_track(mdb, row["id"]) is not None


def test_the_stream_and_its_scrobble_are_one_play_2433(tmp_path):
    mdb = _db(tmp_path)
    row = OTF.register_track(mdb, title="Heard Once", artist="Someone", duration_ms=200000)
    OTF.record_play(mdb, row["id"])                                  # the stream start
    after = OTF.record_play(mdb, row["id"], same_listen_ok=True)    # its scrobble
    assert after["play_count"] == 1
    with mdb._get_connection() as conn:                               # a real replay, later
        conn.execute("UPDATE subsonic_otf_tracks SET last_played_at = ? WHERE id = ?",
                     (time.time() - 3600, row["id"]))
        conn.commit()
    assert OTF.record_play(mdb, row["id"], same_listen_ok=True)["play_count"] == 2


def test_the_fast_start_only_takes_a_close_match_2434():
    pick = OTF._best_candidate
    unrelated = {"title": "Top 100 Mix 2024", "channel": "Mixes", "duration": 7200}
    live = {"title": "Real Artist - Real Song (Live at Wembley)", "channel": "Real Artist", "duration": 205}
    right = {"title": "Real Song", "channel": "Real Artist - Topic", "duration": 201}
    assert pick([unrelated], "Real Song", "Real Artist", 200000) is None
    assert pick([live], "Real Song", "Real Artist", 200000) is None
    assert pick([unrelated, live, right], "Real Song", "Real Artist", 200000) is right
    long = dict(right, duration=420)                                 # an extended video
    assert pick([long], "Real Song", "Real Artist", 200000) is None


def test_a_promoted_deezer_song_keeps_its_id_2435(monkeypatch):
    from api import subsonic as API
    seen = {}
    db = SimpleNamespace(get_profile=lambda pid: {"id": pid},
                         add_to_wishlist_detailed=lambda **kw: seen.update(kw) or {"status": "created"})
    monkeypatch.setattr(OTF, "mark_promoted", lambda *a, **k: True)
    monkeypatch.setattr(OTF, "promote_wishlist", lambda cfg: True)
    import core.permission_store as PS
    monkeypatch.setattr(PS, "music_rights", lambda db, p: {"mode": "download"})
    ctx = SimpleNamespace(db=db, profile_id=1, device={"name": "phone"})
    row = {"id": 2, "title": "Harder, Better, Faster, Stronger", "artist": "Daft Punk",
           "spotify_id": None, "provider": "deezer", "provider_id": "3135556"}
    API._promote_otf(ctx, row, "test")
    data = seen["spotify_track_data"]
    assert data["id"] == "3135556" and data["provider"] == "deezer"


def test_an_album_links_only_through_its_artist_2436(tmp_path):
    from tests.subsonic.test_on_the_fly_2422_2425 import _seed_library_track
    mdb = _db(tmp_path)
    _seed_library_track(mdb, artist="Queen", album="Greatest Hits", title="Bohemian Rhapsody")
    with mdb._get_connection() as conn:
        assert "album_id" not in OTF.lookup_library_ids(conn, "Some Unowned Band", "Greatest Hits")
        assert "album_id" in OTF.lookup_library_ids(conn, "Queen", "Greatest Hits")


def test_restricted_profiles_get_no_unowned_songs_2436(monkeypatch):
    from api import subsonic as API
    import core.permission_store as PS
    monkeypatch.setattr(OTF, "enabled", lambda cfg: True)
    db = SimpleNamespace(get_profile=lambda pid: {"id": pid})
    monkeypatch.setattr(PS, "music_rights", lambda db, p: {"mode": "none"})
    assert API._otf_on(SimpleNamespace(db=db, profile_id=2, hide_explicit=False)) is False
    monkeypatch.setattr(PS, "music_rights", lambda db, p: {"mode": "stream"})
    assert API._otf_on(SimpleNamespace(db=db, profile_id=2, hide_explicit=True)) is False
    assert API._otf_on(SimpleNamespace(db=db, profile_id=2, hide_explicit=False)) is True


class _FakeYDL:
    """yt-dlp stand-in: a flat search returns the entries, a download writes
    the audio where outtmpl says"""
    calls = []

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, target, download=False):
        _FakeYDL.calls.append((target, download))
        if str(target).startswith("ytsearch"):
            return {"entries": [
                {"id": "wrong1", "title": "Top 100 Mix", "channel": "Mixes", "duration": 7200},
                {"id": "right1", "title": "Real Song", "channel": "Real Artist - Topic", "duration": 201},
            ]}
        if download:
            import os
            out = self.opts["outtmpl"].replace("%(id)s", "right1").replace("%(ext)s", "m4a")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as f:
                f.write(b"\x00" * 2048)
        return {"id": "right1"}


def test_the_default_downloader_fetches_the_checked_video_2431(tmp_path):
    mdb = _db(tmp_path)
    row = OTF.register_track(mdb, title="Real Song", artist="Real Artist", duration_ms=200000)
    _FakeYDL.calls = []
    path = OTF._default_downloader(row, str(tmp_path / "cache"), ydl_factory=_FakeYDL)
    assert path and path.endswith(f"otf-{row['id']}.m4a")
    import os
    assert os.path.getsize(path) > 0
    downloaded = [t for t, dl in _FakeYDL.calls if dl]
    assert downloaded == ["https://www.youtube.com/watch?v=right1"]   # the match, not the first hit
    # no staging dir is left in the cache
    assert [p.name for p in (tmp_path / "cache").iterdir()] == [os.path.basename(path)]


def test_the_downloader_gives_up_without_a_close_match_2431(tmp_path):
    class Nothing(_FakeYDL):
        def extract_info(self, target, download=False):
            return {"entries": [{"id": "x", "title": "Unrelated", "channel": "Other", "duration": 50}]}
    mdb = _db(tmp_path)
    row = OTF.register_track(mdb, title="Real Song", artist="Real Artist", duration_ms=200000)
    assert OTF._default_downloader(row, str(tmp_path / "cache"), ydl_factory=Nothing) is None


def test_the_match_check_reads_any_script_collabs_and_whole_words_2437():
    pick = OTF._best_candidate
    assert OTF._fold("命に嫌われている。") == "命に嫌われている"
    jp = {"title": "命に嫌われている。", "channel": "カンザキイオリ - Topic", "duration": 300}
    assert pick([jp], "命に嫌われている。", "カンザキイオリ", 300000) is jp
    collab = {"title": "Get Lucky", "channel": "Daft Punk - Topic", "duration": 248}
    assert pick([collab], "Get Lucky", "Daft Punk, Pharrell Williams", 248000) is collab
    oliver = {"title": "Life Goes On", "channel": "Oliver Tree - Topic", "duration": 162}
    assert pick([oliver], "Life Goes On", "Oliver Tree", 162000) is oliver
    disco = {"title": "Discovery Channel Theme", "channel": "Some Band", "duration": 180}
    assert pick([disco], "Discovery Channel Theme", "Some Band", 180000) is disco
    live = {"title": "One More Time (Live)", "channel": "Daft Punk", "duration": 320}
    assert pick([live], "One More Time", "Daft Punk", 320000) is None


def test_a_scrobbling_app_counts_at_the_scrobble_not_the_stream_start_2439(monkeypatch):
    """feishin loads the next song early: its stream starts long before the
    song plays, so for an app that scrobbles the play counts at the scrobble"""
    from flask import Flask

    from api import subsonic as API
    store = {}
    db = SimpleNamespace(get_metadata=lambda k: store.get(k), set_metadata=lambda k, v: store.__setitem__(k, v))
    monkeypatch.setattr(API, "_scrobblers", None)
    app = Flask(__name__)
    feishin = SimpleNamespace(db=db, device={"id": 7})
    with app.test_request_context("/rest/stream?c=Feishin"):
        assert API._counts_at_stream_start(feishin) is True        # not known yet
        API._mark_scrobbler(feishin)
        assert API._counts_at_stream_start(feishin) is False       # now: at its scrobble
    with app.test_request_context("/rest/stream?c=SomeOtherApp"):
        assert API._counts_at_stream_start(feishin) is True        # another app on that device
    # remembered across a restart
    monkeypatch.setattr(API, "_scrobblers", None)
    with app.test_request_context("/rest/stream?c=feishin"):
        assert API._counts_at_stream_start(feishin) is False


def test_an_app_that_posts_its_calls_is_known_by_its_form_2440(monkeypatch):
    """feishin sends every call, the scrobble too, as a form POST: its client
    name is in the form, not the query string"""
    from flask import Flask

    from api import subsonic as API
    store = {}
    db = SimpleNamespace(get_metadata=lambda k: store.get(k), set_metadata=lambda k, v: store.__setitem__(k, v))
    monkeypatch.setattr(API, "_scrobblers", None)
    app = Flask(__name__)
    feishin = SimpleNamespace(db=db, device={"id": 1})
    with app.test_request_context("/rest/scrobble.view", method="POST", data={"c": "Feishin", "id": "otf-1"}):
        API._mark_scrobbler(feishin)
    with app.test_request_context("/rest/stream.view", method="POST", data={"c": "Feishin", "id": "otf-2"}):
        assert API._counts_at_stream_start(feishin) is False
    assert "1:feishin" in store["subsonic_scrobbling_clients"]
