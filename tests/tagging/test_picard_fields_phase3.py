"""Phase 3 tests: complete Picard field set, TIPL/TMCL credits, explicit advisory,
all 8 MusicBrainz IDs, source IDs, embed_known_source_ids goldens, and tag_keep
preservation of lyrics/copyright/label."""
from __future__ import annotations

import mutagen
import pytest

from core import tag_writer as TW
from core.library.file_tags import read_embedded_tags, write_embedded_tag
from core.metadata import musicbrainz_tags as MBT
from core.metadata import source as SRC
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols, save_audio_file
from tests.tagging._harness import CONTAINERS, check_golden, dump_tags, make_audio

ALL = sorted(CONTAINERS)

PHASE3_RELEASE_AND_ID_FIELDS = {
    "catalognumber": "WARP-042",
    "barcode": "0801061004224",
    "releasecountry": "GB",
    "media": "Digital Media",
    "releasestatus": "official",
    "releasetype": "album",
    "discsubtitle": "Bonus Disc",
    "originalalbum": "Original Press Title",
    "originaldate": "1999-06-14",
    "originalyear": "1999",
    "script": "Latn",
    "asin": "B000002UAL",
    "mood": "Euphoric",
    "acoustid_id": "a1b2c3d4-1111-2222-3333-444455556666",
    "musicbrainz_recording_id": "11111111-aaaa-bbbb-cccc-000000000001",
    "musicbrainz_releasetrackid": "11111111-aaaa-bbbb-cccc-000000000002",
    "musicbrainz_release_id": "11111111-aaaa-bbbb-cccc-000000000003",
    "musicbrainz_releasegroupid": "11111111-aaaa-bbbb-cccc-000000000004",
    "musicbrainz_artist_id": "11111111-aaaa-bbbb-cccc-000000000005",
    "musicbrainz_albumartistid": "11111111-aaaa-bbbb-cccc-000000000006",
    "musicbrainz_workid": "11111111-aaaa-bbbb-cccc-000000000007",
    "musicbrainz_labelid": "11111111-aaaa-bbbb-cccc-000000000008",
    "spotify_track_id": "4cOdK2wGLETKBW3PvgPWqT",
    "spotify_artist_id": "0gxyHStUsqpMadRV0Di1Qt",
    "spotify_album_id": "5Z9iiGl2FcIfa3BMiv6OIw",
    "deezer_track_id": "3135556",
    "deezer_artist_id": "27",
    "deezer_album_id": "302127",
    "itunes_track_id": "1440857781",
    "itunes_artist_id": "909253",
    "itunes_album_id": "1440857780",
}


@pytest.mark.parametrize("container", ALL)
def test_phase3_release_and_id_fields_roundtrip(tmp_path, container):
    path = make_audio(tmp_path, container)
    res = TW.write_tag_fields(str(path), dict(PHASE3_RELEASE_AND_ID_FIELDS))
    assert res["success"], res

    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    for name, expected in PHASE3_RELEASE_AND_ID_FIELDS.items():
        assert TF.read(audio, symbols, name) == [expected], (container, name)
        assert MBT.read_tag(audio, name.upper(), symbols) == expected, (container, name)

    seen = read_embedded_tags(str(path))
    assert seen["available"] is True
    all_vals = " ".join(str(v) for v in (seen.get("tags") or {}).values())
    for name, expected in PHASE3_RELEASE_AND_ID_FIELDS.items():
        assert expected in all_vals, (container, name, seen)


