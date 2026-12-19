"""Regression tests for the Nov 28 bug fixes:
1. Search all missing / bulk show/season search must not treat owned episodes as
   equal-quality replacements.
2. Imported media files must never inherit mode 000 from torrent downloads.
3. Docker yt-dlp updater falls back cleanly to a persisted writable overlay dir
   when /opt/venv is not writable.
"""

from __future__ import annotations

import os
import sys

from core import ytdlp_update
from core.video import importer, wishlist_search


def test_search_all_and_bulk_show_search_keep_upgrade_guard(monkeypatch):
    prepare_calls = []
    batch_calls = []

    def fake_prepare(items, media_type, *, user_initiated=False):
        prepare_calls.append((media_type, user_initiated))
        return list(items)

    def fake_run_batch(todo, media_type, *, all_sources=False, cap=None, user_initiated=True, **_kw):
        batch_calls.append((media_type, user_initiated))
        return len(todo)

    class FakeDB:
        def movie_wishlist_to_download(self, **kw):
            return []

        def episode_wishlist_to_download(self, **kw):
            return [{"tmdb_id": 100, "season_number": 1, "episode_number": 1, "owned": True}]

        def wishlist_manual_search_items(self, scope, tmdb_id, **kw):
            return [{"tmdb_id": tmdb_id, "season_number": 1, "episode_number": 1, "owned": True}]

    monkeypatch.setattr(wishlist_search, "_prepare", fake_prepare)
    monkeypatch.setattr(wishlist_search, "_run_batch", fake_run_batch)
    monkeypatch.setattr(wishlist_search, "_scene", lambda items, _db: items)
    monkeypatch.setattr("api.video.get_video_db", lambda: FakeDB())
    monkeypatch.setattr("core.profile_context.get_current_profile_id", lambda: 1)
    monkeypatch.setattr(wishlist_search.vpw, "is_running", lambda _m: False)
    monkeypatch.setattr(wishlist_search.vpw, "_default_target_dir", lambda _m: "/tv")
    monkeypatch.setattr(wishlist_search.vpw, "_backfill_movie_available_dates", lambda: None)
    monkeypatch.setattr(wishlist_search.vpw, "_try_claim", lambda _m: True)
    monkeypatch.setattr(wishlist_search.vpw, "_release", lambda _m: None)
    monkeypatch.setattr(wishlist_search.vpw, "_default_max_downloads", lambda _m: 10)

    # 1. search_all() ("Search all missing") must pass user_initiated=False
    class _SyncThread:
        def __init__(self, target, args=(), kwargs=None, **_):
            self._t, self._a, self._k = target, args, kwargs or {}

        def start(self):
            self._t(*self._a, **self._k)

    monkeypatch.setattr(wishlist_search.threading, "Thread", _SyncThread)
    res = wishlist_search.search_all()
    assert res["episode"] == "started"
    assert ("episode", False) in prepare_calls
    assert ("episode", False) in batch_calls

    # 2. bulk show/season manual_search passes user_initiated=False
    prepare_calls.clear()
    batch_calls.clear()
    wishlist_search.manual_search("show", 100, wait=True)
    assert prepare_calls == [("episode", False)]
    assert batch_calls == [("episode", False)]

    # 3. single episode manual_search still passes user_initiated=True (recover corrupt copy)
    prepare_calls.clear()
    batch_calls.clear()
    wishlist_search.manual_search("episode", 100, season_number=1, episode_number=1, wait=True)
    assert prepare_calls == [("episode", True)]
    assert batch_calls == [("episode", True)]


def test_atomic_copy_never_propagates_mode_000(tmp_path, monkeypatch):
    src = tmp_path / "src.mkv"
    dst = tmp_path / "dst.mkv"
    src.write_bytes(b"VIDEOBYTES" * 16)

    # 1. atomic_verified_copy copies bytes cleanly without calling shutil.copystat
    called_copystat = []
    monkeypatch.setattr(importer.shutil, "copystat", lambda *a, **kw: called_copystat.append(a))
    importer.atomic_verified_copy(str(src), str(dst))
    assert dst.is_file()
    assert dst.read_bytes() == src.read_bytes()
    assert called_copystat == []

    # 2. ensure_accessible_mode repairs mode 000 to 0o664 under UMASK=002 on POSIX
    chmod_calls = []
    monkeypatch.setattr(importer.os, "name", "posix", raising=False)

    class _FakeStat:
        st_mode = 0o100000  # mode 000!

    monkeypatch.setattr(importer.os, "stat", lambda p, *a, **kw: _FakeStat())
    # the umask comes from /proc/self/status on linux, so pin the reader itself
    monkeypatch.setattr(importer, "_current_umask", lambda: 0o002)
    monkeypatch.setattr(importer.os, "chmod", lambda p, mode: chmod_calls.append(mode))
    importer.ensure_accessible_mode(str(dst))
    assert chmod_calls == [0o664]


def test_ytdlp_updater_falls_back_to_writable_overlay_in_docker(tmp_path, monkeypatch):
    overlay = tmp_path / "py_packages"
    monkeypatch.setenv("SOULSYNC_PY_PACKAGES", str(overlay))
    monkeypatch.setattr(ytdlp_update, "_env_is_writable", lambda: False)

    seen_cmds = []

    def fake_runner(cmd, timeout):
        seen_cmds.append(cmd)
        return 0, "Successfully installed yt-dlp-2026.11.28", ""

    res = ytdlp_update.run_update("nightly", python="/opt/venv/bin/python", runner=fake_runner)
    assert res["ok"] is True
    assert res["changed"] is True
    assert res["overlay_dir"] == str(overlay)
    assert "--target" in seen_cmds[0] and str(overlay) in seen_cmds[0]
    assert str(overlay) in sys.path
    # clean up sys.path
    if str(overlay) in sys.path:
        sys.path.remove(str(overlay))
