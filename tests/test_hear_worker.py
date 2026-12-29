"""the Hear fingerprints: what's done, what's done again, and whose fault it is
when it doesn't work. on SoulSync's own tables, not made-up ones: the first
version read a column that isn't there.
"""

from __future__ import annotations

import base64
import hashlib

import pytest

from core.hear import client, store, worker as hear_worker


class Library:
    """a real library database with an artist and an album in it"""

    def __init__(self, path):
        from database.music_database import MusicDatabase
        self.db = MusicDatabase(str(path))
        with self.db._get_connection() as conn:
            conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'The Artist')")
            conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (1, 'The Album', 1)")
            conn.commit()

    def _get_connection(self):
        return self.db._get_connection()

    @property
    def database_path(self):
        return self.db.database_path

    def add_track(self, track_id=1, file_id=1, path="/music/song.flac", mbid="mbid-1", title="The Song"):
        with self._get_connection() as conn:
            conn.execute("INSERT INTO lib2_tracks (id, title, musicbrainz_id, duration, album_id) "
                         "VALUES (?, ?, ?, 200000, 1)", (track_id, title, mbid))
            conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (?, ?, ?)",
                         (file_id, track_id, path))
            conn.commit()


class FakeConfig:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


NODE = {"metasync.node_url": "http://localhost:8790", "metasync.local_api_key": "mn_local_x"}


@pytest.fixture()
def db(tmp_path):
    return Library(tmp_path / "hear.db")


def _worker(db, cfg, ingest, node=lambda: (True, {"tracks": 0})):
    return hear_worker.HearFingerprintWorker(
        db, cfg,
        extract=lambda path: (b"BLOB:" + path.encode(), 123),
        ingest=ingest,
        resolve=lambda stored: stored,
        gate=lambda: None,
        node=node,
    )


def _ok_ingest(calls):
    def ingest(**kw):
        calls.append(kw)
        return True, {}
    return ingest


def test_step_fingerprints_and_records_state_only_on_node_success(db):
    db.add_track()
    calls = []
    w = _worker(db, FakeConfig(NODE), _ok_ingest(calls))
    store.ensure_tables(db)
    assert w.step() is True
    assert len(calls) == 1
    kw = calls[0]
    assert kw["track_id"] == 1 and kw["recording_mbid"] == "mbid-1"
    assert kw["title"] == "The Song" and kw["artist"] == "The Artist" and kw["album"] == "The Album"
    assert kw["duration_s"] == 200.0 and kw["blob"] == b"BLOB:/music/song.flac"
    with db._get_connection() as conn:
        st = store.state_for(conn, 1)
    assert st["file_id"] == 1 and st["format_version"] == 1 and st["landmarks"] == 123
    assert st["error"] is None
    assert st["blob_digest"] == hashlib.sha256(b"BLOB:/music/song.flac").hexdigest()
    # an untouched song is not picked again
    assert w.step() is False and w.waiting == "all caught up"
    assert len(calls) == 1


def test_a_song_metasync_wont_have_is_that_songs_failure(db):
    """MetaSync is there and says no to this one: it's tried again another day,
    and the next song isn't held up"""
    db.add_track()
    w = _worker(db, FakeConfig(NODE), lambda **kw: (False, {"error": "blob too large"}))
    store.ensure_tables(db)
    assert w.step() is True
    with db._get_connection() as conn:
        st = store.state_for(conn, 1)
    assert "blob too large" in st["error"]
    assert st["format_version"] == 0 and st["attempts"] == 1


def test_metasync_going_off_in_the_middle_is_not_the_songs_fault(db):
    db.add_track()
    there = [(True, {}), (False, {"error": "node_unreachable"})]
    w = _worker(db, FakeConfig(NODE), lambda **kw: (False, {"error": "node_unreachable"}),
                node=lambda: there.pop(0) if len(there) > 1 else there[0])
    store.ensure_tables(db)
    assert w.step() is False and w.waiting == hear_worker.NOT_THERE
    with db._get_connection() as conn:
        assert store.state_for(conn, 1) is None
    # back again: the same song is the next one
    there[:] = [(True, {})]
    calls = []
    w._ingest = _ok_ingest(calls)
    w.wake()
    assert w.step() is True and calls[0]["track_id"] == 1


