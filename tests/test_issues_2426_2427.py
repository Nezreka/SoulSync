"""Tests for #2426 (Metadata Date Field: DATE/ORIGINALDATE & singles) and #2427 (Whisper Lyrics)."""


from __future__ import annotations

from pathlib import Path

import pytest

from core import whisper_lyrics as WL
from core.repair_jobs import album_release_year_repair as ARY


def test_whisper_lrc_formatting_and_hallucination_filtering():
    """#2427: segments_to_lrc formats [mm:ss.xx] timestamps and strips hallucinations."""
    segs = [
        {"start": 0.0, "end": 3.0, "text": "[Music]", "no_speech_prob": 0.1},
        {"start": 4.25, "end": 8.0, "text": "Hello from the other side", "no_speech_prob": 0.05},
        # Immediate stutter duplicate within 1.5s should be dropped
        {"start": 5.0, "end": 6.0, "text": "Hello from the other side", "no_speech_prob": 0.05},
        # High no_speech_prob should be dropped
        {"start": 10.0, "end": 12.0, "text": "ghost words", "no_speech_prob": 0.9, "avg_logprob": -1.0},
        # Common YouTube/Whisper outro hallucination should be dropped
        {"start": 15.0, "end": 17.0, "text": "Thank you for watching!", "no_speech_prob": 0.1},
        # Real chorus repeat spaced > 1.5s apart must be preserved
        {"start": 65.5, "end": 70.0, "text": "Hello from the other side", "no_speech_prob": 0.02},
    ]
    lrc = WL.segments_to_lrc(segs)
    lines = lrc.strip().splitlines()
    assert lines[0] == "[re:SoulSync Whisper]"
    assert lines[1] == "[00:04.25] Hello from the other side"
    assert lines[2] == "[01:05.50] Hello from the other side"
    assert len(lines) == 3
    # Boundary rounding must carry into minutes, never produce [00:60.00]
    assert WL.format_lrc_timestamp(59.999) == "[01:00.00]"
    assert WL.format_lrc_timestamp(0.0) == "[00:00.00]"


def test_a_sung_line_whisper_is_sure_of_is_kept_2448():
    """#2448: over a band whisper's no-speech score runs high on real singing.
    a high score alone isn't silence; a line it was also sure of is kept"""
    segs = [
        {"start": 1.0, "end": 4.0, "text": "we were young and so in love", "no_speech_prob": 0.92,
         "avg_logprob": -0.25},
        {"start": 6.0, "end": 8.0, "text": "ghost words", "no_speech_prob": 0.92, "avg_logprob": -0.9},
    ]
    lines = WL.segments_to_lrc(segs).strip().splitlines()
    assert lines[1:] == ["[00:01.00] we were young and so in love"]


def test_songs_skip_the_speech_detector_unless_asked_2448():
    """#2448: the video subtitle options ran silero vad, trained on talking,
    which misses singing over music. songs leave it off by default; on, it is
    looser than for talking. line timestamps only, language passed through"""
    from core.video.subtitles.ai import engine as E
    off = WL.song_transcribe_options()
    assert off["vad_filter"] is False and "vad_parameters" not in off
    assert off["word_timestamps"] is False and "hallucination_silence_threshold" not in off
    assert "language" not in off
    on = WL.song_transcribe_options(lang="it", vad=True)
    assert on["vad_filter"] is True and on["language"] == "it"
    assert on["vad_parameters"]["threshold"] < E.VAD_PARAMETERS["threshold"]
    # the video side's own options are untouched
    assert E.TRANSCRIBE_OPTIONS["vad_filter"] is True and E.TRANSCRIBE_OPTIONS["word_timestamps"] is True


def test_the_transcribe_call_follows_the_vad_setting_2448(tmp_path, monkeypatch):
    from core.video.subtitles.ai import engine as E
    seen = []

    class _Model:
        def transcribe(self, path, **opts):
            seen.append(opts)
            seg = type("S", (), {"start": 0.5, "end": 2.0, "text": "la la la love",
                                 "avg_logprob": -0.2, "no_speech_prob": 0.9, "compression_ratio": 1.2})
            return iter([seg]), None
    monkeypatch.setattr(E, "load_model", lambda *a, **k: (_Model(), "cpu"))
    monkeypatch.setattr(WL, "_extract_mono_wav", lambda *a, **k: None)
    lrc = WL._run_transcribe("x.flac", str(tmp_path / "x.wav"), str(tmp_path), device="auto", lang="",
                             background=False, cancel_check=None)
    assert seen[-1]["vad_filter"] is False
    assert "[00:00.50] la la la love" in lrc
    WL._run_transcribe("x.flac", str(tmp_path / "x.wav"), str(tmp_path), device="auto", lang="fr",
                       background=False, cancel_check=None, vad=True)
    assert seen[-1]["vad_filter"] is True and seen[-1]["language"] == "fr"


