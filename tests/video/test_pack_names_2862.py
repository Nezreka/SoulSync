"""#2862: packs whose files name their episodes in ways the reader didn't
know ("Nothing in this pack looked like an episode"): 'S01 - 03', a number
at the front ('07 - Title') and a number at the end ('Hellsing Ultimate 10')."""

import pytest

from core.video.season_pack import episode_keys_for, map_pack


@pytest.mark.parametrize("name,season,want", [
    ("Ergo Proxy S01 - 03 VF-VOSTFR [1080p][X265][10BITS][SR-71] (1).mkv", None, [(1, 3)]),
    ("Ergo Proxy S02 – 11 [1080p].mkv", None, [(2, 11)]),
    ("07 - Les fruits du magnolier.mkv", 1, [(1, 7)]),
    ("07. Les fruits du magnolier.mkv", 2, [(2, 7)]),
    ("Hellsing Ultimate 10.mkv", 1, [(1, 10)]),
    ("Hellsing Ultimate 03 [BD 1080p].mkv", 1, [(1, 3)]),
])
def test_the_reported_names_read_as_episodes(name, season, want):
    assert episode_keys_for(name, want_season=season) == want


@pytest.mark.parametrize("name,season", [
    ("Ergo Proxy S01 - 1080p.mkv", None),          # a resolution, not episode 1080
    ("Show S01 - S03 Complete.mkv", None),         # a range of seasons
    ("07 - Les fruits du magnolier.mkv", None),    # no season known: never guess season 1
    ("Hellsing Ultimate 10.mkv", None),
    ("Show 2 (2003).mkv", 1),                      # a movie's year (#2764)
    ("10 Things I Hate About You.mkv", 1),         # a title that starts with a number
    ("Christmas Special 2.mkv", 1),                # a special is not episode 2 (#2764)
    ("Blade Runner 2049.mkv", 1),                  # four digits are never an episode
    ("Show Season 2.mkv", 1),
    ("Show (2019) - 12.mkv", 1),                   # anime numbering: the show's list places it (#2764)
    ("[SubsPlease] Frieren - 01 (1080p).mkv", 1),
    ("Hellsing Ultimate - 03.mkv", 1),
])
def test_names_that_stay_unplaced(name, season):
    assert episode_keys_for(name, want_season=season) == []


def test_the_shows_list_decides_for_an_anime():
    # with the list, a number it doesn't know stays unplaced, never read as the season's
    assert episode_keys_for("Hellsing Ultimate 10.mkv", want_season=1, absolute_map={99: (2, 1)}) == []


def test_a_numbered_pack_maps_every_file(tmp_path):
    folder = tmp_path / "Kaamelott Livre V"
    folder.mkdir()
    files = []
    for n, title in [(1, "Le Phare"), (2, "Les Exploités"), (7, "Les fruits du magnolier")]:
        f = folder / ("%02d - %s.mkv" % (n, title))
        f.write_bytes(b"x" * 10)
        files.append({"path": str(f), "size_bytes": 400 * 1024 * 1024})   # an episode's size
    out = map_pack(files, want_season=5, root=str(folder))
    assert sorted(out["claimed"]) == [(5, 1), (5, 2), (5, 7)]
