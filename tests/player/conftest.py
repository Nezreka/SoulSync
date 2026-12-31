"""player tests: each starts with no conversions running, so a run an
earlier test left open is never reclaimed into this test's slots (#2575)"""

import pytest


@pytest.fixture(autouse=True)
def _no_live_conversions(monkeypatch):
    from core.player import transcode as T
    monkeypatch.setattr(T, "_live", set())


@pytest.fixture(autouse=True)
def _no_remembered_declarations(monkeypatch):
    """a paired device's declaration is kept between requests
    (api.player_stream._DECLARED): never between tests"""
    from api import player_stream as PS
    monkeypatch.setattr(PS, "_DECLARED", {})


@pytest.fixture(autouse=True)
def _no_remembered_channel_facts():
    """what live channels send is kept per channel (core.player.live.relay):
    never between tests"""
    from core.player.live import relay
    relay.forget_facts()
    yield
    relay.forget_facts()


@pytest.fixture(autouse=True)
def _no_real_hevc_probe(monkeypatch):
    """whether this machine's GPU makes HEVC is never asked in a test (a dev
    box with an NVIDIA card would turn the H.264 conversions tests expect
    into HEVC ones), and no 4K pace is remembered between tests or saved.
    tests about HEVC say so themselves"""
    from api import player_stream as PS
    from core.player import pace
    monkeypatch.setattr(PS, "_hevc_encoder", lambda: (False, False, None))
    monkeypatch.setattr(pace, "_memory", {})
    monkeypatch.setattr(pace, "_save", lambda data: None)


@pytest.fixture(autouse=True)
def _no_kept_gpu_decode_failures(monkeypatch):
    """a GPU decode that failed is kept in the config across restarts
    (hwaccel.DECODE_CONFIG_KEY): in a test it's kept in a list, read fresh,
    and the card is never asked its name (nvidia-smi on a dev box)"""
    from core.player import hwaccel
    kept: list = []
    monkeypatch.setattr(hwaccel, "_store_load", lambda: [dict(e) for e in kept])
    monkeypatch.setattr(hwaccel, "_store_save", lambda entries: kept.__setitem__(slice(None), entries))
    detected: dict = {}
    monkeypatch.setattr(hwaccel, "_detect_store_load", lambda: dict(detected) if detected else None)
    monkeypatch.setattr(hwaccel, "_detect_store_save",
                        lambda entry: (detected.clear(), detected.update(entry or {})) and None)
    monkeypatch.setattr(hwaccel, "gpu_id", lambda key, device="": "test-gpu")
    monkeypatch.setattr(hwaccel, "_decode_loaded", False)
    monkeypatch.setattr(hwaccel, "_decode_broken", {})
    monkeypatch.setattr(hwaccel, "SECOND_LOOKS", False)
    monkeypatch.setattr(hwaccel, "_looked", {})
    monkeypatch.setattr(hwaccel, "_tonemap", {})
    monkeypatch.setattr(hwaccel, "try_tonemap_encode", lambda ff, enc: (False, "stubbed in tests"))
    monkeypatch.setattr(hwaccel, "_gpu_ids", {})
    from core.player import hls_cast as HC, transcode as T
    T.clear_keyframe_cache()
    HC.clear_keyframe_cache()
    # isolate HLS shared segment store from any real cache on disk during tests
    monkeypatch.setattr(HC, "_segment_cache_cap_bytes", lambda: 0)
    return kept