def test_vocals_only_hands_back_the_vocal_stem_2448(tmp_path):
    """#2448: whisper hears the band's words better with the band taken out"""
    class _Sep:
        def separate(self, path, out_dir):
            p = tmp_path / "vocals.wav"
            p.write_bytes(b"RIFF")
            return {"vocals": str(p), "drums": str(tmp_path / "drums.wav")}
    assert WL.vocals_only("song.flac", str(tmp_path), separator=_Sep()) == str(tmp_path / "vocals.wav")


def test_a_separation_that_fails_falls_back_to_the_whole_song_2448(tmp_path):
    class _Boom:
        def separate(self, path, out_dir):
            raise RuntimeError("model download failed")
    assert WL.vocals_only("song.flac", str(tmp_path), separator=_Boom()) is None

    class _NoVocals:
        def separate(self, path, out_dir):
            return {"drums": str(tmp_path / "drums.wav")}
    assert WL.vocals_only("song.flac", str(tmp_path), separator=_NoVocals()) is None


def test_the_transcribe_call_reads_the_vocals_when_asked_2448(tmp_path, monkeypatch):
    from core.video.subtitles.ai import engine as E
    read = []

    class _Model:
        def transcribe(self, path, **opts):
            seg = type("S", (), {"start": 0.5, "end": 2.0, "text": "la la la love",
                                 "avg_logprob": -0.2, "no_speech_prob": 0.1, "compression_ratio": 1.2})
            return iter([seg]), None
    monkeypatch.setattr(E, "load_model", lambda *a, **k: (_Model(), "cpu"))
    monkeypatch.setattr(WL, "_extract_mono_wav", lambda src, wav, **k: read.append(src))
    seen_dirs = []

    def _vocals(path, work_dir, **k):
        seen_dirs.append(work_dir)
        return work_dir + "/vocals.wav"
    monkeypatch.setattr(WL, "vocals_only", _vocals)
    WL._run_transcribe("song.flac", str(tmp_path / "x.wav"), str(tmp_path), device="auto", lang="",
                       background=False, cancel_check=None, separate=True)
    assert read[-1].endswith("/vocals.wav")
    import os
    assert not os.path.exists(seen_dirs[-1])  # the stems are thrown away
    # off (the default): the whole song, as before
    WL._run_transcribe("song.flac", str(tmp_path / "x.wav"), str(tmp_path), device="auto", lang="",
                       background=False, cancel_check=None)
    assert read[-1] == "song.flac"


def test_separating_is_off_unless_turned_on_2448():
    class _CM:
        def __init__(self, v):
            self.v = v

        def get(self, key, default=None):
            return self.v if key == "metadata_enhancement.whisper_lyrics_separate" else default
    assert WL.separate_enabled(_CM(False)) is False
    assert WL.separate_enabled(_CM(True)) is True


def test_whisper_default_config_import_and_lock_check(tmp_path, monkeypatch):
    """#2427: is_enabled() reads core.settings.config_manager without ImportError,
    and generate_lyrics_for_file respects core.library2.locks."""
    # Must not raise or swallow ImportError
    assert isinstance(WL.is_enabled(), bool)

    audio = tmp_path / "locked.flac"
    audio.write_bytes(b"fake")
    from core.library2 import locks

    monkeypatch.setattr(locks, "blocks_file", lambda fp, scope, field: True)
    res = WL.generate_lyrics_for_file(str(audio))
    assert res["success"] is False
    assert "locked" in res["error"].lower()


