"""WavPack and DSD songs are found, read and imported like any other file, and
an import never empties the tags of a format it can't write."""

from __future__ import annotations

import struct
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mutagen import File as MutagenFile
from mutagen.apev2 import BINARY, APEValue
from mutagen.id3 import TALB, TIT2, TPE1, TPE2, TRCK

import core.metadata.enrichment as enrichment
from core.audio_files import MUSIC_EXTENSIONS


def _wavpack(path):
    """one real block header: ten seconds of 44.1 kHz stereo"""
    samples, stereo_44100 = 441_000, 9 << 23
    path.write_bytes(b"wvpk" + struct.pack("<IHBBIIIII", 1024, 0x407, 0, 0, samples, 0, 1, stereo_44100, 0)
                     + b"\x01" * 1024)
    audio = MutagenFile(path)
    audio.add_tags()
    return audio


def _dsf(path):
    data = b"\x69" * 8192
    fmt = struct.pack("<4sQIIIIIIQII", b"fmt ", 52, 1, 0, 2, 2, 2_822_400, 1, 4096 * 8, 4096, 0)
    body = fmt + b"data" + struct.pack("<Q", 12 + len(data)) + data
    path.write_bytes(b"DSD " + struct.pack("<QQQ", 28, 28 + len(body), 0) + body)
    audio = MutagenFile(path)
    audio.add_tags()
    return audio


def _dff(path):
    def chunk(name, data):
        return name + struct.pack(">Q", len(data)) + data
    prop = b"SND " + chunk(b"FS  ", struct.pack(">I", 2_822_400)) + chunk(b"CHNL", struct.pack(">H", 2) + b"SLFTSRGT") \
        + chunk(b"CMPR", b"DSD " + b"\x0enot compressed\x00")
    body = b"DSD " + chunk(b"FVER", struct.pack(">I", 0x01050000)) + chunk(b"PROP", prop) \
        + chunk(b"DSD ", b"\x69" * 8192)
    path.write_bytes(b"FRM8" + struct.pack(">Q", len(body)) + body)
    audio = MutagenFile(path)
    audio.add_tags()
    return audio


MAKERS = {".wv": _wavpack, ".dsf": _dsf, ".dff": _dff}


@pytest.fixture(params=sorted(MAKERS))
def song(tmp_path, request):
    path = tmp_path / f"a file{request.param}"
    audio = MAKERS[request.param](path)
    if request.param == ".wv":
        audio.tags.update({"Title": "Teardrop", "Artist": "Massive Attack", "Album Artist": "Massive", "Track": "3/11",
                           "Disc": "2/2", "Album": "Mezzanine", "Year": "1998", "MUSICBRAINZ_ALBUMID": "a-strangers"})
        audio.tags["Cover Art (Front)"] = APEValue(b"cover.jpg\x00\xff\xd8", BINARY)
    else:
        for frame in (TIT2(text=["Teardrop"]), TPE1(text=["Massive Attack"]), TPE2(text=["Massive"]),
                      TALB(text=["Mezzanine"]), TRCK(text=["3/11"])):
            audio.tags.add(frame)
    audio.save()
    return path


# ── found ────────────────────────────────────────────────────────────────────

def test_every_walk_knows_them():
    from core import auto_import_worker, soulsync_client
    from core.imports import staging
    from core.library import folder_watch_paths
    for module in (auto_import_worker, soulsync_client, staging):
        assert module.AUDIO_EXTENSIONS is MUSIC_EXTENSIONS, module.__name__
    assert folder_watch_paths.AUDIO_EXTS > MUSIC_EXTENSIONS
    assert {".wv", ".dsf", ".dff", ".oga", ".alac", ".ape", ".wma"} <= MUSIC_EXTENSIONS
    # a book is the audiobook side's, and nothing can read an mka's tags
    assert not MUSIC_EXTENSIONS & {".m4b", ".mka"}
    source = Path(__file__).resolve().parents[2].joinpath("web_server.py").read_text(encoding="utf-8")
    assert "\nSTAGING_AUDIO_EXTENSIONS = MUSIC_EXTENSIONS\n" in source


