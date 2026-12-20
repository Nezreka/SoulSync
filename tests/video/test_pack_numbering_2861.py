"""#2861: packs numbered another way than TMDB.

A show can say its packs follow one of the other orders TMDB keeps for it (an
episode group: DVD, another country's seasons). A pack's own SxxEyy is read
through that order onto TMDB's numbers; the library stays on TMDB's.
"""
from __future__ import annotations

import json
import os

import pytest

from core.video import pack_numbering as PN
from core.video.season_pack import map_pack

# Dragon Ball Z Kai cut in 3 seasons (the group) where TMDB has 4:
# group season 1 = TMDB S1E1-3, group season 2 = TMDB S2E1-2 then S3E1,
# group season 3 = TMDB S4E1; a specials group holds TMDB S0E1
GROUP = {
    "id": "grp-kai", "name": "Kai (3 seasons)", "type": 6,
    "groups": [
        {"name": "Season 1", "order": 0, "episodes": [
            {"season_number": 1, "episode_number": 1, "order": 0},
            {"season_number": 1, "episode_number": 3, "order": 2},
            {"season_number": 1, "episode_number": 2, "order": 1}]},
        {"name": "Season 2", "order": 1, "episodes": [
            {"season_number": 2, "episode_number": 1, "order": 0},
            {"season_number": 2, "episode_number": 2, "order": 1},
            {"season_number": 3, "episode_number": 1, "order": 2}]},
        {"name": "Season 3", "order": 2, "episodes": [
            {"season_number": 4, "episode_number": 1, "order": 0}]},
        {"name": "Specials", "order": 3, "episodes": [
            {"season_number": 0, "episode_number": 1, "order": 0}]},
    ],
}
BIG = 400 * 1024 * 1024


def _files(*names):
    return [{"path": "/dl/Kai/" + n, "size_bytes": BIG} for n in names]


def test_the_group_becomes_a_translation():
    built = PN.build(GROUP)
    assert built["id"] == "grp-kai" and built["name"] == "Kai (3 seasons)"
    tr = PN.translation(built)
    # orders counted from 0 become seasons from 1; episodes by their order
    assert tr[(1, 1)] == (1, 1) and tr[(1, 2)] == (1, 2) and tr[(1, 3)] == (1, 3)
    assert tr[(2, 3)] == (3, 1) and tr[(3, 1)] == (4, 1)
    assert tr[(0, 1)] == (0, 1)                      # the specials group is season 0
    # stored as JSON and read back the same
    assert PN.translation(PN.loads(PN.dumps(built))) == tr


def test_groups_that_count_from_one_keep_their_seasons():
    g = {"id": "x", "name": "DVD", "groups": [
        {"name": "Volume 1", "order": 1, "episodes": [{"season_number": 1, "episode_number": 5, "order": 0}]}]}
    assert PN.translation(PN.build(g)) == {(1, 1): (1, 5)}


def test_an_empty_or_broken_group_builds_nothing():
    assert PN.build({"id": "x", "groups": []}) is None
    assert PN.build(None) is None
    assert PN.loads("not json") is None and PN.loads(json.dumps({"map": "x"})) is None
    assert PN.translation(None) is None


def test_a_pack_lands_on_tmdbs_numbers():
    tr = PN.translation(PN.build(GROUP))
    out = map_pack(_files("Kai.S02E01.mkv", "Kai.S02E02.mkv", "Kai.S02E03.mkv"),
                   root="/dl/Kai", numbering=tr)
    assert set(out["claimed"]) == {(2, 1), (2, 2), (3, 1)}
    assert out["claimed"][(3, 1)]["path"].endswith("Kai.S02E03.mkv")


def test_the_wanted_season_is_tmdbs():
    """grabbed for TMDB season 3: the group's S02E03 is that season's
    episode 1, and the group's S02E01 (TMDB season 2) is another season"""
    tr = PN.translation(PN.build(GROUP))
    out = map_pack(_files("Kai.S02E01.mkv", "Kai.S02E03.mkv"), want_season=3,
                   root="/dl/Kai", numbering=tr)
    assert set(out["claimed"]) == {(3, 1)}
    assert [s["why"] for s in out["skipped"]] == ["season 2, but this pack is season 3"]


