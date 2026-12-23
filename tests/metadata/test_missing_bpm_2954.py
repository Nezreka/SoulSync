"""#2954: a BPM of 0 that came with a download was kept, and then nothing
filled the real one because the file "had" a bpm."""

import contextlib

import pytest

from core.analysis.worker import MusicAnalysisWorker
from tests.metadata.test_post_processing_hardening import CORE, FORMATS, SYMBOLS, _audio, _enhance, _open


def _set_bpm(path, value):
    audio = _open(path)
    if isinstance(audio.tags, SYMBOLS.ID3):
        audio.tags.add(SYMBOLS.TBPM(encoding=3, text=[value]))
    elif isinstance(audio, SYMBOLS.MP4):
        audio["tmpo"] = [int(value)]
    else:
        audio["bpm"] = [value]
    audio.save()


def _bpm(path):
    audio = _open(path)
    if isinstance(audio.tags, SYMBOLS.ID3):
        frame = audio.tags.get("TBPM")
        return str(frame.text[0]) if frame else None
    value = audio.get("tmpo" if isinstance(audio, SYMBOLS.MP4) else "bpm")
    return str(value[0]) if value else None


@pytest.mark.parametrize("ext", FORMATS)
@pytest.mark.parametrize("came, kept", [("0", None), ("128", "128")])
def test_only_a_real_bpm_is_kept(tmp_path, ext, came, kept):
    path = _audio(tmp_path, ext)
    _set_bpm(path, came)
    ok, _ = _enhance(path, dict(CORE))
    assert ok and _bpm(path) == kept


@pytest.fixture
def analysis(monkeypatch):
    from core.library2 import tag_cache, validation
    from core.metadata import common
    from core.repair_jobs import base
    monkeypatch.setattr(base, "hand_tagged_path_keys", lambda db: set())
    monkeypatch.setattr(base, "is_hand_tagged_path", lambda path, keys: False)
    monkeypatch.setattr(validation, "album_is_hand_tagged", lambda conn, tid: False)
    monkeypatch.setattr(tag_cache, "read_and_persist_tag_cache", lambda *a, **k: None)
    monkeypatch.setattr(common, "get_file_lock", lambda path: contextlib.nullcontext())

    class DB:
        def _get_connection(self):
            return contextlib.closing(type("C", (), {"commit": lambda s: None, "close": lambda s: None})())
    worker = object.__new__(MusicAnalysisWorker)
    worker._get = lambda key, default=None: {"music_analysis.write_tags": "all"}.get(key, default)
    worker.db = DB()
    writes = []
    worker._write = lambda path, bpm, key: writes.append(bpm) or True
    return worker, writes


@pytest.mark.parametrize("tags, source, written", [
    ({"bpm": ["0"]}, "analysis", True),
    ({}, "analysis", True),
    ({}, "metadata", True),          # Deezer's, which the library shows already
    ({"bpm": ["96"]}, "analysis", False),
    ({"bpm": ["96"]}, "metadata", False),
    ({}, "tags", False),
])
def test_a_missing_bpm_is_filled(analysis, tmp_path, tags, source, written):
    worker, writes = analysis
    chosen = {"bpm": 96.7, "bpm_source": source, "bpm_confidence": 0.95,
              "key": None, "key_source": None, "key_confidence": None}
    worker._maybe_write({"id": 1, "track_id": 11, "path": "x.flac", "added_at": None},
                        str(tmp_path / "x.flac"), tags, chosen)
    assert bool(writes) is written
