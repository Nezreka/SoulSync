"""An album's grouping decision belongs to one download wave, not the process.

A single "(Remastered)"/"Deluxe" track lifted the album to "(Deluxe Edition)"
and the decision was kept until a restart, so a standard download of the same
album weeks later was filed as deluxe. Decisions now expire when idle.
"""
import core.imports.album_naming as an


def test_deluxe_upgrade_holds_within_a_wave_and_expires_when_idle(monkeypatch):
    an.clear_album_grouping_cache()
    clock = [1000.0]
    monkeypatch.setattr(an.time, "monotonic", lambda: clock[0])
    artist = {"name": "Band"}

    assert an.resolve_album_group(artist, {"album_name": "Record (Deluxe)"}) == "Record (Deluxe Edition)"
    clock[0] += 60
    # same wave: a standard-titled track joins the deluxe folder
    assert an.resolve_album_group(artist, {"album_name": "Record"}) == "Record (Deluxe Edition)"

    clock[0] += an.ALBUM_GROUP_IDLE_SECONDS + 1
    # much later: a plain download of the album is not deluxe
    assert an.resolve_album_group(artist, {"album_name": "Record"}) == "Record"
    an.clear_album_grouping_cache()


def test_idle_groups_are_dropped_from_memory(monkeypatch):
    an.clear_album_grouping_cache()
    clock = [0.0]
    monkeypatch.setattr(an.time, "monotonic", lambda: clock[0])
    for i in range(5):
        an.resolve_album_group({"name": "A"}, {"album_name": f"Album {i}"})
    assert len(an._album_name_cache) == 5
    clock[0] += an.ALBUM_GROUP_IDLE_SECONDS + 1
    an.resolve_album_group({"name": "A"}, {"album_name": "Fresh"})
    assert set(an._album_name_cache) == {"A::Fresh"}
    an.clear_album_grouping_cache()
