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

import json

import os
import time

import pytest

from core.video import download_ignore as ign
from core.video import orphan_downloads as orph
from database.video_database import VideoDatabase

DAY = 86400
# the real one, before the autouse stub below swaps it out
_ORIGINAL_APPS = orph._other_app_paths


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


# ── review 4 ─────────────────────────────────────────────────────────────────

def _real_apps(monkeypatch, config):
    from core.settings import config_manager
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: config.get(key, default))
    monkeypatch.setattr(orph, "_other_app_paths", _ORIGINAL_APPS)


def test_a_torrent_saved_straight_into_the_soulseek_folder_offers_nothing(db, downloads, monkeypatch):
    root, views, resolve = downloads
    # the shared default (#857): torrents and soulseek in one folder, set relative
    monkeypatch.chdir(root.parent)
    _real_apps(monkeypatch, {"soulseek.download_path": "./downloads"})
    out = orph.find(db, views=views, resolve=resolve)
    assert out["items"] == [] and out["shared"] == [str(root)]


def test_a_torrent_saved_into_a_library_offers_nothing(db, downloads, monkeypatch):
    root, views, resolve = downloads
    _real_apps(monkeypatch, {})
    db.set_setting("movies_path", str(root))
    out = orph.find(db, views=views, resolve=resolve)
    assert out["items"] == [] and out["shared"] == [str(root)]


def test_every_other_app_folder_is_known(db, monkeypatch, tmp_path):
    _real_apps(monkeypatch, {k: str(tmp_path / k) for k in orph.OTHER_APP_KEYS})
    db.set_setting("import_folder_path", str(tmp_path / "import"))
    got = {p for p, _label in orph._other_app_paths(db)}
    assert {str(tmp_path / k) for k in orph.OTHER_APP_KEYS} | {str(tmp_path / "import")} <= got


def test_the_strict_resolver_never_guesses(monkeypatch, tmp_path):
    import core.downloads.routing as routing
    import core.torrent_clients as tc
    (tmp_path / "movies").mkdir()
    monkeypatch.setattr(routing, "resolve_library_routing", lambda *a, **k: routing.LibraryDownloadRouting(library_key=""))
    monkeypatch.setattr(tc, "get_client_profile", lambda cid=None, **k: {
        "save_path": "/remote/dl", "completed_path": str(tmp_path)})
    strict = routing.resolve_completed_path_strict
    assert strict("/remote/dl/movies", client_id="qb") == str(tmp_path / "movies")
    assert strict("/remote/dl", client_id="qb") == str(tmp_path)
    # the guessing resolver lands these on the completed folder; the strict one doesn't
    assert strict("/remote/dl/tv", client_id="qb") is None
    assert strict("/elsewhere/movies", client_id="qb") is None
    assert routing.resolve_completed_path_for_client("/remote/dl/tv", client_id="qb") == str(tmp_path)


def test_a_category_folder_that_cant_be_seen_stops_the_pass(db, downloads, monkeypatch):
    import core.downloads.routing as routing
    import core.torrent_clients as tc
    root, views, _resolve = downloads
    monkeypatch.setattr(routing, "resolve_library_routing", lambda *a, **k: routing.LibraryDownloadRouting(library_key=""))
    monkeypatch.setattr(tc, "get_client_profile", lambda cid=None, **k: {
        "save_path": "/client/downloads", "completed_path": str(root)})
    views[0]["inventory"]["torrents"].append(_torrent("/client/downloads/tv", "Seeding.Show.S01"))
    # the real (strict) resolver: tv isn't there, so it isn't guessed onto the root
    out = orph.find(db, views=views)
    assert out["items"] == [] and "/client/downloads/tv" in out["blocked"]


def test_a_finished_torrent_missing_from_its_folder_stops_the_pass(db, downloads):
    root, views, resolve = downloads
    t = _torrent("/client/downloads", "Not.Here.2020")
    t["complete"], t["name"] = True, "Not.Here.2020"
    views[0]["inventory"]["torrents"].append(t)
    out = orph.find(db, views=views, resolve=resolve)
    assert out["items"] == [] and "Not.Here.2020" in out["blocked"]


def test_a_download_waiting_for_a_manual_import_is_never_taken(db, downloads):
    root, views, resolve = downloads
    dl = db.add_video_download({"kind": "movie", "title": "Gone", "status": "downloading", "source": "torrent",
                                "client_ref": "g", "release_title": "Gone.Movie.2019"})
    db.update_video_download(dl, status="import_failed")
    names = [i["name"] for i in orph.find(db, views=views, resolve=resolve)["items"]]
    assert "Gone.Movie.2019" not in names


