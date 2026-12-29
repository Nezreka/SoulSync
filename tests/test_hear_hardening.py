"""the hostile-review fix pass, pinned: decoded-size caps, a
couldnt_hear measure that separates content, classification before
any network ask and again at the end, session ownership, sequence
discipline, PCM discarded at the end state, a sweeper that does not
wait for traffic, node_unavailable as its own state, strict settings
booleans with named partial saves.
"""

from __future__ import annotations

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


def _tone(seconds: float, amp: float = 0.3) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)


def _landmarks(count: int = 400):
    return (np.arange(count, dtype=np.uint32), np.zeros(count, dtype=np.uint32))


def _session(cfg=None, *, identify=None, decode=None, extract=None):
    return S.Session(
        "s1", config=cfg if cfg is not None else FakeConfig(),
        identify=identify or (lambda **kw: (True, {"tier": "none"})),
        decode=decode or (lambda data: _tone(2.0)),
        extract=extract or (lambda pcm: _landmarks()),
    )


# ── H1: the decoded size is what is capped ───────────────────────────────

def test_one_segment_decoding_past_the_cap_is_refused():
    s = _session(decode=lambda data: _tone(30.0))   # a tiny file, an hour of audio
    with pytest.raises(S.HearError) as caught:
        s.add_chunk(b"x", 0, False)
    assert caught.value.code == "too_large"
    assert s.pcm is None and s.duration_s == 0.0


def test_accumulated_audio_never_passes_the_sample_cap():
    s = _session(decode=lambda data: _tone(7.0))
    s.add_chunk(b"x", 0, False)          # 7 s
    view = s.add_chunk(b"x", 1, False)   # 14 s: past the capture cap, session ends
    assert view["duration_s"] <= (S.MAX_TOTAL_SAMPLES / SR)
    assert view["state"] in S.DONE_STATES and s.pcm is None


def test_decode_segment_bounds_its_own_output():
    # ffmpeg is told to stop: a wav far longer than the decode limit
    # comes back at the limit, not at its full length
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        frames = (np.sin(np.linspace(0, 900, SR * 60)) * 10000).astype("<i2")
        w.writeframes(frames.tobytes())
    pcm = S.decode_segment(buf.getvalue())
    assert len(pcm) <= int(S.DECODE_LIMIT_S * SR) + SR


# ── H2/L3: the measure, its order, and its second look ───────────────────

def test_classify_separates_quiet_noise_and_music():
    rng = np.random.default_rng(3)
    assert S.classify(np.zeros(4 * SR, dtype=np.float32)) == "quiet"
    assert S.classify(_tone(4.0, amp=0.0005)) == "quiet"          # a tone too faint to use
    noise = (0.3 * rng.standard_normal(4 * SR)).astype(np.float32)
    assert S.classify(noise) == "noise"                            # loud, and not music
    assert S.classify(_tone(4.0)) == "hearable"
    mixed = np.concatenate([np.zeros(3 * SR, dtype=np.float32), _tone(2.0)])
    assert S.classify(mixed) == "hearable"                         # quiet start, loud later


def test_unhearable_capture_spends_no_network_ask():
    asked = []

    def identify(**kw):
        asked.append(kw)
        return True, {"tier": "none"}

    cfg = FakeConfig({"hear.network_ask_enabled": True})
    s = _session(cfg, identify=identify, decode=lambda data: np.zeros(2 * SR, dtype=np.float32))
    for i in range(3):
        s.add_chunk(b"x", i, False)      # 6 s of silence, network allowed
    assert asked and all(a["network"] is False for a in asked)   # local only, ever
    view = s.add_chunk(b"x", 3, True)
    assert view["state"] == "couldnt_hear" and view["network_asked"] is False


