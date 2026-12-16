"""Two libraries, for real (#1199, docs/library-v2-dir-ownership.md §6).

Until these existed no test created a second directory, so the suite could not
see the state the feature is about. Every test here runs against a real
MusicDatabase with a shared folder and an own folder for "Kim", and asks the
production code -- not a fake of it -- whose file is whose, what each library
lists, where a download lands and what a job touches.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from core import library_scope
from core.library2 import library_roots
from database.music_database import MusicDatabase
from tests.support.catalogue_seed import seed_album, seed_artist, seed_track


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """A database with the shared folder and Kim's own folder configured."""
    shared = tmp_path / "Transfer"
    kim_root = tmp_path / "libraries" / "kim"
    shared.mkdir()
    kim_root.mkdir(parents=True)
    db = MusicDatabase(str(tmp_path / "music.db"))
    kim = db.create_profile("Kim")
    sam = db.create_profile("Sam")
    assert db.set_profile_library(kim, "own", str(kim_root))

    import database.music_database as md
    import core.imports.paths as paths
    monkeypatch.setattr(md, "get_database", lambda: db)
    monkeypatch.setattr(library_scope, "own_library_supported", lambda: True)
    cfg = SimpleNamespace(get=lambda key, default=None: str(shared)
                          if key == "soulseek.transfer_path" else default,
                          get_active_media_server=lambda: "plex")
    monkeypatch.setattr(paths, "_get_config_manager", lambda: cfg)
    library_scope.invalidate_library_scope_cache()
    library_roots.sync_library_roots(db)
    yield SimpleNamespace(db=db, kim=kim, sam=sam, shared=str(shared), kim_root=str(kim_root))
    library_scope.invalidate_library_scope_cache()


def _album_with_file(db, *, artist, album, title, path, key):
    with db._get_connection() as conn:
        artist_id = seed_artist(conn, server_id=f"ar-{artist}", name=artist, server_source="soulsync")
        album_id = seed_album(conn, server_id=f"al-{key}", title=album,
                              artist_id=artist_id, server_source="soulsync")
        track_id = seed_track(conn, server_id=f"t-{key}", title=title, album_id=album_id,
                              artist_id=artist_id, server_source="soulsync", file_path=path)
        conn.commit()
    return artist_id, album_id, track_id


def _owner_of(db, path):
    with db._get_connection() as conn:
        return conn.execute("SELECT owner_profile_id FROM lib2_track_files WHERE path=?",
                            (path,)).fetchone()[0]


# ── owning by path (E-15) ────────────────────────────────────────────────────

class TestOwningByPath:
    def test_a_file_in_kims_folder_is_kims(self, lib):
        path = os.path.join(lib.kim_root, "A", "B", "01.flac")
        _album_with_file(lib.db, artist="A", album="B", title="One", path=path, key="k1")
        assert _owner_of(lib.db, path) == lib.kim

    def test_a_file_in_the_shared_folder_is_nobodys(self, lib):
        path = os.path.join(lib.shared, "A", "B", "01.flac")
        _album_with_file(lib.db, artist="A", album="B", title="One", path=path, key="s1")
        with lib.db._get_connection() as conn:
            conn.execute("UPDATE lib2_track_files SET owner_profile_id=? WHERE path=?",
                         (lib.kim, path))
            # a stamp that contradicts the folder does not survive a move
            conn.execute("UPDATE lib2_track_files SET path=? WHERE path=?",
                         (path.replace("01.flac", "01 - One.flac"), path))
            conn.commit()
        assert _owner_of(lib.db, path.replace("01.flac", "01 - One.flac")) is None

    def test_an_own_folder_inside_the_shared_one_wins_its_files(self, lib, tmp_path):
        nested = os.path.join(lib.shared, "kim")
        os.makedirs(nested)
        assert lib.db.set_profile_library(lib.kim, "own", nested)
        library_scope.invalidate_library_scope_cache()
        library_roots.sync_library_roots(lib.db)
        path = os.path.join(nested, "A", "B", "01.flac")
        _album_with_file(lib.db, artist="A", album="B", title="One", path=path, key="n1")
        assert _owner_of(lib.db, path) == lib.kim

    def test_a_sibling_folder_with_the_same_prefix_is_not_kims(self, lib):
        path = lib.kim_root + "berly/A/B/01.flac"
        _album_with_file(lib.db, artist="A", album="B", title="One", path=path, key="kb")
        assert _owner_of(lib.db, path) is None

    def test_a_move_between_libraries_changes_hands(self, lib):
        shared_path = os.path.join(lib.shared, "A", "B", "01.flac")
        _album_with_file(lib.db, artist="A", album="B", title="One", path=shared_path, key="m1")
        kim_path = os.path.join(lib.kim_root, "A", "B", "01.flac")
        with lib.db._get_connection() as conn:
            conn.execute("UPDATE lib2_track_files SET path=? WHERE path=?", (kim_path, shared_path))
            conn.commit()
        assert _owner_of(lib.db, kim_path) == lib.kim

    def test_a_path_under_no_folder_keeps_its_writers_stamp(self, lib):
        path = "/media-server/view/A/B/01.flac"
        _, _, track_id = _album_with_file(lib.db, artist="A", album="B", title="One",
                                          path=path, key="x1")
        with lib.db._get_connection() as conn:
            conn.execute("UPDATE lib2_track_files SET owner_profile_id=? WHERE track_id=?",
                         (lib.kim, track_id))
            conn.commit()
        assert _owner_of(lib.db, path) == lib.kim

    def test_switching_kim_back_to_shared_hands_her_files_to_the_house(self, lib):
        path = os.path.join(lib.kim_root, "A", "B", "01.flac")
        _album_with_file(lib.db, artist="A", album="B", title="One", path=path, key="r1")
        assert lib.db.set_profile_library(lib.kim, "shared", None)
        library_scope.invalidate_library_scope_cache()
        library_roots.sync_library_roots(lib.db)
        assert _owner_of(lib.db, path) is None

    def test_an_unchanged_configuration_rewrites_nothing(self, lib):
        assert library_roots.sync_library_roots(lib.db) == 0


