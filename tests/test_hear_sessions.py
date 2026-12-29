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


def _pcm(seconds: float, amp: float = 0.3) -> np.ndarray:
    """a loud clean tone: hearable by the level + flatness measures"""
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SR), dtype=np.float32)


def _landmarks(count: int):
    return (np.arange(count, dtype=np.uint32), np.zeros(count, dtype=np.uint32))


def _session(cfg=None, *, identify=None, extract=None, seconds=2.0):
    return S.Session(
        "s1", config=cfg if cfg is not None else FakeConfig(),
        identify=identify or (lambda **kw: (True, {"tier": "none"})),
        decode=lambda data: _pcm(seconds),
        extract=extract or (lambda pcm: _landmarks(400)),
    )


def test_local_match_from_three_seconds():
    asked = []

    def identify(**kw):
        asked.append(kw)
        return True, {"tier": "match", "source": "local",
                      "recording": {"title": "The Song", "artist": "The Artist"},
                      "score": 40, "margin": 35, "witnesses": 1, "track_id": 9}

    s = _session(identify=identify, seconds=2.0)
    view = s.add_chunk(b"x", 0, False)
    assert view["state"] == "listening" and asked == []   # only 2 s in
    view = s.add_chunk(b"x", 1, False)
    assert view["state"] == "matched"
    assert len(asked) == 1 and asked[0]["network"] is False
    result = view["result"]
    assert result["tier"] == "match" and result["in_library"] is True
    assert result["track_id"] == 9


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
    s = S.Session("s1", config=FakeConfig(),
                  identify=lambda **kw: (True, {"tier": "none"}),
                  decode=lambda data: _silence(2.0),
                  extract=lambda pcm: _landmarks(400))
    s.add_chunk(b"x", 0, False)
    s.add_chunk(b"x", 1, False)
    view = s.add_chunk(b"x", 2, False)   # 6 s of silence: measured, not yet final
    assert view["state"] == "listening"
    view = s.add_chunk(b"x", 3, True)    # the capture ends unhearable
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
    store = S.SessionStore(config=FakeConfig(), sweep=False, decode=lambda data: _pcm(1.0),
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
        config=cfg, sweep=False,
        decode=lambda data: _pcm(2.0),
        extract=lambda pcm: _landmarks(400),
        identify=lambda **kw: (True, {"tier": "match", "source": "local",
                                      "recording": {"title": "The Song", "artist": "The Artist"},
                                      "score": 30, "margin": 25, "witnesses": 1, "track_id": 4}),
        in_library=lambda result: {"track_id": 4},
    )
    monkeypatch.setattr(hear_routes, "_store", store)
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


def test_routes_unknown_session_and_missing_audio_are_json(client):
    missing = client.get("/api/hear/session/nope")
    assert missing.status_code == 404 and missing.get_json()["error"] == "no_session"
    started = client.post("/api/hear/session").get_json()
    # an upload with no declared length is refused before anything is read
    undeclared = client.post(f"/api/hear/session/{started['session_id']}/chunk", data=b"")
    assert undeclared.status_code == 411 and undeclared.get_json()["error"] == "length_required"
    # a declared but empty audio field is a plain no_audio
    empty = client.post(f"/api/hear/session/{started['session_id']}/chunk",
                        data={"audio": (io.BytesIO(b""), "seg.wav")})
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
    assert body["compute_enabled"] is True        # on by default with a node
    assert body["network_ask_enabled"] is False   # explicit setting, off
    assert body["answering_enabled"] is True
    assert body["node_status"]["tracks"] == 10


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