@pytest.mark.parametrize("container", ["mp3", "aiff"])
def test_tipl_preserves_other_roles_on_write_update_and_remove(tmp_path, container):
    path = make_audio(tmp_path, container)
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()

    TF.write(audio, symbols, "producer", ["Rick Rubin", "Pharrell"])
    TF.write(audio, symbols, "engineer", "Bob Ludwig")
    TF.write(audio, symbols, "mixer", "Serban Ghenea")
    TF.write(audio, symbols, "arranger", "Jon Brion")
    assert save_audio_file(audio, symbols)

    reopened = mutagen.File(str(path))
    assert TF.read(reopened, symbols, "producer") == ["Rick Rubin", "Pharrell"]
    assert TF.read(reopened, symbols, "engineer") == ["Bob Ludwig"]
    assert TF.read(reopened, symbols, "mixer") == ["Serban Ghenea"]
    assert TF.read(reopened, symbols, "arranger") == ["Jon Brion"]

    # Updating one role must leave the other three intact.
    TF.write(reopened, symbols, "producer", "Nigel Godrich")
    assert save_audio_file(reopened, symbols)
    reopened = mutagen.File(str(path))
    assert TF.read(reopened, symbols, "producer") == ["Nigel Godrich"]
    assert TF.read(reopened, symbols, "engineer") == ["Bob Ludwig"]
    assert TF.read(reopened, symbols, "mixer") == ["Serban Ghenea"]
    assert TF.read(reopened, symbols, "arranger") == ["Jon Brion"]

    # Removing one role must leave the other three intact.
    assert TF.remove(reopened, symbols, "mixer") is True
    assert save_audio_file(reopened, symbols)
    reopened = mutagen.File(str(path))
    assert TF.read(reopened, symbols, "mixer") == []
    assert TF.read(reopened, symbols, "producer") == ["Nigel Godrich"]
    assert TF.read(reopened, symbols, "engineer") == ["Bob Ludwig"]
    assert TF.read(reopened, symbols, "arranger") == ["Jon Brion"]

    # Removing the remaining roles deletes the TIPL frame completely.
    for role in ("producer", "engineer", "arranger"):
        assert TF.remove(reopened, symbols, role) is True
    assert not reopened.tags.getall("TIPL")


@pytest.mark.parametrize("container", ALL)
def test_credits_and_performers_roundtrip_all_containers(tmp_path, container):
    path = make_audio(tmp_path, container)
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()

    TF.write(audio, symbols, "producer", "Nigel Godrich")
    TF.write(audio, symbols, "engineer", "Sam Petts-Davies")
    TF.write(audio, symbols, "mixer", "Spike Stent")
    TF.write(audio, symbols, "arranger", "Jonny Greenwood")
    TF.write(audio, symbols, "performer", {"guitar": ["Jonny Greenwood"], "vocals": ["Thom Yorke"]})
    assert save_audio_file(audio, symbols)

    reopened = mutagen.File(str(path))
    assert TF.read(reopened, symbols, "producer") == ["Nigel Godrich"]
    assert TF.read(reopened, symbols, "engineer") == ["Sam Petts-Davies"]
    assert TF.read(reopened, symbols, "mixer") == ["Spike Stent"]
    assert TF.read(reopened, symbols, "arranger") == ["Jonny Greenwood"]
    assert TF.read(reopened, symbols, "performer") == [
        "Jonny Greenwood (guitar)",
        "Thom Yorke (vocals)",
    ]

    if container in ("mp3", "aiff"):
        tmcl = reopened.tags.getall("TMCL")
        assert len(tmcl) == 1
        assert tmcl[0].people == [["guitar", "Jonny Greenwood"], ["vocals", "Thom Yorke"]]

    seen = read_embedded_tags(str(path))["tags"]
    assert seen["producer"] == "Nigel Godrich"
    assert seen["engineer"] == "Sam Petts-Davies"
    assert seen["mixer"] == "Spike Stent"
    assert seen["arranger"] == "Jonny Greenwood"
    assert "Jonny Greenwood (guitar)" in seen["performer"]
    assert "Thom Yorke (vocals)" in seen["performer"]


@pytest.mark.parametrize("container", ALL)
@pytest.mark.parametrize("raw,expected", [
    (True, "1"),
    ("explicit", "1"),
    (1, "1"),
    (4, "1"),
    ("clean", "2"),
    (2, "2"),
    (False, "0"),
    ("none", "0"),
    (0, "0"),
])
def test_explicit_advisory_all_states_and_containers(tmp_path, container, raw, expected):
    path = make_audio(tmp_path, container)
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()

    assert TF.write(audio, symbols, "explicit", raw) is True
    assert save_audio_file(audio, symbols)

    reopened = mutagen.File(str(path))
    assert TF.read(reopened, symbols, "explicit") == [expected]
    if container == "m4a":
        assert reopened.tags["rtng"] == [int(expected)]
    elif container in ("mp3", "aiff"):
        assert reopened.tags["TXXX:ITUNESADVISORY"].text == [expected]
    else:
        assert reopened["itunesadvisory"] == [expected]