@pytest.mark.parametrize("answer, why", [
    ({"error": client.NO_HEAR}, hear_worker.TOO_OLD),
    ({"error": "node_unreachable"}, hear_worker.NOT_THERE),
])
def test_no_song_is_read_when_metasync_cant_take_it(db, answer, why):
    db.add_track()
    read = []
    w = _worker(db, FakeConfig(NODE), _ok_ingest([]), node=lambda: (False, answer))
    w._extract = lambda path: read.append(path) or (b"", 0)
    store.ensure_tables(db)
    assert w.step() is False and w.waiting == why
    assert read == []


def test_a_song_with_no_name_is_left_out(db):
    db.add_track(title="  ")
    db.add_track(track_id=2, file_id=2, path="/music/two.flac")
    calls = []
    w = _worker(db, FakeConfig(NODE), _ok_ingest(calls))
    store.ensure_tables(db)
    while w.step():
        pass
    assert [c["track_id"] for c in calls] == [2]


def test_the_server_stopping_leaves_the_song_for_next_time(db):
    db.add_track()
    from core.background_work.proc import Stopped

    def stopped(_path):
        raise Stopped("the server is stopping")

    w = _worker(db, FakeConfig(NODE), _ok_ingest([]))
    w._extract = stopped
    store.ensure_tables(db)
    assert w.step() is False
    with db._get_connection() as conn:
        assert store.state_for(conn, 1) is None


def test_replaced_file_refingerprints(db):
    db.add_track()
    calls = []
    w = _worker(db, FakeConfig(NODE), _ok_ingest(calls))
    store.ensure_tables(db)
    assert w.step() is True
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET file_state = 'deleted' WHERE id = 1")
        conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (2, 1, '/music/song-v2.flac')")
        conn.commit()
    assert w.step() is True
    assert calls[-1]["blob"] == b"BLOB:/music/song-v2.flac"
    with db._get_connection() as conn:
        assert store.state_for(conn, 1)["file_id"] == 2


def test_a_replaced_file_nobody_can_read_leaves_metasync(db, monkeypatch):
    db.add_track()
    gone = []
    monkeypatch.setattr(client, "remove", lambda cfg, *, track_id: gone.append(track_id) or (True, {}))
    w = _worker(db, FakeConfig(NODE), _ok_ingest([]))
    store.ensure_tables(db)
    assert w.step() is True
    for _ in range(hear_worker.MAX_ATTEMPTS):
        assert gone == []           # it may only be a drive having a bad day
        w._failed(1, 2, "broken")
    assert gone == [1]
    with db._get_connection() as conn:
        state = store.state_for(conn, 1)
    assert state["blob_digest"] is None and state["error"] == "broken"
    w._failed(1, 2, "broken")       # it's told once
    assert gone == [1]


def test_no_node_configured_waits_and_does_nothing(db):
    db.add_track()
    calls = []
    w = _worker(db, FakeConfig({}), _ok_ingest(calls))
    store.ensure_tables(db)
    assert w.step() is False
    assert "MetaSync" in (w.waiting or "")
    assert calls == []


def test_it_starts_by_itself_for_a_small_library_and_asks_for_a_big_one(db, monkeypatch):
    db.add_track()
    db.add_track(track_id=2, file_id=2, path="/music/two.flac")

    def why(values):
        return hear_worker.HearFingerprintWorker(db, FakeConfig(values)).why_off()

    assert why(NODE) is None
    assert why({}) == hear_worker.NOT_SET_UP
    assert why(NODE | {"hear.compute_enabled": False}) == "switched off"
    assert why(NODE | {"hear.compute_enabled": "false"}) == "switched off"
    monkeypatch.setattr(hear_worker, "ON_BY_ITSELF", 1)
    assert why(NODE) == hear_worker.ASKS_FIRST
    assert why(NODE | {"hear.compute_enabled": True}) is None