def test_whisper_generate_lyrics_for_file_writes_lrc_and_respects_existing(tmp_path, monkeypatch):
    """#2427: generate_lyrics_for_file writes atomic .lrc, embeds, and never clobbers existing."""
    audio = tmp_path / "song.flac"
    audio.write_bytes(b"fake-audio")

    monkeypatch.setattr(
        WL,
        "status",
        lambda cm=None, **kw: {
            "available": True,
            "enabled": True,
            "engine": "faster-whisper",
            "ffmpeg": True,
            "installed_models": ["small"],
            "active_model": "small",
            "reason": None,
        },
    )
    monkeypatch.setattr(
        WL,
        "transcribe_to_lrc",
        lambda path, **kw: "[re:SoulSync Whisper]\n[00:01.00] Singing in the rain\n",
    )
    embedded = []
    from core import lyrics_client as lc_mod

    monkeypatch.setattr(lc_mod.lyrics_client, "_embed_lyrics", lambda fp, txt: embedded.append((fp, txt)) or True)

    res = WL.generate_lyrics_for_file(str(audio), embed=True)
    assert res["success"] is True
    assert res["source"] == "whisper"
    assert res["embedded"] is True
    lrc_file = Path(res["lrc_path"])
    assert lrc_file.is_file()
    assert "[00:01.00] Singing in the rain" in lrc_file.read_text(encoding="utf-8")
    assert len(embedded) == 1

    # Second call without overwrite returns already_exists without re-transcribing
    res2 = WL.generate_lyrics_for_file(str(audio), overwrite=False)
    assert res2["success"] is True
    assert res2["already_exists"] is True


def test_resolve_canonical_album_year_disambiguates_single_vs_album_2426():
    """#2426: when a 1-track single shares a title with an album on MusicBrainz,
    resolve_canonical_album_year picks the Single release group instead of bailing."""

    class _FakeMB:
        def search_release(self, title, artist, limit=5):
            return [
                {
                    "id": "rel-album",
                    "date": "2024-05-10",
                    "release-group": {
                        "id": "rg-album",
                        "primary-type": "Album",
                        "first-release-date": "2024-05-10",
                    },
                },
                {
                    "id": "rel-single",
                    "date": "2024-02-14",
                    "release-group": {
                        "id": "rg-single",
                        "primary-type": "Single",
                        "first-release-date": "2024-02-14",
                    },
                },
            ]

        def search_release_groups(self, *args, **kwargs):
            return []

    got = ARY.resolve_canonical_album_year(
        mb_client=_FakeMB(),
        album_title="Shared Title",
        artist_name="Indie Band",
        track_count=1,
        prefer_original_year=True,
        memo={},
        track_titles=["Shared Title"],
    )
    assert got is not None
    year, full_date, rel_id, rg_id = got
    assert year == "2024"
    assert full_date == "2024-02-14"
    assert rel_id == "rel-single"
    assert rg_id == "rg-single"


def test_missing_lyrics_job_whisper_fallback_surfaces_absent_tracks_2427(tmp_path, monkeypatch):
    """#2427: when whisper_lyrics_enabled is True and Whisper is available,
    MissingLyricsJob surfaces LRClib-absent tracks as Whisper findings."""
    from types import SimpleNamespace
    from core.repair_jobs.base import JobContext
    from core.repair_jobs.missing_lyrics import MissingLyricsJob
    from core import lyrics_client as LC
    from core import whisper_lyrics as WL

    audio = tmp_path / "rare.flac"
    audio.write_bytes(b"fLaC")

    class _FakeConfig:
        def get(self, key, default=None):
            if key == "metadata_enhancement.lrclib_enabled":
                return True
            if key == "metadata_enhancement.whisper_lyrics_enabled":
                return True
            return default

    class _FakeDB:
        def _get_connection(self):
            raise RuntimeError("no sqlite needed for this unit test")

    subject = {
        "track_id": 42,
        "file_id": 99,
        "album_id": 7,
        "artist_id": 3,
        "title": "Rare Track",
        "artist_name": "Underground",
        "album_title": "Demo",
        "path": str(audio),
        "duration": 180000,
    }
    monkeypatch.setattr(
        "core.library2.maintenance_subjects.active_file_subjects",
        lambda db, cfg: [subject],
    )
    monkeypatch.setattr(
        "core.library2.paths.resolve_lib2_path",
        lambda path, config_manager=None: path,
    )
    monkeypatch.setattr(
        "core.repair_jobs.missing_lyrics.MissingLyricsJob._load_pending_keys",
        lambda self, db: (set(), set()),
    )
    monkeypatch.setattr(
        "core.repair_jobs.missing_lyrics.MissingLyricsJob._get_settings",
        lambda self, ctx: {},
    )
    monkeypatch.setattr(WL, "status", lambda cfg=None, model_name=None: {"available": True, "active_model": "base"})

    fake_client = SimpleNamespace(
        api=object(),
        check_remote_lyrics=lambda *a, **k: SimpleNamespace(status="absent", reason="not found", error_kind="not_found"),
    )
    monkeypatch.setattr(LC, "lyrics_client", fake_client)

    findings = []
    ctx = JobContext(
        db=_FakeDB(),
        transfer_folder=str(tmp_path),
        config_manager=_FakeConfig(),
        create_finding=lambda **kwargs: (findings.append(kwargs) or True),
    )

    res = MissingLyricsJob().scan(ctx)
    assert res.findings_created == 1
    assert len(findings) == 1
    assert findings[0]["details"]["source"] == "whisper"
    assert "Whisper" in findings[0]["description"]


