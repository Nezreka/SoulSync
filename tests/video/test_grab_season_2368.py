"""#2368: a season search found nothing a whole-show search found.

"La quête d'Ewilan" season 1 is on the french trackers as a "Saison 1" pack.
the season search sent "Title S01" only, which never matches that name, and the
parser didn't read "Saison 1" as a season at all. the whole-show search sent the
bare title and found it."""

from core.video.prowlarr_search import build_strategies
from core.video.release_parse import parse_release, search_title


def _text_queries(strats):
    return [q for kind, q, _extra in strats if kind == "search"]


def test_a_season_search_also_asks_for_the_title_alone():
    qs = _text_queries(build_strategies("season", "La quête d'Ewilan", season=1))
    assert "La quête d'Ewilan S01" in qs
    assert "La quête d'Ewilan" in qs


def test_each_other_name_is_searched_with_and_without_the_season():
    qs = _text_queries(build_strategies("season", "The Quest of Ewilan", season=1,
                                        alt_titles=["La quête d'Ewilan"]))
    assert "La quête d'Ewilan S01" in qs
    assert "La quête d'Ewilan" in qs


def test_an_episode_search_is_unchanged():
    qs = _text_queries(build_strategies("episode", "Dark", season=1, episode=2))
    assert "Dark" not in qs


def test_saison_staffel_temporada_and_stagione_are_season_packs():
    for name in ("La.Quete.d.Ewilan.Saison.1.FRENCH.1080p.WEB.x264-GRP",
                 "Dark.Staffel.1.GERMAN.1080p.WEB.x264-GRP",
                 "La.Casa.de.Papel.Temporada.1.SPANISH.1080p.WEB-GRP",
                 "Gomorra.Stagione.1.ITA.1080p.WEB-GRP"):
        p = parse_release(name)
        assert p["season"] == 1, name
        assert p["is_season_pack"] is True, name


def test_the_season_word_ends_the_title():
    assert search_title("La.Quete.d.Ewilan.Saison.1.FRENCH.1080p.WEB.x264-GRP") \
        == search_title("La.Quete.d.Ewilan.S01.FRENCH.1080p.WEB.x264-GRP")


def test_a_title_word_without_a_number_stays_in_the_title():
    # "Temporada" alone is a word in a title, not a season
    assert "temporada" in search_title("Temporada.Alta.2019.1080p.WEB-GRP").lower()