def test_a_file_the_order_does_not_have_is_never_placed_raw():
    tr = PN.translation(PN.build(GROUP))
    out = map_pack(_files("Kai.S03E09.mkv", "Kai.S00E01.mkv", "Kai.S00E07.mkv"),
                   root="/dl/Kai", numbering=tr)
    assert set(out["claimed"]) == {(0, 1), (0, 7)}   # specials it doesn't list stay as named
    (skip,) = out["skipped"]
    assert skip["path"].endswith("S03E09.mkv") and skip["unplaced"]
    assert "isn't in the order" in skip["why"]


def test_a_bare_episode_number_is_not_given_tmdbs_season():
    """with another order the wanted season is TMDB's; '07 - Title' carries
    no season of its own, so it isn't guessed into the wanted one"""
    tr = PN.translation(PN.build(GROUP))
    out = map_pack(_files("02 - The Title.mkv"), want_season=1, root="/dl/Kai", numbering=tr)
    assert out["claimed"] == {}
    # without an order the old reading is unchanged
    plain = map_pack(_files("02 - The Title.mkv"), want_season=1, root="/dl/Kai")
    assert set(plain["claimed"]) == {(1, 2)}


def test_without_an_order_nothing_changes():
    out = map_pack(_files("Kai.S02E03.mkv"), root="/dl/Kai")
    assert set(out["claimed"]) == {(2, 3)}


# ── the library side ──

@pytest.fixture()
def vdb(tmp_path):
    from database.video_database import VideoDatabase
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    conn = db._get_connection()
    try:
        conn.execute("INSERT INTO shows (id, title, tmdb_id, monitored) VALUES (1, 'Kai', 61709, 1)")
        conn.commit()
    finally:
        conn.close()
    return db


def test_the_show_keeps_its_order(vdb):
    assert vdb.show_pack_numbering(1) is None
    built = PN.build(GROUP)
    assert vdb.set_show_pack_numbering(1, built)
    assert vdb.show_pack_numbering(1)["id"] == "grp-kai"
    assert vdb.set_show_pack_numbering(1, None) and vdb.show_pack_numbering(1) is None
    assert not vdb.set_show_pack_numbering(999, built)


def test_the_importer_reads_the_shows_order(vdb):
    from core.video import download_monitor as dm
    from tests.video.test_video_pack_movies_extras_2764 import _pack_row
    vdb.set_show_pack_numbering(1, PN.build(GROUP))
    ctx = dm._pack_show_context(vdb, _pack_row(media_id="61709", title="Kai"))
    assert ctx["numbering"][(2, 3)] == (3, 1)
    vdb.set_show_pack_numbering(1, None)
    assert dm._pack_show_context(vdb, _pack_row(media_id="61709", title="Kai"))["numbering"] is None


# ── the routes ──

class _TMDB:
    def __init__(self, fail=False):
        self.fail = fail

    def episode_groups(self, tv_id):
        if self.fail:
            raise RuntimeError("down")
        return [{"id": "grp-kai", "name": "Kai (3 seasons)", "type": 6, "group_count": 4,
                 "episode_count": 8, "description": "the japanese cut"}]

    def episode_group(self, group_id):
        if self.fail:
            raise RuntimeError("down")
        return GROUP if group_id == "grp-kai" else {"id": group_id, "groups": []}


def _client(tmp_path, monkeypatch, tmdb, is_admin=True):
    from tests.video.test_library_manage import _client as make
    client, db = make(tmp_path, is_admin=is_admin)
    conn = db._get_connection()
    try:
        conn.execute("INSERT INTO shows (id, title, tmdb_id, monitored) VALUES (1, 'Kai', 61709, 1)")
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr("core.video.enrichment.clients.build_clients", lambda db: {"tmdb": tmdb})
    return client, db


