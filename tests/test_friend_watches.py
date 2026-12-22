"""what you watched at a friend's: your own copy marked, a history row, and
your checks on their catalog."""

from __future__ import annotations

from core.friends import watches as Wt

FRIEND = {"id": 3, "name": "Alex's place"}
ME = {"id": 2, "name": "Mia"}


class Library:
    def __init__(self, movies=(), shows=(), episodes=None):
        self.movies, self.shows, self.episodes = dict(movies), dict(shows), episodes or {}

    def owned_by_tmdb_ids(self, kind, ids):
        table = self.movies if kind == "movie" else self.shows
        return [{"id": table[t]} for t in ids if t in table]

    def episode_id_for(self, show_id, season, episode):
        return self.episodes.get((show_id, season, episode))


def asker(answers):
    asked = []

    def ask(path):
        asked.append(path)
        return answers.get(path)
    ask.asked = asked
    return ask


def run(kind, item, answers, library):
    marked, written = [], []
    out = Wt.record(FRIEND, ME, kind, item, 6000, ask=asker(answers), video_db=library,
                    mark=lambda k, i: marked.append((k, i)), write=written.extend)
    return out, marked, written


def test_a_movie_you_have_too_is_marked_on_your_copy():
    out, marked, written = run("movie", "42", {"/api/video/detail/movie/42": {"tmdb_id": 27205, "title": "Inception",
                                                                              "year": 2010}},
                               Library(movies={27205: 7}))
    assert marked == [("movie", 7)] and out["own_id"] == 7
    row = written[0][1]
    assert (row["title"], row["server_name"], row["user"], row["percent"], row["subtitle"]) == (
        "Inception", "Alex's place", "Mia", 100, "at Alex's place")
    assert row["stopped_at"] - row["started_at"] == 6000


def test_one_you_dont_have_still_goes_in_your_history():
    out, marked, written = run("movie", "42", {"/api/video/detail/movie/42": {"tmdb_id": 1, "title": "Up"}}, Library())
    assert marked == [] and out["own_id"] is None and written[0][1]["title"] == "Up"


def test_an_episode_is_matched_by_its_show_season_and_number():
    answers = {"/api/player/episode/9/context": {"show_id": 5, "season_number": 2, "episode_number": 3},
               "/api/video/detail/show/5": {"tmdb_id": 1396, "title": "Breaking Bad", "year": 2008, "seasons": [
                   {"episodes": [{"season_number": 2, "episode_number": 3, "title": "Bit by a Dead Bee"}]}]}}
    out, marked, written = run("episode", "9", answers, Library(shows={1396: 11}, episodes={(11, 2, 3): 77}))
    assert marked == [("episode", 77)]
    row = written[0][1]
    assert (row["grandparent_title"], row["title"], row["season"], row["episode"]) == (
        "Breaking Bad", "Bit by a Dead Bee", 2, 3)


def test_a_friend_that_doesnt_answer_records_nothing():
    out, marked, written = run("movie", "42", {}, Library(movies={27205: 7}))
    assert (out["found"], marked, written) == ({}, [], [])


def test_your_checks_on_their_catalog():
    rows = {("movie", "1"): (5000.0, 6000.0, True), ("movie", "2"): (600.0, 6000.0, False),
            ("movie", "3"): (5.0, 6000.0, False), ("episode", "9"): (0.0, None, True)}
    out = Wt.overlay_catalog({"movies": [], "recent_episodes": [{"id": 9, "runtime_seconds": 1800}],
                              "watched": {"movie": []}}, rows)
    assert out["watched"]["movie"] == ["1"] and out["watched"]["episode"] == ["9"]
    assert out["progress"]["movie"] == {"2": {"position_seconds": 600.0, "duration_seconds": 6000, "watched": False}}
    assert out["recent_episodes"][0]["watched"] is True