# ── what each library lists (E-03) ───────────────────────────────────────────

class TestWhatEachLibraryLists:
    @pytest.fixture
    def two(self, lib):
        _album_with_file(lib.db, artist="Shared Band", album="House", title="S",
                         path=os.path.join(lib.shared, "Shared Band", "House", "01.flac"), key="h")
        _album_with_file(lib.db, artist="Kims Band", album="Mine", title="K",
                         path=os.path.join(lib.kim_root, "Kims Band", "Mine", "01.flac"), key="k")
        return lib

    def _names(self, db, scope):
        from core.library2.queries import list_artists
        with library_scope.library_scope(scope):
            with db._get_connection() as conn:
                artists, _ = list_artists(conn, limit=50, include_size=False)
        return {a["name"] for a in artists}

    def test_kim_sees_her_library_only(self, two):
        assert self._names(two.db, two.kim) == {"Kims Band"}

    def test_the_shared_library_does_not_list_kims(self, two):
        assert self._names(two.db, "shared") == {"Shared Band"}

    def test_all_libraries_lists_both(self, two):
        assert self._names(two.db, None) == {"Shared Band", "Kims Band"}

    def test_an_artist_kim_wants_but_does_not_have_is_in_her_library(self, two):
        from core.library2.monitor_rules import PROVENANCE_USER, record_rule
        with two.db._get_connection() as conn:
            wanted = seed_artist(conn, server_id="ar-wanted", name="Wanted Band",
                                 server_source="soulsync")
            record_rule(conn, "artist", wanted, True, PROVENANCE_USER, profile_id=two.kim)
            conn.commit()
        assert "Wanted Band" in self._names(two.db, two.kim)

    def test_an_artist_kim_wants_one_track_of_is_in_her_library(self, two):
        from core.library2.monitor_rules import PROVENANCE_USER, record_rule
        with two.db._get_connection() as conn:
            artist = seed_artist(conn, server_id="ar-one", name="One Track Band",
                                 server_source="soulsync")
            album = seed_album(conn, server_id="al-one", title="Single",
                               artist_id=artist, server_source="soulsync")
            seed_track(conn, server_id="t-filler", title="Filler", album_id=album,
                       artist_id=artist, server_source="soulsync")
            wanted = seed_track(conn, server_id="t-one", title="The One", album_id=album,
                                artist_id=artist, server_source="soulsync")
            record_rule(conn, "track", wanted, True, PROVENANCE_USER, profile_id=two.kim)
            conn.commit()
        assert "One Track Band" in self._names(two.db, two.kim)

    def test_kims_monitoring_is_not_the_houses(self, two):
        """The global monitored column is the shared library's intent; Kim's
        rule shows in her library and nowhere else."""
        from core.library2.monitor_rules import PROVENANCE_USER, record_rule
        from core.library2.queries import list_artists
        with two.db._get_connection() as conn:
            kims = conn.execute("SELECT id FROM lib2_artists WHERE name='Kims Band'").fetchone()[0]
            record_rule(conn, "artist", kims, True, PROVENANCE_USER, profile_id=two.kim)
            conn.commit()
            with library_scope.library_scope(two.kim):
                mine, _ = list_artists(conn, monitored="monitored", include_size=False)
            with library_scope.library_scope("shared"):
                house, _ = list_artists(conn, monitored="monitored", include_size=False)
        assert [a["name"] for a in mine] == ["Kims Band"]
        assert house == []


