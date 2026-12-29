"""Hear identify sessions and the settings surface.

the session promises, pinned: local identify runs from about 3 seconds
of accumulated audio; the network ask fires once at about 5 seconds,
only with no strong local hit and only when the network-ask setting is
on; a capture with almost no landmarks is couldnt_hear, not a guess;
audio lives in memory only and a finished session holds none of it;
unknown sessions and bad audio are JSON answers, never HTML. the
settings endpoints keep the defaults: compute on with a node,
network asks off, answering read and set through the node.
"""

from __future__ import annotations

import io
import wave

import numpy as np
import pytest
from flask import Flask

import api.hear_routes as hear_routes
import api.metasync_settings as ms
from core.hear import sessions as S

SR = S.fpv1.SAMPLE_RATE


class FakeConfig:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


def _pcm(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SR), dtype=np.float32)


def _landmarks(count: int):
    return (np.arange(count, dtype=np.uint32), np.zeros(count, dtype=np.uint32))


def _session(cfg=None, *, identify=None, extract=None, seconds=2.0, in_library=None):
    return S.Session(
        "s1", config=cfg if cfg is not None else FakeConfig(),
        identify=identify or (lambda **kw: (True, {"tier": "none"})),
        decode=lambda data: _pcm(seconds),
        extract=extract or (lambda pcm: _landmarks(400)),
        in_library=in_library,
    )


def test_local_match_from_three_seconds():
    asked = []

    def identify(**kw):
        asked.append(kw)
        return True, {"tier": "match", "source": "local",
                      "recording": {"title": "The Song", "artist": "The Artist"},
                      "score": 40, "margin": 35, "witnesses": 1, "track_id": 9}

    s = _session(identify=identify, seconds=2.0, in_library=lambda r: {"track_id": r["track_id"]})
    view = s.add_chunk(b"x", 0, False)
    assert view["state"] == "listening" and asked == []   # only 2 s in
    view = s.add_chunk(b"x", 1, False)
    assert view["state"] == "matched"
    assert len(asked) == 1 and asked[0]["network"] is False
    result = view["result"]
    assert result["tier"] == "match" and result["in_library"] is True
    assert result["track_id"] == 9
    # it's over: what was heard is gone, not kept until the session runs out
    assert s.pcm is None and view["duration_s"] == 4.0


def test_a_song_metasync_knows_and_this_profile_may_not_play_has_only_a_name():
    s = _session(identify=lambda **kw: (True, {"tier": "match", "source": "local", "track_id": "9",
                                               "recording": {"title": "The Song", "artist": "The Artist"}}),
                 seconds=4.0, in_library=lambda r: None)
    result = s.add_chunk(b"x", 0, False)["result"]
    assert result["in_library"] is False and "track_id" not in result
    assert result["recording"]["title"] == "The Song"


def test_a_session_is_the_profiles_that_opened_it():
    store = S.SessionStore(config=FakeConfig())
    mine = [store.create(1) for _ in range(S.MAX_A_PROFILE + 1)]
    theirs = store.create(2)
    assert store.get(theirs.id, 1) is None and store.get(theirs.id, 2) is theirs
    # one more than a profile gets: its own oldest made room, nobody else's
    assert store.get(mine[0].id, 1) is None and store.get(mine[-1].id, 1) is mine[-1]


@pytest.fixture()
def library(tmp_path):
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "hear.db"))
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'The Artist')")
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (1, 'The Album', 1)")
        for i, (title, mbid, explicit, path) in enumerate([
                ("The Song", "aaaa", 0, "/music/1.flac"), ("The Song", "bbbb", 1, "/music/2.flac"),
                ("Not here", "cccc", 0, None)], start=1):
            conn.execute("INSERT INTO lib2_tracks (id, title, musicbrainz_id, explicit, album_id) VALUES (?,?,?,?,1)",
                         (i, title, mbid, explicit))
            if path:
                conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (?, ?, ?)", (i, i, path))
        conn.commit()
    return db


@pytest.mark.parametrize("answer, hide, found", [
    ({"track_id": "2"}, False, 2),
    ({"track_id": "2"}, True, None),                                             # a kids profile
    ({"track_id": "77"}, False, None),                                           # deleted since
    ({"track_id": "3"}, False, None),                                            # wished for, not here
    ({"recording": {"recording_mbid": "BBBB"}}, False, 2),
    ({"recording": {"title": "the song", "artist": "The Artist"}}, True, 1),
    ({"recording": {"title": "the song", "artist": "Somebody Else"}}, False, None),
])
def test_what_an_answer_is_in_this_library(library, answer, hide, found):
    got = S.library_lookup(library, answer, hide_explicit=hide)
    # the app opens the album and the artist from these, and shows its cover
    assert got == (None if found is None else {"track_id": found, "album_id": 1, "artist_id": 1})


