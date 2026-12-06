"""Regression tests for the 7 bugs caught during the Phase 3 & 4 self-review:
1. tagfields.remove_at for synced_lyrics actually deletes ID3 SYLT (returns bool, not list)
   and on MP4 never deletes plain ©lyr lyrics.
2. lossy_tags.carry_tags_to_lossy_copy translates Vorbis initialkey -> TKEY/initialkey,
   movementname -> MVNM/©mvn, itunesadvisory -> rtng, and syncedlyrics -> SYLT (not TXXX:SYNCEDLYRICS).
3. tagfields.read_at normalizes ID3 advisory codes ('4' / 'Explicit' -> '1').
4. tagfields TIPL write/remove migrates and strips legacy ID3v2.3 IPLS frames (no stale duplicates).
5. SYLT readers ignore format=1 (MPEG frames) instead of misinterpreting frame numbers as milliseconds.
6. lyrics_client._embed_lyrics accepts explicit plain_text alongside synced LRC.
7. file_tags + tagfields round-trip delete of synced_lyrics via UI tag editor.
"""
from __future__ import annotations

import mutagen
import pytest

from core.library.file_tags import read_embedded_tags, write_embedded_tag
from core.lyrics_client import LyricsClient
from core.metadata import lyrics_tags as LT
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols, save_audio_file
from core.metadata.lossy_tags import carry_tags_to_lossy_copy
from tests.tagging._harness import make_audio


@pytest.mark.parametrize("container", ["mp3", "aiff"])
def test_remove_synced_lyrics_deletes_id3_sylt_and_returns_bool(tmp_path, container):
    path = make_audio(tmp_path, container)
    assert LT.write_lyrics_to_file(
        str(path), synced="[00:01.00]Hello\n[00:02.00]World", write_sidecar=False
    )["success"]
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    assert audio.tags.getall("SYLT")

    removed = TF.remove(audio, symbols, "synced_lyrics")
    assert removed is True
    assert not audio.tags.getall("SYLT")
    assert TF.remove(audio, symbols, "synced_lyrics") is False
    # USLT plain lyrics must remain untouched.
    assert audio.tags.getall("USLT")


def test_remove_synced_lyrics_on_mp4_never_deletes_plain_lyrics(tmp_path):
    path = make_audio(tmp_path, "m4a")
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()

    TF.write(audio, symbols, "lyrics", "Plain unsynced lyrics")
    assert TF.remove(audio, symbols, "synced_lyrics") is False
    assert audio["\xa9lyr"] == ["Plain unsynced lyrics"]

    TF.write(audio, symbols, "synced_lyrics", "[00:01.00]Synced line")
    assert TF.remove(audio, symbols, "synced_lyrics") is True
    assert "\xa9lyr" not in audio


def test_ui_tag_editor_delete_synced_lyrics_on_mp3(tmp_path):
    path = make_audio(tmp_path, "mp3")
    assert write_embedded_tag(str(path), "synced_lyrics", "[00:01.00]Line")["success"]
    assert read_embedded_tags(str(path))["tags"].get("synced_lyrics") == "[00:01.00]Line"
    assert write_embedded_tag(str(path), "synced_lyrics", "")["success"]
    assert "synced_lyrics" not in read_embedded_tags(str(path))["tags"]


def test_id3_advisory_read_normalizes_legacy_values(tmp_path):
    from mutagen.id3 import TXXX

    path = make_audio(tmp_path, "mp3")
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    audio.tags.add(TXXX(encoding=3, desc="ITUNESADVISORY", text=["4"]))
    assert save_audio_file(audio, symbols)
    assert TF.read(mutagen.File(str(path)), symbols, "explicit") == ["1"]

    audio = mutagen.File(str(path))
    audio.tags.delall("TXXX:ITUNESADVISORY")
    audio.tags.add(TXXX(encoding=3, desc="ITUNESADVISORY", text=["Clean"]))
    assert save_audio_file(audio, symbols)
    assert TF.read(mutagen.File(str(path)), symbols, "explicit") == ["2"]