def test_missing_lyrics_job_whisper_disabled_skips_absent_tracks_2427(tmp_path, monkeypatch):
    """#2427: when whisper_lyrics_enabled is False, LRClib-absent tracks stay skipped."""
    from types import SimpleNamespace
    from core.repair_jobs.base import JobContext
    from core.repair_jobs.missing_lyrics import MissingLyricsJob
    from core import lyrics_client as LC

    audio = tmp_path / "instrumental.flac"
    audio.write_bytes(b"fLaC")

    class _FakeConfig:
        def get(self, key, default=None):
            if key == "metadata_enhancement.lrclib_enabled":
                return True
            if key == "metadata_enhancement.whisper_lyrics_enabled":
                return False
            return default

    class _FakeDB:
        def _get_connection(self):
            raise RuntimeError("no sqlite needed for this unit test")

    subject = {
        "track_id": 43,
        "file_id": 100,
        "album_id": 7,
        "artist_id": 3,
        "title": "Instrumental",
        "artist_name": "Underground",
        "album_title": "Demo",
        "path": str(audio),
        "duration": 180000,
    }
    monkeypatch.setattr(
        "core.library2.maintenance_subjects.active_file_subjects",
        lambda db, cfg: [subject],
    )
    monkeypatch.setattr(
        "core.library2.paths.resolve_lib2_path",
        lambda path, config_manager=None: path,
    )
    monkeypatch.setattr(
        "core.repair_jobs.missing_lyrics.MissingLyricsJob._load_pending_keys",
        lambda self, db: (set(), set()),
    )
    monkeypatch.setattr(
        "core.repair_jobs.missing_lyrics.MissingLyricsJob._get_settings",
        lambda self, ctx: {},
    )

    fake_client = SimpleNamespace(
        api=object(),
        check_remote_lyrics=lambda *a, **k: SimpleNamespace(status="absent", reason="not found", error_kind="not_found"),
    )
    monkeypatch.setattr(LC, "lyrics_client", fake_client)

    findings = []
    ctx = JobContext(
        db=_FakeDB(),
        transfer_folder=str(tmp_path),
        config_manager=_FakeConfig(),
        create_finding=lambda **kwargs: (findings.append(kwargs) or True),
    )

    res = MissingLyricsJob().scan(ctx)
    assert res.findings_created == 0
    assert res.skipped == 1
    assert findings == []


def test_missing_lyrics_job_lrclib_disabled_still_surfaces_whisper_2427(tmp_path, monkeypatch):
    """#2427: when LRClib is disabled but whisper_lyrics_enabled is True and
    available, MissingLyricsJob skips LRClib probes and surfaces Whisper findings."""
    from core.repair_jobs.base import JobContext
    from core.repair_jobs.missing_lyrics import MissingLyricsJob
    from core import whisper_lyrics as WL

    audio = tmp_path / "local_only.flac"
    audio.write_bytes(b"fLaC")

    class _FakeConfig:
        def get(self, key, default=None):
            if key == "metadata_enhancement.lrclib_enabled":
                return False
            if key == "metadata_enhancement.whisper_lyrics_enabled":
                return True
            return default

    class _FakeDB:
        def _get_connection(self):
            raise RuntimeError("no sqlite needed")

    subject = {
        "track_id": 44,
        "file_id": 101,
        "album_id": 8,
        "artist_id": 4,
        "title": "Local Song",
        "artist_name": "Indie",
        "album_title": "EP",
        "path": str(audio),
        "duration": 120000,
    }
    monkeypatch.setattr(
        "core.library2.maintenance_subjects.active_file_subjects",
        lambda db, cfg: [subject],
    )
    monkeypatch.setattr(
        "core.library2.paths.resolve_lib2_path",
        lambda path, config_manager=None: path,
    )
    monkeypatch.setattr(
        "core.repair_jobs.missing_lyrics.MissingLyricsJob._load_pending_keys",
        lambda self, db: (set(), set()),
    )
    monkeypatch.setattr(
        "core.repair_jobs.missing_lyrics.MissingLyricsJob._get_settings",
        lambda self, ctx: {},
    )
    monkeypatch.setattr(WL, "status", lambda cfg=None, model_name=None: {"available": True, "active_model": "base"})

    findings = []
    ctx = JobContext(
        db=_FakeDB(),
        transfer_folder=str(tmp_path),
        config_manager=_FakeConfig(),
        create_finding=lambda **kwargs: (findings.append(kwargs) or True),
    )
    res = MissingLyricsJob().scan(ctx)
    assert res.findings_created == 1
    assert findings[0]["details"]["source"] == "whisper"


