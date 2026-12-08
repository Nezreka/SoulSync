"""golden snapshots of the download tagger (enhance_file_metadata): what a new
download's file ends up holding, per container. the metadata it's given is
fixed and the network steps (cover fetch, source-id lookups) are stubbed, so
the snapshot pins exactly what the tagger writes."""
from __future__ import annotations

from unittest.mock import patch

import pytest

import core.metadata.enrichment as EN
from core import tag_writer as TW
from tests.tagging._harness import CONTAINERS, check_golden, dump_tags, make_audio

ALL = sorted(CONTAINERS)


class _Cfg:
    def get(self, key, default=None):
        return default


META = {
    "title": "Song Title (Remix) é", "artist": "Track Artist", "album_artist": "Album Artist",
    "album": "The Album: Deluxe", "date": "2019-11-02", "genre": "Electronic",
    "track_number": 3, "total_tracks": 12, "disc_number": 1, "total_discs": 2,
    "_artists_list": ["Track Artist", "Guest"], "_album_artists_list": ["Album Artist"],
    "isrc": "GBAYE0601498", "musicbrainz_recording_id": "1d7b5b1a-1111-2222-3333-444455556666",
    "musicbrainz_release_id": "9a7c5b1a-1111-2222-3333-444455556666",
}


def _run(path, meta):
    with patch.object(EN, "get_config_manager", return_value=_Cfg()), \
         patch.object(EN, "extract_source_metadata", return_value=dict(meta)), \
         patch.object(EN, "embed_source_ids"), \
         patch.object(EN, "verify_metadata_written", return_value=True), \
         patch.object(EN, "embed_album_art_metadata", return_value=True):
        return EN.enhance_file_metadata(str(path), context={}, artist={"name": meta["album_artist"]},
                                        album_info={})


@pytest.mark.parametrize("container", ALL)
def test_a_new_download_is_tagged_the_same(tmp_path, container):
    path = make_audio(tmp_path, container)
    assert _run(path, META) is True
    check_golden(f"download_tagger__{container}", dump_tags(path))


@pytest.mark.parametrize("container", ALL)
def test_a_download_over_a_file_that_came_tagged(tmp_path, container):
    """a release that arrived with its own tags: what the tagger keeps (the
    recording facts tag_keep protects) and what it replaces, pinned"""
    path = make_audio(tmp_path, container)
    came_with = {"title": "Old Title", "artist": "Uploader Artist", "album": "Old Album",
                 "composer": "Real Composer", "bpm": 128, "key": "Am", "lyrics": "la la",
                 "copyright": "(c) Old", "label": "Old Label", "grouping": "Old Group"}
    assert TW.write_tag_fields(str(path), came_with)["success"]
    assert _run(path, META) is True
    check_golden(f"download_over_tagged__{container}", dump_tags(path))


@pytest.mark.parametrize("dest", ["mp3", "m4a", "opus"])
def test_a_lossy_copy_carries_the_same_tags(tmp_path, dest):
    """carry_tags_to_lossy_copy: a fully tagged FLAC's tags onto its lossy copy"""
    from core.metadata.lossy_tags import carry_tags_to_lossy_copy
    from tests.tagging._harness import PNG_1PX
    from tests.tagging.test_golden_writers import _every_field_values
    (tmp_path / "src").mkdir()
    src = make_audio(tmp_path / "src", "flac")
    assert TW.write_tag_fields(str(src), _every_field_values(), cover_data=(PNG_1PX, "image/png"))["success"]
    assert TW.write_tags_to_file(str(src), {"title": "T", "artist_name": "A", "album_title": "Al",
                                             "track_number": 2, "track_count": 10, "disc_number": 1},
                                 embed_cover=False)["success"]
    (tmp_path / "dst").mkdir()
    out = make_audio(tmp_path / "dst", dest)
    carry_tags_to_lossy_copy(str(src), str(out), "MP3-320" if dest == "mp3" else "AAC-256")
    check_golden(f"lossy_copy__flac_to_{dest}", dump_tags(out))