def test_the_sheet_lists_tmdbs_orders_and_saves_one(tmp_path, monkeypatch):
    client, db = _client(tmp_path, monkeypatch, _TMDB())
    got = client.get("/api/video/detail/show/1/pack-numbering").get_json()
    assert got["current"] is None
    assert got["groups"] == [{"id": "grp-kai", "name": "Kai (3 seasons)", "type": 6,
                              "type_name": "Production", "seasons": 4, "episodes": 8,
                              "description": "the japanese cut"}]
    saved = client.put("/api/video/detail/show/1/pack-numbering", json={"group_id": "grp-kai"}).get_json()
    assert saved["current"] == {"id": "grp-kai", "name": "Kai (3 seasons)"} and saved["episodes"] == 8
    assert db.show_pack_numbering(1)["id"] == "grp-kai"
    assert client.get("/api/video/detail/show/1/pack-numbering").get_json()["current"]["id"] == "grp-kai"
    # back to TMDB's own
    assert client.put("/api/video/detail/show/1/pack-numbering", json={"group_id": None}).get_json()["current"] is None
    assert db.show_pack_numbering(1) is None


def test_tmdb_down_keeps_the_choice_and_says_so(tmp_path, monkeypatch):
    client, db = _client(tmp_path, monkeypatch, _TMDB(fail=True))
    db.set_show_pack_numbering(1, PN.build(GROUP))
    got = client.get("/api/video/detail/show/1/pack-numbering").get_json()
    assert got["success"] and got["groups"] == [] and "TMDB" in got["note"]
    assert got["current"]["id"] == "grp-kai"
    r = client.put("/api/video/detail/show/1/pack-numbering", json={"group_id": "grp-kai"})
    assert r.status_code == 502
    assert db.show_pack_numbering(1)["id"] == "grp-kai"      # untouched


def test_bad_saves_are_refused(tmp_path, monkeypatch):
    client, db = _client(tmp_path, monkeypatch, _TMDB())
    assert client.put("/api/video/detail/show/1/pack-numbering", json={"group_id": "empty"}).status_code == 400
    assert client.put("/api/video/detail/show/99/pack-numbering", json={"group_id": "grp-kai"}).status_code == 404
    assert db.show_pack_numbering(1) is None


def test_only_the_admin_sets_it():
    from api.video.access import ADMIN_WRITE_SUFFIXES
    assert "/pack-numbering" in ADMIN_WRITE_SUFFIXES


# ── a real pack import ──

from tests.video.test_video_pack_movies_extras_2764 import (  # noqa: E402,F401 - the importer harness
    _DB, _VDB, _eps, _make, _pack_row, _seed, lib)


def test_a_pack_import_files_each_episode_where_tmdb_has_it(tmp_path, lib, monkeypatch):
    """grabbed for TMDB season 2: the pack calls it S01E04 (its season 1 runs
    one episode longer), and it goes in as S02E01"""
    import core.video.season_pack as sp
    from core.video import download_monitor as dm
    monkeypatch.setattr(sp, "MIN_EPISODE_BYTES", 1024)   # the harness writes tiny files
    _seed({1: 1, 2: 1}, per_season=3)
    _VDB["db"].set_show_pack_numbering(1, PN.build({"id": "g", "name": "Long seasons", "groups": [
        {"name": "Season 1", "order": 1, "episodes": [
            {"season_number": 1, "episode_number": n, "order": n - 1} for n in (1, 2, 3)]
            + [{"season_number": 2, "episode_number": 1, "order": 3}]}]}))
    root = _make(tmp_path, ["South Park S01E04.mkv", "South Park S01E02.mkv"])
    row = _pack_row(release="South Park S01 1080p", season=2)
    out = dm._make_pack_importer(_DB(), lib["organize"])(row, root, None)
    assert _eps(lib) == [(2, 1)]
    left = json.loads(out["import_note"])["pack"]["not_placed"]
    assert [os.path.basename(x["file"]) for x in left] == ["South Park S01E02.mkv"]