def test_repair_worker_fix_missing_lyrics_whisper_direct_2427(tmp_path, monkeypatch):
    """#2427: _fix_missing_lyrics calls whisper_lyrics directly for source='whisper',
    respects _explicit_single_fix, and surfaces Whisper errors instead of LRClib text."""
    from core.repair_worker import RepairWorker
    from core import whisper_lyrics as WL

    audio = tmp_path / "song.flac"
    audio.write_bytes(b"fLaC")

    worker = RepairWorker.__new__(RepairWorker)
    fake_cfg = object()
    worker._config_manager = fake_cfg
    worker._resolve_finding_path = lambda entity_id, raw_path: (str(audio), 42)
    refreshed = []
    worker._refresh_lib2_tag_cache = lambda details, resolved: refreshed.append(resolved)

    calls = []

    def _fake_ok(path, config_manager=None, embed=True, background=True):
        calls.append((path, config_manager, embed, background))
        return {"success": True, "model": "base"}

    monkeypatch.setattr(WL, "generate_lyrics_for_file", _fake_ok)
    out = worker._fix_missing_lyrics(
        "track",
        "lib2:42",
        str(audio),
        {"file_path": str(audio), "source": "whisper", "_explicit_single_fix": True},
    )
    assert out["success"] is True
    assert "Whisper (base)" in out["message"]
    assert calls == [(str(audio), fake_cfg, True, False)]
    assert refreshed == [str(audio)]

    # Error propagation
    monkeypatch.setattr(
        WL,
        "generate_lyrics_for_file",
        lambda *a, **k: {"success": False, "error": "No vocals detected in this track."},
    )
    err = worker._fix_missing_lyrics(
        "track",
        "lib2:42",
        str(audio),
        {"file_path": str(audio), "source": "whisper"},
    )
    assert err["success"] is False
    assert err["error"] == "No vocals detected in this track."


def _flac(tmp_path):
    import shutil
    import subprocess
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    path = tmp_path / "t.flac"
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=stereo", "-t", "0.1", str(path)], check=True)
    return path


def test_originaldate_is_never_made_from_this_releases_date_2426(tmp_path):
    """a 2020 remaster of a 1975 album must not claim 2020 as its original:
    with no ORIGINALDATE in the file, none is written; DATE carries the date"""
    from mutagen.flac import FLAC

    from core.tag_writer import write_tags_to_file
    path = _flac(tmp_path)
    assert write_tags_to_file(str(path), {"title": "T", "year": 2020, "release_date": "2020-03-14"},
                              embed_cover=False)["success"]
    tags = FLAC(str(path))
    assert "originaldate" not in tags and "originalyear" not in tags
    assert str(tags.get("date", [""])[0]).startswith("2020")


def test_an_existing_originaldate_gets_more_precise_in_the_same_year_2426(tmp_path):
    from mutagen.flac import FLAC

    from core.tag_writer import write_tags_to_file
    path = _flac(tmp_path)
    f = FLAC(str(path))
    f["originaldate"] = "2020"
    f.save()
    write_tags_to_file(str(path), {"title": "T", "year": 2020, "release_date": "2020-03-14"}, embed_cover=False)
    # 2020 -> 2020-03-14: the same year, more precise. startswith("2020") also
    # passed when nothing was written at all
    assert FLAC(str(path)).get("originaldate") == ["2020-03-14"]
    assert FLAC(str(path)).get("originalyear") == ["2020"]
    # a different year is the real original: left alone
    f = FLAC(str(path))
    f["originaldate"] = "1975"
    f.save()
    write_tags_to_file(str(path), {"title": "T", "year": 2020, "release_date": "2020-03-14"}, embed_cover=False)
    assert FLAC(str(path)).get("originaldate", [""])[0] == "1975"
