"""a media server can split one show in two (Plex kept "Big Brother (AU)" and
"Big.Brother.(AU)" on two drives as two shows, Dec 5). the copy holding season
17 showed all of season 16 as missing, and "Get all" asked for 26 episodes it
had. each page now counts the other copy's episodes and plays them from there."""

from __future__ import annotations

import pytest

from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _season(n, owned):
    return {"season_number": n, "episodes": [
        {"episode_number": e, "title": f"S{n}E{e}",
         **({"file": {"relative_path": f"s{n}e{e}.mkv", "size_bytes": 5}} if e in owned else {})}
        for e in (1, 2, 3)]}


def _split(db):
    a = db.upsert_show_tree("plex", {"server_id": "a", "title": "Big Brother (AU)", "seasons": [
        _season(16, set()), _season(17, {1, 2, 3})]})
    b = db.upsert_show_tree("plex", {"server_id": "b", "title": "Big Brother (AU)", "seasons": [
        _season(16, {1, 3}), _season(17, set())]})
    with db.connect() as c:
        c.execute("UPDATE shows SET tmdb_id=990 WHERE id IN (?, ?)", (a, b))
        c.commit()
    return a, b


def _season_of(d, n):
    return next(s for s in d["seasons"] if s["season_number"] == n)


def test_each_copy_counts_the_other_copys_episodes(db):
    a, b = _split(db)
    s16 = _season_of(db.show_detail(a), 16)
    assert [e["owned"] for e in s16["episodes"]] == [True, False, True]
    assert s16["episode_owned"] == 2
    s17 = _season_of(db.show_detail(b), 17)
    assert s17["episode_owned"] == 3
    assert db.show_detail(a)["episode_owned"] == 5


def test_an_episode_from_the_other_copy_plays_from_there(db):
    a, b = _split(db)
    with db.connect() as c:
        b_ids = {r[0] for r in c.execute("SELECT id FROM episodes WHERE show_id=? AND has_file=1", (b,))}
        a_ids = {r[0] for r in c.execute("SELECT id FROM episodes WHERE show_id=?", (a,))}
    s16 = _season_of(db.show_detail(a), 16)
    owned_ids = {e["id"] for e in s16["episodes"] if e["owned"]}
    assert owned_ids <= b_ids
    # the one nobody has stays this show's own row
    missing = [e for e in s16["episodes"] if not e["owned"]]
    assert len(missing) == 1 and missing[0]["id"] in a_ids


def test_a_show_with_no_twin_is_unchanged(db):
    sid = db.upsert_show_tree("plex", {"server_id": "x", "title": "Solo", "seasons": [_season(1, {2})]})
    with db.connect() as c:
        c.execute("UPDATE shows SET tmdb_id=5 WHERE id=?", (sid,))
        c.commit()
    s1 = _season_of(db.show_detail(sid), 1)
    assert [e["owned"] for e in s1["episodes"]] == [False, True, False]
    assert len(s1["episodes"]) == 3
