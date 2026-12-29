"""a friend's music in this library's own lists (core/friends/merged.py): in its
place in every list, once, never instead of a file that's here, and never passed
on to somebody else's server"""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

from core.friends import merged as M  # noqa: E402
from core.friends import place as P  # noqa: E402
from core.friends import sharing as SH  # noqa: E402
from core.friends import shelf as SHELF  # noqa: E402
from core.friends import store as S  # noqa: E402
from core.friends import wire as W  # noqa: E402
from tests.test_friend_music import V2, songs  # noqa: E402,F401
from tests.test_friend_sharing import FRIEND, _ask, _share  # noqa: E402
from tests.test_friend_sharing import friend as linked  # noqa: E402,F401

SONGS = "/api/player/shared/songs"


def _db():
    return web_server.get_database()


def _as(pid):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = pid
    return c


def _song(ident, title, artist="Aaa Friends", album="Far Album", **more):
    return {"id": ident, "title": title, "artist": artist, "album_artist": artist, "artist_id": more.pop("artist_id", 5),
            "album": album, "album_id": more.pop("album_id", 50), "year": 1999, "number": ident, "duration_ms": 180000, **more}


@pytest.fixture
def ada(monkeypatch):
    """a friend with a few songs, merged. ``theirs`` is what their server says"""
    from core.friends import links as F
    db, me = _db(), F._identity()
    row = S.save_link(db, lookup_id="ad" * 16, public_key=me.public_key, name="Ada", addresses=[], cert_fingerprint="ab" * 32,
                      own_secret=S.new_secret(), their_secret=S.new_secret())
    theirs = [_song(1, "Going Out"), _song(2, "Coming Home"), _song(3, "Rude One", explicit=1),
              _song(4, "Open Song", "Friendly Band", "First Album", artist_id=6, album_id=60, duration_ms=200000),
              _song(5, "Brand New", "Friendly Band", "Lost Tapes", artist_id=6, album_id=61, year=2020)]
    asked = []

    def ask(friend, path):
        asked.append(path)
        if isinstance(theirs[0], Exception):
            raise theirs[0]
        after = int(path.rpartition("=")[2])
        some = [s for s in theirs if s["id"] > after][:2]
        return {"success": True, "rows": some, "next": some[-1]["id"] if len(some) == 2 else None}
    monkeypatch.setattr(SHELF, "ask", ask)
    M.set_on(db, row["id"], True)
    yield {"id": row["id"], "row": S.get(db, row["id"]), "theirs": theirs, "asked": asked,
           "sync": lambda **k: M.sync(db, S.get(db, row["id"]), pause=lambda s: None, **k)}
    M.forget(db, row["id"])
    P.forget(db, row["id"])
    S.remove(db, row["id"])


def _all(kind, who=1, limit=3, who_sees_less=False, **args):
    """the whole list, a page at a time"""
    out, after, client = [], "", _as(who)
    for _ in range(50):
        got = client.get(f"{V2}/{kind}", query_string={"friends": "1", "limit": limit, "after": after, **args}).get_json()
        assert got["success"], got
        out += got[kind]
        after = got["next"]
        if not after:
            # a row this profile may not see is counted, like in every list
            assert len(out) == got["total"] or who_sees_less
            return out
    raise AssertionError("no end")


def _names(rows):
    return [(r.get("name") or r["title"], (r.get("friend") or {}).get("name")) for r in rows]


# ── what we give a friend ────────────────────────────────────────────────

def test_a_friend_gets_the_shared_songs_and_nothing_else(linked, songs):  # noqa: F811
    _share(music=True)
    first = min(songs["clean"], songs["bad"]) - 1
    got = _ask(f"{SONGS}?after={first}").get_json()
    rows = {r["id"]: r for r in got["rows"]}
    assert songs["clean"] in rows and songs["bad"] in rows
    assert not {songs["mine"], songs["wish"], songs["missing"]} & set(rows)
    one = rows[songs["clean"]]
    assert (one["title"], one["artist"], one["album"], one["album_id"]) == ("Open Song", "Friendly Band", "First Album", songs["album"])
    assert set(one) <= {"id", "title", "artist", "album_artist", "artist_id", "album", "album_id", "year", "disc", "number",
                        "duration_ms", "explicit", "format"}
    # an age limit is about explicit songs too
    _share(music=True, max_rating="PG")
    assert songs["bad"] not in {r["id"] for r in _ask(f"{SONGS}?after={first}").get_json()["rows"]}