def test_the_import_folder_and_a_refresh_find_one(song, tmp_path, monkeypatch):
    from api import database_admin as da
    from core.imports import staging
    from core.repair_jobs import base
    monkeypatch.setattr(staging, "get_staging_path", lambda: str(tmp_path))
    assert [f["filename"] for f in staging.collect_staging_files()] == [song.name]

    seen = []
    monkeypatch.setattr(da, "config_manager", SimpleNamespace(get=lambda *args: str(tmp_path)))
    monkeypatch.setattr(da, "docker_resolve_path", lambda p: p)
    monkeypatch.setattr(da, "_db_update_phase_callback", lambda text: seen.append(text))
    monkeypatch.setattr(da, "_db_update_error_callback", lambda text: seen.append(text))
    monkeypatch.setattr(da, "get_database", lambda: None)
    monkeypatch.setattr(base, "walk_library", lambda path: [(str(tmp_path), [], [song.name])])
    monkeypatch.setattr(da, "_known_library_files", lambda db: (_ for _ in ()).throw(RuntimeError("far enough")))
    da._run_soulsync_full_refresh()
    assert "Importing local index from 1 files..." in seen


# ── read ─────────────────────────────────────────────────────────────────────

def test_a_scan_and_an_import_read_its_tags(song):
    from core.auto_import_worker import _read_file_tags
    from core.imports.staging import read_staging_file_metadata
    from core.soulsync_client import _read_tags
    before = song.read_bytes()
    tags = _read_tags(str(song))
    assert (tags["title"], tags["artist"], tags["album_artist"], tags["album"], tags["track_number"]) == (
        "Teardrop", "Massive Attack", "Massive", "Mezzanine", 3)
    if song.suffix == ".wv":
        assert (tags["disc_number"], tags["year"], tags["duration_ms"]) == (2, "1998", 10_000)
    assert _read_file_tags(str(song))["track_number"] == 3
    assert read_staging_file_metadata(str(song))["track_number"] == 3
    assert song.read_bytes() == before


def test_lossless_beats_an_mp3_of_the_same_song():
    from core.imports.album_matching import default_quality_rank
    from core.imports.file_ops import get_quality_tier_from_extension
    from core.library.duplicate_keep import format_rank_for_path
    for ext in (".wv", ".dsf", ".dff", ".alac"):
        assert default_quality_rank(ext) > default_quality_rank(".mp3")
        assert format_rank_for_path("a" + ext) > format_rank_for_path("a.mp3")
        assert get_quality_tier_from_extension("a" + ext)[0] == "lossless"


# ── tagged ───────────────────────────────────────────────────────────────────

CORE = {"title": "Angel", "artist": "Massive Attack", "album_artist": "Massive Attack", "album": "Mezzanine",
        "track_number": 1, "total_tracks": 11, "disc_number": 1}


def _enhance(path):
    with patch.object(enrichment, "get_config_manager", return_value=SimpleNamespace(get=lambda key, default=None: default)), \
         patch.object(enrichment, "extract_source_metadata", return_value=dict(CORE)), \
         patch.object(enrichment, "embed_source_ids"), \
         patch.object(enrichment, "embed_album_art_metadata", return_value=True):
        return enrichment.enhance_file_metadata(str(path), context={}, artist={"name": "Massive Attack"}, album_info={})


def test_an_import_tags_dsd_and_leaves_wavpack_its_own(song):
    done = _enhance(song)
    audio = MutagenFile(song)
    if song.suffix == ".wv":
        # its tags can't be written: they stay, but for a stranger's album id
        assert done is False
        assert {k: str(v) for k, v in audio.tags.items() if v.kind == 0} == {
            "Title": "Teardrop", "Artist": "Massive Attack", "Album Artist": "Massive", "Track": "3/11",
            "Disc": "2/2", "Album": "Mezzanine", "Year": "1998"}
        assert "Cover Art (Front)" in audio.tags
    else:
        assert (str(audio.tags["TIT2"]), str(audio.tags["TPE2"]), str(audio.tags["TRCK"])) == (
            "Angel", "Massive Attack", "1/11")
    assert audio.info.length > 0


def test_the_tag_editor_writes_dsd(song):
    from core.tag_writer import read_file_tags, write_tags_to_file
    done = write_tags_to_file(str(song), {"title": "Risingson"})
    if song.suffix == ".wv":
        assert done["success"] is False and "Unsupported" in done["error"]
        assert str(MutagenFile(song).tags["Title"]) == "Teardrop"
    else:
        assert done["success"] is True, done
        assert read_file_tags(str(song))["title"] == "Risingson"
