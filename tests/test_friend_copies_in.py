"""copies from a friend's server, both ends of it: this server plays the
friend too, so every ask and every byte goes through the real routes."""

from __future__ import annotations

import json
import os
import threading

import pytest

web_server = pytest.importorskip("web_server")

from core.connect.identity import ServerIdentity  # noqa: E402
from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402
from core.friends import copies_filing as FL  # noqa: E402
from core.friends import copies_in as IN  # noqa: E402
from core.friends import copies_out as OUT  # noqa: E402
from core.friends import links as F  # noqa: E402
from core.friends import sharing as SH  # noqa: E402
from core.friends import shelf as SHELF  # noqa: E402
from core.friends import store as S  # noqa: E402
from core.friends import wire as W  # noqa: E402
from tests import lib2_seed  # noqa: E402

REMOTE = {CONNECT_ENVIRON_KEY: True}
FRIEND = ServerIdentity(key=bytes([31] * 32).hex())
BYTES = bytes(range(256)) * 400


def _over_there(call):
    """on a thread of its own: two servers never share a request"""
    out = []
    t = threading.Thread(target=lambda: out.append(call()))
    t.start()
    t.join()
    return out[0]


class Answer:
    """a flask answer with urllib3's face. ``cut`` ends the line early"""

    def __init__(self, r, cut=None):
        self.status, self.headers, self._data, self.cut = r.status_code, r.headers, r.data, cut

    def read(self, _n=None):
        return self._data

    def stream(self, n):
        data = self._data if self.cut is None else self._data[:self.cut]
        for i in range(0, len(data), n):
            yield data[i:i + n]
        if self.cut is not None:
            raise ConnectionError("cut")

    def release_conn(self):
        pass

    close = release_conn


@pytest.fixture
def line(monkeypatch):
    """the connection between the two. ``down`` and ``cut`` break it"""
    state = {"down": False, "cut": None, "asked": []}

    def fetch(_me, *, to_id, addresses, pin, path, headers=None):
        if state["down"]:
            raise W.Unreachable("down")
        state["asked"].append((path, dict(headers or {})))
        return _over_there(lambda: Answer(web_server.app.test_client().get(
            path, environ_overrides=REMOTE, headers={
                **(headers or {}), **W.sign(FRIEND, F._identity().lookup_id, path, b"", method="GET")}),
            state["cut"] if "/file/" in path else None)), "x"

    def send(_me, *, to_id, addresses, pin, path, payload, timeout=15):
        if state["down"]:
            raise W.Unreachable("down")
        body = json.dumps(payload).encode()
        r = _over_there(lambda: web_server.app.test_client().post(path, data=body, environ_overrides=REMOTE, headers={
            **W.sign(FRIEND, F._identity().lookup_id, path, body), "Content-Type": "application/json"}))
        return r.status_code, r.get_json()

    monkeypatch.setattr(W, "fetch", fetch)
    monkeypatch.setattr(W, "send", send)
    return state


@pytest.fixture
def friend(monkeypatch, tmp_path, line):
    db = web_server.get_database()
    row = S.save_link(db, lookup_id=FRIEND.lookup_id, public_key=FRIEND.public_key, name="Alex's place",
                      addresses=[], cert_fingerprint="ab" * 32, own_secret=S.new_secret(), their_secret=S.new_secret())
    OUT._reset_for_tests()
    IN._reset_for_tests()
    monkeypatch.setattr(OUT, "_away_kbps", lambda: 0)
    monkeypatch.setattr(OUT, "_tell", lambda *a: None)
    monkeypatch.setattr(OUT, "play_kbps", lambda *a: 10_000_000)
    monkeypatch.setattr(OUT, "limits", lambda: {"total_kbps": 0, "at_once": 3})
    monkeypatch.setattr(IN, "folder", lambda ref: str(tmp_path / "friends" / ref))
    yield row
    with db._get_connection() as conn:
        for table in ("friend_pulls", "friend_shelf", "friend_shelves", "friend_copies"):
            conn.execute(f"DELETE FROM {table}")
        conn.commit()
    S.remove(db, row["id"])
    SH.forget(db, row["lookup_id"])