def test_nobody_else_gets_that_list(linked, songs):  # noqa: F811
    assert _as(1).get(SONGS).status_code == 404
    _share(music=False, libraries=[1])
    assert _ask(SONGS).status_code == 403


def test_a_friend_never_gets_another_friends_music(linked, songs, ada):  # noqa: F811
    ada["sync"]()
    _share(music=True)
    names = str(_ask(f"{V2}/songs?limit=500&friends=1").get_json()) + str(_ask(f"{V2}/artists?limit=500&friends=1").get_json()) \
        + str(_ask(f"{SONGS}?after=0").get_json()) + str(_ask(f"{V2}/quick-search?q=Going&friends=1").get_json())
    assert "Going Out" not in names and "Aaa Friends" not in names
    assert M.friends_for(_db(), SH.virtual_id(FRIEND["id"] if isinstance(FRIEND, dict) else 1)) == []


# ── in our lists ─────────────────────────────────────────────────────────

def test_their_songs_have_their_place_in_ours(songs, ada):  # noqa: F811
    assert ada["sync"]() == 5
    listed = _all("songs")
    names = _names(listed)
    assert [n for n in names if n[1]] == [("Brand New", "Ada"), ("Coming Home", "Ada"), ("Going Out", "Ada"), ("Rude One", "Ada")]
    # ours is there, and theirs of the same song isn't
    assert [n for n in names if n[0] == "Open Song"] == [("Open Song", None)]
    keys = [n[0].lower() for n in names]
    assert keys == sorted(keys)
    row = next(r for r in listed if r["title"] == "Going Out")
    assert row["friend"] == {"id": ada["id"], "name": "Ada", "online": False}
    assert row["album_thumb_url"] == f"/api/friends/{ada['id']}/api/library/v2/artwork/album/50"


def test_albums_and_artists_too(songs, ada):  # noqa: F811
    ada["sync"]()
    assert [n for n in _names(_all("albums")) if n[1]] == [("Far Album", "Ada"), ("Lost Tapes", "Ada")]
    newest = _names(_all("albums", sort="year"))
    assert newest.index(("Lost Tapes", "Ada")) < newest.index(("Far Album", "Ada"))
    # when they were added there says nothing here: ours first
    assert [n[1] for n in _names(_all("albums", sort="added"))][-2:] == ["Ada", "Ada"]
    # an artist who is here has a page here
    assert [n for n in _names(_all("artists")) if n[1]] == [("Aaa Friends", "Ada")]


def test_only_theirs_or_without_them(songs, ada):  # noqa: F811
    ada["sync"]()
    only = _as(1).get(f"{V2}/songs?friends={ada['id']}").get_json()
    assert only["total"] == 4 and all(r["friend"]["id"] == ada["id"] for r in only["songs"])
    assert "friend" not in str(_as(1).get(f"{V2}/songs?limit=500").get_json())
    assert _as(1).get(f"{V2}/songs?friends=99999").get_json()["total"] == 0


def test_search_finds_them_after_ours(songs, ada):  # noqa: F811
    ada["sync"]()
    got = _as(1).get(f"{V2}/quick-search?q=friend&friends=1").get_json()
    assert [n for n in _names(got["artists"]) if n[1]] == [("Aaa Friends", "Ada")]
    assert _names(got["albums"])[-1][1] == "Ada"
    assert "Ada" not in str(_as(1).get(f"{V2}/quick-search?q=friend").get_json())
    assert _names(_all("songs", search="coming")) == [("Coming Home", "Ada")]


def test_who_may_not_visit_does_not_see_them(songs, ada):  # noqa: F811
    ada["sync"]()
    db = _db()
    kid = db.create_profile("Merged kid", allowed_sides="both")
    try:
        assert _as(kid).get("/api/friends").get_json()["friends"][-1]["in_library"] is True
        P.set_visitors(db, ada["id"], [1])
        assert not [n for n in _names(_all("songs", who=kid)) if n[1]]
        assert not [f for f in _as(kid).get("/api/friends").get_json()["friends"] if f["in_library"]]
    finally:
        db.delete_profile(kid)


def test_a_clean_profile_sees_no_explicit_song(songs, ada, monkeypatch):  # noqa: F811
    ada["sync"]()
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda *a, **k: True)
    assert "Rude One" not in [n[0] for n in _names(_all("songs", who_sees_less=True)) if n[1]]


