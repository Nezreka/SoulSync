"""A verified dump of the wanted title is accepted under the name the DAT
gives it: a moved article ("Legend of Zelda, The", NES Zelda was refused 9
times) and a compilation's "Series - Title" (the US PS1 Chrono Trigger is
"Final Fantasy Chronicles - Chrono Trigger", grabbed and refused 10 times).
Different games still never match."""

from core.games.acquisition import _base_title_key, _same_title


def test_a_moved_article_is_the_same_title():
    assert _base_title_key("Legend of Zelda, The (USA)") == _base_title_key("The Legend of Zelda")
    assert _base_title_key("Legend of Zelda, The - Ocarina of Time (USA)") == "the legend of zelda ocarina of time"


def test_a_compilations_title_after_the_dash_is_the_title():
    assert _same_title("Final Fantasy Chronicles - Chrono Trigger (USA) (Rev 1)", _base_title_key("Chrono Trigger"))
    assert _same_title("Legend of Zelda, The (USA) (Rev 1)", _base_title_key("The Legend of Zelda"))


def test_different_games_still_never_match():
    key = _base_title_key("Mario Kart 64")
    assert not _same_title("Super Mario Kart (USA)", key)
    assert not _same_title("Chrono Cross (USA)", _base_title_key("Chrono Trigger"))
    assert not _same_title("Final Fantasy Chronicles - Final Fantasy IV (USA)", _base_title_key("Chrono Trigger"))
    assert not _same_title("Mario Kart 64 (USA)", _base_title_key("Mario Kart"))
