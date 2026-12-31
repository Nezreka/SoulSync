"""files that went in by their pack's own numbers, moved to where the order
picked afterwards has them (#3036).

Thibs' Hunter x Hunter came as a pack of 7 seasons for a show of 3: four new
seasons in the library, and picking the 7 season order changed nothing.
"""

from __future__ import annotations

import os

from core.video import file_history
from core.video import pack_numbering as PN
from tests.video.test_library_manage import _add_file, _client, _row, db  # noqa: F401 - fixtures

# TMDB: 2 seasons of 4 and 3. the pack: 3 seasons of 3, 2 and 2
TMDB = [(1, 1), (1, 2), (1, 3), (1, 4), (2, 1), (2, 2), (2, 3)]
PACK = [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2), (3, 1), (3, 2)]
ORDER = {"id": "g", "name": "DVD", "map": [[*p, *t] for p, t in zip(PACK, TMDB, strict=True)]}
KNOWN = ["Story %d" % n for n in range(1, 8)]


def _sql(db, sql, *args):
    conn = db._get_connection()
    try:
        out = [tuple(r) for r in conn.execute(sql, args).fetchall()]
        conn.commit()
        return out
    finally:
        conn.close()


def _show(db):
    show_id = db.upsert_show_tree("plex", {"server_id": "hxh", "title": "Hunter", "year": 2011, "seasons": []})
    _sql(db, "UPDATE shows SET tmdb_id=46298 WHERE id=?", show_id)
    for s in (1, 2):
        db.backfill_episodes(show_id, s, [
            {"episode_number": e, "title": KNOWN[TMDB.index((s, e))], "air_date": "2011-%02d-%02d" % (s, e)}
            for (ss, e) in TMDB if ss == s])
    return show_id


def _file(db, show_id, tmp_path, at, *, name=None, size=32):
    """a file under episode ``at``, made when nobody but the pack knows it"""
    s, e = at
    _sql(db, "INSERT OR IGNORE INTO seasons (show_id, season_number) VALUES (?, ?)", show_id, s)
    _sql(db, "INSERT OR IGNORE INTO episodes (show_id, season_id, season_number, episode_number) "
             "SELECT show_id, id, season_number, ? FROM seasons WHERE show_id=? AND season_number=?",
         e, show_id, s)
    ((eid,),) = _sql(db, "SELECT id FROM episodes WHERE show_id=? AND season_number=? AND episode_number=?",
                     show_id, s, e)
    path = tmp_path / "TV/Hunter (2011)" / ("Season %02d" % s) / (name or "Hunter - S%02dE%02d.mkv" % at)
    return _add_file(db, episode_id=eid, path=path, size=size), path


def _came_in(db, path, original, release, *, size=32, kind="show"):
    _sql(db, "INSERT INTO video_download_history (kind, title, release_title, filename, dest_path, size_bytes, "
             "media_id, media_source, outcome) VALUES (?, 'Hunter', ?, ?, ?, ?, '46298', 'tmdb', 'completed')",
         kind, release, original, str(path), size)


def _pack(db, tmp_path, keys=PACK):
    """the whole pack filed the raw way, as it went in before the order"""
    show_id, files = _show(db), {}
    for i, key in enumerate(keys):
        fid, path = _file(db, show_id, tmp_path, key, size=100 + i)
        name = "Hunter.S%02dE%02d.1080p.mkv" % key
        _came_in(db, path, name, name, size=100 + i)
        files[key] = fid
    return show_id, files


def _where(db, show_id):
    return {f: (s, e) for f, s, e in _sql(
        db, "SELECT f.id, e.season_number, e.episode_number FROM media_files f "
            "JOIN episodes e ON e.id=f.episode_id WHERE e.show_id=?", show_id)}


