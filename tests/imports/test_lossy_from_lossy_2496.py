"""#2496: the lossy copy can also convert a lossy download (opt-in).

an mp3-320-only library had aac 320 downloads quarantined for a quality
mismatch, because the conversion only ever ran for lossless files. with
"Also convert lossy downloads" on, a lossy file is judged by what it will
become (never above its own bitrate), converted, and counted no better than
the file it came from."""
from core.imports.file_ops import lossy_conversion_plan
from core.imports.pipeline import retained_lossy_quality
from core.quality.model import AudioQuality, QualityTarget


def test_the_plan_never_converts_up_or_into_its_own_codec():
    assert lossy_conversion_plan(AudioQuality("aac", 320, 44100, None), "mp3", "320") == ("mp3", "320")
    assert lossy_conversion_plan(AudioQuality("aac", 256, 44100, None), "mp3", "320") == ("mp3", "256")
    assert lossy_conversion_plan(AudioQuality("mp3", 320, 44100, None), "mp3", "320") is None
    assert lossy_conversion_plan(AudioQuality("m4a", 256, 44100, None), "aac", "256") is None
    assert lossy_conversion_plan(AudioQuality("opus", None, 48000, None), "mp3", "320") is None
    assert lossy_conversion_plan(AudioQuality("mp3", 320, 44100, None), "opus", "320") == ("opus", "256")


def test_a_probed_bitrate_is_read_as_the_standard_rate_it_was_encoded_at():
    """an "aac 320" probes at 317-319: it is converted at, and judged as, mp3 320"""
    assert lossy_conversion_plan(AudioQuality("aac", 318, 44100, None), "mp3", "320") == ("mp3", "320")
    assert lossy_conversion_plan(AudioQuality("aac", 250, 44100, None), "mp3", "320") == ("mp3", "256")
    assert lossy_conversion_plan(AudioQuality("aac", 20, 44100, None), "mp3", "320") == ("mp3", "20")


def test_the_guard_passes_an_aac_probed_just_under_320(monkeypatch):
    on = {"lossy_copy_enabled": True, "lossy_copy_from_lossy": True,
          "lossy_copy_codec": "mp3", "lossy_copy_bitrate": "320"}
    assert _guard(monkeypatch, AudioQuality("aac", 318, 44100, None), on) is None


def test_a_converted_file_counts_no_better_than_its_source():
    src = AudioQuality("aac", 256, 44100, None)
    out = AudioQuality("mp3", 256, 44100, None)
    kept = retained_lossy_quality(src, out)
    assert kept.tier_score() <= src.tier_score() and kept.tier_score() <= out.tier_score()
    # an mp3 made into an opus scores higher as an opus: it's still counted as the mp3
    mp3 = AudioQuality("mp3", 256, 44100, None)
    assert retained_lossy_quality(mp3, AudioQuality("opus", 256, 48000, None)) is mp3
    # a lossless source counts as its output, as before
    flac = AudioQuality("flac", 900, 44100, 16)
    assert retained_lossy_quality(flac, out) is out
    assert retained_lossy_quality(None, out) is out


def _guard(monkeypatch, aq, profile):
    from core.imports import guards
    import core.imports.file_ops as fo
    import core.quality.selection as sel
    monkeypatch.setattr(fo, "probe_audio_quality", lambda path: aq)
    monkeypatch.setattr(sel, "load_profile_by_id", lambda pid: profile)
    monkeypatch.setattr(sel, "targets_from_profile",
                        lambda p: ([QualityTarget(label="MP3 320", format="mp3", min_bitrate=320)], False))
    return guards.check_quality_target("/x/song.m4a", {"track_info": {"name": "Song"}})


def test_the_guard_judges_a_lossy_file_by_what_it_becomes(monkeypatch):
    aac320 = AudioQuality("aac", 320, 44100, None)
    on = {"lossy_copy_enabled": True, "lossy_copy_from_lossy": True,
          "lossy_copy_codec": "mp3", "lossy_copy_bitrate": "320"}
    assert _guard(monkeypatch, aac320, on) is None
    # off (the default): the mismatch stands, as before
    off = dict(on, lossy_copy_from_lossy=False)
    assert "Quality mismatch" in (_guard(monkeypatch, aac320, off) or "")
    # a 128 kbps aac would become a 128 kbps mp3: still a mismatch
    assert "Quality mismatch" in (_guard(monkeypatch, AudioQuality("aac", 128, 44100, None), on) or "")


