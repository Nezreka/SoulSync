"""tagging phase 2 can't break a reader: every SoulSync reader of the moved
fields (composer, grouping, key, conductor, remixer, lyricist, language,
work, movement, compilation, album artists) finds at least as much in a file
written the new way as in one written the old way, in every container.

old way = exactly what the writer did before phase 2: a freeform tag named
after the field (TXXX:COMPOSER, ----:COMPOSER, the vorbis "key" comment,
"True" for compilation). each field carries a unique marker, so a reader
"finding" a field means the marker shows up in what it returns."""
from __future__ import annotations

import pytest

from core import tag_writer as TW
from core.metadata import musicbrainz_tags as MBT
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio

MOVED = ["composer", "grouping", "key", "conductor", "remixer", "lyricist", "language",
         "work", "movement", "album_artists"]
CONTAINERS = ["mp3", "flac", "ogg", "opus", "m4a", "aiff"]


def _marker(field):
    return f"M{abs(hash(field)) % 100000:05d}{field[:3].upper()}"


def _write_old_way(path):
    import mutagen
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    symbols = get_mutagen_symbols()
    for f in MOVED:
        TF.write_at(audio, symbols, MBT._freeform_field(f.upper()), [_marker(f)])
    TF.write_at(audio, symbols, MBT._freeform_field("COMPILATION"), ["True"])
    audio.save()


def _write_new_way(path):
    values = {f: _marker(f) for f in MOVED}
    values["compilation"] = True
    assert TW.write_tag_fields(str(path), values)["success"]


def _flatten(obj):
    out = set()
    if isinstance(obj, dict):
        for v in obj.values():
            out |= _flatten(v)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            out |= _flatten(v)
    elif obj is not None:
        out.add(str(obj))
    return out


def _found(texts):
    joined = " ".join(texts)
    return {f for f in MOVED if _marker(f) in joined}


def _readers(path):
    """what each SoulSync reader of these fields returns, by reader name"""
    import mutagen

    from core.analysis.music_analysis import read_bpm_key_tags
    from core.library.file_tags import read_embedded_tags
    from core.metadata.tag_keep import snapshot_kept_tags
    out = {}
    audio = mutagen.File(str(path))
    out["read_tag_field"] = _found({str(TW.read_tag_field(audio, f)) for f in MOVED})
    out["read_file_tags"] = _found(_flatten(TW.read_file_tags(str(path))))
    out["file_tags_inspector"] = _found(_flatten(read_embedded_tags(str(path))))
    out["analysis_key"] = _found({str(read_bpm_key_tags(str(path))[1])})
    snap = snapshot_kept_tags(mutagen.File(str(path)), get_mutagen_symbols())
    out["tag_keep"] = _found(_flatten(getattr(snap, "__dict__", snap) if not isinstance(snap, (dict, tuple, list)) else snap))
    return out


@pytest.mark.parametrize("container", CONTAINERS)
def test_no_reader_finds_less_in_a_new_style_file(tmp_path, container):
    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()
    old = make_audio(tmp_path / "old", container)
    new = make_audio(tmp_path / "new", container)
    _write_old_way(old)
    _write_new_way(new)
    before, after = _readers(old), _readers(new)
    for reader in before:
        lost = before[reader] - after[reader]
        assert not lost, f"{reader} no longer finds {sorted(lost)} on {container}"


@pytest.mark.parametrize("container", CONTAINERS)
def test_the_field_reader_finds_every_moved_field_both_ways(tmp_path, container):
    """old files keep reading; new files read natively"""
    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()
    old = make_audio(tmp_path / "old", container)
    new = make_audio(tmp_path / "new", container)
    _write_old_way(old)
    _write_new_way(new)
    assert _readers(old)["read_tag_field"] == set(MOVED)
    assert _readers(new)["read_tag_field"] == set(MOVED)


@pytest.mark.parametrize("container", CONTAINERS)
def test_the_download_tagger_keeps_them_both_ways(tmp_path, container):
    """tag_keep is what survives a download re-tag: new-style files must keep
    every field it kept from old-style ones (and MP3 now keeps them at all)"""
    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()
    old = make_audio(tmp_path / "old", container)
    new = make_audio(tmp_path / "new", container)
    _write_old_way(old)
    _write_new_way(new)
    assert _readers(old)["tag_keep"] <= _readers(new)["tag_keep"]