class TestDoWeHaveIt:
    """The matchers every "already have this" answer ends in (download
    analysis, wishlist cleanup, watchlist scan) ask the caller's library."""

    @pytest.fixture
    def two(self, lib):
        _album_with_file(lib.db, artist="House Band", album="House", title="Admin Song",
                         path=os.path.join(lib.shared, "House Band", "House", "01.flac"),
                         key="h")
        _album_with_file(lib.db, artist="Kims Band", album="Mine", title="Kim Song",
                         path=os.path.join(lib.kim_root, "Kims Band", "Mine", "01.flac"),
                         key="k")
        return lib

    @pytest.mark.parametrize("scope, title, artist, has", [
        ("kim", "Admin Song", "House Band", False),
        ("kim", "Kim Song", "Kims Band", True),
        ("shared", "Kim Song", "Kims Band", False),
        ("shared", "Admin Song", "House Band", True),
        (None, "Kim Song", "Kims Band", True),
    ])
    def test_a_track(self, two, scope, title, artist, has):
        with library_scope.library_scope(two.kim if scope == "kim" else scope):
            track, _conf = two.db.check_track_exists(title, artist, confidence_threshold=0.7)
        assert (track is not None) is has

    def test_a_source_artist_opens_in_the_library_only_when_it_is_there(self, two):
        from core.artist_source_lookup import find_library_artist_for_source
        with two.db._get_connection() as conn:
            conn.execute("UPDATE lib2_artists SET spotify_id='sp-house' WHERE name='House Band'")
            conn.execute("UPDATE lib2_artists SET spotify_id='sp-kim' WHERE name='Kims Band'")
            conn.commit()
        with library_scope.library_scope(two.kim):
            assert find_library_artist_for_source(two.db, "spotify", "sp-house") is None
            assert find_library_artist_for_source(two.db, "spotify", "sp-kim") is not None

    def test_a_streamed_answer_keeps_the_library_it_was_asked_in(self, two):
        """SSE/NDJSON bodies run after the request is gone; the completion
        badges of Kim's artist page must still be Kim's."""
        def body():
            yield library_scope.current_library_scope()
        with library_scope.library_scope(two.kim):
            stream = library_scope.scoped_stream(body())
        assert list(stream) == [two.kim]

    def test_an_album_and_its_tracks(self, two):
        with library_scope.library_scope(two.kim):
            album, _conf = two.db.check_album_exists("House", "House Band")
            assert album is None
            album, _conf = two.db.check_album_exists("Mine", "Kims Band")
            assert album is not None
            [track] = two.db.get_tracks_by_album(album.id)
            assert track.file_path.startswith(two.kim_root)