def test_a_real_aac_file_becomes_an_mp3_at_no_more_than_its_bitrate(tmp_path):
    import shutil
    import subprocess

    import pytest

    from core.imports.file_ops import create_lossy_copy, probe_audio_quality
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    src = tmp_path / "Song.m4a"
    made = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                           "anoisesrc=color=pink:duration=6:sample_rate=44100:amplitude=0.4",
                           "-ac", "2", "-c:a", "aac", "-b:a", "192k", str(src)], capture_output=True)
    if made.returncode != 0:
        pytest.skip("this ffmpeg can't make aac")
    settings = {"enabled": True, "codec": "mp3", "bitrate": "320", "delete_original": False}
    assert create_lossy_copy(str(src), settings=settings) is None          # off: lossless only
    out = create_lossy_copy(str(src), settings=dict(settings, from_lossy=True))
    assert out and out.endswith(".mp3")
    got = probe_audio_quality(out)
    assert got.format == "mp3" and got.bitrate <= 200, "never converted up to 320"


def test_the_original_stays_when_ffmpeg_wrote_no_copy(tmp_path, monkeypatch):
    """keep lossy output only deletes the original once the copy is on disk,
    not on ffmpeg's word alone"""
    from types import SimpleNamespace

    import core.metadata.lossy_tags as LT
    from core.imports import file_ops

    src = tmp_path / "Song.flac"
    src.write_bytes(b"fLaC" + b"\0" * 64)
    monkeypatch.setattr(file_ops.shutil, "which", lambda name: "ffmpeg")
    monkeypatch.setattr(file_ops.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=0, stderr="", stdout=""))
    monkeypatch.setattr(LT, "carry_tags_to_lossy_copy", lambda *a, **k: None)
    file_ops.create_lossy_copy(str(src), settings={"enabled": True, "codec": "mp3", "bitrate": "320",
                                                   "delete_original": True})
    assert src.exists()


def test_the_setting_is_kept_on_the_profile(tmp_path):
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "m.db"))
    pid = db.create_quality_profile("Lossy library", {"ranked_targets": [], "lossy_copy_from_lossy": True})
    assert pid
    got = next(p for p in db.list_quality_profiles() if p["id"] == pid)
    assert got["lossy_copy_from_lossy"] is True
    assert db.update_quality_profile(pid, {"ranked_targets": [], "lossy_copy_from_lossy": False})
    got = next(p for p in db.list_quality_profiles() if p["id"] == pid)
    assert got["lossy_copy_from_lossy"] is False


def _convert_writing(tmp_path, monkeypatch, copy_bytes, reads_as_audio):
    from types import SimpleNamespace

    import core.metadata.lossy_tags as LT
    from core.imports import file_ops

    src = tmp_path / "Song.flac"
    src.write_bytes(b"fLaC" + b"\0" * 64)

    def fake_ffmpeg(cmd, *a, **k):
        open(cmd[-1], "wb").write(copy_bytes)
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(file_ops.shutil, "which", lambda name: "ffmpeg")
    monkeypatch.setattr(file_ops.subprocess, "run", fake_ffmpeg)
    monkeypatch.setattr(LT, "carry_tags_to_lossy_copy", lambda *a, **k: None)
    monkeypatch.setattr(file_ops, "probe_audio_quality",
                        lambda p: SimpleNamespace() if reads_as_audio else None)
    file_ops.create_lossy_copy(str(src), settings={"enabled": True, "codec": "mp3", "bitrate": "320",
                                                   "delete_original": True})
    return src


def test_the_original_stays_when_the_copy_does_not_read_as_audio(tmp_path, monkeypatch):
    """a tag save that died halfway leaves a non-empty, broken copy: the
    original is the only good file then, so it stays"""
    assert _convert_writing(tmp_path, monkeypatch, b"junk" * 64, reads_as_audio=False).exists()


def test_the_original_goes_once_the_copy_reads_as_audio(tmp_path, monkeypatch):
    assert not _convert_writing(tmp_path, monkeypatch, b"ID3" + b"\0" * 64, reads_as_audio=True).exists()
