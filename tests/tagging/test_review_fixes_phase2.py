"""Gemini's review of phase 2, each point pinned:
1. the UI tag editor (file_tags.write_embedded_tag) writes and deletes the
   moved fields at their standard spot, takes out the old custom copy, and a
   compilation edited to 0/False/no removes the flag;
2. tagfields.write_at never turns a false flag into "on";
3. the native-name check is case-blind ("lyrics" == "LYRICS")."""
from __future__ import annotations

import mutagen
import pytest

from core.library.file_tags import read_embedded_tags as _read_embedded, write_embedded_tag


def read_embedded_tags(path):
    """the tags the inspector shows (its result nests them under "tags")"""
    return _read_embedded(path).get("tags") or {}
from core.metadata import musicbrainz_tags as MBT
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio

CONTAINERS = ["mp3", "flac", "ogg", "opus", "m4a", "aiff"]
EDITABLE = ["composer", "grouping", "key", "conductor", "remixer", "lyricist", "language",
            "work", "movement", "album_artists", "artistsort", "albumartistsort"]


def _keys(path):
    audio = mutagen.File(str(path))
    return {str(k).lower() for k in (audio.tags.keys() if audio.tags else [])}


def _plant_old_copy(path, field):
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    TF.write_at(audio, get_mutagen_symbols(), MBT._freeform_field(field.upper()), ["Old"])
    audio.save()


def _all_values(path):
    """every value anywhere in the file's tags, as text"""
    audio = mutagen.File(str(path))
    out = []
    for _key, val in (audio.tags.items() if audio.tags else []):
        for v in (val if isinstance(val, list) else [getattr(val, "text", val)]):
            if isinstance(v, (list, tuple)):
                out.extend(str(x) for x in v)
            else:
                out.append(bytes(v).decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) or hasattr(v, "dataformat") else str(v))
    return out


def _had_old_copy(field):
    """only fields an older SoulSync wrote to a custom tag have an old copy"""
    return MBT._legacy_field(field.upper()) is not None


@pytest.mark.parametrize("container", CONTAINERS)
@pytest.mark.parametrize("field", EDITABLE)
def test_an_editor_edit_lands_natively_and_leaves_one_copy(tmp_path, container, field):
    path = make_audio(tmp_path, container)
    if _had_old_copy(field):
        _plant_old_copy(path, field)
    res = write_embedded_tag(str(path), field, "Edited")
    assert res.get("success"), res
    assert read_embedded_tags(str(path)).get(field) == "Edited"
    assert "Old" not in _all_values(path), "the old copy was left in the file"
    # and it sits where the shared reader looks
    assert MBT.read_tag(mutagen.File(str(path)), field.upper(), get_mutagen_symbols()) == "Edited"


@pytest.mark.parametrize("container", CONTAINERS)
@pytest.mark.parametrize("field", EDITABLE)
def test_an_editor_delete_takes_it_out_everywhere(tmp_path, container, field):
    path = make_audio(tmp_path, container)
    write_embedded_tag(str(path), field, "Edited")
    if _had_old_copy(field):
        _plant_old_copy(path, field)        # both copies present
    assert write_embedded_tag(str(path), field, None).get("success")
    assert field not in read_embedded_tags(str(path))
    assert "Old" not in _all_values(path) and "Edited" not in _all_values(path)


@pytest.mark.parametrize("container", CONTAINERS)
@pytest.mark.parametrize("off", ["0", "False", "no", "", "off", "Off"])
def test_a_compilation_edited_off_removes_the_flag(tmp_path, container, off):
    path = make_audio(tmp_path, container)
    assert write_embedded_tag(str(path), "compilation", "1").get("success")
    assert read_embedded_tags(str(path)).get("compilation")
    assert write_embedded_tag(str(path), "compilation", off).get("success")
    assert not read_embedded_tags(str(path)).get("compilation")
    assert not {"tcmp", "cpil", "compilation"} & _keys(path)


@pytest.mark.parametrize("container", ["mp3", "flac", "m4a", "opus"])
@pytest.mark.parametrize("off", [False, 0, "False", "0", "no", "off"])
def test_the_table_never_writes_a_false_flag_as_on(tmp_path, container, off):
    path = make_audio(tmp_path, container)
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    symbols = get_mutagen_symbols()
    TF.write(audio, symbols, "compilation", True)
    TF.write(audio, symbols, "compilation", off)
    assert TF.read(audio, symbols, "compilation") == []


@pytest.mark.parametrize("container", ["mp3", "flac", "m4a", "opus"])
@pytest.mark.parametrize("off", [False, 0, "False", "0", "no", "off", "OFF", ""])
def test_the_music_tag_writer_takes_the_same_words_for_off(tmp_path, container, off):
    """musicbrainz_tags.write_tag and the table agree on what "off" is: it had
    its own list without "off" (Gemini, Phase 2 review)"""
    path = make_audio(tmp_path, container)
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    symbols = get_mutagen_symbols()
    MBT.write_tag(audio, "COMPILATION", "1", symbols)
    assert TF.read(audio, symbols, "compilation")
    MBT.write_tag(audio, "COMPILATION", off, symbols)
    assert TF.read(audio, symbols, "compilation") == []


@pytest.mark.parametrize("spelling", ["LYRICS", "lyrics", "Lyrics", "COPYRIGHT", "copyright"])
def test_the_native_check_is_case_blind(spelling):
    native = MBT.tag_field(spelling)
    assert not native.id3.startswith("TXXX:"), native