class TestRemovalDetection:
    """A full refresh of the shared server detaches what that server lost --
    and nothing another library holds (#1199)."""

    def _mapped(self, lib, artist, album, key, root, library=""):
        """Seed a row the way a scan of that server library maps it."""
        artist_id, album_id, _ = _album_with_file(
            lib.db, artist=artist, album=album, title="T",
            path=os.path.join(root, artist, album, "01.flac"), key=key)
        with lib.db._get_connection() as conn:
            conn.executemany(
                "INSERT INTO lib2_media_server_mappings(entity_type, entity_id, server_source,"
                " server_library_id, server_id) VALUES(?,?,?,?,?)",
                [("artist", artist_id, "plex", library, f"ar-{key}"),
                 ("album", album_id, "plex", library, f"al-{key}")])
            conn.commit()

    def test_an_own_library_scan_maps_beside_the_shared_one(self, lib):
        from core.library2.media_server_sync import upsert_artist
        self._mapped(lib, "Both Band", "Both", "b", lib.shared)
        with lib.db._get_connection() as conn:
            # A scan only stamps an artist its own library holds a file of
            # (it never creates one): Kim has her copy of the track too.
            conn.execute(
                "INSERT INTO lib2_track_files(track_id, path, is_primary, file_state, owner_profile_id)"
                " SELECT track_id, ?, 0, 'active', ? FROM lib2_track_files LIMIT 1",
                (os.path.join(lib.kim_root, "Both Band", "Both", "01.flac"), lib.kim))
            with library_scope.library_scope(lib.kim):
                upsert_artist(conn.cursor(), server_source="plex", server_id="ar-kims-copy",
                              name="Both Band")
            conn.commit()
            ids = dict(conn.execute(
                "SELECT server_library_id, server_id FROM lib2_media_server_mappings"
                " WHERE entity_type='artist'").fetchall())
        assert ids == {"": "ar-b", f"own:{lib.kim}": "ar-kims-copy"}

    def test_the_shared_refresh_sees_only_the_shared_librarys_ids(self, lib):
        self._mapped(lib, "House Band", "House", "h", lib.shared)
        self._mapped(lib, "Kims Band", "Mine", "k", lib.kim_root, library=f"own:{lib.kim}")
        assert lib.db.get_all_artist_ids_for_server("plex") == {"ar-h"}
        assert lib.db.get_all_album_ids_for_server("plex") == {"al-h"}
        assert lib.db.get_all_artist_ids_for_server("plex", owner_profile_id=lib.kim) == {"ar-k"}

    def _both(self, lib):
        """One release both libraries hold, mapped by both scans; the
        compatibility columns hold whichever scan wrote last (Kim's)."""
        kim_lib = f"own:{lib.kim}"
        with lib.db._get_connection() as conn:
            a = seed_artist(conn, server_id="ar-x", name="Both Band", server_source="soulsync")
            al = seed_album(conn, server_id="al-x", title="Same", artist_id=a,
                            server_source="soulsync")
            t = seed_track(conn, server_id="t-x", title="S", album_id=al, artist_id=a,
                           server_source="soulsync",
                           file_path=os.path.join(lib.shared, "Both", "Same", "01.flac"))
            conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary, file_state)"
                         " VALUES(?,?,0,'active')",
                         (t, os.path.join(lib.kim_root, "Both", "Same", "01.flac")))
            conn.executemany(
                "INSERT INTO lib2_media_server_mappings(entity_type, entity_id, server_source,"
                " server_library_id, server_id) VALUES(?,?, 'plex', ?, ?)",
                [("artist", a, "", "ar-s"), ("album", al, "", "al-s"), ("track", t, "", "tr-s"),
                 ("artist", a, kim_lib, "ar-k"), ("album", al, kim_lib, "al-k"),
                 ("track", t, kim_lib, "tr-k")])
            conn.execute("UPDATE lib2_artists SET server_source='plex', server_id='ar-k' WHERE id=?", (a,))
            conn.execute("UPDATE lib2_albums SET server_source='plex', server_id='al-k' WHERE id=?", (al,))
            conn.execute("UPDATE lib2_tracks SET server_source='plex', server_id='tr-k' WHERE id=?", (t,))
            conn.execute("UPDATE lib2_track_files SET server_source='plex'")
            conn.commit()

    def _left(self, lib):
        with lib.db._get_connection() as conn:
            maps = {tuple(r) for r in conn.execute(
                "SELECT entity_type, server_library_id, server_id FROM lib2_media_server_mappings")}
            files = {r[0].startswith(lib.kim_root): r[1] for r in conn.execute(
                "SELECT path, server_source FROM lib2_track_files")}
        return maps, files

    def test_the_shared_id_sets_ignore_the_compatibility_columns(self, lib):
        self._both(lib)
        assert lib.db.get_all_artist_ids_for_server("plex") == {"ar-s"}
        assert lib.db.get_all_album_ids_for_server("plex") == {"al-s"}
        assert lib.db.get_all_track_ids_for_server("plex") == {"tr-s"}
        assert lib.db.get_all_track_ids_for_server("plex", owner_profile_id=lib.kim) == {"tr-k"}

    def test_the_house_losing_a_release_leaves_kims_copy_mapped(self, lib):
        self._both(lib)
        lib.db.delete_removed_content(set(), {"al-s"}, "plex", owner_profile_id=None)
        maps, files = self._left(lib)
        assert ("album", f"own:{lib.kim}", "al-k") in maps
        assert ("track", f"own:{lib.kim}", "tr-k") in maps
        assert ("album", "", "al-s") not in maps
        assert files == {False: None, True: "plex"}  # only the house's file let go

    def test_a_stale_track_in_kims_scan_leaves_the_houses_mapping(self, lib):
        self._both(lib)
        lib.db.delete_stale_tracks({"tr-k"}, "plex", owner_profile_id=lib.kim)
        maps, _files = self._left(lib)
        assert ("track", "", "tr-s") in maps
        assert ("track", f"own:{lib.kim}", "tr-k") not in maps

    def test_an_album_still_on_the_server_survives_its_old_artist(self, lib):
        self._mapped(lib, "Old Name", "Kept", "o", lib.shared)
        lib.db.delete_removed_content({"ar-o"}, set(), "plex", owner_profile_id=None,
                                      keep_album_ids={"al-o"})
        maps, _files = self._left(lib)
        assert ("album", "", "al-o") in maps
        assert ("artist", "", "ar-o") not in maps

    def test_removed_content_is_detached_on_a_real_database(self, lib):
        self._mapped(lib, "House Band", "House", "h", lib.shared)
        result = lib.db.delete_removed_content({"ar-h"}, set(), "plex", owner_profile_id=None)
        assert result["artists_removed"] == 1
        with lib.db._get_connection() as conn:
            left = conn.execute("SELECT COUNT(*) FROM lib2_media_server_mappings"
                                " WHERE entity_type='artist' AND server_id='ar-h'").fetchone()[0]
        assert left == 0


