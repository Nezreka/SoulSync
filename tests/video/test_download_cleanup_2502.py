"""#2502 (Cleanuparr parity), the rest: the download ignore list and
orphaned downloads.

The ignore list (names, trackers or indexers, categories, hashes) keeps a
release away from the unsafe-file refusal, the slow rule and the stall check;
empty, nothing changes. Orphaned downloads: an entry in a torrent client's
download folder that no torrent there claims, unchanged for N days, not
active and not ignored, is found by a preview that touches nothing and
recycled into that folder's .soulsync_recycle (never deleted), and can be put
back. A client that can't be asked is skipped whole.
"""

from __future__ import annotations

import os
import time

import pytest

from core.video import download_ignore as ign
from core.video import orphan_downloads as orph
from database.video_database import VideoDatabase

DAY = 86400


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


# ── the ignore list ──────────────────────────────────────────────────────────

def test_empty_ignores_nothing(db):
    cfg = ign.load(db)
    assert ign.is_empty(cfg) and ign.matches(cfg, names=("Anything",), trackers=("x",)) is None


def test_each_kind_of_entry_matches(db):
    cfg = ign.save(db, {"names": "SPARKS\n", "trackers": ["privatehd.to"], "categories": "keep-seeding",
                        "hashes": ["ABCDEF"]})
    assert ign.load(db) == cfg
    assert ign.matches(cfg, names=("Movie.2020.1080p-SPARKS",)) == "name: SPARKS"
    assert ign.matches(cfg, trackers=("tracker.privatehd.to",)) == "tracker: privatehd.to"
    assert ign.matches(cfg, category="Keep-Seeding") == "category: keep-seeding"
    assert ign.matches(cfg, info_hash="abcdef") == "hash: ABCDEF"
    assert ign.matches(cfg, names=("Other.Release",), category="movies") is None
    # whole words only: a group name inside another word is not it
    assert ign.matches(cfg, names=("Movie.2020-SPARKSX",)) is None
    assert ign.matches(cfg, trackers=("notprivatehd.to",)) is None


def test_an_ignored_download_is_never_given_up_on(tmp_path, monkeypatch, db):
    import core.video.client_download as cd
    import core.video.download_monitor as dm
    db.set_setting("slow_min_kbps", "100")
    ign.save(db, {"categories": ["keep-seeding"]})
    dl_id = db.add_video_download({"kind": "movie", "title": "Heat", "status": "downloading",
                                   "source": "torrent", "client_ref": "h", "username": "idx",
                                   "filename": "Heat.1995.1080p", "media_id": "9",
                                   "media_source": "tmdb", "target_dir": str(tmp_path)})
    db.update_video_download(dl_id, slow_since=0.0, progress_at="2000-01-01 00:00:00")
    dm._slow_seen.add(dl_id)
    failed = []
    monkeypatch.setattr(dm, "_fail_or_retry", lambda db, dl, why, **kw: failed.append(why))
    monkeypatch.setattr(cd, "process_active_client_download", lambda dl, **kw: {
        "status": "downloading", "progress": 10.0, "speed_bps": 1, "eta_seconds": None,
        "_category": "keep-seeding"})
    monkeypatch.setattr(dm, "_make_organizer", lambda db: None)
    monkeypatch.setattr(dm, "_make_pack_importer", lambda db, org: None)
    dm._tick(db)
    assert failed == []


def test_an_ignored_release_skips_the_unsafe_check(db, monkeypatch):
    import api.video as videoapi
    import core.automation.handlers.video_process_wishlist as vpw
    monkeypatch.setattr(videoapi, "get_video_db", lambda: db)
    ign.save(db, {"names": ["TRUSTED"]})
    assert vpw._ignored({"title": "Film.2020-TRUSTED"}, {}) is True
    assert vpw._ignored({"title": "Film.2020-OTHER"}, {}) is False


# ── orphaned downloads ───────────────────────────────────────────────────────

def _old(path, days):
    t = time.time() - days * DAY
    os.utime(path, (t, t))
    if os.path.isdir(path):
        for root, _d, files in os.walk(path):
            for f in files:
                os.utime(os.path.join(root, f), (t, t))