def test_a_pack_filed_raw_goes_where_the_order_has_it(db, tmp_path):
    show_id, files = _pack(db, tmp_path)
    assert "error" in PN.refile_plan(db, show_id)              # no order picked: nothing to say
    db.set_show_pack_numbering(show_id, ORDER)

    plan = PN.refile_plan(db, show_id)
    assert plan["files"] == 4 and plan["blocked"] == []         # S1E1-3 are the same either way
    assert all(m["sure"] for m in plan["moves"])
    assert ("S03E01", "S02E02", "Story 6") in [(m["from"], m["to"], m["title"]) for m in plan["moves"]]

    res = PN.refile(db, show_id)
    assert res["success"] and (res["moved"], res["not_renamed"]) == (4, 0)
    assert _where(db, show_id) == {files[p]: t for p, t in zip(PACK, TMDB, strict=True)}
    # season 3 was only ever the pack's, and the names on disk follow
    assert _sql(db, "SELECT season_number FROM seasons WHERE show_id=? ORDER BY 1", show_id) == [(1,), (2,)]
    (new,) = _row(db, "SELECT relative_path FROM media_files WHERE id=?", files[(3, 1)])
    assert "S02E02" in os.path.basename(new) and os.path.exists(new)
    # said once: where they are now is where they belong
    assert PN.refile_plan(db, show_id)["moves"] == []

    undone = file_history.undo_batch(db, res["batch"])
    assert undone["success"], undone
    assert _where(db, show_id) == {f: p for p, f in files.items()}
    assert PN.refile_plan(db, show_id)["files"] == 4


def test_a_pack_that_went_in_after_the_order_is_left_alone(db, tmp_path):
    """its file says S02E01 and it sits on S01E04, which the importer did"""
    show_id = _show(db)
    fid, path = _file(db, show_id, tmp_path, (2, 1))
    _came_in(db, path, "Hunter.S01E05.mkv", "Hunter.S01E05.mkv")
    db.set_show_pack_numbering(show_id, ORDER)
    assert PN.refile_plan(db, show_id)["moves"] == []
    assert _where(db, show_id) == {fid: (2, 1)}


def test_what_nobody_can_know_is_only_offered(db, tmp_path):
    """a file the server had all along on S02E01 may well be TMDB's S02E01"""
    show_id = _show(db)
    fid, _p = _file(db, show_id, tmp_path, (2, 1))
    db.set_show_pack_numbering(show_id, ORDER)
    plan = PN.refile_plan(db, show_id)
    assert [(m["file_id"], m["sure"]) for m in plan["moves"]] == [(fid, False)] and plan["files"] == 0
    assert not PN.refile(db, show_id)["success"]
    assert PN.refile(db, show_id, [fid])["moved"] == 1
    assert _where(db, show_id) == {fid: (1, 4)}


def test_an_episode_grabbed_on_its_own_carries_tmdbs_number(db, tmp_path):
    show_id = _show(db)
    fid, path = _file(db, show_id, tmp_path, (2, 1))
    _came_in(db, path, "Hunter S02E01 1080p WEB", "Hunter S02E01 1080p WEB", kind="episode")
    db.set_show_pack_numbering(show_id, ORDER)
    assert [(m["file_id"], m["sure"]) for m in PN.refile_plan(db, show_id)["moves"]] == [(fid, False)]


def test_nothing_lands_on_a_file_that_stays(db, tmp_path):
    show_id, files = _pack(db, tmp_path)
    db.set_show_pack_numbering(show_id, ORDER)
    # S02E02 stays, so what wanted its place stays, and what wanted that one's
    left_out = [files[k] for k in ((2, 1), (3, 1), (3, 2))]
    plan = PN.refile_plan(db, show_id, left_out)
    assert {b["file_id"]: b["why"] for b in plan["blocked"]} == {
        files[(3, 1)]: "S02E02 already has a file that stays"}
    assert plan["files"] == 2
    res = PN.refile(db, show_id, left_out)
    assert res["moved"] == 2 and [b["file_id"] for b in res["blocked"]] == [files[(3, 1)]]
    where = _where(db, show_id)
    assert len(set(where.values())) == len(where)               # never two on one episode


def test_a_file_moved_by_hand_stays_moved(db, tmp_path):
    from core.video import library_actions
    show_id, files = _pack(db, tmp_path, [(2, 2)])
    db.set_show_pack_numbering(show_id, ORDER)
    ((target,),) = _sql(db, "SELECT id FROM episodes WHERE show_id=? AND season_number=1 AND episode_number=4",
                        show_id)
    # someone put it on S2E1 themselves: S2E1 is also a number of the pack
    ((s2e1,),) = _sql(db, "SELECT id FROM episodes WHERE show_id=? AND season_number=2 AND episode_number=1",
                      show_id)
    assert library_actions.renumber(db, show_id, [files[(2, 2)]], 2, 1)["moved"] == 1
    assert PN.refile_plan(db, show_id)["moves"] == [], (target, s2e1)


# ── TVDB's orders ──