class TestUpgradingAnInstall:
    """The legacy import on an install that already had own libraries
    (upstream 3.4.4): Kim's files become Kim's intent, not the house's."""

    def test_import_monitoring_is_derived_per_library(self, lib):
        from core.library2.importer import reconcile_import_monitoring
        _, _, kims = _album_with_file(lib.db, artist="Kims Band", album="Mine", title="K",
                                      path=os.path.join(lib.kim_root, "Kims Band", "Mine", "01.flac"),
                                      key="k")
        _, _, house = _album_with_file(lib.db, artist="House Band", album="House", title="S",
                                       path=os.path.join(lib.shared, "House Band", "House", "01.flac"),
                                       key="h")
        with lib.db._get_connection() as conn:
            conn.execute("UPDATE lib2_tracks SET monitored=0")
            reconcile_import_monitoring(conn.cursor(), profile_id=1)
            reconcile_import_monitoring(conn.cursor(), profile_id=lib.kim)
            conn.commit()
            rules = {(r[0], r[1]): r[2] for r in conn.execute(
                "SELECT entity_id, profile_id, provenance FROM lib2_monitor_rules"
                " WHERE entity_type='track'")}
            flags = dict(conn.execute("SELECT id, monitored FROM lib2_tracks").fetchall())
        assert rules.get((house, 1)) == "file_import"
        assert (kims, 1) not in rules            # the house does not want Kim's copy
        assert rules.get((kims, lib.kim)) == "file_import"
        assert flags[house] == 1 and flags[kims] == 0   # global flag = shared library


# ── where a download lands (E-04) ────────────────────────────────────────────

class TestWhereADownloadLands:
    def test_a_batch_kim_starts_fills_her_library(self, lib):
        from core.runtime_state import _BatchRegistry
        batches = _BatchRegistry()
        batches["b"] = {"profile_id": lib.kim}
        assert batches["b"]["library_owner_id"] == lib.kim
        assert library_scope.batch_scope(batches["b"]) == lib.kim

    def test_a_shared_profiles_batch_fills_the_shared_library(self, lib):
        from core.runtime_state import _BatchRegistry
        batches = _BatchRegistry()
        batches["b"] = {"profile_id": lib.sam}
        assert "library_owner_id" in batches["b"]
        assert batches["b"]["library_owner_id"] is None

    def test_a_decided_shared_library_is_not_overruled_by_the_profile(self, lib, monkeypatch):
        import core.imports.paths as paths
        from core import runtime_state
        monkeypatch.setitem(runtime_state.download_batches, "decided",
                            {"profile_id": lib.kim, "library_owner_id": None})
        ctx = {"batch_id": "decided", "profile_id": lib.kim}
        assert paths.import_owner_id(ctx) is None
        assert paths.transfer_root_for_context(ctx) == lib.shared

    def test_the_file_goes_into_kims_folder(self, lib, monkeypatch):
        import core.imports.paths as paths
        ctx = {"library_owner_id": lib.kim}
        assert paths.transfer_root_for_context(ctx) == lib.kim_root

    def test_a_pinned_batch_that_names_no_library_gets_the_one_selected(self, lib):
        """Enriched search and "tag it yourself" create pinned batches without
        naming a library; they must not be filed as shared on purpose."""
        from core.downloads.pinned_batch import PinnedFile, create_pinned_batch
        from core.runtime_state import download_batches, download_tasks
        pinned = [PinnedFile(candidate={"username": "u", "filename": "f.flac"},
                             track_info={"name": "One"})]
        with library_scope.library_scope(lib.kim):
            batch_id, task_ids = create_pinned_batch(pinned, name="x", profile_id=1)
        try:
            assert download_batches[batch_id]["library_owner_id"] == lib.kim
        finally:
            download_batches.pop(batch_id, None)
            for task_id in task_ids:
                download_tasks.pop(task_id, None)

    def test_a_server_without_own_libraries_says_where_kims_downloads_go(self, lib, monkeypatch):
        import core.imports.paths as paths
        monkeypatch.setattr(library_scope, "own_library_supported", lambda: False)
        library_scope.invalidate_library_scope_cache()
        paths.reset_own_library_fallback_notifications()
        assert paths.transfer_root_for_context({"profile_id": lib.kim}) == lib.shared
        assert lib.kim in paths._notified_own_lib_fallback

    def test_a_scope_set_for_a_unit_of_work_decides_a_new_file(self, lib):
        with library_scope.library_scope(lib.kim):
            assert library_scope.owner_for_new_file(None) == lib.kim
        with library_scope.library_scope("shared"):
            assert library_scope.owner_for_new_file(lib.kim) is None


# ── wishlist and duplicate downloads ─────────────────────────────────────────