def test_network_fires_once_at_five_seconds_only_when_allowed():
    asked = []

    def identify(**kw):
        asked.append(kw)
        return True, {"tier": "none"}

    cfg = FakeConfig({"hear.network_ask_enabled": True})
    s = _session(cfg, identify=identify, seconds=2.0)
    s.add_chunk(b"x", 0, False)
    s.add_chunk(b"x", 1, False)          # 4 s: local asks only
    assert [a["network"] for a in asked] == [False]
    view = s.add_chunk(b"x", 2, False)   # 6 s: the network ask fires
    assert [a["network"] for a in asked] == [False, False, True]
    assert view["network_asked"] is True
    s.add_chunk(b"x", 3, False)          # and never twice
    assert [a["network"] for a in asked].count(True) == 1


def test_network_never_fires_when_the_setting_is_off():
    asked = []

    def identify(**kw):
        asked.append(kw)
        return True, {"tier": "none"}

    s = _session(FakeConfig(), identify=identify, seconds=2.0)
    for i in range(4):
        s.add_chunk(b"x", i, False)
    assert asked and all(a["network"] is False for a in asked)


def test_network_likely_answers_but_local_likely_does_not_end_it():
    def identify(**kw):
        if kw["network"]:
            return True, {"tier": "likely", "source": "network",
                          "recording": {"title": "T", "artist": "A"},
                          "score": 20, "margin": 10, "witnesses": 1}
        return True, {"tier": "likely", "source": "local",
                      "recording": {"title": "T", "artist": "A"},
                      "score": 20, "margin": 10, "witnesses": 1}

    cfg = FakeConfig({"hear.network_ask_enabled": True})
    s = _session(cfg, identify=identify, seconds=2.0)
    s.add_chunk(b"x", 0, False)
    view = s.add_chunk(b"x", 1, False)   # 4 s: local likely is not an answer
    assert view["state"] == "listening"
    view = s.add_chunk(b"x", 2, False)   # 6 s: network likely is
    assert view["state"] == "matched" and view["result"]["tier"] == "likely"
    assert view["result"]["in_library"] is False


def test_quiet_capture_is_couldnt_hear_not_a_guess():
    s = _session(extract=lambda pcm: _landmarks(2), seconds=2.0)
    s.add_chunk(b"x", 0, False)
    view = s.add_chunk(b"x", 1, False)
    assert view["state"] == "listening"
    view = s.add_chunk(b"x", 2, False)   # 6 s in, almost no landmarks
    assert view["state"] == "couldnt_hear"


def test_final_chunk_with_no_hit_is_no_match():
    s = _session(seconds=2.0)
    view = s.add_chunk(b"x", 0, True)
    assert view["state"] == "no_match"


def test_duplicate_seq_is_not_counted_twice():
    s = _session(seconds=2.0)
    s.add_chunk(b"x", 0, False)
    view = s.add_chunk(b"x", 0, False)
    assert view["duration_s"] == 2.0


def test_store_expires_sessions_and_discards_audio():
    store = S.SessionStore(config=FakeConfig(), decode=lambda data: _pcm(1.0),
                           extract=lambda pcm: _landmarks(10),
                           identify=lambda **kw: (True, {"tier": "none"}))
    session = store.create()
    session.add_chunk(b"x", 0, False)
    assert session.pcm is not None
    session.expires_at = 0
    assert store.get(session.id) is None
    assert session.pcm is None


def test_decode_segment_reads_a_real_wav():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.sin(np.linspace(0, 50, 16000)) * 10000).astype("<i2").tobytes())
    pcm = S.decode_segment(buf.getvalue())
    assert len(pcm) == pytest.approx(SR, rel=0.05)
    with pytest.raises(S.HearError):
        S.decode_segment(b"this is not audio")


# ── the routes ───────────────────────────────────────────────────────────

@pytest.fixture()
def client(monkeypatch):
    cfg = FakeConfig({"hear.network_ask_enabled": True})
    store = S.SessionStore(
        config=cfg,
        decode=lambda data: _pcm(2.0),
        extract=lambda pcm: _landmarks(400),
        identify=lambda **kw: (True, {"tier": "match", "source": "local",
                                      "recording": {"title": "The Song", "artist": "The Artist"},
                                      "score": 30, "margin": 25, "witnesses": 1, "track_id": 4}),
        in_library=lambda result: {"track_id": 4},
    )
    monkeypatch.setattr(hear_routes, "_store", store)
    monkeypatch.setattr(S, "why_not", lambda config: None)
    hear_routes.configure(get_database=None, config_manager=cfg)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(hear_routes.create_blueprint())
    return app.test_client()


def test_routes_run_a_session_to_a_match(client):
    started = client.post("/api/hear/session")
    assert started.status_code == 200
    sid = started.get_json()["session_id"]
    view = client.post(f"/api/hear/session/{sid}/chunk?seq=0", data=b"segment").get_json()
    assert view["state"] == "listening"
    view = client.post(f"/api/hear/session/{sid}/chunk?seq=1", data=b"segment").get_json()
    assert view["state"] == "matched"
    assert view["result"]["recording"]["title"] == "The Song"
    assert view["result"]["in_library"] is True
    got = client.get(f"/api/hear/session/{sid}").get_json()
    assert got["state"] == "matched" and got["success"] is True