@pytest.fixture
def library(tmp_path):
    from api.video import get_video_db
    conn = get_video_db()._get_connection()
    made = {}
    f = tmp_path / "Wild.Robot.2024.1080p.WEB-DL.mkv"
    f.write_bytes(BYTES)
    made["movie"] = conn.execute("INSERT INTO movies (title, year, tmdb_id, runtime_minutes) "
                                 "VALUES ('The Wild Robot', 2024, 991001, 100)").lastrowid
    conn.execute("INSERT INTO media_files (movie_id, relative_path, size_bytes, resolution, video_codec, audio_codec) "
                 "VALUES (?, ?, ?, '1080', 'h264', 'eac3')", (made["movie"], str(f), len(BYTES)))
    made["show"] = conn.execute("INSERT INTO shows (title, year, tmdb_id) VALUES ('Severance', 2022, 991002)").lastrowid
    season = conn.execute("INSERT INTO seasons (show_id, season_number) VALUES (?, 1)", (made["show"],)).lastrowid
    made["episodes"] = []
    for n in (1, 2):
        e = tmp_path / f"sev{n}.mkv"
        e.write_bytes(BYTES)
        eid = conn.execute("INSERT INTO episodes (show_id, season_id, season_number, episode_number, title) "
                           "VALUES (?, ?, 1, ?, ?)", (made["show"], season, n, f"Part {n}")).lastrowid
        conn.execute("INSERT INTO media_files (episode_id, relative_path, size_bytes, resolution) "
                     "VALUES (?, ?, ?, '1080')", (eid, str(e), len(BYTES)))
        made["episodes"].append(eid)
    conn.commit()
    yield made
    for e in made["episodes"]:
        conn.execute("DELETE FROM media_files WHERE episode_id = ?", (e,))
    conn.execute("DELETE FROM media_files WHERE movie_id = ?", (made["movie"],))
    conn.execute("DELETE FROM shows WHERE id = ?", (made["show"],))
    conn.execute("DELETE FROM movies WHERE id = ?", (made["movie"],))
    conn.commit()
    conn.close()


def db():
    return web_server.get_database()


def _share(**kw):
    SH.save_share(db(), FRIEND.lookup_id, {**SH.NOTHING, "libraries": [1, 2], "copies": "auto", **kw})


def _search(friend, on=True):
    SHELF.set_auto(db(), friend["id"], on)
    return SHELF.sync(db(), friend, pause=lambda _s: None)


def _admin(method, path, **kw):
    c = web_server.app.test_client()
    return getattr(c, method)(path, **kw)


# ── the list ─────────────────────────────────────────────────────────────

def test_the_wishlist_is_searched_at_home(friend, library, line):
    _share()
    assert SHELF.searched(db()) == []
    got = _search(friend)
    assert got["mode"] == "auto" and got["rows"] >= 3
    asked = len(line["asked"])
    hits = FL.video_hits({"scope": "movie", "title": "The Wild Robot", "tmdb_id": 991001}, "movie")
    assert [h["title"] for h in hits] == ["The.Wild.Robot.2024.1080p.WEB-DL.DDP.x264"]
    assert hits[0]["username"] == "Alex's place" and hits[0]["size_bytes"] == len(BYTES)
    ep = FL.video_hits({"scope": "episode", "title": "Severance", "tmdb_id": 991002, "season": 1, "episode": 2}, "episode")
    assert [h["title"] for h in ep] == ["Severance.S01E02.1080p"]
    assert FL.video_hits({"scope": "season", "title": "Severance", "tmdb_id": 991002, "season": 1}, "episode") == []
    assert len(line["asked"]) == asked                  # nothing of it told the friend


def test_what_leaves_their_library_leaves_the_list(friend, library):
    _share()
    _search(friend)
    from api.video import get_video_db
    conn = get_video_db()._get_connection()
    conn.execute("DELETE FROM media_files WHERE movie_id = ?", (library["movie"],))
    conn.commit()
    conn.close()
    SHELF.sync(db(), friend, whole=True, pause=lambda _s: None)
    assert SHELF.videos(db(), "movie", 991001) == []
    _share(copies="off")
    assert SHELF.sync(db(), friend, pause=lambda _s: None)["mode"] == "off"
    assert SHELF.videos(db(), "episode", 991002, 1, 1) == [] and SHELF.searched(db()) == []