class TestNothingCrossesLibraries:
    def test_the_same_track_is_wanted_once_per_library(self, lib):
        from core.wishlist.processing import _tag_wishlist_owner
        from core.wishlist.selection import sanitize_and_dedupe_wishlist_tracks
        kims = [{"id": "sp1", "name": "Song", "artists": ["A"]}]
        sams = [{"id": "sp1", "name": "Song", "artists": ["A"]}]
        admins = [{"id": "sp1", "name": "Song", "artists": ["A"]}]
        _tag_wishlist_owner(kims, lib.kim)
        _tag_wishlist_owner(sams, lib.sam)
        _tag_wishlist_owner(admins, 1)
        tracks, dupes = sanitize_and_dedupe_wishlist_tracks(kims + sams + admins)
        # Sam and the admin share one library: one download. Kim gets her own.
        assert dupes == 1
        assert sorted(t["_wishlist_library"] or 0 for t in tracks) == [0, lib.kim]

    def test_a_sibling_batch_for_another_library_does_not_stand_a_task_down(self, lib, monkeypatch):
        from core.downloads import task_worker
        batches = {"mine": {"library_owner_id": lib.kim}, "theirs": {"library_owner_id": None}}
        tasks = {
            "t-mine": {"batch_id": "mine", "track_info": {"name": "Song", "artists": [{"name": "A"}]}},
            "t-theirs": {"batch_id": "theirs", "status": "completed", "file_path": "/x.flac",
                         "track_info": {"name": "Song", "artists": [{"name": "A"}]}},
        }
        monkeypatch.setattr(task_worker, "download_batches", batches)
        monkeypatch.setattr(task_worker, "download_tasks", tasks)
        assert task_worker._find_owning_sibling("t-mine", None) == (None, None)
        batches["theirs"]["library_owner_id"] = lib.kim
        assert task_worker._find_owning_sibling("t-mine", None)[0] == "t-theirs"


# ── jobs work in one library (E-14) ──────────────────────────────────────────