@pytest.mark.parametrize("node, network, says", [
    ((False, {"error": "no_hear"}), False, "needs an update"),
    ((False, {"error": "node_unreachable"}), False, "can't reach"),
    ((True, {"tracks": 0}), False, "No song has a fingerprint yet"),
    ((True, {"tracks": 0}), True, None),
    ((True, {"tracks": 12}), False, None),
])
def test_it_says_why_before_anybody_holds_a_phone_up(client, monkeypatch, node, network, says):
    monkeypatch.undo()
    S._ready_at.clear()
    cfg = FakeConfig({"metasync.node_url": "http://localhost:8790", "metasync.local_api_key": "mn_local_x",
                      "hear.network_ask_enabled": network})
    monkeypatch.setattr(S.hear_client, "node_status", lambda config, **kw: node)
    why = S.why_not(cfg)
    assert (says in why) if says else why is None
    S._ready_at.clear()
    hear_routes.configure(config_manager=FakeConfig())
    refused = client.post("/api/hear/session")
    assert refused.status_code == 409 and "MetaSync" in refused.get_json()["message"]


def test_routes_unknown_session_and_missing_audio_are_json(client):
    missing = client.get("/api/hear/session/nope")
    assert missing.status_code == 404 and missing.get_json()["error"] == "no_session"
    started = client.post("/api/hear/session").get_json()
    empty = client.post(f"/api/hear/session/{started['session_id']}/chunk", data=b"")
    assert empty.status_code == 400 and empty.get_json()["error"] == "no_audio"


def test_routes_carry_the_device_and_permission_marks():
    from core.connect.device_access import device_access
    from core.permissions import declared_access
    app = Flask(__name__)
    app.register_blueprint(hear_routes.create_blueprint())
    for ep, fn in app.view_functions.items():
        if ep.startswith("hear_routes."):
            assert device_access(fn) == "playback", ep
            assert declared_access(fn) == ("perm", "music.access"), ep


def test_web_server_registers_hear():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "web_server.py").read_text(
        encoding="utf-8", errors="replace")
    assert "from api.hear_routes import configure as _configure_hear_api" in source
    assert "app.register_blueprint(_create_hear_blueprint())" in source
    assert "from core.hear.worker import start_worker as _start_hear_worker" in source


# ── the settings surface ─────────────────────────────────────────────────

@pytest.fixture()
def ms_client(monkeypatch):
    monkeypatch.setattr(ms, "_hear_library_count", lambda: 1200)
    cfg = FakeConfig({"metasync.node_url": "http://localhost:8790",
                      "metasync.local_api_key": "mn_local_x"})
    ms.configure(config_manager=cfg)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(ms.create_blueprint())
    return app.test_client(), cfg


def test_hear_settings_defaults_and_node_status(ms_client, monkeypatch):
    client, _cfg = ms_client
    monkeypatch.setattr("core.hear.client.node_status",
                        lambda cfg: (True, {"tracks": 10, "landmarks": 1000, "bytes_used": 5,
                                            "data_dir": "/data", "answering_enabled": True}))
    body = client.get("/api/metasync/hear").get_json()
    assert body["success"] is True
    assert body["compute_enabled"] is True        # a small library just starts
    assert body["asks_first"] is False and body["estimated_bytes"] == 1200 * 200 * 1024
    assert body["network_ask_enabled"] is False   # explicit setting, off
    assert body["answering_enabled"] is True
    assert body["node_status"]["tracks"] == 10


def test_a_big_library_is_asked_first(ms_client, monkeypatch):
    client, cfg = ms_client
    monkeypatch.setattr(ms, "_hear_library_count", lambda: 312_000)
    monkeypatch.setattr("core.hear.client.node_status", lambda cfg: (False, {"error": "no_hear"}))
    body = client.get("/api/metasync/hear").get_json()
    assert body["compute_enabled"] is False and body["asks_first"] is True
    assert body["node_error"] == "too_old"
    monkeypatch.setattr("core.hear.client.node_status", lambda cfg: (True, {"answering_enabled": True}))
    body = client.put("/api/metasync/hear", json={"compute_enabled": "false"}).get_json()
    assert body["compute_enabled"] is False and body["asks_first"] is False
    assert cfg.values["hear.compute_enabled"] is False


def test_hear_settings_writes_toggles_and_answering(ms_client, monkeypatch):
    client, cfg = ms_client
    seen = []
    monkeypatch.setattr("core.hear.client.node_status",
                        lambda cfg: (True, {"answering_enabled": False}))
    monkeypatch.setattr("core.hear.client.node_config",
                        lambda cfg, *, answering_enabled=None: seen.append(answering_enabled) or (True, {}))
    body = client.put("/api/metasync/hear", json={
        "compute_enabled": False, "network_ask_enabled": True, "answering_enabled": True,
    }).get_json()
    assert body["success"] is True
    assert cfg.values["hear.compute_enabled"] is False
    assert cfg.values["hear.network_ask_enabled"] is True
    assert seen == [True]