@pytest.fixture()
def downloads(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    (root / "Claimed.Movie.2020").mkdir()
    (root / "Claimed.Movie.2020" / "a.mkv").write_bytes(b"x" * 10)
    (root / "Gone.Movie.2019").mkdir()
    (root / "Gone.Movie.2019" / "b.mkv").write_bytes(b"x" * 100)
    (root / "loose.old.mkv").write_bytes(b"x" * 50)
    (root / "fresh.leftover.mkv").write_bytes(b"x" * 5)
    (root / "Ignored-SPARKS").mkdir()
    (root / orph.TRASH_DIRNAME).mkdir()
    for name in ("Claimed.Movie.2020", "Gone.Movie.2019", "loose.old.mkv", "Ignored-SPARKS"):
        _old(str(root / name), 30)
    views = [_client("qb", [_torrent("/client/downloads", "Claimed.Movie.2020")])]

    def resolve(path, cid):
        # the client's /client/downloads is our root; anything else is unreachable
        if str(path).startswith("/client/downloads"):
            return str(root) + str(path)[len("/client/downloads"):]
        return "/nowhere" + str(path)
    return root, views, resolve


def _torrent(save, *names, paths=()):
    return {"save_path": save, "names": list(names), "paths": list(paths)}


def _client(cid, torrents, paths=("/client/downloads",)):
    return {"client_id": cid, "name": cid, "inventory": {"paths": list(paths), "torrents": torrents}}


@pytest.fixture(autouse=True)
def _no_other_apps(monkeypatch):
    # the real one reads the live config: no other apps unless a test says so
    monkeypatch.setattr(orph, "_other_app_paths", lambda db: [])


def test_the_preview_lists_only_unclaimed_old_entries_and_touches_nothing(db, downloads):
    root, views, resolve = downloads
    ign.save(db, {"names": ["SPARKS"]})
    out = orph.find(db, older_than_days=14, views=views, resolve=resolve)
    assert [i["name"] for i in out["items"]] == ["Gone.Movie.2019", "loose.old.mkv"]
    assert out["items"][0]["size_bytes"] == 100 and out["folders"] == [str(root)]
    assert sorted(os.listdir(root)) == sorted(["Claimed.Movie.2020", "Gone.Movie.2019", "loose.old.mkv",
                                               "fresh.leftover.mkv", "Ignored-SPARKS", orph.TRASH_DIRNAME])


def test_a_client_that_cant_be_asked_stops_the_whole_pass(db, downloads):
    root, views, resolve = downloads
    out = orph.find(db, views=views + [{"client_id": "tr", "name": "Transmission", "inventory": None}],
                    resolve=resolve)
    assert out["items"] == [] and "Transmission" in out["blocked"]


def test_a_torrent_whose_folder_cant_be_reached_stops_the_whole_pass(db, downloads):
    root, views, resolve = downloads
    views[0]["inventory"]["torrents"].append(_torrent("/mnt/gone", "Gone.Movie.2019"))
    out = orph.find(db, views=views, resolve=resolve)
    assert out["items"] == [] and "/mnt/gone" in out["blocked"]


def test_two_clients_sharing_a_folder_keep_each_others_files(db, downloads):
    root, views, resolve = downloads
    views.append(_client("de", [_torrent("/client/downloads", "Gone.Movie.2019")]))
    names = {i["name"] for i in orph.find(db, views=views, resolve=resolve)["items"]}
    # Gone.Movie.2019 is the other client's; nothing ignored in this test
    assert names == {"loose.old.mkv", "Ignored-SPARKS"}


def test_client_and_app_folders_are_never_taken(db, downloads, monkeypatch):
    root, views, resolve = downloads
    # a category folder under the default save path, and a torrent saved deeper in a folder
    (root / "movies").mkdir()
    (root / "movies" / "x.mkv").write_bytes(b"x")
    (root / "tv").mkdir()
    (root / "tv" / "2024").mkdir()
    (root / "music").mkdir()
    for name in ("movies", "tv", "music"):
        _old(str(root / name), 30)
    views[0]["inventory"]["paths"].append("/client/downloads/movies")
    views[0]["inventory"]["torrents"].append(_torrent("/client/downloads/tv/2024", "Show.S01"))
    monkeypatch.setattr(orph, "_other_app_paths", lambda db: [str(root / "music")])
    names = [i["name"] for i in orph.find(db, views=views, resolve=resolve)["items"]]
    assert not {"movies", "tv", "music"} & set(names)


def test_an_unfinished_file_belongs_to_its_torrent(db, downloads):
    root, views, resolve = downloads
    (root / "Half.Movie.2021.mkv.!qB").write_bytes(b"x")
    (root / "Half.Movie.2021.mkv.part").write_bytes(b"x")
    _old(str(root / "Half.Movie.2021.mkv.!qB"), 30)
    _old(str(root / "Half.Movie.2021.mkv.part"), 30)
    views[0]["inventory"]["torrents"].append(_torrent("/client/downloads", "Half.Movie.2021.mkv"))
    names = [i["name"] for i in orph.find(db, views=views, resolve=resolve)["items"]]
    assert not [n for n in names if n.startswith("Half")]


def test_an_active_download_is_never_taken(db, downloads):
    root, views, resolve = downloads
    # by the path it lands at, or by its release name (its torrent's folder)
    dl = db.add_video_download({"kind": "movie", "title": "Gone", "status": "downloading", "source": "torrent",
                                "client_ref": "g"})
    db.update_video_download(dl, dest_path=str(root / "Gone.Movie.2019" / "b.mkv"))
    names = [i["name"] for i in orph.find(db, views=views, resolve=resolve)["items"]]
    assert "Gone.Movie.2019" not in names
    db.add_video_download({"kind": "movie", "title": "Loose", "status": "downloading", "source": "torrent",
                           "client_ref": "l", "release_title": "loose.old.mkv"})
    names = [i["name"] for i in orph.find(db, views=views, resolve=resolve)["items"]]
    assert "loose.old.mkv" not in names


def test_recycle_moves_only_what_a_fresh_look_finds_and_put_back_returns_it(db, downloads):
    root, views, resolve = downloads
    res = orph.recycle(db, [str(root / "Gone.Movie.2019"), str(root / "Claimed.Movie.2020"),
                            str(root / "fresh.leftover.mkv")], views=views, resolve=resolve)
    assert res["moved"] == 1 and res["size_bytes"] == 100
    assert sorted(res["skipped"]) == sorted([str(root / "Claimed.Movie.2020"), str(root / "fresh.leftover.mkv")])
    assert not (root / "Gone.Movie.2019").exists()
    binned = os.listdir(root / orph.TRASH_DIRNAME)
    assert any(n.endswith("Gone.Movie.2019") for n in binned)
    rec = orph.recycled(db)
    assert len(rec) == 1 and rec[0]["original"] == str(root / "Gone.Movie.2019")
    assert orph.put_back(db, rec[0]["trash_path"])["success"]
    assert (root / "Gone.Movie.2019" / "b.mkv").exists() and orph.recycled(db) == []


def test_the_daily_recycle_purge_empties_the_download_folder_bins(db, downloads, monkeypatch):
    import api.video as videoapi
    from core.automation.handlers import video_purge_recycle
    from core.video import organization
    root, views, resolve = downloads
    orph.recycle(db, [str(root / "Gone.Movie.2019")], views=views, resolve=resolve)
    assert orph.trash_dirs(db) == [str(root / orph.TRASH_DIRNAME)]
    entry = orph.recycled(db)[0]["trash_path"]
    # the bin ages an entry by the stamp in its name
    aged = os.path.join(os.path.dirname(entry), "20000101_000000_Gone.Movie.2019")
    os.rename(entry, aged)
    monkeypatch.setattr(videoapi, "get_video_db", lambda: db)
    monkeypatch.setattr(organization, "load", lambda db: {"recycle_keep_days": 7})
    removed, _freed = video_purge_recycle._default_purge()
    assert removed == 1 and not os.path.exists(aged)