def test_two_friends_with_the_same_song_show_it_once(songs, ada, monkeypatch):  # noqa: F811
    ada["sync"]()
    from core.friends import links as F
    db = _db()
    bo = S.save_link(db, lookup_id="b0" * 16, public_key=F._identity().public_key, name="Bo", addresses=[],
                     cert_fingerprint="ab" * 32, own_secret=S.new_secret(), their_secret=S.new_secret())
    try:
        M.set_on(db, bo["id"], True)
        ada["theirs"][:] = [_song(1, "Going Out"), _song(9, "Only Bo", album="Other", album_id=51)]
        M.sync(db, S.get(db, bo["id"]), pause=lambda s: None)
        names = [n for n in _names(_all("songs")) if n[1]]
        assert names.count(("Going Out", "Ada")) == 1 and ("Going Out", "Bo") not in names and ("Only Bo", "Bo") in names
        assert ("Going Out", "Bo") in _names(_as(1).get(f"{V2}/songs?friends={bo['id']}").get_json()["songs"])
    finally:
        M.forget(db, bo["id"])
        S.remove(db, bo["id"])


# ── keeping it ───────────────────────────────────────────────────────────

def test_a_song_that_arrives_here_takes_over(songs, ada):  # noqa: F811
    from tests import lib2_seed as seed
    ada["sync"]()
    db = _db()
    with db._get_connection() as conn:
        tid = seed.track(conn, "Aaa Friends", "Far Album", "Going Out", duration=180000)
        conn.commit()
    try:
        ada["sync"]()
        names = _names(_all("songs"))
        assert ("Going Out", None) in names and ("Going Out", "Ada") not in names
    finally:
        with db._get_connection() as conn:
            conn.execute("DELETE FROM lib2_track_files WHERE track_id = ?", (tid,))
            album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id = ?", (tid,)).fetchone()[0]
            conn.execute("DELETE FROM lib2_tracks WHERE id = ?", (tid,))
            conn.execute("DELETE FROM lib2_albums WHERE id = ?", (album,))
            conn.execute("DELETE FROM lib2_artists WHERE name = 'Aaa Friends'")
            conn.commit()


def test_only_the_new_ones_are_read_and_what_went_goes_with_the_whole_list(songs, ada):  # noqa: F811
    ada["sync"]()
    ada["asked"].clear()
    ada["theirs"].append(_song(8, "Later"))
    assert ada["sync"]() == 1 and ada["asked"] == [f"{SONGS}?after=5"]
    del ada["theirs"][0]
    ada["sync"]()
    assert ("Going Out", "Ada") in _names(_all("songs"))
    ada["sync"](whole=True)
    assert ("Going Out", "Ada") not in _names(_all("songs"))


@pytest.mark.parametrize("answer, note, stays", [
    (W.Unreachable("refused"), "away", True), (SHELF.Refused("not_found"), "old", True),
    (SHELF.Refused("nothing_shared"), "no_music", False)])
def test_what_the_admin_is_told(songs, ada, answer, note, stays):  # noqa: F811
    ada["sync"]()
    ada["theirs"].insert(0, answer)
    import time
    M.step(_db(), now=time.time() + 7 * 3600)
    said = _as(1).get(f"/api/friend-servers/{ada['id']}/music").get_json()
    assert said["on"] and said["note"] == note and bool(said["songs"]) is stays


def test_rubbish_is_not_kept(ada):
    ada["theirs"][:] = [_song(1, "Fine"), {**_song(2, "x"), "album_id": "3"}, "no", {"id": 3}, _song(4, ["a"])]
    ada["theirs"][2:4] = [{**_song(3, "Odd"), "year": "19", "duration_ms": -5, "artist": None, "album_artist": {"a": 1}}]
    ada["sync"]()
    rows = _as(1).get(f"{V2}/songs?friends={ada['id']}").get_json()["songs"]
    assert [(r["title"], r["artist_name"], r["year"], r["duration"]) for r in rows] == [
        ("Fine", "Aaa Friends", 1999, 180000), ("Odd", "Unknown Artist", None, None)]


def test_switching_it_off_forgets_all_of_it(songs, ada):  # noqa: F811
    ada["sync"]()
    assert _as(1).put(f"/api/friend-servers/{ada['id']}/music", json={"on": "yes"}).status_code == 400
    assert _as(1).put(f"/api/friend-servers/{ada['id']}/music", json={"on": False}).get_json()["on"] is False
    assert not [n for n in _names(_all("songs")) if n[1]]
    with _db()._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM friend_songs WHERE friend_id = ?", (ada["id"],)).fetchone()[0] == 0


# ── by name ──────────────────────────────────────────────────────────────