def test_tipl_write_and_remove_strips_legacy_ipls_duplicates(tmp_path):
    from mutagen.id3 import IPLS

    path = make_audio(tmp_path, "mp3")
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    audio.tags.add(IPLS(encoding=3, people=[["producer", "Old Producer"], ["engineer", "Keep Engineer"]]))
    assert TF.read(audio, symbols, "producer") == ["Old Producer"]

    TF.write(audio, symbols, "producer", "New Producer")
    assert not audio.tags.getall("IPLS")
    assert TF.read(audio, symbols, "producer") == ["New Producer"]
    assert TF.read(audio, symbols, "engineer") == ["Keep Engineer"]

    assert TF.remove(audio, symbols, "producer") is True
    assert TF.read(audio, symbols, "producer") == []
    assert TF.read(audio, symbols, "engineer") == ["Keep Engineer"]


def test_sylt_format_1_mpeg_frames_is_ignored_not_misread_as_ms(tmp_path):
    from mutagen.id3 import SYLT

    path = make_audio(tmp_path, "mp3")
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    audio.tags.add(SYLT(encoding=3, lang="eng", format=1, type=1, desc="", text=[("Bogus frame", 200)]))
    assert save_audio_file(audio, symbols)

    reopened = mutagen.File(str(path))
    assert TF.read(reopened, symbols, "synced_lyrics") == []
    assert LT.read_lyrics_from_file(str(path), include_sidecar=False)["synced"] is None
    assert "synced_lyrics" not in read_embedded_tags(str(path))["tags"]


def test_lossy_copy_translates_vorbis_names_to_native_mp3_and_m4a_frames(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "dst").mkdir()
    src = make_audio(tmp_path / "src", "flac")
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(src))
    if audio.tags is None:
        audio.add_tags()
    TF.write(audio, symbols, "title", "Test")
    TF.write(audio, symbols, "artist", "Artist")
    TF.write(audio, symbols, "key", "Am")
    TF.write(audio, symbols, "movement", "Allegro")
    TF.write(audio, symbols, "explicit", "1")
    TF.write(audio, symbols, "lyrics", "Line one")
    TF.write(audio, symbols, "synced_lyrics", "[00:01.00]Line one")
    assert save_audio_file(audio, symbols)

    mp3 = make_audio(tmp_path / "dst", "mp3")
    assert carry_tags_to_lossy_copy(str(src), str(mp3), "MP3-320") is True
    mp3_audio = mutagen.File(str(mp3))
    assert mp3_audio.tags["TKEY"].text == ["Am"]
    assert mp3_audio.tags["MVNM"].text == ["Allegro"]
    assert mp3_audio.tags.getall("SYLT")[0].format == 2
    assert "TXXX:SYNCEDLYRICS" not in mp3_audio.tags
    assert "TXXX:INITIALKEY" not in mp3_audio.tags
    assert "TXXX:MOVEMENTNAME" not in mp3_audio.tags

    m4a = make_audio(tmp_path / "dst", "m4a")
    assert carry_tags_to_lossy_copy(str(src), str(m4a), "AAC-256") is True
    m4a_audio = mutagen.File(str(m4a))
    assert m4a_audio["rtng"] == [1]
    assert m4a_audio["\xa9mvn"] == ["Allegro"]
    assert m4a_audio["\xa9lyr"] == ["Line one"]
    assert "----:com.apple.iTunes:ITUNESADVISORY" not in m4a_audio
    assert "----:com.apple.iTunes:SYNCEDLYRICS" not in m4a_audio


def test_lyrics_client_embed_preserves_explicit_plain_alongside_synced(tmp_path):
    path = make_audio(tmp_path, "flac")
    client = LyricsClient.__new__(LyricsClient)
    plain = "Verse one\n\nChorus line"
    synced = "[00:01.00]Verse one\n[00:05.00]Chorus line"
    assert client._embed_lyrics(str(path), synced, plain_text=plain) is True
    got = LT.read_lyrics_from_file(str(path), include_sidecar=False)
    assert got["plain"] == plain
    assert got["synced"] == synced
