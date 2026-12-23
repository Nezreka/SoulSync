"""#2873 follow-up: the segment and trailer caches can be moved by setting.
The lookup imported a module that doesn't exist, so the setting was ignored."""
from pathlib import Path

from core.player import hls_cast, trailer_stream


def test_the_settings_move_both_caches(monkeypatch, tmp_path):
    monkeypatch.delenv("SOULSYNC_SEGMENT_CACHE_DIR", raising=False)
    monkeypatch.delenv("SOULSYNC_TRAILER_CACHE_DIR", raising=False)
    values = {"player.transcode.segment_cache_dir": str(tmp_path / "segs"),
              "player.trailer_cache_dir": str(tmp_path / "trailers")}
    from core import settings
    monkeypatch.setattr(settings.config_manager, "get", lambda k, d=None: values.get(k, d))
    assert hls_cast.segment_cache_dir() == Path(tmp_path / "segs")
    assert trailer_stream.trailer_cache_dir() == Path(tmp_path / "trailers")