def test_a_friend_that_is_away_is_looked_at_again_soon(friend, library, line):
    _share()
    SHELF.set_auto(db(), friend["id"], True)
    line["down"] = True
    SHELF.step(db(), now=1_000_000)
    assert SHELF._shelves(db())[friend["id"]]["checked_at"] == 1_000_000 - SHELF.CHECK_EVERY + 1800


# ── asking, and the bytes ────────────────────────────────────────────────

def test_a_copy_comes_home_whole(friend, library, tmp_path):
    _share()
    pull = IN.request(db(), friend["id"], "movie", [library["movie"]], by="Boulder")[0]
    assert (pull["state"], pull["title"], pull["size"]) == ("ready", "The Wild Robot", len(BYTES))
    path = IN.fetch(db(), pull["ref"])
    assert open(path, "rb").read() == BYTES and os.path.basename(path) == "The Wild Robot 2024.mkv"
    st = IN.status(pull["ref"], db=db())
    assert (st.state, st.progress, st.content_path) == ("completed", 1.0, path)
    IN._tell_done(db())
    assert OUT.listing(db())["past"][0]["state"] == "done"
    os.remove(path)                                     # the import took it
    IN._sweep(db(), 0)
    assert not os.path.exists(IN.folder(pull["ref"])) and IN.get(db(), pull["ref"])["path"] == ""


def test_a_dropped_line_carries_on_from_the_last_byte(friend, library, line):
    _share()
    ref = IN.request(db(), friend["id"], "movie", [library["movie"]], by="Boulder")[0]["ref"]
    line["cut"] = 70_000
    with pytest.raises(IN.Later):
        IN.fetch(db(), ref)
    assert IN.get(db(), ref)["got"] == 70_000
    line["cut"] = None
    path = IN.fetch(db(), ref)
    assert line["asked"][-1][1]["Range"] == "bytes=70000-"
    assert open(path, "rb").read() == BYTES


def test_a_replaced_file_starts_over(friend, library, line, tmp_path):
    _share()
    ref = IN.request(db(), friend["id"], "movie", [library["movie"]], by="Boulder")[0]["ref"]
    line["cut"] = 70_000
    with pytest.raises(IN.Later):
        IN.fetch(db(), ref)
    line["cut"] = None
    new = BYTES[::-1] + b"more"
    (tmp_path / "Wild.Robot.2024.1080p.WEB-DL.mkv").write_bytes(new)
    assert open(IN.fetch(db(), ref), "rb").read() == new


def test_a_friend_who_is_away_is_waited_for_then_given_up(friend, library, line):
    import time
    _share()
    ref = IN.request(db(), friend["id"], "movie", [library["movie"]], by="Boulder")[0]["ref"]
    IN._set(db(), ref, state=IN.QUEUED)
    line["down"] = True
    IN._run(db(), ref, threading.Event())
    row = IN.get(db(), ref)
    assert row["state"] == "queued" and "isn't answering" in row["note"] and row["next_try"] > time.time()
    st = IN.status(ref, db=db())
    assert st.state == "queued" and st.waiting_in_queue            # never a stalled download
    IN._set(db(), ref, moved_at=time.time() - IN.GIVE_UP - 5)
    IN._run(db(), ref, threading.Event())
    assert IN.get(db(), ref)["state"] == "failed"


def test_an_ask_waits_and_starts_with_the_yes(friend, library):
    _share(copies="ask")
    pull = IN.request(db(), friend["id"], "movie", [library["movie"]], by="Boulder")[0]
    assert pull["state"] == "asked"
    assert IN.request(db(), friend["id"], "movie", [library["movie"]], by="x")[0]["ref"] == pull["ref"]
    IN._check(db(), 10_000_000)
    assert IN.get(db(), pull["ref"])["state"] == "asked"
    OUT.decide(db(), [pull["copy_id"]], True)
    IN._check(db(), 10_000_000 + IN.CHECK_EVERY + 1)
    assert IN.get(db(), pull["ref"])["state"] == "ready"