class TestJobsWorkInOneLibrary:
    @pytest.fixture
    def two(self, lib):
        """ONE album with a copy in each library -- the case a job must not mix up."""
        artist_id, album_id, _ = _album_with_file(
            lib.db, artist="A", album="B", title="S",
            path=os.path.join(lib.shared, "A", "B", "01.flac"), key="js")
        with lib.db._get_connection() as conn:
            seed_track(conn, server_id="t-jk", title="K", album_id=album_id,
                       artist_id=artist_id, server_source="soulsync",
                       file_path=os.path.join(lib.kim_root, "A", "B", "01.flac"))
            conn.commit()
        return lib

    def _subject_paths(self, db, scope):
        from core.library2.maintenance_subjects import active_file_subjects
        with library_scope.library_scope(scope):
            return {os.path.dirname(os.path.dirname(os.path.dirname(s["path"])))
                    for s in active_file_subjects(db, None)}

    def test_a_run_started_in_kims_library_walks_her_files(self, two):
        assert self._subject_paths(two.db, two.kim) == {two.kim_root}

    def test_a_scheduled_run_walks_every_library(self, two):
        assert self._subject_paths(two.db, None) == {two.kim_root, two.shared}

    def test_findings_follow_the_folder_of_their_file(self, two):
        from core.repair_worker import _findings_library_clause
        with two.db._get_connection() as conn:
            conn.executemany(
                "INSERT INTO repair_findings (job_id, finding_type, severity, status, "
                " entity_type, entity_id, file_path, title, description) "
                "VALUES ('j', 't', 'info', 'pending', 'track', '1', ?, ?, '')",
                [(os.path.join(two.kim_root, "x.flac"), "kim"),
                 (os.path.join(two.shared, "x.flac"), "shared"),
                 (None, "no file")])
            conn.commit()
            for scope, expected in ((two.kim, {"kim"}), ("shared", {"shared", "no file"})):
                with library_scope.library_scope(scope):
                    clause = _findings_library_clause()
                titles = {r[0] for r in conn.execute(
                    f"SELECT title FROM repair_findings WHERE {clause}")}
                assert titles == expected

    def test_an_album_finding_with_no_file_shows_where_its_album_lives(self, lib):
        """completeness, tag consistency, genres and discography findings name
        an album or artist, not a file. they counted as the shared library's,
        so kim never saw a finding about her own album."""
        from core.repair_worker import _findings_library_clause
        k_artist, k_album, k_track = _album_with_file(
            lib.db, artist="Kims Band", album="Mine", title="K",
            path=os.path.join(lib.kim_root, "Kims Band", "Mine", "01.flac"), key="k")
        s_artist, s_album, _ = _album_with_file(
            lib.db, artist="House Band", album="House", title="H",
            path=os.path.join(lib.shared, "House Band", "House", "01.flac"), key="h")
        with lib.db._get_connection() as conn:
            empty = seed_album(conn, server_id="al-empty", title="Wanted",
                               artist_id=s_artist, server_source="soulsync")
            conn.executemany(
                "INSERT INTO repair_findings (job_id, finding_type, severity, status, "
                " entity_type, entity_id, file_path, title, description) "
                "VALUES ('j', 't', 'info', 'pending', ?, ?, NULL, ?, '')",
                [("album", f"lib2:{k_album}", "kim album"),
                 ("artist", f"lib2:{k_artist}", "kim artist"),
                 ("track", f"lib2:{k_track}", "kim track"),
                 ("album", f"lib2:{s_album}", "house album"),
                 ("album", f"lib2:{empty}", "nobody's yet")])
            conn.commit()
            for scope, expected in (
                    (lib.kim, {"kim album", "kim artist", "kim track", "nobody's yet"}),
                    ("shared", {"house album", "nobody's yet"})):
                with library_scope.library_scope(scope):
                    clause = _findings_library_clause()
                titles = {r[0] for r in conn.execute(
                    f"SELECT title FROM repair_findings WHERE {clause}")}
                assert titles == expected

    def test_the_findings_badges_count_the_library_on_screen(self, two):
        from core.repair_worker import RepairWorker
        with two.db._get_connection() as conn:
            conn.executemany(
                "INSERT INTO repair_findings (job_id, finding_type, severity, status, "
                " entity_type, entity_id, file_path, title, description) "
                "VALUES ('j', 't', 'info', 'pending', 'track', '1', ?, ?, '')",
                [(os.path.join(two.kim_root, "x.flac"), "kim"),
                 (os.path.join(two.shared, "x.flac"), "shared")])
            conn.commit()
        worker = RepairWorker.__new__(RepairWorker)
        worker.db = two.db
        worker._jobs = {}
        worker._ensure_jobs_loaded = lambda: None
        for scope, pending in ((two.kim, 1), ("shared", 1), (None, 2)):
            with library_scope.library_scope(scope):
                counts = worker.get_findings_counts()
            assert counts["pending"] == pending
            assert counts["by_job"]["j"]["total"] == pending

    def _group_worker(self, two):
        from core.repair_worker import RepairWorker
        with two.db._get_connection() as conn:
            conn.executemany(
                "INSERT INTO repair_findings (job_id, finding_type, severity, status, "
                " entity_type, entity_id, file_path, title, description) "
                "VALUES ('j', 'library_retag', 'info', ?, 'track', '1', ?, ?, '')",
                [("pending", os.path.join(two.kim_root, "x.flac"), "kim"),
                 ("pending", os.path.join(two.shared, "x.flac"), "shared"),
                 ("pending", os.path.join(two.shared, "y.flac"), "shared"),
                 ("dismissed", os.path.join(two.kim_root, "d.flac"), "kim"),
                 ("dismissed", os.path.join(two.shared, "d.flac"), "shared")])
            conn.commit()
        worker = RepairWorker.__new__(RepairWorker)
        worker.db = two.db
        return worker

    def _statuses(self, two):
        with two.db._get_connection() as conn:
            return sorted(tuple(r) for r in conn.execute(
                "SELECT title, status FROM repair_findings"))

    def test_the_inbox_group_counts_the_library_on_screen(self, two):
        """review 5 W3-TT-1: the group row's "Fix all (N)" counted every library"""
        worker = self._group_worker(two)
        for scope, pending, dismissed in ((two.kim, 1, 1), ("shared", 2, 1), (None, 3, 2)):
            with library_scope.library_scope(scope):
                group = {g["finding_type"]: g for g in worker.get_finding_groups()}
            assert group["library_retag"]["pending"] == pending
            assert group["library_retag"]["dismissed"] == dismissed

    def test_dismiss_all_stays_in_the_library_on_screen(self, two):
        """review 5 W3-TT-1: dismissing a type in kim's library silenced the
        shared library's findings of that type too"""
        worker = self._group_worker(two)
        with library_scope.library_scope(two.kim):
            assert worker.dismiss_findings_by_type("library_retag") == 1
        assert ("shared", "pending") in self._statuses(two)
        assert ("kim", "pending") not in self._statuses(two)

    def test_reopen_all_stays_in_the_library_on_screen(self, two):
        """review 5 W3-TT-1: reopen all brought back every library's dismissed rows"""
        worker = self._group_worker(two)
        with library_scope.library_scope(two.kim):
            assert worker.reopen_findings_bulk(finding_type="library_retag") == 1
        assert ("shared", "dismissed") in self._statuses(two)
        assert ("kim", "dismissed") not in self._statuses(two)

    def test_a_reorganize_queued_for_all_libraries_runs_in_each_folder(self, two):
        from core.reorganize_runner import _libraries_for
        with two.db._get_connection() as conn:
            album_id = conn.execute("SELECT id FROM lib2_albums WHERE title='B'").fetchone()[0]
        item = SimpleNamespace(album_id=album_id, library=None)
        assert _libraries_for(two.db, item) == [("shared", two.shared), (two.kim, two.kim_root)]
        item.library = two.kim
        assert _libraries_for(two.db, item) == [(two.kim, two.kim_root)]

    @pytest.mark.parametrize("scope_name, kim_primary", [
        ("kim", False), ("shared", True)])
    def test_a_reorganize_plans_the_copy_of_the_library_it_runs_in(self, lib, scope_name,
                                                                   kim_primary):
        """Whichever copy is primary, a pass for one library moves that
        library's file into that library's folder -- never the other copy."""
        from core.imports.paths import transfer_root_for_context
        from core.library2.reorganize_plan import plan_album_reorganize
        shared_path = os.path.join(lib.shared, "A", "B", "01.flac")
        kim_path = os.path.join(lib.kim_root, "A", "B", "01.flac")
        _, album_id, track_id = _album_with_file(lib.db, artist="A", album="B", title="S",
                                                 path=shared_path, key="x")
        with lib.db._get_connection() as conn:
            # the planner refuses a track without a number rather than guess one
            conn.execute("UPDATE lib2_tracks SET track_number=1 WHERE id=?", (track_id,))
            conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary, file_state)"
                         " VALUES(?,?,0,'active')", (track_id, kim_path))
            conn.execute("UPDATE lib2_track_files SET is_primary = (path = ?) WHERE track_id=?",
                         (kim_path if kim_primary else shared_path, track_id))
            conn.commit()

        def build(context, *_a, **_k):
            return os.path.join(transfer_root_for_context(context), "X", "Y", "01.flac"), True

        scope, root, mine = ((lib.kim, lib.kim_root, kim_path) if scope_name == "kim"
                             else ("shared", lib.shared, shared_path))
        with library_scope.library_scope(scope):
            with lib.db._get_connection() as conn:
                plan = plan_album_reorganize(conn, album_id, build_final_path_fn=build,
                                             transfer_dir=root,
                                             resolve_file_path_fn=lambda p: p)
        item = plan["tracks"][0]
        assert item["current_path_abs"] == mine
        assert item["new_path_abs"].startswith(root)

    def test_a_retag_writes_the_file_of_the_library_it_runs_in(self, two):
        from core.library2.retag import _track_rows
        with two.db._get_connection() as conn:
            ids = [r[0] for r in conn.execute("SELECT id FROM lib2_tracks")]
            with library_scope.library_scope(two.kim):
                paths = {r["file_path"] for r in _track_rows(conn, ids) if r["file_path"]}
        assert paths and all(p.startswith(two.kim_root) for p in paths)


