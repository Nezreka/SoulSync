"""the library by folder (core/library2/folders.py, /api/library/v2/folders)."""

from __future__ import annotations

import pytest

from core.library2 import folders as F
from core.library2.schema import ensure_library_v2_schema
from tests import lib2_seed

SONGS: dict[str, int] = {}

PATHS = [
    # two servers wrote the same folder down differently
    "H:/Music/Ada/First/01 - Ada one.flac", "H:/Music/Ada/First/2 - Ada two.flac", "H:/Music/Ada/First/10 - Ada ten.flac",
    "H:\\Music\\Ada\\Second\\01 - Later.flac",
    # a name that sorts between "Ada" and "Ada/"
    "H:/Music/Ada (Live)/01 - Loud.flac",
    "H:/Music/Bo/Disc 2/01 - b.flac", "H:/Music/Bo/Disc 10/01 - c.flac", "H:/Music/Bo/00 - intro.flac",
    "H:/Music/loose 2.mp3", "H:/Music/loose 10.mp3",
    "/mnt/backup/Cy/Old/01 - Old one.flac",
]


@pytest.fixture
def lib(tmp_path):
    c = lib2_seed.row_conn(str(tmp_path / "folders.db"))
    ensure_library_v2_schema(c)
    SONGS.clear()
    for i, path in enumerate(PATHS):
        SONGS[path] = lib2_seed.track(c, f"Artist {i % 4}", f"Album {i}", f"Song {i}", path=path)
    c.commit()
    F.forget()
    return c


def _at(c, *names, **kw):
    """the folder of these names, from the top"""
    here = F.level(c, **kw)
    for n in names:
        here = F.level(c, next(f["path"] for f in here["folders"] if f["name"] == n), **kw)
    return here


def _names(here):
    return [f["name"] for f in here["folders"]]


def test_the_top_is_where_the_music_starts_and_says_no_more(lib):
    top = F.level(lib)
    assert [(f["name"], f["songs"]) for f in top["folders"]] == [("Old", 1), ("Music", 10)]
    said = str(top)
    assert "mnt" not in said and "H:" not in said


def test_a_folder_two_servers_spell_differently_is_one(lib):
    music = _at(lib, "Music")
    assert _names(music) == ["Ada", "Ada (Live)", "Bo"]
    assert [f["songs"] for f in music["folders"]] == [4, 1, 3]
    assert _names(_at(lib, "Music", "Ada")) == ["First", "Second"]
    assert _at(lib, "Music", "Ada", "Second")["songs"] == [SONGS[PATHS[3]]]


def test_files_and_folders_are_in_a_file_managers_order(lib):
    assert _at(lib, "Music")["songs"] == [SONGS[PATHS[8]], SONGS[PATHS[9]]]
    assert _at(lib, "Music", "Ada", "First")["songs"] == [SONGS[p] for p in PATHS[:3]]
    assert _names(_at(lib, "Music", "Bo")) == ["Disc 2", "Disc 10"]


def test_the_way_back_up(lib):
    here = _at(lib, "Music", "Ada", "First")
    assert [u["name"] for u in here["up"]] == ["Music", "Ada"]
    assert _names(F.level(lib, here["up"][1]["path"])) == ["First", "Second"]


def test_everything_below_in_order_from_any_place(lib):
    music = _at(lib, "Music")["path"]
    want = [SONGS[p] for p in (PATHS[8], PATHS[9], *PATHS[:3], PATHS[3], PATHS[4], PATHS[7], PATHS[5], PATHS[6])]
    for count in (1, 3, 4, 500):
        got, after = [], 0
        while after is not None:
            ids, after = F.below(lib, music, after=after, count=count)
            got += ids
        assert got == want
    assert sorted(F.below(lib, music, mixed=True)[0]) == sorted(want)


def test_a_file_twice_doesnt_bring_a_second_page(lib):
    """8 doubles in the first 500 and a tap on Play queued 992 songs"""
    music = _at(lib, "Music")["path"]
    lib.execute("INSERT INTO lib2_track_files (track_id, path) VALUES (?, ?)", (SONGS[PATHS[8]], "H:/Music/00 - again.flac"))
    lib.commit()
    want = [SONGS[p] for p in (PATHS[8], PATHS[9], *PATHS[:3])]
    ids, after = F.below(lib, music, count=5)
    assert ids == want
    more, _ = F.below(lib, music, after=after, count=5)
    assert more[0] == SONGS[PATHS[3]]


def test_one_music_folder_opens_at_once(tmp_path):
    c = lib2_seed.row_conn(str(tmp_path / "one.db"))
    ensure_library_v2_schema(c)
    for a in "AB":
        lib2_seed.track(c, a, a, a, path=f"/data/media/music/{a}/1.flac")
    top = F.level(c)
    assert (top["name"], _names(top), top["up"]) == ("music", ["A", "B"], [])


def test_a_folder_that_isnt_there(lib):
    music = _at(lib, "Music")["path"]
    for bad in ("nothere", f"{music}/Nobody", f"{music}/", f"{music}/..", f"{music}/Ada/First/01 - Ada one.flac"):
        with pytest.raises(F.Gone):
            F.level(lib, bad)


def test_many_folders_come_in_pages_and_can_be_searched(lib):
    for i in range(450):
        lib2_seed.track(lib, "M", f"M {i}", f"m{i}", path=f"H:/Music/Folder {i}/1.flac")
    lib.commit()
    music = _at(lib, "Music")["path"]
    pages = [F.level(lib, music, page=n) for n in (1, 2, 3, 99)]
    assert [len(p["folders"]) for p in pages] == [200, 200, 53, 53]
    assert (pages[0]["folder_count"], pages[0]["pages"]) == (453, 3)
    assert pages[1]["songs"] == []
    assert _names(F.level(lib, music, search="folder 44")) == ["Folder 44"] + [f"Folder {i}" for i in range(440, 450)]


