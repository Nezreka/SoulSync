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
