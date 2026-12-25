"""#2953: importing into a library track wrote the album's year over the
source's whole date."""

from unittest.mock import MagicMock, patch

import pytest

from core.metadata import source as src


def _date(sent, **reference):
    cfg = MagicMock()
    cfg.get.side_effect = lambda key, default=None: {
        "metadata_enhancement.enabled": True, "metadata_enhancement.embed_album_art": False,
        "metadata_enhancement.tags.write_multi_artist": False, "metadata_enhancement.tags.feat_in_title": False,
    }.get(key, default)
    context = {
        "source": "spotify", "artist": {"name": "BABYMETAL"},
        "album": {"name": "RATATATA", "release_date": sent, "total_tracks": 1, "album_type": "single"},
        "track_info": {"name": "RATATATA", "artists": [{"name": "BABYMETAL"}], "track_number": 1},
        "original_search_result": {"title": "RATATATA", "album": "RATATATA", "artists": [{"name": "BABYMETAL"}]},
        "_metadata_reference": {"title": "RATATATA", "artist_name": "BABYMETAL", "track_artist": "BABYMETAL",
                                "album_title": "RATATATA", **reference}}
    with patch.object(src, "get_config_manager", return_value=cfg):
        return str(src.extract_source_metadata(context, {"name": "BABYMETAL"}, {"track_number": 1})["date"])


@pytest.mark.parametrize("sent, reference, written", [
    ("2024-05-24", {"year": 2024, "release_date": "2024-05-24"}, "2024-05-24"),
    ("2024-05-24", {"year": 2024}, "2024-05-24"),
    ("2024", {"year": 2024, "release_date": "2024-05-24"}, "2024-05-24"),
    # another year in the library is the library's answer
    ("2024-05-24", {"year": 2019, "release_date": "2019-09-13"}, "2019-09-13"),
    # a year somebody typed is what they want in the file
    ("2024-05-24", {"year": 2024, "_manual_fields": {"year": 2024}}, "2024"),
    ("2024-05-24", {}, "2024-05-24"),
])
def test_the_date_keeps_its_day(sent, reference, written):
    assert _date(sent, **reference) == written