def test_status_counts_done_failed_total(db):
    db.add_track()
    db.add_track(track_id=2, file_id=2, path="/music/two.flac")
    w = _worker(db, FakeConfig(NODE), _ok_ingest([]))
    store.ensure_tables(db)
    assert w.step() is True
    st = w.status()
    assert st["done"] == 1 and st["total"] == 2 and st["left"] == 1 and st["failed"] == 0
    assert st["enabled"] is True


def test_a_song_that_left_the_library_leaves_metasync(db, monkeypatch):
    for i in (1, 2, 3):
        db.add_track(track_id=i, file_id=i, path=f"/music/{i}.flac")
    w = _worker(db, FakeConfig(NODE), _ok_ingest([]))
    store.ensure_tables(db)
    for _ in range(3):
        assert w.step() is True
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET file_state = 'deleted' WHERE id = 1")
        # a drive that's off isn't a song that's gone
        conn.execute("UPDATE lib2_track_files SET file_state = 'missing_confirmed' WHERE id = 2")
        conn.commit()
    removed, there = [], [False]
    monkeypatch.setattr(hear_worker.hear_client, "remove",
                        lambda cfg, *, track_id: (there[0], removed.append(track_id) or {}))
    assert w.sweep() == 0 and removed == [1]
    with db._get_connection() as conn:
        assert store.state_for(conn, 1) is not None     # MetaSync still has it
    there[0] = True
    assert w.sweep() == 1
    with db._get_connection() as conn:
        assert store.state_for(conn, 1) is None
        assert store.state_for(conn, 2) and store.state_for(conn, 3)
    assert w.sweep() == 0 and removed == [1, 1]         # once a day


# ── the node client ──────────────────────────────────────────────────────

class _Resp:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


@pytest.fixture()
def calls(monkeypatch):
    seen = []

    def fake_request(method, url, headers=None, timeout=None, **kw):
        seen.append({"method": method, "url": url, "headers": headers, "kw": kw})
        return _Resp(200, {"ok": True})

    monkeypatch.setattr("core.player.playlist_catalog.requests.request", fake_request)
    return seen


def test_client_ingest_sends_the_contract_shape(calls):
    ok, _ = client.ingest(FakeConfig(NODE), track_id=7, recording_mbid=None, title="T",
                           artist="A", album=None, duration_s=12.5, blob=b"\x01\x02")
    assert ok is True
    call = calls[0]
    assert call["method"] == "POST" and call["url"] == "http://localhost:8790/local/hear/ingest"
    assert call["headers"]["Authorization"] == "Bearer mn_local_x"
    body = call["kw"]["json"]
    assert body["track_id"] == "7" and body["format_version"] == 1
    assert body["recording_mbid"] is None and body["duration_s"] == 12.5
    assert base64.b64decode(body["blob_b64"]) == b"\x01\x02"
    assert body["blob_digest"] == hashlib.sha256(b"\x01\x02").hexdigest()


def test_client_other_calls_hit_the_contract_paths(calls):
    cfg = FakeConfig(NODE)
    assert client.remove(cfg, track_id=3)[0] is True
    assert client.node_status(cfg)[0] is True
    assert client.node_config(cfg, answering_enabled=True)[0] is True
    assert client.identify(cfg, blob=b"q", duration_s=5.0, network=True)[0] is True
    urls = [(c["method"], c["url"]) for c in calls]
    assert urls == [
        ("POST", "http://localhost:8790/local/hear/remove"),
        ("GET", "http://localhost:8790/local/hear/status"),
        ("POST", "http://localhost:8790/local/hear/config"),
        ("POST", "http://localhost:8790/local/hear/identify"),
    ]
    assert calls[0]["kw"]["json"] == {"track_id": "3", "format_version": 1}
    assert calls[2]["kw"]["json"] == {"answering_enabled": True}
    ident = calls[3]["kw"]["json"]
    assert ident["network"] is True and ident["duration_s"] == 5.0
    assert base64.b64decode(ident["landmarks_b64"]) == b"q"


def test_client_never_raises_without_a_node():
    ok, answer = client.node_status(FakeConfig({}))
    assert ok is False and answer["error"] == "metasync_not_configured"