def test_quiet_opening_that_gets_loud_is_judged_on_the_whole_capture():
    asked = []
    calls = {"n": 0}

    def decode(data):
        calls["n"] += 1
        return np.zeros(2 * SR, dtype=np.float32) if calls["n"] <= 3 else _tone(2.0)

    def identify(**kw):
        asked.append(kw)
        return True, {"tier": "none"}

    cfg = FakeConfig({"hear.network_ask_enabled": True})
    s = _session(cfg, identify=identify, decode=decode)
    for i in range(3):
        view = s.add_chunk(b"x", i, False)   # 6 s of quiet: not killed, no network spent
    assert view["state"] == "listening"
    assert all(a["network"] is False for a in asked)
    view = s.add_chunk(b"x", 3, False)       # now it is loud: the ask fires late, once
    assert [a["network"] for a in asked].count(True) == 1
    view = s.add_chunk(b"x", 4, True)
    assert view["state"] == "no_match"       # heard fine, just not a known song


# ── M4: a node that could not be asked is not a no-match ─────────────────

def test_node_unavailable_is_its_own_end_state():
    s = _session(identify=lambda **kw: (False, {"error": "node_unreachable"}))
    s.add_chunk(b"x", 0, False)
    view = s.add_chunk(b"x", 1, True)
    assert view["state"] == "node_unavailable"


def test_answered_none_is_a_true_no_match():
    s = _session(identify=lambda **kw: (True, {"tier": "none"}))
    view = s.add_chunk(b"x", 0, True)
    assert view["state"] == "no_match"


# ── M2: done means the audio is gone; expiry needs no traffic ────────────

def test_done_session_holds_no_audio():
    def identify(**kw):
        return True, {"tier": "match", "source": "local",
                      "recording": {"title": "T", "artist": "A"},
                      "score": 30, "margin": 25, "witnesses": 1, "track_id": 1}

    s = _session(identify=identify)
    s.add_chunk(b"x", 0, False)
    view = s.add_chunk(b"x", 1, False)
    assert view["state"] == "matched" and s.pcm is None
    assert s.view()["result"]["recording"]["title"] == "T"   # the answer survives the audio


def test_sweeper_reaps_without_any_traffic():
    store = S.SessionStore(config=FakeConfig(), sweep=False,
                           decode=lambda data: _tone(1.0),
                           extract=lambda pcm: _landmarks(10),
                           identify=lambda **kw: (True, {"tier": "none"}))
    session = store.create()
    session.expires_at = 0
    store._prune()   # what the sweeper thread runs on its own clock
    assert store.get(session.id) is None and session.pcm is None
    swept = S.SessionStore(config=FakeConfig(), sweep=True)
    assert swept._thread is not None and swept._thread.daemon and swept._thread.is_alive()


# ── M1 + M3: ownership and sequence discipline ───────────────────────────

def test_store_hides_sessions_from_other_owners():
    store = S.SessionStore(config=FakeConfig(), sweep=False)
    session = store.create(owner="device:aaa")
    assert store.get(session.id, owner="device:aaa") is session
    assert store.get(session.id, owner="device:bbb") is None
    assert store.get(session.id, owner="profile:2") is None


def test_seq_is_required():
    s = _session()
    with pytest.raises(S.HearError) as caught:
        s.add_chunk(b"x", None, False)
    assert caught.value.code == "seq_required"


def test_out_of_order_segments_are_reordered_not_scrambled():
    sizes = {b"a": 1.0, b"b": 2.0}
    s = _session(decode=lambda data: _tone(sizes[data]))
    view = s.add_chunk(b"b", 1, False)          # seq 1 first: held, nothing appended
    assert view["duration_s"] == 0.0 and view["state"] == "listening"
    view = s.add_chunk(b"b", 1, False)          # the same held segment again: still held once
    assert view["duration_s"] == 0.0
    view = s.add_chunk(b"a", 0, False)          # seq 0 lands: both append, in order
    assert view["duration_s"] == 3.0
    view = s.add_chunk(b"a", 0, False)          # a retry of a counted segment: no double audio
    assert view["duration_s"] == 3.0


def test_a_segment_too_far_ahead_is_refused():
    s = _session()
    with pytest.raises(S.HearError) as caught:
        s.add_chunk(b"x", 9, False)
    assert caught.value.code == "seq_gap"


# ── the routes: ownership, length discipline, seq ────────────────────────