# ── "Fix all" runs on a thread of its own ────────────────────────────────────

@pytest.mark.parametrize("pick", ["kim", "all"])
def test_fix_all_writes_the_files_of_the_library_it_was_started_in(lib, monkeypatch, pick):
    """The run is picked from the library on screen, but a thread start drops
    the scope. Its fixes then looked in the shared library, found none of Kim's
    files there, and retired every finding as stale."""
    from mutagen.flac import FLAC

    from core.repair_worker import RepairWorker

    path = os.path.join(lib.kim_root, "A", "B", "01.flac")
    os.makedirs(os.path.dirname(path))
    with open(path, "wb") as handle:
        handle.write(b"fLaC\x80\x00\x00\x22\x00\x10\x00\x10" + b"\x00" * 6
                     + b"\x0a\xc4\x42\xf0" + b"\x00" * 20)
    _, _, track_id = _album_with_file(lib.db, artist="A", album="B", title="One", path=path, key="fa")
    config = SimpleNamespace(
        get=lambda key, default=None: {"soulseek.transfer_path": lib.shared,
                                       "library.music_paths": [lib.kim_root]}.get(key, default),
        get_active_media_server=lambda: "plex")
    monkeypatch.setattr("core.metadata.common.get_config_manager", lambda: config)
    with lib.db._get_connection() as conn:
        file_id = conn.execute("SELECT id FROM lib2_track_files WHERE path=?", (path,)).fetchone()[0]
        finding = conn.execute(
            "INSERT INTO repair_findings(job_id, finding_type, severity, status, entity_type, entity_id,"
            " file_path, title, details_json) VALUES('library_retag', 'library_retag', 'info', 'pending',"
            " 'track', ?, ?, 'Tags out of date', ?)",
            (f"lib2:{track_id}", path, json.dumps({
                "retag_options": {"cover_art": "skip", "lyrics": "skip"}, "file_ids": [file_id],
                "diff": [{"field": "title", "file_key": "title", "file_value": "",
                          "db_value": "One", "changed": True}]}))).lastrowid
        conn.commit()

    worker = RepairWorker(database=lib.db)
    worker._config_manager = config
    with library_scope.library_scope(lib.kim if pick == "kim" else None):
        assert worker.start_bulk_fix(job_id="library_retag")["started"] is True
    worker._bulk_fix_thread.join(timeout=30)

    status = worker.get_bulk_fix_status()
    assert (status["fixed"], status["failed"]) == (1, 0), status["errors"]
    assert FLAC(path)["title"] == ["One"]
    with lib.db._get_connection() as conn:
        assert conn.execute("SELECT user_action FROM repair_findings WHERE id=?",
                            (finding,)).fetchone()[0] != "obsolete"
