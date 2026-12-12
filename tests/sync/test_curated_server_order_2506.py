"""#2506: a curated mirror's server playlist follows its order in every
sync mode, and a song added only on the server keeps its place."""
from core.sync.playlist_edit import plan_align_keep_extras_in_place, plan_align_rewrite


def test_a_server_only_song_stays_after_the_song_it_followed():
    # on plex: A, C, P (added on plex after C), E. the mirror now wants A B C D E
    current = ["A", "C", "P", "E", "B", "D"]          # append put B and D last
    assert plan_align_keep_extras_in_place(current, ["A", "B", "C", "D", "E"]) == \
        ["A", "B", "C", "P", "D", "E"]
    # the plain align would have put P at the end
    assert plan_align_rewrite(current, ["A", "B", "C", "D", "E"], keep_extras=True)[-1] == "P"


def test_extras_before_any_matched_song_stay_first():
    assert plan_align_keep_extras_in_place(["P", "A", "B"], ["B", "A"]) == ["P", "B", "A"]


def test_a_repeated_song_keeps_its_extras_with_the_right_copy():
    assert plan_align_keep_extras_in_place(["A", "P", "B", "A", "Q"], ["A", "B", "A"]) == \
        ["A", "P", "B", "A", "Q"]


def test_a_matched_song_missing_from_the_playlist_is_refused():
    assert plan_align_keep_extras_in_place(["A"], ["A", "B"]) is None