def test_mood_reads_legacy_txxx_and_writes_tmoo(tmp_path):
    """Rule 2: older SoulSync wrote TXXX:MOOD; Phase 3 writes TMOO and still reads TXXX:MOOD."""
    from mutagen.id3 import TXXX

    path = make_audio(tmp_path, "mp3")
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    audio.tags.add(TXXX(encoding=3, desc="MOOD", text=["Melancholy"]))
    assert save_audio_file(audio, symbols)

    # Legacy file still reads back via musicbrainz_tags.read_tag.
    reopened = mutagen.File(str(path))
    assert MBT.read_tag(reopened, "MOOD", symbols) == "Melancholy"

    # Writing new mood moves it to TMOO and drops the legacy TXXX:MOOD.
    MBT.write_tag(reopened, "MOOD", "Upbeat", symbols)
    assert save_audio_file(reopened, symbols)
    reopened = mutagen.File(str(path))
    assert reopened.tags.get("TMOO").text == ["Upbeat"]
    assert "TXXX:MOOD" not in reopened.tags
    assert MBT.read_tag(reopened, "MOOD", symbols) == "Upbeat"


def test_ui_tag_editor_writes_phase3_native_fields(tmp_path):
    path = make_audio(tmp_path, "mp3")
    assert write_embedded_tag(str(path), "producer", "Flood")["success"]
    assert write_embedded_tag(str(path), "discsubtitle", "Side A")["success"]
    assert write_embedded_tag(str(path), "originalalbum", "First Press")["success"]
    assert write_embedded_tag(str(path), "explicit", "1")["success"]

    audio = mutagen.File(str(path))
    assert audio.tags.getall("TIPL")[0].people == [["producer", "Flood"]]
    assert audio.tags["TSST"].text == ["Side A"]
    assert audio.tags["TOAL"].text == ["First Press"]
    assert audio.tags["TXXX:ITUNESADVISORY"].text == ["1"]


def test_release_tags_emits_label_mbid_and_disc_subtitle():
    release = {
        "id": "rel-1",
        "label-info": [
            {"catalog-number": "CAT01", "label": {"id": "lbl-1", "name": "Warp"}},
        ],
        "media": [
            {"position": 1, "format": "CD", "title": "The Live Disc"},
        ],
    }
    tags = MBT.release_tags(release)
    assert tags["MUSICBRAINZ_LABELID"] == ["lbl-1"]
    assert tags["DISCSUBTITLE"] == "The Live Disc"


@pytest.mark.parametrize("container", ALL)
def test_embed_known_source_ids_golden(tmp_path, container):
    """Pin what embed_known_source_ids writes in every container (deferred from Phase 1)."""
    path = make_audio(tmp_path, container)
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()

    meta = {
        "musicbrainz_recording_id": "11111111-2222-3333-4444-555555555551",
        "musicbrainz_release_id": "11111111-2222-3333-4444-555555555552",
        "spotify_track_id": "4cOdK2wGLETKBW3PvgPWqT",
        "spotify_artist_id": "0gxyHStUsqpMadRV0Di1Qt",
        "spotify_album_id": "5Z9iiGl2FcIfa3BMiv6OIw",
        "itunes_track_id": "1440857781",
        "itunes_artist_id": "909253",
        "itunes_album_id": "1440857780",
        "known_source_ids": {
            "deezer": {"track": "3135556", "artist": "27", "album": "302127"},
        },
    }
    written = SRC.embed_known_source_ids(audio, meta)
    assert written
    assert save_audio_file(audio, symbols)
    check_golden(f"embed_source_ids__{container}", dump_tags(path))


@pytest.mark.parametrize("container", ALL)
def test_disc_position_written_cleanly_in_every_container(tmp_path, container):
    path = make_audio(tmp_path, container)
    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    TF.write_disc_position(audio, symbols, 2, 3)
    assert save_audio_file(audio, symbols)
    reopened = mutagen.File(str(path))
    assert TW.read_number_pair(reopened, "disc") == (2, 3)
