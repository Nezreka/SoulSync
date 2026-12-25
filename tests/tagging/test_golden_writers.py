"""golden snapshots of what every tag writer puts in every container.

the safety net under the tagging work: nothing about what lands in a file may
change unless a snapshot in tests/tagging/golden is regenerated on purpose
and its diff reviewed (see _harness.py).
"""
from __future__ import annotations

import pytest

from core import tag_writer as TW
from core.metadata import tagfields as TF
from tests.tagging._harness import CONTAINERS, PNG_1PX, check_golden, dump_tags, make_audio

ALL = sorted(CONTAINERS)


@pytest.fixture(autouse=True)
def _pinned_settings(monkeypatch):
    """the writer reads a few settings: pinned, so a snapshot never depends on
    the machine's config. each combination worth pinning gets its own test"""
    monkeypatch.setattr(TW, "_multi_artist_write_enabled", lambda: False)
    monkeypatch.setattr(TW, "_feat_in_title_enabled", lambda: False)
    import core.holiday_music as HM
    monkeypatch.setattr(HM, "tag_genres", lambda genres, ctx, **_: genres)


# a value for every field the table knows, of the kind the field takes
def _every_field_values():
    import hashlib
    values = {}
    for name, field in TF.FIELDS.items():
        if field.kind == "int":
            values[name] = 128
        elif field.kind == "flag":
            values[name] = True
        elif field.kind == "advisory":
            values[name] = "1"
        elif field.kind == "tmcl":
            values[name] = ["Slash (guitar)", "Axl Rose (vocals)"]
        elif name in ("artists", "album_artists"):
            values[name] = ["Alpha One", "Beta Two"]
        elif name == "date":
            values[name] = "2021-03-14"
        elif name == "originaldate":
            values[name] = "2020-01-15"
        elif name == "originalyear":
            values[name] = "2020"
        elif name == "lyrics":
            values[name] = "line one\nline two"
        elif name == "synced_lyrics":
            values[name] = "[00:01.00]line one\n[00:02.50]line two"
        elif name == "encoder":
            continue                       # ffmpeg's: volatile by design
        elif name.startswith("musicbrainz_") or name == "acoustid_id":
            tail = hashlib.sha1(name.encode("ascii")).hexdigest()[:12]
            values[name] = f"11111111-2222-3333-4444-{tail}"
        else:
            values[name] = f"{name} value é ü 日本"
    return values


@pytest.mark.parametrize("from_artist", [True, False])
def test_the_writer_says_when_the_genres_are_the_artists(tmp_path, monkeypatch, from_artist):
    """they fill an empty tag, and don't make the song holiday music (#2332)"""
    import core.holiday_music as HM
    seen = []
    monkeypatch.setattr(HM, "tag_genres", lambda genres, ctx, borrowed=False: seen.append(borrowed) or genres)
    data = {"title": "Fantasy", "artist_name": "Mariah Carey", "album_title": "Daydream", "genres": ["Christmas"]}
    if from_artist:
        data["genres_from_artist"] = True
    path = make_audio(tmp_path, ALL[0])
    assert TW.write_tags_to_file(str(path), data, embed_cover=False)["success"]
    assert seen == [from_artist]


@pytest.mark.parametrize("container", ALL)
def test_every_table_field_lands_where_it_should(tmp_path, container):
    path = make_audio(tmp_path, container)
    res = TW.write_tag_fields(str(path), _every_field_values(), cover_data=(PNG_1PX, "image/png"))
    assert res["success"], res
    check_golden(f"fields_all__{container}", dump_tags(path))


RICH = {
    "title": "Song Title (Remix) é",
    "artist_name": "Album Artist",
    "track_artist": "Track Artist feat. Guest",
    "album_title": "The Album: Deluxe",
    "release_date": "2019-11-02",
    "genres": ["Electronic", "House"],
    "track_number": 3,
    "track_count": 12,
    "disc_number": 1,
    "bpm": 124,
}


@pytest.mark.parametrize("container", ALL)
def test_a_full_retag_writes_the_same_tags(tmp_path, container):
    path = make_audio(tmp_path, container)
    res = TW.write_tags_to_file(str(path), dict(RICH), embed_cover=True, cover_data=(PNG_1PX, "image/png"))
    assert res["success"], res
    check_golden(f"retag_rich__{container}", dump_tags(path))


@pytest.mark.parametrize("container", ALL)
def test_a_full_retag_with_multi_artist_on(tmp_path, container, monkeypatch):
    monkeypatch.setattr(TW, "_multi_artist_write_enabled", lambda: True)
    path = make_audio(tmp_path, container)
    data = dict(RICH, artists=["Track Artist", "Guest"])
    res = TW.write_tags_to_file(str(path), data, embed_cover=False)
    assert res["success"], res
    check_golden(f"retag_multi_artist__{container}", dump_tags(path))


@pytest.mark.parametrize("container", ALL)
def test_writing_twice_changes_nothing(tmp_path, container):
    """a second identical write leaves the file exactly as the first did: no
    duplicated frames, comments or atoms"""
    path = make_audio(tmp_path, container)
    TW.write_tags_to_file(str(path), dict(RICH), embed_cover=True, cover_data=(PNG_1PX, "image/png"))
    once = dump_tags(path)
    TW.write_tags_to_file(str(path), dict(RICH), embed_cover=True, cover_data=(PNG_1PX, "image/png"))
    assert dump_tags(path) == once


@pytest.mark.parametrize("container", ALL)
def test_a_retag_over_existing_tags(tmp_path, container):
    """what a re-tag keeps from the file and what it replaces, pinned"""
    path = make_audio(tmp_path, container)
    existing = _every_field_values()
    assert TW.write_tag_fields(str(path), existing)["success"]
    partial = {"title": "New Title", "artist_name": "New Artist", "album_title": "New Album",
               "release_date": "2020", "track_number": 1, "track_count": 9}
    assert TW.write_tags_to_file(str(path), partial, embed_cover=False)["success"]
    check_golden(f"retag_over_existing__{container}", dump_tags(path))


@pytest.mark.parametrize("container", ALL)
def test_what_the_reader_reads_back(tmp_path, container):
    """read_file_tags is what every preview and comparison sees: pinned too"""
    path = make_audio(tmp_path, container)
    TW.write_tags_to_file(str(path), dict(RICH), embed_cover=True, cover_data=(PNG_1PX, "image/png"))
    got = TW.read_file_tags(str(path))
    got.pop("file_path", None)
    for k in list(got):
        if k in ("encoder", "duration", "bitrate", "sample_rate", "file_size", "size", "length", "mtime"):
            got.pop(k)
    from tests.tagging._harness import _norm
    check_golden(f"read_back__{container}", _norm(got))