@pytest.fixture()
def routes(monkeypatch):
    cfg = FakeConfig({"hear.network_ask_enabled": True})
    store = S.SessionStore(
        config=cfg, sweep=False,
        decode=lambda data: _tone(2.0),
        extract=lambda pcm: _landmarks(),
        identify=lambda **kw: (True, {"tier": "none"}),
    )
    monkeypatch.setattr(hear_routes, "_store", store)
    hear_routes.configure(get_database=None, config_manager=cfg)
    owner = {"key": "profile:1"}
    monkeypatch.setattr(hear_routes, "_owner_key", lambda: owner["key"])
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(hear_routes.create_blueprint())
    return app.test_client(), owner, app


def test_routes_cross_owner_reads_as_no_session(routes):
    client, owner, _app = routes
    sid = client.post("/api/hear/session").get_json()["session_id"]
    owner["key"] = "profile:2"
    got = client.get(f"/api/hear/session/{sid}")
    assert got.status_code == 404 and got.get_json()["error"] == "no_session"
    posted = client.post(f"/api/hear/session/{sid}/chunk?seq=0", data=b"segment")
    assert posted.status_code == 404
    owner["key"] = "profile:1"
    assert client.get(f"/api/hear/session/{sid}").status_code == 200


def test_routes_chunk_without_seq_is_a_json_400(routes):
    client, _owner, _app = routes
    sid = client.post("/api/hear/session").get_json()["session_id"]
    resp = client.post(f"/api/hear/session/{sid}/chunk", data=b"segment")
    assert resp.status_code == 400 and resp.get_json()["error"] == "seq_required"


def test_routes_chunk_without_content_length_is_411(routes):
    _client, _owner, app = routes
    # a chunked upload declares no length: strip CONTENT_LENGTH from
    # the environ of an otherwise ordinary chunk request
    with app.test_request_context("/api/hear/session/x/chunk?seq=0", method="POST",
                                  data=b"segment") as ctx:
        ctx.request.environ.pop("CONTENT_LENGTH", None)
        assert ctx.request.content_length is None
        data, problem = hear_routes._chunk_bytes()
    assert data is None and problem[1] == 411
    assert problem[0].get_json()["error"] == "length_required"


def test_routes_oversized_chunk_is_refused_on_its_length(routes):
    client, _owner, _app = routes
    sid = client.post("/api/hear/session").get_json()["session_id"]
    big = b"x" * (S.MAX_CHUNK_BYTES + 1)
    resp = client.post(f"/api/hear/session/{sid}/chunk?seq=0", data=big)
    assert resp.status_code == 413 and resp.get_json()["error"] == "too_large"


# ── L2: settings booleans are strict, partial saves are named ────────────

@pytest.fixture()
def ms_client(monkeypatch):
    cfg = FakeConfig({"metasync.node_url": "http://localhost:8790",
                      "metasync.local_api_key": "mn_local_x"})
    ms.configure(config_manager=cfg)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(ms.create_blueprint())
    return app.test_client(), cfg


def test_settings_rejects_non_boolean_switches(ms_client):
    client, cfg = ms_client
    for bad in ("yes", 1, 0, ["true"], {"v": True}):
        resp = client.put("/api/metasync/hear", json={"compute_enabled": bad})
        assert resp.status_code == 400, bad
        assert "hear.compute_enabled" not in cfg.values
    body = client.put("/api/metasync/hear", json={"compute_enabled": "false"}).get_json()
    assert body["success"] is True and cfg.values["hear.compute_enabled"] is False


def test_settings_partial_save_names_what_saved(ms_client, monkeypatch):
    client, cfg = ms_client
    monkeypatch.setattr("core.hear.client.node_config",
                        lambda cfg, *, answering_enabled=None: (False, {"error": "node_unreachable"}))
    monkeypatch.setattr("core.hear.client.node_status",
                        lambda cfg: (False, {"error": "node_unreachable"}))
    resp = client.put("/api/metasync/hear", json={
        "compute_enabled": False, "answering_enabled": True})
    body = resp.get_json()
    assert body["success"] is False and body["saved"] == ["compute_enabled"]
    assert cfg.values["hear.compute_enabled"] is False   # saved, and said so
