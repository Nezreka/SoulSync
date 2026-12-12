"""Phase 4 tests: plain lyrics (USLT/LYRICS/©lyr), synced lyrics (ID3 SYLT with ms
timestamps, Vorbis SYNCEDLYRICS, optional MP4 ©lyr), enhanced word-level LRC sidecars,
read-back across all 6 containers, tag_keep preservation, and golden snapshots."""
from __future__ import annotations

import mutagen
import pytest

from core.library.file_tags import read_embedded_tags
from core.lyrics_client import LyricsClient
from core.metadata import lyrics_tags as LT
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from core.metadata.tag_keep import restore_kept_tags, snapshot_kept_tags
from tests.tagging._harness import CONTAINERS, check_golden, dump_tags, make_audio

ALL = sorted(CONTAINERS)

SAMPLE_PLAIN = "First line of the song\nSecond line with é ü 日本"
SAMPLE_LRC = "[00:01.20]First line of the song\n[00:04.50]Second line with é ü 日本"
SAMPLE_ENHANCED = (
    "[00:01.20] <00:01.20>First <00:01.60>line <00:02.00>of <00:02.20>the <00:02.50>song\n"
    "[00:04.50] <00:04.50>Second <00:05.00>line <00:05.40>with <00:05.80>é <00:06.10>ü <00:06.40>日本"
)


def test_lrc_parser_multi_timestamp_offset_and_enhanced():
    raw = (
        "[ar:Artist]\n"
        "[ti:Title]\n"
        "[offset:500]\n"
        "[00:10.00][01:02.50]Chorus line\n"
        "[00:05.00]Verse line\n"
    )
    parsed = LT.parse_lrc(raw)
    assert parsed == [
        ("Verse line", 4500),
        ("Chorus line", 9500),
        ("Chorus line", 62000),
    ]
    assert LT.format_lrc(parsed) == "[00:04.50]Verse line\n[00:09.50]Chorus line\n[01:02.00]Chorus line"
    assert LT.is_synced_lrc(SAMPLE_LRC) is True
    assert LT.is_enhanced_lrc(SAMPLE_LRC) is False
    assert LT.is_enhanced_lrc(SAMPLE_ENHANCED) is True
    assert LT.to_line_synced_lrc(SAMPLE_ENHANCED) == SAMPLE_LRC
    assert LT.strip_lrc_timestamps(SAMPLE_ENHANCED) == SAMPLE_PLAIN
    assert LT.strip_lrc_timestamps(SAMPLE_PLAIN) == SAMPLE_PLAIN


@pytest.mark.parametrize("container", ALL)
def test_plain_lyrics_roundtrip_all_containers(tmp_path, container):
    path = make_audio(tmp_path, container)
    res = LT.write_lyrics_to_file(str(path), plain=SAMPLE_PLAIN, write_sidecar=False)
    assert res["success"] is True
    assert res["embedded_plain"] is True
    assert res["embedded_synced"] is False
    assert res["sidecar_path"] is None

    got = LT.read_lyrics_from_file(str(path), include_sidecar=False)
    assert got["has_lyrics"] is True
    assert got["plain"] == SAMPLE_PLAIN
    assert got["synced"] is None

    if container in ("mp3", "aiff"):
        audio = mutagen.File(str(path))
        assert not audio.tags.getall("SYLT")
        assert audio.tags.getall("USLT")[0].text == SAMPLE_PLAIN