def test_a_profile_doesnt_see_a_folder_it_can_hear_nothing_of(lib):
    def allow(ids):
        return {i for i in ids if i not in (SONGS[PATHS[4]], SONGS[PATHS[0]])}
    assert _names(_at(lib, "Music", allow=allow)) == ["Ada", "Bo"]
    assert _at(lib, "Music", "Ada", "First", allow=allow)["songs"] == [SONGS[PATHS[1]], SONGS[PATHS[2]]]
    with pytest.raises(F.Gone):
        F.level(lib, _at(lib, "Music")["path"] + "/Ada (Live)", allow=allow)
    music = _at(lib, "Music")["path"]
    assert SONGS[PATHS[0]] not in F.below(lib, music, allow=allow)[0]
    # nothing but hidden songs for a while isn't the end of the folder
    ids, _ = F.below(lib, music, count=1, after=2, allow=allow)
    assert ids == [SONGS[PATHS[1]]]


def test_a_library_of_ones_own_shows_its_own_folders(lib):
    lib.execute("UPDATE lib2_track_files SET owner_profile_id = 7 WHERE path LIKE '%Bo%'")
    lib.commit()
    own = F.level(lib, scope=7)
    assert (own["name"], _names(own), len(own["songs"])) == ("Bo", ["Disc 2", "Disc 10"], 1)


def test_a_deleted_file_is_not_listed(lib):
    lib.execute("UPDATE lib2_track_files SET file_state = 'deleted' WHERE path = ?", (PATHS[1],))
    lib.commit()
    assert _at(lib, "Music", "Ada", "First")["songs"] == [SONGS[PATHS[0]], SONGS[PATHS[2]]]


def test_it_only_reads_the_paths_index(lib):
    for sql in ("SELECT path FROM lib2_track_files WHERE path >= ? AND path < ? ORDER BY path LIMIT 1",
                "SELECT COUNT(*) FROM lib2_track_files WHERE path >= ? AND path < ?"):
        plan = " ".join(str(r[3]) for r in lib.execute(f"EXPLAIN QUERY PLAN {sql}", ("a", "b")))
        assert "COVERING INDEX" in plan


# ── the routes ───────────────────────────────────────────────────────────

URL = "/api/library/v2/folders"


@pytest.fixture
def api(tmp_path, monkeypatch):
    from flask import Flask

    import api.library_v2 as lib2_api
    from core.player.sources import music
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "music.db"))
    state = {"hide": False}
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    monkeypatch.setattr(music, "_scope", lambda: "shared")
    monkeypatch.setattr(music, "hides_explicit", lambda: state["hide"])
    F.forget()
    app = Flask(__name__)
    lib2_api.register_library_v2_routes(app, get_database=lambda: db, config_get=lambda k, d=None: d)

    @app.before_request
    def _admin():
        from flask import g
        g.profile_id, g.is_admin, g.can_download = 1, True, True

    with db._get_connection() as conn:
        for i in range(3):
            lib2_seed.track(conn, "Ada", "First", f"Ada {i}", path=f"/data/music/Ada/{i}.flac", explicit=int(i == 1))
            lib2_seed.track(conn, "Rude", "Loud", f"Rude {i}", path=f"/data/music/Rude/{i}.flac", explicit=1)
        conn.commit()
    return app.test_client(), state


def test_the_routes_give_songs_a_player_can_play(api):
    client, _ = api
    top = client.get(URL).get_json()
    assert (top["success"], top["name"], [f["name"] for f in top["folders"]]) == (True, "music", ["Ada", "Rude"])
    ada = client.get(URL, query_string={"path": top["folders"][0]["path"]}).get_json()
    assert [s["title"] for s in ada["songs"]] == ["Ada 0", "Ada 1", "Ada 2"]
    assert ada["song_count"] == 3
    first = client.get(f"{URL}/songs", query_string={"path": top["path"], "count": 4}).get_json()
    rest = client.get(f"{URL}/songs", query_string={"path": top["path"], "count": 4, "after": first["next"]}).get_json()
    assert [s["title"] for s in first["songs"] + rest["songs"]] == ["Ada 0", "Ada 1", "Ada 2", "Rude 0", "Rude 1", "Rude 2"]
    assert rest["next"] is None
    assert len(client.get(f"{URL}/songs", query_string={"path": top["path"], "shuffle": 1}).get_json()["songs"]) == 6


def test_a_profile_that_hides_explicit_songs(api):
    client, state = api
    everything = client.get(URL).get_json()
    state["hide"] = True
    top = client.get(URL).get_json()
    assert [f["name"] for f in top["folders"]] == ["Ada"]
    ada = client.get(URL, query_string={"path": top["folders"][0]["path"]}).get_json()
    assert [s["title"] for s in ada["songs"]] == ["Ada 0", "Ada 2"]
    assert client.get(URL, query_string={"path": everything["folders"][1]["path"]}).status_code == 404
    assert [s["title"] for s in client.get(f"{URL}/songs", query_string={"path": top["path"]}).get_json()["songs"]] == ["Ada 0", "Ada 2"]


def test_a_folder_that_went_says_so(api):
    client, _ = api
    gone = client.get(URL, query_string={"path": "12345678/Nobody"})
    assert gone.status_code == 404 and gone.get_json()["success"] is False
    assert client.get(f"{URL}/songs").status_code == 404