def test_a_song_is_found_by_its_name(ada):
    ada["theirs"][:] = [_song(1, "Nightcall", "Kavinsky feat. Lovefoxxx", "OutRun", duration_ms=258000),
                        _song(2, "Nightcall (Live)", "Kavinsky", "On Stage", duration_ms=259000)]
    ada["sync"]()

    def find(title, artist, **more):
        with _db()._get_connection() as conn:
            got = M.find(conn, M.friends_for(_db(), 1), {"title": title, "artist": artist, **more})
        return got and got["id"]
    assert find("Nightcall", "Kavinsky") == 1
    assert find("nightcall", "KAVINSKY", duration_ms=260000) == 1
    assert find("Nightcall (Live)", "Kavinsky") == 2
    assert find("Nightcall", "Kavinsky", duration_ms=400000) is None
    assert find("Nightcall (Slowed)", "Kavinsky") is None
    assert find("Nightcall", "London Grammar") is None


# ── a page of theirs, shuffle, playlists ─────────────────────────────────

def test_an_album_at_a_friends(songs, ada):  # noqa: F811
    ada["theirs"].append(_song(6, "Rarity", "Friendly Band", "First Album", artist_id=6, album_id=60))
    ada["sync"]()
    c = _as(1)
    far = c.get(f"{V2}/friends/{ada['id']}/albums/50").get_json()
    assert (far["title"], far["artist_name"], far["year"]) == ("Far Album", "Aaa Friends", 1999)
    assert [(s["title"], s["track_id"]) for s in far["songs"]] == [("Going Out", None), ("Coming Home", None), ("Rude One", None)]
    # the one that's here too is the one that plays
    both = c.get(f"{V2}/friends/{ada['id']}/albums/60").get_json()
    assert {s["title"]: s["track_id"] for s in both["songs"]} == {"Open Song": songs["clean"], "Rarity": None}
    assert c.get(f"{V2}/friends/{ada['id']}/albums/999").status_code == 404
    assert c.get(f"{V2}/friends/999/albums/50").status_code == 404


def test_an_artist_there_and_here(songs, ada):  # noqa: F811
    ada["sync"]()
    c = _as(1)
    there = c.get(f"{V2}/friends/{ada['id']}/artists/5").get_json()
    assert there["name"] == "Aaa Friends" and [a["title"] for a in there["albums"]] == ["Far Album"]
    # on the page of an artist who's here: what a friend has more of
    more = c.get(f"{V2}/artists/{songs['artist']}/friends").get_json()["albums"]
    assert [(a["title"], a["friend"]["name"]) for a in more] == [("Lost Tapes", "Ada")]


def _shuffled(count, **args):
    out, after, seed = [], "0", "s1"
    for _ in range(60):
        got = _as(1).get(f"{V2}/songs/shuffle", query_string={
            "friends": "1", "count": count, "after": after, "seed": seed, **args}).get_json()
        out += [(s["title"], bool(s.get("friend"))) for s in got["songs"]]
        after = got["next"]
        if after is None:
            return out
    raise AssertionError("no end")


def test_shuffle_plays_both_and_each_once(songs, ada):  # noqa: F811
    ada["theirs"] += [_song(100 + n, f"More {n}") for n in range(20)]
    ada["sync"]()
    heard = _shuffled(7)
    theirs = [t for t, friend in heard if friend]
    assert len(theirs) == len(set(theirs)) == 24
    listed = _names(_all("songs", limit=50))
    assert sorted(t for t, f in heard if not f) == sorted(t for t, f in listed if not f)
    # not theirs at the end, or all at the start
    assert {True, False} <= {f for _t, f in heard[:14]}
    assert _shuffled(7) == heard and _shuffled(500, search="more") and all(f for _t, f in _shuffled(500, search="more 1"))


def test_a_playlists_song_says_whose_it_is(songs, ada):  # noqa: F811
    from core.playlists import user_playlists as up
    ada["sync"]()
    db = _db()
    pid = up.create_playlist(db, 1, "Merged mix")
    try:
        up.replace_tracks(db, db.get_mirrored_playlist(pid), [{"title": "Coming Home", "artist": "aaa friends", "duration_ms": 181000},
                                                              {"title": "Nobody Has It", "artist": "Aaa Friends"}])
        got = {s["title"]: s for s in _as(1).get(f"/api/player/playlists/{pid}").get_json()["playlist"]["songs"]}
        assert got["Coming Home"]["friend"] == {"id": ada["id"], "name": "Ada", "song": 2, "album_id": 50}
        assert "friend" not in got["Nobody Has It"]
    finally:
        db.delete_mirrored_playlist(pid)