@pytest.mark.parametrize("container", ALL)
def test_synced_lyrics_embed_and_readback_all_containers(tmp_path, container):
    path = make_audio(tmp_path, container)
    res = LT.write_lyrics_to_file(
        str(path),
        synced=SAMPLE_LRC,
        embed=True,
        write_sidecar=True,
        synced_in_mp4=False,
    )
    assert res["success"] is True
    assert res["sidecar_path"] == LT.lrc_sidecar_path(str(path))

    audio = mutagen.File(str(path))
    if container in ("mp3", "aiff"):
        assert res["embedded_plain"] is True
        assert res["embedded_synced"] is True
        uslt = audio.tags.getall("USLT")
        sylt = audio.tags.getall("SYLT")
        assert len(uslt) == 1 and uslt[0].text == SAMPLE_PLAIN
        assert len(sylt) == 1
        assert sylt[0].format == 2
        assert sylt[0].type == 1
        assert sylt[0].text == [("First line of the song", 1200), ("Second line with é ü 日本", 4500)]
    elif container == "m4a":
        # With synced_in_mp4=False, ©lyr holds clean plain lyrics and .lrc holds synced.
        assert audio["\xa9lyr"] == [SAMPLE_PLAIN]
    else:
        assert audio["lyrics"] == [SAMPLE_PLAIN]
        assert audio["syncedlyrics"] == [SAMPLE_LRC]

    got = LT.read_lyrics_from_file(str(path), include_sidecar=True)
    assert got["plain"] == SAMPLE_PLAIN
    assert got["synced"] == SAMPLE_LRC
    assert got["sidecar"] == SAMPLE_LRC

    seen = read_embedded_tags(str(path))["tags"]
    assert seen["lyrics"] == SAMPLE_PLAIN
    if container != "m4a":
        assert seen["synced_lyrics"] == SAMPLE_LRC

    check_golden(f"lyrics_synced__{container}", dump_tags(path))


def test_mp4_synced_in_file_opt_in(tmp_path):
    path = make_audio(tmp_path, "m4a")
    res = LT.write_lyrics_to_file(
        str(path),
        synced=SAMPLE_LRC,
        embed=True,
        write_sidecar=False,
        synced_in_mp4=True,
    )
    assert res["success"] is True
    assert res["embedded_synced"] is True
    assert res["sidecar_path"] is None

    audio = mutagen.File(str(path))
    assert audio["\xa9lyr"] == [SAMPLE_LRC]

    got = LT.read_lyrics_from_file(str(path), include_sidecar=False)
    assert got["synced"] == SAMPLE_LRC
    assert got["plain"] == SAMPLE_PLAIN


@pytest.mark.parametrize("container", ALL)
def test_enhanced_lrc_kept_in_sidecar_and_line_synced_in_tags(tmp_path, container):
    path = make_audio(tmp_path, container)
    res = LT.write_lyrics_to_file(
        str(path),
        enhanced=SAMPLE_ENHANCED,
        embed=True,
        write_sidecar=True,
        synced_in_mp4=True,
    )
    assert res["success"] is True
    assert res["sidecar_path"] is not None

    got = LT.read_lyrics_from_file(str(path), include_sidecar=True)
    assert got["enhanced"] == SAMPLE_ENHANCED
    assert got["synced"] == SAMPLE_LRC
    assert got["plain"] == SAMPLE_PLAIN

    # Embedded synced tag must NOT contain inline <mm:ss.xx> word tags.
    embedded_only = LT.read_lyrics_from_file(str(path), include_sidecar=False)
    assert embedded_only["synced"] == SAMPLE_LRC
    assert "<00:" not in (embedded_only["synced"] or "")


@pytest.mark.parametrize("container", ["mp3", "flac", "ogg", "opus", "aiff"])
def test_tag_keep_preserves_embedded_synced_lyrics(tmp_path, container):
    path = make_audio(tmp_path, container)
    res = LT.write_lyrics_to_file(str(path), synced=SAMPLE_LRC, write_sidecar=False)
    assert res["success"] is True

    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    snap = snapshot_kept_tags(audio, symbols)
    audio.tags.clear()
    restored = restore_kept_tags(audio, symbols, snap)
    assert restored >= 2
    assert TF.read(audio, symbols, "synced_lyrics") == [SAMPLE_LRC]
    assert TF.read(audio, symbols, "lyrics") == [SAMPLE_PLAIN]


@pytest.mark.parametrize("container", ALL)
def test_lyrics_client_embed_lyrics_works_for_all_containers_including_aiff(tmp_path, container):
    path = make_audio(tmp_path, container)
    client = LyricsClient.__new__(LyricsClient)
    assert client._embed_lyrics(str(path), SAMPLE_LRC) is True
    got = LT.read_lyrics_from_file(str(path), include_sidecar=False)
    assert got["plain"] == SAMPLE_PLAIN
    if container != "m4a":
        assert got["synced"] == SAMPLE_LRC
