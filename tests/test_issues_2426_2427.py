"""Tests for #2426 (Metadata Date Field: DATE/ORIGINALDATE & singles) and #2427 (Whisper Lyrics)."""

from __future__ import annotations

from pathlib import Path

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
        {"start": 10.0, "end": 12.0, "text": "ghost words", "no_speech_prob": 0.9},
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