def test_a_client_set_up_but_not_complete_stops_the_pass(monkeypatch):
    import core.torrent_clients as tc

    class Half:
        def is_configured(self):
            return False
    monkeypatch.setattr(tc, "get_adapter_for_client", lambda cid=None: Half())
    views = orph._client_views(lambda: [{"id": "qb", "name": "qBittorrent", "url": "http://qb:8080"},
                                        {"id": "default", "name": "Default", "url": ""}])
    # an address but nothing else stops the pass; the never-set-up default is just skipped
    assert views == [{"client_id": "qb", "name": "qBittorrent", "inventory": None}]


def test_a_torrent_with_no_save_path_stops_the_pass(db, downloads):
    root, views, resolve = downloads
    views[0]["inventory"]["torrents"].append(_torrent("", "Somewhere"))
    out = orph.find(db, views=views, resolve=resolve)
    assert out["items"] == [] and "Somewhere" in out["blocked"]


def test_an_adopted_torrent_keeps_its_files_whoever_removes_it(db, monkeypatch):
    import api.video as videoapi
    import core.torrent_clients as tc
    from core.video import client_grab
    monkeypatch.setattr(videoapi, "_video_db", db)
    seen = []

    class Client:
        def is_configured(self):
            return True

        async def remove(self, ref, delete_files=False):
            seen.append((ref, delete_files))
            return True
    monkeypatch.setattr(tc, "get_adapter_for_client", lambda cid=None: Client())
    client_grab.remember_adopted("theirs")
    client_grab.remove("torrent", "theirs", delete_files=True)
    client_grab.remove("torrent", "ours", delete_files=True)
    assert seen == [("theirs", False), ("ours", True)]


def test_a_path_mapping_is_honoured_exactly(monkeypatch, tmp_path):
    import core.downloads.routing as routing
    import core.torrent_clients as tc
    from core.settings import config_manager
    (tmp_path / "seed" / "movies").mkdir(parents=True)
    (tmp_path / "seed" / "X" / "movies").mkdir(parents=True)  # a loose prefix would land here
    monkeypatch.setattr(routing, "resolve_library_routing", lambda *a, **k: routing.LibraryDownloadRouting(library_key=""))
    monkeypatch.setattr(tc, "get_client_profile", lambda cid=None, **k: {})
    maps = [{"from": "/data/torrents", "to": str(tmp_path / "seed")}]
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: maps if key == "download_source.path_mappings"
                        else default)
    strict = routing.resolve_completed_path_strict
    assert strict("/data/torrents/movies") == str(tmp_path / "seed" / "movies")
    assert strict("/data/torrents/tv") is None          # not there: no guess
    assert strict("/data/torrentsX/movies") is None     # a prefix, not a word


def test_the_blocked_message_says_what_to_set(db, downloads):
    root, views, resolve = downloads
    views[0]["inventory"]["torrents"].append(_torrent("/mnt/gone", "Gone.Movie.2019"))
    assert "remote path mapping" in orph.find(db, views=views, resolve=resolve)["blocked"]


def test_a_torrent_missing_its_files_doesnt_stop_the_pass_and_is_named(db, downloads):
    root, views, resolve = downloads
    t = _torrent("/client/downloads", "Lost.Film.2020")
    t.update(complete=True, missing=True, name="Lost.Film.2020")
    views[0]["inventory"]["torrents"].append(t)
    out = orph.find(db, views=views, resolve=resolve)
    assert out["blocked"] is None and out["missing"] == ["Lost.Film.2020"]


def test_a_shared_folder_says_what_its_shared_with(db, downloads, monkeypatch):
    root, views, resolve = downloads
    monkeypatch.setattr(orph, "_other_app_paths", lambda db: [(str(root), "Soulseek")])
    out = orph.find(db, views=views, resolve=resolve)
    assert out["shared_with"] == {str(root): "Soulseek"}


def test_a_finished_torrent_still_wearing_a_download_suffix_counts(db, downloads):
    root, views, resolve = downloads
    (root / "Seed.Film.2020.mkv.!qB").write_bytes(b"x")
    t = _torrent("/client/downloads", "Seed.Film.2020.mkv")
    t.update(complete=True, name="Seed.Film.2020.mkv")
    views[0]["inventory"]["torrents"].append(t)
    assert orph.find(db, views=views, resolve=resolve)["blocked"] is None