def test_a_no_ends_it_with_the_reason(friend, library):
    _share(copies="ask")
    pull = IN.request(db(), friend["id"], "movie", [library["movie"]], by="Boulder")[0]
    OUT.decide(db(), [pull["copy_id"]], False)
    IN._check(db(), 10_000_000)
    row = IN.get(db(), pull["ref"])
    assert (row["state"], row["note"]) == ("refused", "Alex's place said no.")


def test_cancelling_tells_the_friend_and_leaves_nothing(friend, library, line):
    _share()
    ref = IN.request(db(), friend["id"], "movie", [library["movie"]], by="Boulder")[0]["ref"]
    line["cut"] = 70_000
    with pytest.raises(IN.Later):
        IN.fetch(db(), ref)
    assert IN.cancel(ref, db=db())
    assert not os.path.exists(IN.folder(ref)) and IN.status(ref, db=db()).state == "failed"
    IN._tell_done(db())
    assert OUT.listing(db())["going"] == []


def test_one_video_at_a_time_from_each_friend(friend, library):
    _share()
    pulls = IN.request(db(), friend["id"], "episode", library["episodes"], by="Boulder")
    for p in pulls:
        IN._set(db(), p["ref"], state=IN.QUEUED)
    ran = []

    def spawn(_db, ref):
        ran.append(ref)
        IN._stops[ref] = threading.Event()
    IN._run_next(db(), 9e12, spawn)
    IN._run_next(db(), 9e12, spawn)
    assert ran == [pulls[0]["ref"]]
    IN._stops.clear()
    IN._set(db(), pulls[0]["ref"], state=IN.DONE)
    IN._run_next(db(), 9e12, spawn)
    assert ran == [p["ref"] for p in pulls]


def test_unlinking_ends_every_copy(friend, library):
    _share()
    _search(friend)
    ref = IN.request(db(), friend["id"], "movie", [library["movie"]], by="Boulder")[0]["ref"]
    IN.forget(db(), friend["id"])
    assert IN.get(db(), ref)["state"] == "cancelled" and SHELF._shelves(db()) == {}


# ── the video pipeline ───────────────────────────────────────────────────

def test_the_wishlist_grabs_it_like_any_release(friend, library, monkeypatch, tmp_path):
    from core.automation.handlers import video_process_wishlist as VW
    _share()
    _search(friend)
    assert VW.with_friends(["torrent"]) == ["torrent", "friend"]
    assert VW.with_friends(["friend", "torrent"]) == ["friend", "torrent"]
    item = {"tmdb_id": 991001, "title": "The Wild Robot", "year": 2024}
    monkeypatch.setattr(VW, "_acceptable_titles", lambda t, *a, **k: [t])
    monkeypatch.setattr(VW, "search_titles", lambda t, *a, **k: [t])
    monkeypatch.setattr(VW, "tmdb_identity", lambda *a, **k: {})
    cands, err = VW._search_one_source("friend", item, "movie")
    assert err is None and [c["source"] for c in cands] == ["friend"]
    assert cands[0]["resolution"] == "1080p" and cands[0]["accepted"], cands[0]["rejected"]
    out = FL.grab(item, cands[0], "movie", str(tmp_path))
    assert out["ok"]
    row = VW.build_download_record(item, {**cands[0], "_client_ref": out["ref"]}, cands, media_type="movie",
                                   target_dir=str(tmp_path), query=None)
    assert (row["source"], row["client_ref"], row["username"]) == ("friend", out["ref"], "Alex's place")
    # and the monitor follows it through the same seam as a torrent
    from core.video.client_download import process_active_client_download
    waiting = process_active_client_download({**row, "id": 1})
    assert waiting["_client_queued"] is True
    IN._run(db(), out["ref"], threading.Event())
    seen = {}
    done = process_active_client_download({**row, "id": 1}, organizer=lambda dl, src: seen.update(src=src) or {
        "status": "completed", "progress": 100.0, "dest_path": "x"})
    assert done["status"] == "completed" and open(seen["src"], "rb").read() == BYTES


