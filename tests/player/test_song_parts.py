"""a song's instruments for its beat map are split in the background (#3232)"""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from core import background_work
from core.background_work import proc
from core.diagnostics import memory_guard
from core.player import beatmap as BM
from core.player import song_parts as SP
from core.sample import stems

PARTS = {"drums": {"kick": [[1.0, 1.0]], "snare": [], "hat": []}, "bass": [], "vocals": [], "lead": []}


@pytest.fixture
def server(tmp_path, monkeypatch):
    """a server that has the model, and room"""
    model = tmp_path / "model.onnx"
    model.write_bytes(b"x")
    did = SimpleNamespace(model=model, split=[], waited=[], maps=tmp_path / "maps")
    monkeypatch.setattr(SP, "MODE", "")
    monkeypatch.setattr(SP, "_failed", {})
    monkeypatch.setattr(SP, "_waiting", {})
    monkeypatch.setattr(SP, "_worker", None)
    monkeypatch.setattr(SP.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(stems, "model_path", lambda: str(model))
    monkeypatch.setattr(stems, "ensure_model", lambda: str(model))
    monkeypatch.setattr(memory_guard, "short_of", lambda more, keep=0.0: None)
    governor = SimpleNamespace(wait_for_room=lambda job, cost: did.waited.append((job, cost)))
    monkeypatch.setattr(background_work, "get_governor", lambda: governor)
    monkeypatch.setattr(SP, "split", lambda path: did.split.append(path) or PARTS)
    return did


def _map(server, name="a"):
    path = server.maps / f"{name}.json"
    BM._keep(path, {"version": BM.VERSION, "track_id": 1, "bpm": 120.0, "parts": {}, "separation": "hpss"})
    return path


def _done():
    worker = SP._worker
    if worker is not None:
        worker.join(10)
    assert SP._worker is None and not SP._waiting


def test_it_is_split_when_there_is_room_and_only_the_parts_change(server):
    path = _map(server)
    assert SP.ask(path, 1, "song.flac", 200.0)
    _done()
    assert server.waited == [("beat_maps", background_work.HEAVY)]
    kept = BM._kept(path, 1)
    assert (kept["parts"], kept["separation"], kept["bpm"]) == (PARTS, "demucs", 120.0)


def test_nobody_gets_the_model_by_playing_a_game(server, monkeypatch):
    server.model.unlink()
    assert not SP.ask(_map(server), 1, "song.flac", 200.0)
    monkeypatch.setattr(SP, "MODE", "1")
    assert SP.ask(_map(server), 1, "song.flac", 200.0), "somebody said so"
    _done()
    monkeypatch.setattr(SP, "MODE", "0")
    server.model.write_bytes(b"x")
    assert not SP.ask(_map(server), 1, "song.flac", 200.0)


def test_what_is_not_split(server, monkeypatch):
    assert not SP.ask(_map(server), 1, "a set.flac", SP.MAX_S + 1)
    assert not SP.ask(_map(server), 1, "nobody knows how long.flac", 0.0)
    monkeypatch.setattr(SP.importlib.util, "find_spec", lambda name: None)
    assert not SP.ask(_map(server), 1, "song.flac", 200.0)
    assert server.split == []


def test_a_list_of_songs_takes_turns_and_has_an_end(server, monkeypatch):
    import threading
    go, at_once = threading.Event(), []

    def slow(path):
        at_once.append(path)
        assert go.wait(10)
        return PARTS

    monkeypatch.setattr(SP, "split", slow)
    asked = [SP.ask(_map(server, str(n)), n, f"{n}.flac", 200.0) for n in range(SP.WAITING + 2)]
    assert asked == [True] * SP.WAITING + [False, False]
    assert SP.ask(_map(server, "0"), 0, "0.flac", 200.0), "it's in the list already"
    assert len(at_once) <= 1
    go.set()
    _done()
    assert at_once == [f"{n}.flac" for n in range(SP.WAITING)]


def test_no_memory_is_not_the_songs_fault(server, monkeypatch):
    asked = []
    monkeypatch.setattr(memory_guard, "short_of", lambda more, keep=0.0: asked.append((more, keep)) or (2 << 30, 1 << 30))
    path = _map(server)
    assert SP.ask(path, 1, "song.flac", 240.0)
    _done()
    assert server.split == [] and BM._kept(path, 1)["separation"] == "hpss"
    assert asked[0][0] == SP.NEEDS_MB << 20 and asked[0][1] > 0
    monkeypatch.setattr(memory_guard, "short_of", lambda more, keep=0.0: None)
    assert SP.ask(path, 1, "song.flac", 240.0), "the next time somebody plays it"
    _done()
    assert server.split == ["song.flac"]


@pytest.mark.parametrize("why,again", [(proc.Parked("paused"), True), (RuntimeError("no song"), False)])
def test_a_song_that_cannot_be_split_is_not_tried_on_every_play(server, monkeypatch, why, again):
    def no(path):
        raise why

    monkeypatch.setattr(SP, "split", no)
    path = _map(server)
    assert SP.ask(path, 1, "song.flac", 200.0)
    _done()
    assert SP.ask(path, 1, "song.flac", 200.0) is again
    _done()
    assert BM._kept(path, 1)["separation"] == "hpss"


def test_the_governor_has_the_process_in_its_hands(monkeypatch):
    ran = []

    def run(cmd, **how):
        ran.append((cmd, how))
        return SimpleNamespace(returncode=0, stderr=b"", stdout=b"a library says hello\n" + SP.MARK.encode() + json.dumps(PARTS).encode() + b"\n")

    monkeypatch.setattr(proc, "run", run)
    monkeypatch.setattr(stems, "ensure_model", lambda: "the model")
    assert SP.split("song.flac") == PARTS
    cmd, how = ran[0]
    assert cmd == [sys.executable, "-m", "core.player.song_parts", "song.flac", "the model"]
    assert (how["job"], how["cost"], how["cwd"]) == (SP.JOB, background_work.HEAVY, SP._ROOT)
    monkeypatch.setattr(proc, "run", lambda cmd, **how: SimpleNamespace(returncode=1, stdout=b"", stderr=b"it broke"))
    with pytest.raises(RuntimeError, match="it broke"):
        SP.split("song.flac")


def test_the_process_hands_back_notes_and_nothing_else(monkeypatch, capsys):
    """a model that gives the whole song to the drums"""
    sr = stems.MODEL_SR
    song = np.zeros((sr * 12, 2), np.float32)
    for n in range(20):
        at = int((0.5 + n * 0.5) * sr)
        x = np.arange(int(0.15 * sr)) / sr
        song[at:at + x.size] = (0.8 * np.exp(-x * 25) * np.sin(2 * np.pi * 60 * x))[:, None]
    opened = []

    class Model:
        def run(self, wanted, given):
            piece = given["mix"]
            out = np.zeros((1, 4, *piece.shape[1:]), np.float32)
            out[0, stems.MODEL_SOURCES.index("drums")] = piece[0]
            return [out]

    monkeypatch.setattr(stems, "_open_session", lambda path=None: opened.append(path) or Model())
    monkeypatch.setattr(SP, "read", lambda path, rate, channels, length=0.0: song)
    SP.main(["song.flac", "the model"])
    said = capsys.readouterr().out.strip().splitlines()[-1]
    parts = json.loads(said[len(SP.MARK):])
    assert opened == ["the model"]
    assert [round(hit[0] * 2) / 2 for hit in parts["drums"]["kick"]] == [0.5 + n * 0.5 for n in range(20)]
    assert max(abs(hit[0] - round(hit[0] * 2) / 2) for hit in parts["drums"]["kick"]) < 0.03, "and they're on time"
    assert parts["bass"] == parts["vocals"] == parts["lead"] == []


def test_a_long_song_is_split_by_the_minute_without_a_seam():
    """like a splitter that hears nothing of what lies outside its piece"""
    import soxr
    sr, seconds, asked = stems.MODEL_SR, SP.PIECE_S * 2 + 7, []
    x = np.arange(sr * seconds) / sr
    song = np.stack([0.5 * np.sin(2 * np.pi * (200 + x) * x)] * 2, axis=1).astype(np.float32)

    def separate(piece):
        asked.append(piece.shape[0] / sr)
        cut = piece.copy()
        cut[:sr] = 0
        return {"drums": cut, "bass": piece * 0.5}

    found = SP._by_the_minute(song, sr, BM.SR, separate)
    assert asked == [SP.PIECE_S + SP.LAP_S, SP.PIECE_S + 2 * SP.LAP_S, SP.LAP_S + 7]
    whole = soxr.resample(song.mean(axis=1), sr, BM.SR)
    assert found["bass"].size == whole.size == BM.SR * seconds
    np.testing.assert_allclose(found["bass"], whole * 0.5, atol=2e-3)
    np.testing.assert_allclose(found["drums"][BM.SR * 2:], whole[BM.SR * 2:], atol=2e-3)


def test_a_song_split_in_sample_studio_has_its_parts_right_away(tmp_path, monkeypatch):
    from core.analysis import features
    from core.sample import store
    song = tmp_path / "song.flac"
    song.write_bytes(b"x")
    pcm = np.random.default_rng(1).standard_normal(BM.SR * 12).astype(np.float32) * 0.1
    monkeypatch.setattr(features, "_decode", lambda path, **k: pcm)
    monkeypatch.setattr(SP, "read", lambda path, sr, channels: pcm[:, None])
    asked = []
    monkeypatch.setattr(SP, "ask", lambda *a: asked.append(a) or True)
    has = {}
    monkeypatch.setattr(store, "get_stems", lambda track, method, source_sig=None: has.get(source_sig))
    BM.set_root(tmp_path / "maps")
    try:
        assert BM.for_file(3, str(song))["separation"] == "hpss"
        assert [(a[1], a[2], round(a[3])) for a in asked] == [(3, str(song), 12)]
        has[store.source_signature(str(song))] = {"backend": "htdemucs-onnx", "stems": {n: f"{n}.wav" for n in BM.STEMS}}
        assert BM.for_file(3, str(song))["separation"] == "demucs", "split there since"
        assert BM.for_file(3, str(song))["separation"] == "demucs" and len(asked) == 1
        for old in (tmp_path / "maps").iterdir():
            old.unlink()
        assert BM.for_file(3, str(song))["separation"] == "demucs" and len(asked) == 1, "and the first time too"
        has[store.source_signature(str(song))]["backend"] = "stub"
        for old in (tmp_path / "maps").iterdir():
            old.unlink()
        assert BM.for_file(3, str(song))["separation"] == "hpss", "four copies of the song aren't stems"
    finally:
        BM.set_root(None)
