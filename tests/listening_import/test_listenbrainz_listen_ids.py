"""listens to listenbrainz carry the library track's musicbrainz ids, isrc,
length and number, only when the play really is that track"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.listening_stats_worker import ListeningStatsWorker
from database.music_database import MusicDatabase
from tests import lib2_seed

REC = "b1a9c0e9-d987-4042-ae91-78d6a3267d69"
REL = "0e9a1a3b-0bb8-4d6b-a0e8-2f6d8c9e1e0a"
RG = "a0a8f3f2-7c5f-4b5c-9e57-2a1b6f0c9d11"
ART = "66fc5bf8-daa4-4241-b378-9bc9077939d2"


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "music.db"))


def _seed(db, *, title="Schism", artist="Tool"):
    conn = db._get_connection()
    tid = lib2_seed.track(conn, artist, "Lateralus", title, track_number=6, duration=403_000,
                          isrc="USVI20100331", musicbrainz_id=REC,
                          album_cols={"musicbrainz_id": REL, "musicbrainz_release_group_id": RG})
    conn.execute("UPDATE lib2_artists SET musicbrainz_id = ? WHERE name = ?", (ART, artist))
    conn.commit()
    conn.close()
    return tid


def _play(db, title, artist, tid):
    db.insert_listening_events([{"track_id": f"t-{title}", "title": title, "artist": artist, "album": "Lateralus",
                                 "played_at": "2026-12-01 10:00:00", "duration_ms": 1, "server_source": "soulsync",
                                 "profile_id": 1, "scrobble_eligible": 1, "lib2_track_id": tid}])


def _worker(db):
    cfg = {"listenbrainz.scrobble_enabled": True, "listenbrainz.token": "tok"}
    return ListeningStatsWorker(db, SimpleNamespace(get=lambda k, d=None: cfg.get(k, d)), None)


def _rows(w):
    from core.listening_scope import owner_clause
    return w._unscrobbled("scrobbled_listenbrainz", owner_clause(1), None, 50)


def test_a_play_of_the_library_track_carries_its_ids(db):
    tid = _seed(db)
    _play(db, "Schism", "Tool", tid)
    w = _worker(db)
    rows = _rows(w)
    info = w._listen_ids(rows)[rows[0][0]]
    assert info == {"recording_mbid": REC, "release_mbid": REL, "release_group_mbid": RG, "artist_mbids": [ART],
                    "isrc": "USVI20100331", "duration_ms": 403_000, "tracknumber": 6}
    listens = w._as_listens(rows, w._listen_ids(rows))
    assert listens[0]["additional_info"]["recording_mbid"] == REC


def test_a_play_linked_to_the_wrong_track_sends_no_ids(db):
    tid = _seed(db)
    _play(db, "Parabola", "Tool", tid)        # linked by mistake: another song
    _play(db, "Schism", "A Perfect Circle", tid)
    w = _worker(db)
    assert w._listen_ids(_rows(w)) == {}


def test_a_featured_credit_still_counts_as_the_artist(db):
    tid = _seed(db)
    _play(db, "Schism", "Tool feat. Someone", tid)
    w = _worker(db)
    assert w._listen_ids(_rows(w))


def test_every_listen_says_it_came_from_soulsync_with_only_real_ids(monkeypatch):
    from core import listenbrainz_client as L
    c = L.ListenBrainzClient.__new__(L.ListenBrainzClient)
    c.base_url = "https://api.listenbrainz.org/1"
    c.token = "tok"
    monkeypatch.setattr(c, "is_authenticated", lambda: True)
    sent = []
    monkeypatch.setattr(c, "_make_request_with_retry",
                        lambda m, url, json=None, **k: sent.append(json) or SimpleNamespace(status_code=200, ok=True,
                                                                                            json=lambda: {}))
    assert c.submit_listens([
        {"artist": "Tool", "track": "Schism", "timestamp": 1700000000,
         "additional_info": {"recording_mbid": REC, "isrc": "", "artist_mbids": []}},
        {"artist": "Soen", "track": "Lotus", "timestamp": 1700000100},
    ])
    metas = [p["track_metadata"]["additional_info"] for p in sent[0]["payload"]]
    assert metas == [{"recording_mbid": REC, "submission_client": "SoulSync"}, {"submission_client": "SoulSync"}]