def test_an_unanswered_ask_is_held_and_a_no_moves_on(friend, library, tmp_path):
    _share(copies="ask")
    _search(friend)
    best = FL.video_hits({"scope": "movie", "title": "The Wild Robot", "tmdb_id": 991001}, "movie")[0]
    out = FL.grab({"tmdb_id": 991001}, best, "movie", str(tmp_path))
    assert (out["ok"], out["held"], out["error"]) == (False, True, "Waiting for Alex's place to say yes.")
    pull = IN._rows(db(), "1 = 1")[0]
    OUT.decide(db(), [pull["copy_id"]], False)
    IN._check(db(), 10_000_000)
    out = FL.grab({"tmdb_id": 991001}, best, "movie", str(tmp_path))
    assert out["skip"] and out["error"] == "Alex's place said no."
    assert len(IN._rows(db(), "1 = 1")) == 1            # the next rounds leave no rows


def test_a_yes_starts_the_download_by_itself(friend, library, monkeypatch, tmp_path):
    from core.automation.handlers import video_process_wishlist as VW
    _share(copies="ask")
    pull = IN.request(db(), friend["id"], "episode", [library["episodes"][0]], by="Boulder")[0]
    OUT.decide(db(), [pull["copy_id"]], True)
    started = []
    monkeypatch.setattr(VW, "_default_active_keys", lambda mt: set())
    monkeypatch.setattr(VW, "_default_target_dir", lambda mt: str(tmp_path))
    monkeypatch.setattr(VW, "grab_target_dir", lambda item, mt, root: root)
    monkeypatch.setattr(VW, "_default_enqueue", lambda item, best, c, mt, d: started.append((item, best, mt)) or {"ok": True})
    monkeypatch.setattr(SHELF, "step", lambda *a, **k: None)
    IN.step(db(), now=10_000_000, spawn=lambda *a: None)
    item, best, mt = started[0]
    assert (item["show_tmdb_id"], item["season_number"], item["episode_number"], mt) == (991002, 1, 1, "episode")
    assert best["source"] == "friend" and best["download_url"].startswith(f"friend://{friend['id']}/episode/")


# ── the button on a friend's page ────────────────────────────────────────

def test_copying_a_show_leaves_out_what_is_here(friend, library, monkeypatch):
    _share(copies="ask")
    monkeypatch.setattr(FL, "already_here", lambda kind, rows: {rows[0]["id"]})
    r = _admin("post", f"/api/friend-servers/{friend['id']}/copies", json={"kind": "show", "id": library["show"]})
    assert r.get_json() == {"success": True, "asked": 1, "started": 0, "refused": 0, "have": 1}
    listed = _admin("get", "/api/friend-copies/in").get_json()
    assert [(x["title"], x["subtitle"], x["friend_name"]) for x in listed["waiting"]] == [
        ("Severance", "S01E02 · Part 2", "Alex's place")]
    ref = listed["waiting"][0]["ref"]
    assert _admin("post", f"/api/friend-copies/in/{ref}/cancel").status_code == 200
    assert _admin("get", "/api/friend-copies/in").get_json()["waiting"] == []


def test_only_an_admin_copies_from_a_phone_too(friend, library, monkeypatch):
    from core.connect import device_tokens as T
    _share()
    monkeypatch.setattr(FL, "already_here", lambda kind, rows: set())
    kid = db().create_profile("copy kid", "#123456", None, is_admin=False)
    path = f"/api/friend-servers/{friend['id']}/copies"
    made = []

    def ask(profile):
        token, tid = T.create(db(), name="copy phone")
        made.append(tid)
        assert T.pick_profile(db(), tid, profile)
        c = web_server.app.test_client()
        head = {"X-Device-Token": token}
        return (c.get(path, headers=head).status_code,
                c.post(path, headers=head, json={"kind": "movie", "id": library["movie"]}).status_code)
    try:
        assert ask(kid) == (403, 403)
        assert IN.listing(db())["going"] == []
        assert ask(1) == (200, 200)
        assert [x["title"] for x in IN.listing(db())["going"]] == ["The Wild Robot"]
    finally:
        for tid in made:
            T.revoke(db(), tid)
        db().delete_profile(kid)


