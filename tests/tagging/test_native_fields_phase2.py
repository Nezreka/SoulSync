"""tagging phase 2: every field the table knows is written where players and
Picard read it, files an older SoulSync tagged still read the same, a rewrite
leaves one copy, and a compilation flag set to false is no flag."""
from __future__ import annotations

import mutagen
import pytest

from core import tag_writer as TW
from tests.tagging._harness import make_audio

# field -> (old custom spot, new spot) per container, as written before phase 2
LEGACY = {
    "mp3": {"composer": ("TXXX:COMPOSER", "TCOM"), "grouping": ("TXXX:GROUPING", "TIT1"),
            "key": ("TXXX:KEY", "TKEY"), "conductor": ("TXXX:CONDUCTOR", "TPE3")},
    "flac": {"key": ("key", "initialkey"), "movement": ("movement", "movementname")},
    "m4a": {"composer": ("----:com.apple.iTunes:COMPOSER", "\xa9wrt"),
            "grouping": ("----:com.apple.iTunes:GROUPING", "\xa9grp")},
}


def _write_legacy(path, container, spot, value):
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    if container == "mp3":
        from mutagen.id3 import TXXX
        audio.tags.add(TXXX(encoding=3, desc=spot.split(":", 1)[1], text=[value]))
    elif container == "m4a":
        from mutagen.mp4 import MP4FreeForm
        audio[spot] = [MP4FreeForm(value.encode("utf-8"))]
    else:
        audio[spot] = [value]
    audio.save()


def _keys(path):
    audio = mutagen.File(str(path))
    return {str(k) for k in (audio.tags.keys() if audio.tags else [])}


CASES = [(c, f) for c, fields in LEGACY.items() for f in fields]


@pytest.mark.parametrize("container,field", CASES)
def test_a_file_an_older_version_tagged_still_reads(tmp_path, container, field):
    path = make_audio(tmp_path, container)
    old_spot, _ = LEGACY[container][field]
    _write_legacy(path, container, old_spot, "Old Value")
    assert TW.read_tag_field(mutagen.File(str(path)), field) == "Old Value"


@pytest.mark.parametrize("container,field", CASES)
def test_a_rewrite_moves_it_and_leaves_one_copy(tmp_path, container, field):
    path = make_audio(tmp_path, container)
    old_spot, new_spot = LEGACY[container][field]
    _write_legacy(path, container, old_spot, "Old Value")
    assert TW.write_tag_fields(str(path), {field: "New Value"})["success"]
    keys = {k.lower() for k in _keys(path)}
    assert new_spot.lower() in keys
    assert old_spot.lower() not in keys, f"the old {old_spot} copy was left beside {new_spot}"
    assert TW.read_tag_field(mutagen.File(str(path)), field) == "New Value"


@pytest.mark.parametrize("container", ["mp3", "flac", "m4a", "opus"])
def test_a_compilation_set_false_is_no_flag(tmp_path, container):
    path = make_audio(tmp_path, container)
    assert TW.write_tag_fields(str(path), {"compilation": True})["success"]
    flag = {"mp3": "TCMP", "flac": "compilation", "m4a": "cpil", "opus": "compilation"}[container]
    assert flag in {k.lower() if container != "mp3" else k for k in _keys(path)}
    assert TW.write_tag_fields(str(path), {"compilation": False})["success"]
    assert flag not in {k.lower() if container != "mp3" else k for k in _keys(path)}


def test_false_never_marks_a_file_a_compilation(tmp_path):
    path = make_audio(tmp_path, "mp3")
    TW.write_tag_fields(str(path), {"compilation": "False"})
    assert "TCMP" not in _keys(path)
