"""A store track with the wanted track's own isrc is the wanted recording, so a
few seconds between its length and the catalogue's is no reason to refuse it."""

from types import SimpleNamespace as NS

import pytest

from core.downloads import validation
from core.downloads.track_hint import track_isrc
from core.imports.file_integrity import duration_reference_for_context, same_recording
from core.matching_engine import MusicMatchingEngine

ISRC, OTHER = "GBAYE0601498", "GBAYE0601499"
WANTED_MS = 240_000


@pytest.fixture(autouse=True)
def _engine(monkeypatch):
    monkeypatch.setattr(validation, "matching_engine", MusicMatchingEngine())
    monkeypatch.setattr(validation.config_manager, "get", lambda key, default=None: default)


def row(ms, isrc, source="qobuz"):
    return NS(username=source, filename="1||Air - Venus", artist="Air", title="Venus", album="Talkie Walkie",
              duration=ms, quality="flac", bitrate=1411, size=0, track_number=1,
              _source_metadata={"source": source, "track_id": "1", "isrc": isrc})


def accepted(ms, found, wanted=ISRC):
    track = NS(id="x", name="Venus", artists=["Air"], album="Talkie Walkie", duration_ms=WANTED_MS,
               popularity=0, isrc=wanted)
    return bool(validation._score_streaming_candidates([row(ms, found)], track))


@pytest.mark.parametrize("ms", [236_000, 231_000, 248_000])
def test_the_same_recording_a_few_seconds_off_is_taken(ms):
    assert accepted(ms, ISRC)


@pytest.mark.parametrize("ms,found,wanted", [
    (225_000, ISRC, ISRC),        # an edit filed under the album version's isrc
    (260_000, ISRC, ISRC),
    (236_000, OTHER, ISRC),       # another recording
    (236_000, None, ISRC),
    (236_000, ISRC, None),
    (236_000, "", ""),
])
def test_without_that_proof_the_length_still_decides(ms, found, wanted):
    assert not accepted(ms, found, wanted)


def test_a_tolerance_the_user_set_is_kept(monkeypatch):
    monkeypatch.setattr(validation.config_manager, "get", lambda key, default=None:
                        2 if key == "post_processing.duration_tolerance_seconds" else default)
    assert not accepted(236_000, ISRC)


def context(listed, found=ISRC, wanted=ISRC):
    return {"track_info": {"name": "Venus", "external_ids": {"isrc": wanted}},
            "original_search_result": {"_source_metadata": {"isrc": found}},
            "_advertised_duration_ms": listed}


def test_the_file_is_measured_against_the_stores_length():
    # 236 s is what the store sells: that file passes, and one cut short at
    # 229 s does not, which a plain ten seconds would have let in
    assert duration_reference_for_context(WANTED_MS, context(236_000)) == 236_000
    # and as the import has it by then
    from core.imports.context import normalize_import_context
    assert duration_reference_for_context(WANTED_MS, normalize_import_context(context(236_000))) == 236_000


@pytest.mark.parametrize("ctx", [
    context(225_000), context(30_000), context(236_000, found=OTHER), context(236_000, found=None),
    context(236_000, wanted=None), context(0), context(None), {}, None,
])
def test_any_other_file_is_measured_against_the_catalogue(ctx):
    assert duration_reference_for_context(WANTED_MS, ctx) == WANTED_MS


def test_an_isrc_is_read_in_every_shape():
    assert same_recording("gb-aye-06-01498", ISRC)
    assert not same_recording("n/a", "n/a") and not same_recording("", None)
    assert track_isrc({"isrc": ISRC.lower()}) == track_isrc({"external_ids": {"isrc": ISRC}}) == ISRC
    assert track_isrc({"external_ids": None}) is None and track_isrc(None) is None


def test_every_store_says_which_recording_its_row_is():
    from core.deezer_download_client import DeezerDownloadClient
    from core.qobuz_client import QobuzClient
    from core.quality.model import AudioQuality
    from core.tidal_download_client import QUALITY_MAP, _v2_to_track_result
    deezer = DeezerDownloadClient.__new__(DeezerDownloadClient)
    deezer._quality = "flac"
    qobuz = QobuzClient.__new__(QobuzClient)
    item = {"id": 1, "title": "Venus", "duration": 236, "streamable": True, "isrc": ISRC}
    for got in (deezer._item_to_track_result(item), qobuz._qobuz_to_track_result(item, {})):
        assert got._source_metadata["isrc"] == ISRC
    got = _v2_to_track_result({"data": {"attributes": {"title": "Venus", "isrc": ISRC, "duration": "PT3M56S"}}},
                              "1", QUALITY_MAP["lossless"], AudioQuality("flac"),
                              {"title": "Venus", "duration_ms": WANTED_MS})
    # the length of the track it is, not the one we asked for
    assert got.duration == 236_000