def test_what_is_here_is_known_by_its_ids(friend, library):
    rows = [{"id": 1, "tmdb_id": 991001}, {"id": 2, "tmdb_id": 5}]
    assert FL.already_here("movie", rows) == {1}
    assert FL.already_here("episode", [{"id": 7, "tmdb_id": 991002, "season": 1, "episode": 2},
                                       {"id": 8, "tmdb_id": 991002, "season": 1, "episode": 9}]) == {7}


def test_a_friend_who_shares_no_copies_says_so(friend, library, line):
    from api import friend_copies as A
    A._about.clear()
    _share(copies="off")
    assert _admin("get", f"/api/friend-servers/{friend['id']}/copies").get_json()["copies"] == "off"
    r = _admin("post", f"/api/friend-servers/{friend['id']}/copies", json={"kind": "movie", "id": library["movie"]})
    assert r.status_code == 409 and "doesn't let you copy" in r.get_json()["message"]
    line["down"] = True
    r = _admin("get", f"/api/friend-servers/{friend['id']}/copies?fresh=1")
    assert r.status_code == 502


# ── songs ────────────────────────────────────────────────────────────────

@pytest.fixture
def song(tmp_path):
    f = tmp_path / "song.flac"
    f.write_bytes(BYTES)
    with db()._get_connection() as conn:
        tid = lib2_seed.track(conn, "Mogwai", "Young Team", "Yes! I Am a Long Way from Home", owned=True)
        conn.execute("UPDATE lib2_track_files SET path = ?, size = ?, format = 'flac', bitrate = 900, bit_depth = 16, "
                     "sample_rate = 44100 WHERE track_id = ?", (str(f), len(BYTES), tid))
        conn.commit()
    yield tid
    with db()._get_connection() as conn:
        conn.execute("DELETE FROM lib2_track_files WHERE track_id = ?", (tid,))
        conn.execute("DELETE FROM lib2_tracks WHERE id = ?", (tid,))
        conn.commit()


class Engine:
    def __init__(self):
        self.records = {}
        self.worker = self

    def dispatch(self, *, source_name, target_id, display_name, original_filename, impl_callable, extra_record_fields):
        self.records["d1"] = {"id": "d1", "filename": original_filename, "username": source_name, "state": "Queued",
                              "progress": 0.0, **extra_record_fields}
        self.path = impl_callable("d1", target_id, display_name)
        return "d1"

    def get_record(self, _s, i):
        return self.records.get(i)

    def update_record(self, _s, i, changes):
        self.records[i].update(changes)

    def iter_records_for_source(self, _s):
        return list(self.records.values())


def _plugin():
    from core.download_plugins.friend import FriendDownloadPlugin
    p = FriendDownloadPlugin()
    p.set_engine(Engine())
    return p


def test_a_wished_song_is_found_and_downloaded(friend, song):
    import asyncio

    from core.downloads.track_hint import track_hint_context
    _share(music=True)
    plugin = _plugin()
    assert not plugin.is_configured()
    _search(friend)
    assert plugin.is_configured()
    with track_hint_context({"title": "Yes! I Am A Long Way From Home (Remastered)", "artist": "Mogwai"}):
        tracks, _ = asyncio.run(plugin.search("x"))
    assert [(t.username, t.artist, t.quality, t.bit_depth) for t in tracks] == [("friend", "Mogwai", "flac", 16)]
    with track_hint_context({"title": "Yes! I Am A Long Way From Home", "artist": "Somebody Else"}):
        assert asyncio.run(plugin.search("x"))[0] == []
    assert len(asyncio.run(plugin.search("Mogwai Yes! I Am a Long Way from Home"))[0]) == 1
    assert asyncio.run(plugin.download("friend", tracks[0].filename)) == "d1"
    assert open(plugin._engine.path, "rb").read() == BYTES


