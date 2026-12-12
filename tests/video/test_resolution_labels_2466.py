"""#2466: $resolution can say what you call it (2160p as 4K).

the label is used wherever a path is rendered (imports, mass rename, the
misnamed check, a new episode's season folder), so they all agree. nothing
set keeps the file's own resolution, so no one's names change on update."""

from core.video import organization as org

TPL = "$title ($year) [$resolution]/$title ($year) [$resolution]"


def _movie(res, labels=None):
    s = org.normalize({"movie_template": TPL, "resolution_labels": labels or {}})
    return org.render_path("movie", "/m", {"title": "Dune", "year": 2021, "resolution": res}, s, ".mkv")["filename"]


def test_a_label_replaces_that_resolution_only():
    labels = {"2160p": "4K"}
    assert _movie("2160p", labels) == "Dune (2021) [4K].mkv"
    assert _movie("4k", labels) == "Dune (2021) [4K].mkv"
    assert _movie("1080p", labels) == "Dune (2021) [1080p].mkv"


def test_no_labels_changes_nothing():
    assert _movie("2160p") == "Dune (2021) [2160p].mkv"
    assert org.default_settings()["resolution_labels"] == {}


def test_episodes_and_their_season_folders_use_it_too():
    s = org.normalize({"episode_template": "$series [$resolution]/Season $season [$resolution]/$series S$seasonE$episode",
                       "resolution_labels": {"720p": "HD"}})
    fields = {"series": "Lost", "season": 1, "episode": 2, "resolution": "720p"}
    assert org.render_path("episode", "/tv", fields, s, ".mkv")["filename"] == "Lost S01E02.mkv"
    assert org.episode_folders_below_series(s, fields) == ["Season 01 [HD]"]


def test_a_label_can_never_make_a_folder_or_a_bad_name():
    clean = org.clean_resolution_labels({"2160p": " 4K/../x ", "1080p": 'F:u*l?l"<HD>|', "720p": "   ",
                                         "999p": "nope", "480p": "x" * 40})
    assert clean == {"2160p": "4K..x", "1080p": "FullHD", "480p": "x" * 24}
    assert _movie("2160p", {"2160p": "4K/evil"}) == "Dune (2021) [4Kevil].mkv"
    assert org.normalize({"resolution_labels": "junk"})["resolution_labels"] == {}