def _tvdb(cut, start=0):
    out, i = [], start
    for s, n in enumerate(cut, 1):
        for e in range(1, n + 1):
            i += 1
            out.append({"id": i, "season_number": s, "episode_number": e, "title": "Story %d" % i,
                        "air_date": "2011-%02d-%02d" % (TMDB[i - 1][0], TMDB[i - 1][1])})
    return out


def test_tvdbs_dvd_order_reads_onto_the_library():
    library = {k: ("2011-%02d-%02d" % k, KNOWN[i]) for i, k in enumerate(TMDB)}
    built = PN.build_tvdb({"type": "dvd", "name": "DVD Order"}, _tvdb((3, 2, 2)), _tvdb((5, 2)), library)
    assert (built["id"], built["name"]) == ("tvdb:dvd", "TVDB: DVD Order")
    assert PN.translation(built) == dict(zip(PACK, TMDB, strict=True))
    assert PN.build_tvdb({"type": "dvd"}, [], [], library) is None


class _TMDB:
    def episode_groups(self, _tv):
        return []


class _TVDB:
    enabled = True
    down = False

    def season_orders(self, _series):
        if self.down:
            raise RuntimeError("down")
        return [{"type": "official", "name": "Aired Order", "seasons": 2},
                {"type": "dvd", "name": "DVD Order", "seasons": 3}]

    def order_episodes(self, _series, order):
        return _tvdb((3, 2, 2)) if order == "dvd" else _tvdb((5, 2))


def test_the_sheet_offers_tvdbs_orders_and_moves_the_files(tmp_path, monkeypatch):
    client, db = _client(tmp_path)
    tvdb = _TVDB()
    monkeypatch.setattr("core.video.enrichment.clients.build_clients", lambda _db: {"tmdb": _TMDB(), "tvdb": tvdb})
    show_id, files = _pack(db, tmp_path)
    _sql(db, "UPDATE shows SET tvdb_id=252322 WHERE id=?", show_id)
    url = "/api/video/detail/show/%d/pack-numbering" % show_id
    assert [(g["id"], g["seasons"]) for g in client.get(url).get_json()["groups"]] == [
        ("tvdb:official", 2), ("tvdb:dvd", 3)]
    assert client.put(url, json={"group_id": "tvdb:nope"}).status_code == 400
    assert client.put(url, json={"group_id": "tvdb:dvd"}).get_json()["episodes"] == 7

    move = "/api/video/manager/renumber/%d" % show_id
    plan = client.post(move, json={"by_order": True}).get_json()
    assert plan["success"] and plan["order"] == "TVDB: DVD Order" and plan["files"] == 4
    assert _where(db, show_id)[files[(3, 2)]] == (3, 2)          # a plan moves nothing
    assert client.post(move, json={"by_order": True, "file_ids": ["1"]}).status_code == 400
    done = client.post(move, json={"by_order": True, "apply": True}).get_json()
    assert done["success"] and done["moved"] == 4
    assert _where(db, show_id)[files[(3, 2)]] == (2, 3)

    tvdb.down = True
    got = client.get(url).get_json()
    assert got["groups"] == [] and "TVDB" in got["note"] and got["current"]["id"] == "tvdb:dvd"
    assert client.put(url, json={"group_id": "tvdb:dvd"}).status_code == 502


def test_tvdb_pages_until_there_are_no_more(monkeypatch):
    from core.video.enrichment.clients import TVDBClient
    c, asked = TVDBClient("k"), []

    def get(path, params=None):
        asked.append((path, params["page"]))
        return {"data": {"episodes": [{"id": params["page"], "seasonNumber": 1, "number": params["page"] + 1,
                                       "aired": "", "name": "x"}]},
                "links": {"next": "more" if params["page"] < 2 else None}}
    monkeypatch.setattr(c, "_authed_get", get)
    assert [e["episode_number"] for e in c.order_episodes(5, "dvd")] == [1, 2, 3]
    assert asked == [("/series/5/episodes/dvd", n) for n in range(3)]
    monkeypatch.setattr(c, "_authed_get", lambda *_a, **_k: {"data": {"seasons": [
        {"number": 0, "type": {"type": "dvd", "name": "DVD Order"}},
        {"number": 1, "type": {"type": "dvd", "name": "DVD Order"}},
        {"number": 0, "type": {"type": "absolute", "name": "Absolute Order"}}]}})
    assert c.season_orders(5) == [{"type": "dvd", "name": "DVD Order", "seasons": 1}]