def test_a_song_that_needs_a_yes_is_asked_for_once(friend, song):
    import asyncio

    from core.downloads.track_hint import track_hint_context
    _share(music=True, copies="ask")
    _search(friend)
    plugin = _plugin()
    for _ in range(3):
        with track_hint_context({"title": "Yes! I Am a Long Way from Home", "artist": "Mogwai"}):
            assert asyncio.run(plugin.search("x"))[0] == []
    asked = OUT.listing(db())["asked"]
    assert [a["title"] for a in asked] == ["Yes! I Am a Long Way from Home"]
    OUT.decide(db(), [asked[0]["id"]], True)
    IN._check(db(), 10_000_000)
    with track_hint_context({"title": "Yes! I Am a Long Way from Home", "artist": "Mogwai"}):
        assert len(asyncio.run(plugin.search("x"))[0]) == 1


def test_a_song_held_until_tomorrow_keeps_its_yes(friend, song, monkeypatch):
    import asyncio
    _share(music=True)
    monkeypatch.setattr(OUT, "admit", lambda *a, **k: (_ for _ in ()).throw(OUT.Busy("daily_limit", 9000)))
    plugin = _plugin()
    with pytest.raises(RuntimeError, match="limit for today"):
        asyncio.run(plugin.download("friend", f"{friend['id']}:{song}||x"))
    row = IN._rows(db(), "1 = 1")[0]
    assert row["state"] == "ready" and row["next_try"] > 0


def test_a_picked_album_is_filed_under_our_own_sources_names(friend, song, monkeypatch):
    _share(music=True)
    batches = []
    monkeypatch.setattr(FL, "song_batch", lambda tracks, profile: batches.append(tracks) or {"success": True})
    monkeypatch.setattr(FL, "_album_of", lambda rows: {"source": "deezer", "tracks": [
        {"id": "77", "name": "Yes! I Am a Long Way From Home", "track_number": 1, "duration_ms": 0,
         "artists": [{"name": "Mogwai"}]}], "album": {"id": "5", "name": "Young Team", "images": []}})
    monkeypatch.setattr(SHELF, "step", lambda *a, **k: None)
    IN.request(db(), friend["id"], "track", [song], by="Boulder")
    IN.step(db(), now=10_000_000, spawn=lambda *a: None)
    IN.step(db(), now=10_000_000, spawn=lambda *a: None)          # started once
    track = batches[0][0]
    assert len(batches) == 1
    assert (track["id"], track["provider"], track["album"]["name"]) == ("77", "deezer", "Young Team")
    cand = FL.pinned_candidate(track)
    assert cand.filename.startswith(f"{friend['id']}:{song}||") and cand.quality == "flac"
    monkeypatch.setattr(FL, "_album_of", lambda rows: None)
    plain = FL.payloads(IN._rows(db(), "1 = 1"))[0]
    assert plain["name"] == "Yes! I Am a Long Way from Home" and plain["album"]["name"] == "Young Team"


def test_friends_are_the_last_source_unless_placed(monkeypatch):
    from core import download_orchestrator as D
    o = D.DownloadOrchestrator.__new__(D.DownloadOrchestrator)
    o.hybrid_primary, o.hybrid_secondary = "soulseek", "youtube"
    on = {"v": True, "plugin": False}
    o.client = lambda name: type("P", (), {"is_configured": lambda self: on["v" if name == "friend" else name]})()

    def order(mode, listed):
        monkeypatch.setattr(D.config_manager, "get", lambda k, d=None: {
            "download_source.mode": mode, "download_source.hybrid_order": listed}.get(k, d))
        o.refresh_friends()
        return o.mode, o.hybrid_order
    assert order("hybrid", ["tidal", "soulseek"]) == ("hybrid", ["tidal", "soulseek", "friend"])
    assert order("hybrid", ["friend", "tidal"]) == ("hybrid", ["friend", "tidal"])
    assert order("soulseek", ["tidal"]) == ("hybrid", ["soulseek", "friend"])
    assert order("torrent", ["tidal"])[0] == "torrent"
    # plugins come after them
    on["plugin"] = True
    assert order("soulseek", ["tidal"]) == ("hybrid", ["soulseek", "friend", "plugin"])
    on["v"] = on["plugin"] = False
    assert order("soulseek", ["tidal"]) == ("soulseek", ["tidal"])
