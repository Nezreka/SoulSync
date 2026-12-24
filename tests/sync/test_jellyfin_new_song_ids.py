"""A renamed file is a new song to Jellyfin: a playlist must still get it.

Reported on reddit (Dec 23 2026, jellyfin): "soulsync runs into issues when
syncing around 5% of songs with jellyfin because of metadata mismatches". the
songs were matched, their ids were dead. jellyfin makes a song's id from the
path of its file, so every Organize, naming template or rename gave songs new
ids. the quick update asked for the "recently updated" songs with a sort
jellyfin doesn't have, and a renamed file keeps its old date added, so only a
full scan ever saw the new ids. until then the old one was sent, and jellyfin
answers that with 204 and leaves the song out.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import core.database_update_worker as duw
from core.library import live_ids
from core.library2.media_mappings import upsert_mapping
from database.music_database import MusicDatabase
from tests.support.catalogue_seed import seed_library_track
from tests.support.jellyfin_server import JellyfinServer

OLD, NEW = "2024-03-01T10:00:00Z", "2026-12-20T10:00:00Z"


class Library:
    """a library of songs, on disk paths and in the database, and the server
    that sees the same files under another mount"""

    def __init__(self, tmp_path, monkeypatch, songs=130):
        # the first ones are the oldest: a renamed one is far behind the
        # hundred newest, where the recently added list is given up
        self.db = MusicDatabase(str(tmp_path / "music.db"))
        self.server = JellyfinServer()
        self.files, self.rows = {}, {}
        with self.db._get_connection() as conn:
            for n in range(songs):
                title = f"Song {n:03d}"
                here = f"/music/Artist {n % 5}/Album {n % 10}/{title}.flac"
                there = here.replace("/music", "/media")
                added = f"2024-02-01T{n // 60:02d}:{n % 60:02d}:00Z"
                self.files[there] = (title, f"Artist {n % 5}", f"Album {n % 10}", 1000 + n, added)
                self.rows[title] = seed_library_track(
                    conn, artist=f"Artist {n % 5}", album=f"Album {n % 10}", title=title,
                    artist_server_id=JellyfinServer.id_of("MusicArtist", f"Artist {n % 5}"),
                    album_server_id=JellyfinServer.id_of("MusicAlbum", there.rsplit("/", 1)[0]),
                    track_server_id=JellyfinServer.id_of("Audio", there), server_source="jellyfin",
                    file_path=here, file_size=1000 + n, duration=200000, track_number=1)
                upsert_mapping(conn.cursor(), "track", self.rows[title], "jellyfin",
                               JellyfinServer.id_of("Audio", there), server_path=there)
            conn.commit()
        self.server.scan(self.files, OLD)
        self.client = self.server.client(monkeypatch)

    def rename(self, title, folder="Renamed"):
        """what an Organize does: the file and the library row move, and the
        server's next scan finds the file at its new place"""
        old = next(p for p, song in self.files.items() if song[0] == title)
        artist = old.split("/")[2]
        new = f"/media/{artist}/{folder}/01 - {title}.flac"
        self.files[new] = self.files.pop(old)
        with self.db._get_connection() as conn:
            conn.execute("UPDATE lib2_track_files SET path=? WHERE track_id=?",
                         (new.replace("/media", "/music"), self.rows[title]))
            conn.commit()
        self.server.scan(self.files, NEW)
        return JellyfinServer.id_of("Audio", old), JellyfinServer.id_of("Audio", new)

    def held(self, title):
        with self.db._get_connection() as conn:
            return conn.execute(
                "SELECT server_id FROM lib2_media_server_mappings WHERE entity_type='track' "
                "AND server_source='jellyfin' AND entity_id=?", (self.rows[title],)).fetchone()[0]

    def update(self, **kw):
        """the quick library update, all of it"""
        worker = duw.DatabaseUpdateWorker(
            self.client, database_path=str(self.db.database_path), server_type="jellyfin",
            force_sequential=True, **kw)
        errors = []
        worker.connect_callback("error", errors.append)
        worker.run()
        assert not errors
        return worker

    def listings(self):
        """the ids-only listings the server was asked for since the last look"""
        found = [p for e, p in self.server.asked
                 if e == "/Users/u/Items" and p.get("Fields") == "" and p.get("StartIndex") == 0
                 and p.get("IncludeItemTypes") == "Audio"]
        self.server.asked.clear()
        return found


@pytest.fixture()
def library(tmp_path, monkeypatch):
    return Library(tmp_path, monkeypatch)


# ── the quick library update ────────────────────────────────────────────────

def test_the_quick_update_gives_a_renamed_song_its_new_id(library):
    library.db.save_sync_match_cache("sp7", "song 007", "artist 2", "jellyfin",
                                     library.held("Song 007"), "Song 007", 0.9)
    old, new = library.rename("Song 007")
    assert library.held("Song 007") == old != new

    library.update()

    assert library.held("Song 007") == new
    # the remembered match follows, and nothing became a second song
    assert library.db.read_sync_match_cache("sp7", "jellyfin")["server_track_id"] == new
    with library.db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0] == 130
        assert conn.execute("SELECT COUNT(*) FROM lib2_track_files").fetchone()[0] == 130


def test_the_first_update_asks_for_every_song_the_next_one_for_the_changed_ones(library):
    library.update()
    first, = library.listings()
    assert "MinDateLastSaved" not in first
    library.update()
    second, = library.listings()
    assert second["MinDateLastSaved"].endswith("Z") and second["MinDateLastSaved"] > NEW
    # a song renamed later is saved later, whatever its date added says
    _old, new = library.rename("Song 005")
    library.server.songs[new]["_saved"] = "2999-01-01T00:00:00Z"
    library.update()
    assert library.held("Song 005") == new


def test_no_answer_from_the_server_leaves_the_songs_for_the_next_update(library):
    _old, new = library.rename("Song 007")
    listing = library.client.get_track_ids_saved_since
    library.client.get_track_ids_saved_since = lambda *a, **k: None
    library.update()
    library.client.get_track_ids_saved_since = listing
    library.client.get_tracks_by_ids, fetch = lambda *a, **k: None, library.client.get_tracks_by_ids
    library.update()
    library.client.get_tracks_by_ids = fetch
    assert library.held("Song 007") != new
    library.listings()
    library.update()
    asked, = library.listings()
    assert "MinDateLastSaved" not in asked      # still the first look
    assert library.held("Song 007") == new


def test_an_update_stopped_half_way_looks_again(library, monkeypatch):
    _old, new = library.rename("Song 007")
    real = MusicDatabase.insert_or_update_media_track
    workers = []

    def stop(self, *a, **k):
        workers[0].should_stop = True
        return False
    monkeypatch.setattr(MusicDatabase, "insert_or_update_media_track", stop)
    init = duw.DatabaseUpdateWorker.__init__

    def remember(self, *a, **k):
        init(self, *a, **k)
        workers.append(self)
    monkeypatch.setattr(duw.DatabaseUpdateWorker, "__init__", remember)
    library.update()
    assert library.db.get_metadata("jellyfin_changed_songs") is None
    monkeypatch.setattr(MusicDatabase, "insert_or_update_media_track", real)
    library.update()
    assert library.held("Song 007") == new


def test_a_library_renamed_as_a_whole_is_finished_by_the_next_updates(tmp_path, monkeypatch):
    library = Library(tmp_path, monkeypatch, songs=160)
    monkeypatch.setattr(duw, "CHANGED_SONGS_PER_RUN", 20)
    renamed = {f"Song {n:03d}": library.rename(f"Song {n:03d}", "New")[1] for n in range(50)}
    counts = []
    for _ in range(3):
        library.update()
        counts.append(sum(library.held(title) == new for title, new in renamed.items()))
    assert counts == [20, 40, 50]
    state = json.loads(library.db.get_metadata("jellyfin_changed_songs"))
    assert state["after"] == "" and state["since"]


def test_songs_the_library_cannot_take_are_not_read_again_every_time(library, monkeypatch):
    """a server that also holds songs of nobody's here: unknown for good"""
    monkeypatch.setattr(duw, "CHANGED_SONGS_PER_RUN", 20)
    for n in range(30):
        library.files[f"/media/Audiobooks/Book/{n:02d}.mp3"] = (
            f"Chapter {n}", "Reader", "Book", 5 + n, "2023-01-01T00:00:00Z")
    library.server.scan(library.files, OLD)
    _old, new = library.rename("Song 007")
    fetched = []
    fetch = library.client.get_tracks_by_ids
    library.client.get_tracks_by_ids = lambda ids, **k: fetched.extend(ids) or fetch(ids, **k)
    library.update()
    library.update()
    assert len(fetched) == len(set(fetched)) == 31
    assert library.held("Song 007") == new
    fetched.clear()
    library.server.songs[new]["_saved"] = OLD
    library.update()
    assert fetched == []


def test_another_jellyfin_library_starts_from_the_beginning(library):
    library.update()
    library.listings()
    library.client.music_library_id = "other"
    library.update()
    asked, = library.listings()
    assert "MinDateLastSaved" not in asked


def test_an_own_library_keeps_its_own_place(library):
    state = duw._ChangedSongs(library.db, "jellyfin", "kims", owner_profile_id=7)
    state.take([])
    state.save()
    assert library.db.get_metadata("jellyfin_changed_songs") is None
    assert duw._ChangedSongs(library.db, "jellyfin", "kims", owner_profile_id=7).since is not None


def test_the_listing_is_paged_and_ends_when_told(library, monkeypatch):
    monkeypatch.setattr(type(library.client), "_ID_PAGE_SIZE", 50)
    seen = []
    ids = library.client.get_track_ids_saved_since(on_page=lambda n: seen.append(n))
    assert len(ids) == 130 and seen == [50, 100, 130]
    assert library.client.get_track_ids_saved_since(on_page=lambda n: False) is None
    library.server.silent = True
    assert library.client.get_track_ids_saved_since() is None


# ── the playlist write ──────────────────────────────────────────────────────

def _match(library, title, held=None):
    """what the matcher hands on: the library song under the id it holds"""
    server_id = held or library.held(title)
    return SimpleNamespace(ratingKey=server_id, id=server_id, title=title, artist="Artist", album="Album")


def _sync(library, matches, mode="replace", client=None, server="jellyfin"):
    from services.sync_service import PlaylistSyncService
    service = PlaylistSyncService.__new__(PlaylistSyncService)
    service.syncing_playlists = set()
    steps = []
    service.progress_callbacks = {"Mix": lambda p: steps.append(p.current_step)}
    service.clear_progress_callback = Mock()
    service._find_track_in_media_server = AsyncMock(side_effect=[(m, 1.0) for m in matches])
    service._get_active_media_client = lambda *a, **k: (client or library.client, server)
    playlist = SimpleNamespace(id="pl", name="Mix", tracks=[
        SimpleNamespace(id=str(n), name=m.title, artists=["Artist"], album="Album", duration_ms=200000)
        for n, m in enumerate(matches)])
    result = asyncio.run(service.sync_playlist(playlist, sync_mode=mode))
    return result, steps


@pytest.fixture()
def syncing(library, monkeypatch):
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: library.db)
    return library


@pytest.mark.parametrize("mode", ["replace", "append", "reconcile"])
def test_a_renamed_song_reaches_the_playlist_before_any_update(syncing, mode):
    old, new = syncing.rename("Song 007")
    matches = [_match(syncing, t) for t in ("Song 001", "Song 007", "Song 002")]
    assert matches[1].ratingKey == old

    result, steps = _sync(syncing, matches, mode)

    assert set(syncing.server.playlists["PL"]) == {syncing.held("Song 001"), new, syncing.held("Song 002")}
    assert result.synced_tracks == 3 and result.unplaced_tracks == 0
    assert [d["server_placement"] for d in result.match_details] == ["on_playlist"] * 3
    assert result.match_details[1]["matched_track"]["id"] == new
    assert "Finding 1 song on Jellyfin again" in steps
    assert syncing.held("Song 007") == new      # and it is remembered


def test_a_song_the_library_has_no_server_id_for_is_found_by_its_file(syncing):
    from services.sync_service import NotOnServerTrack
    row = syncing.rows["Song 009"]
    live = syncing.held("Song 009")
    with syncing.db._get_connection() as conn:
        conn.execute("DELETE FROM lib2_media_server_mappings WHERE entity_type='track' AND entity_id=?", (row,))
        conn.execute("UPDATE lib2_tracks SET server_source=NULL, server_id=NULL WHERE id=?", (row,))
        conn.commit()
    ghost = NotOnServerTrack(SimpleNamespace(id=row, server_id_known=False, title="Song 009",
                                             artist_name="Artist 4", album_title="Album 9"))

    result, _steps = _sync(syncing, [_match(syncing, "Song 001"), ghost])

    assert live in syncing.server.playlists["PL"]
    assert result.unplaced_tracks == 0
    assert syncing.held("Song 009") == live


def test_a_song_the_server_really_lost_stays_reported(syncing):
    old = syncing.held("Song 007")
    path = next(p for p, song in syncing.files.items() if song[0] == "Song 007")
    del syncing.files[path]
    syncing.server.scan(syncing.files, NEW)

    result, _steps = _sync(syncing, [_match(syncing, "Song 001"), _match(syncing, "Song 007")])

    assert syncing.server.playlists["PL"] == [syncing.held("Song 001")]
    assert result.unplaced_tracks == 1
    assert syncing.held("Song 007") == old


def test_nothing_is_looked_up_when_every_id_is_known(syncing):
    syncing.server.asked.clear()
    result, steps = _sync(syncing, [_match(syncing, f"Song {n:03d}") for n in range(120)])
    assert result.unplaced_tracks == 0
    assert not [p for _e, p in syncing.server.asked if p.get("SearchTerm")]
    assert not [s for s in steps if s.startswith("Finding")]


def test_a_better_copy_counts_as_on_the_playlist(syncing, monkeypatch):
    """#2679 swapped the copy for the write alone: the readback looked for the
    id of the other one, and the playlist was synced again at every run"""
    import services.sync_service as ss
    better = _match(syncing, "Song 002")
    monkeypatch.setattr(ss, "_prefer_better_copies",
                        lambda tracks, server, client: [better if t.title == "Song 001" else t for t in tracks])
    result, _steps = _sync(syncing, [_match(syncing, "Song 001"), _match(syncing, "Song 003")])
    assert syncing.server.playlists["PL"][0] == better.ratingKey
    assert result.unplaced_tracks == 0


# ── which song it is ────────────────────────────────────────────────────────

def _live(path, size=0, key="new"):
    return SimpleNamespace(ratingKey=key, path=path, file_size=size)


@pytest.mark.parametrize("path, size, same", [
    ("/media/Artist/Album/01 - Song.flac", 0, True),             # another mount
    ("D:\\Music\\Artist\\Album\\01 - Song.flac", 0, True),        # a windows server
    ("/media/artist/album/01 - song.FLAC", 0, True),
    ("/media/A/Artist/Album/01 - Song.flac", 0, True),           # a letter folder above
    ("/media/Artist/Other Album/01 - Song.flac", 0, False),      # the same name elsewhere
    ("/media/Artist/Other Album/01 - Song.flac", 555, True),     # its exact bytes too
    ("/media/Artist/Album/02 - Song.flac", 555, False),          # another file of that size
    ("/media/Artist/Album/01 - Song (Live).flac", 0, False),
    (None, 555, False),
])
def test_only_the_same_file_counts(path, size, same):
    files = [("/app/Transfer/Artist/Album/01 - Song.flac", 555)]
    assert live_ids.same_file(_live(path, size), files) is same


def test_a_name_written_in_another_unicode_form_is_the_same_file():
    import unicodedata
    ours = "/music/Beyonc\u00e9/Album/01 - D\u00e9j\u00e0 Vu.flac"
    assert live_ids.same_file(_live(unicodedata.normalize("NFD", ours)), [(ours, 1)])


def test_two_files_that_could_be_it_are_no_answer(syncing):
    old, new = syncing.rename("Song 007")
    twin = new.replace(new[0], "f", 1) if new[0] != "f" else "0" + new[1:]
    syncing.server.songs[twin] = {**syncing.server.songs[new], "Id": twin,
                                  "Path": "/backup" + syncing.server.songs[new]["Path"][6:]}
    assert live_ids.find_live_ids(syncing.client, "jellyfin", [_match(syncing, "Song 007", old)]) == {}
    assert syncing.held("Song 007") == old


def test_a_tag_without_the_guest_is_found_by_the_short_title(syncing):
    old, new = syncing.rename("Song 007")
    with syncing.db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET title='Song 007 (feat. Somebody)' WHERE id=?",
                     (syncing.rows["Song 007"],))
        conn.commit()
    assert live_ids.find_live_ids(syncing.client, "jellyfin", [_match(syncing, "Song 007", old)]) == {0: new}


def test_a_live_id_another_row_holds_is_used_and_not_taken(syncing):
    old, new = syncing.rename("Song 007")
    with syncing.db._get_connection() as conn:
        upsert_mapping(conn.cursor(), "track", syncing.rows["Song 008"], "jellyfin", new)
        conn.commit()
    assert live_ids.find_live_ids(syncing.client, "jellyfin", [_match(syncing, "Song 007", old)]) == {0: new}
    assert syncing.held("Song 008") == new
    assert syncing.held("Song 007") == old


def test_a_server_that_cannot_answer_changes_nothing(syncing):
    old, _new = syncing.rename("Song 007")
    syncing.server.silent = True
    assert live_ids.find_live_ids(syncing.client, "jellyfin", [_match(syncing, "Song 007", old)]) == {}
    syncing.server.silent = False
    syncing.client.find_song_files = Mock(side_effect=RuntimeError("gone"))
    assert live_ids.find_live_ids(syncing.client, "jellyfin", [_match(syncing, "Song 007", old)]) == {}
    # it can't say which ids it knows: that isn't "none of them", and no song
    # of the playlist is searched for
    syncing.client.find_song_files = Mock(return_value=[])
    syncing.client._known_track_ids = lambda ids: None
    assert live_ids.find_live_ids(syncing.client, "jellyfin", [_match(syncing, "Song 007", old)]) == {}
    assert not syncing.client.find_song_files.called
    # one that answers with nonsense, and one that can't be asked at all: then
    # the library isn't read either
    ghost = SimpleNamespace(ratingKey=None, library_row_id=syncing.rows["Song 007"])
    assert live_ids.find_live_ids(Mock(), "jellyfin", [_match(syncing, "Song 007", old), ghost]) == {}
    db = Mock()
    assert live_ids.find_live_ids(SimpleNamespace(), "plex", [_match(syncing, "Song 007", old), ghost], db) == {}
    assert db.mock_calls == []


def test_a_whole_renamed_library_is_left_to_the_update(syncing, monkeypatch):
    monkeypatch.setattr(live_ids, "MAX_SONGS", 3)
    ids = [syncing.rename(f"Song {n:03d}")[0] for n in range(5)]
    tracks = [_match(syncing, f"Song {n:03d}", ids[n]) for n in range(5)]
    assert len(live_ids.find_live_ids(syncing.client, "jellyfin", tracks)) == 3
    assert live_ids.find_live_ids(syncing.client, "jellyfin", tracks[3:], stop=lambda: True) == {}


def test_navidrome_songs_without_an_id_are_looked_up_too(syncing):
    from core.navidrome_client import NavidromeClient, NavidromeTrack
    client = NavidromeClient.__new__(NavidromeClient)
    client.music_folder_id = "2"
    client.ensure_connection = lambda: True
    asked = []

    def answer(endpoint, params=None, **_kw):
        asked.append((endpoint, params))
        return {"searchResult3": {"song": [
            {"id": "nd-1", "title": "Song 005", "path": "/nd/Artist 0/Album 5/Song 005.flac", "size": 1005},
            {"id": "nd-2", "title": "Song 005", "path": "/nd/Artist 0/Live/Song 005.flac", "size": 77}]}}
    client._make_request = answer
    assert all(isinstance(t, NavidromeTrack) for t in client.find_song_files("Song 005"))
    ghost = SimpleNamespace(ratingKey=None, library_row_id=syncing.rows["Song 005"])
    assert live_ids.find_live_ids(client, "navidrome", [ghost]) == {0: "nd-1"}
    assert asked[-1][1]["musicFolderId"] == "2"
    with syncing.db._get_connection() as conn:
        held = dict(conn.execute("SELECT server_source, server_id FROM lib2_media_server_mappings "
                                 "WHERE entity_type='track' AND entity_id=?", (syncing.rows["Song 005"],)).fetchall())
    assert held["navidrome"] == "nd-1" and held["jellyfin"]      # each server keeps its own


# ── the playlist editor ─────────────────────────────────────────────────────

@pytest.fixture()
def editor(syncing, monkeypatch):
    import web_server
    saved = []
    monkeypatch.setattr(web_server, "get_database", lambda: syncing.db)
    monkeypatch.setattr(web_server, "_server_playlist_guard",
                        lambda server, pid, name: (syncing.client, pid, name, None))
    monkeypatch.setattr(web_server.config_manager, "get_active_media_server", lambda: "jellyfin")
    monkeypatch.setattr(web_server, "_persist_find_and_add_match", lambda *a, **k: saved.append(a))
    syncing.saved = saved

    def call(route, **body):
        view = getattr(web_server, f"server_playlist_{route}_track")
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        with web_server.app.test_request_context(json={"playlist_name": "Mix", **body}):
            answer = view("PL")
        return answer if isinstance(answer, tuple) else (answer, 200)
    syncing.call = call
    return syncing


def test_a_renamed_song_can_be_added_by_hand(editor):
    old, new = editor.rename("Song 007")
    answer, status = editor.call("add", track_id=old, source_track_id="sp7", source_title="Song 007")
    assert (status, answer.get_json()) == (200, {"success": True, "message": "Track added"})
    assert editor.server.playlists["PL"] == [new]
    assert new in editor.saved[0]


def test_a_song_without_a_server_id_can_be_added_by_hand(editor):
    row, live = editor.rows["Song 009"], editor.held("Song 009")
    with editor.db._get_connection() as conn:
        conn.execute("DELETE FROM lib2_media_server_mappings WHERE entity_type='track' AND entity_id=?", (row,))
        conn.execute("UPDATE lib2_tracks SET server_source=NULL, server_id=NULL WHERE id=?", (row,))
        conn.commit()
    answer, status = editor.call("add", track_id=str(row))
    assert status == 200 and answer.get_json()["success"]
    assert editor.server.playlists["PL"] == [live]


def test_a_song_the_server_does_not_have_is_still_refused(editor):
    row = editor.rows["Song 009"]
    path = next(p for p, song in editor.files.items() if song[0] == "Song 009")
    del editor.files[path]
    editor.server.scan(editor.files, NEW)
    with editor.db._get_connection() as conn:
        conn.execute("DELETE FROM lib2_media_server_mappings WHERE entity_type='track' AND entity_id=?", (row,))
        conn.execute("UPDATE lib2_tracks SET server_source=NULL, server_id=NULL WHERE id=?", (row,))
        conn.commit()
    for body in ({"track_id": str(row)}, {"track_id": str(row), "catalogue_track_id": str(row)}):
        answer, status = editor.call("add", **body)
        assert status == 400 and "not on" in answer.get_json()["error"]
    answer, status = editor.call("replace", old_track_id="x", new_track_id=str(row))
    assert status == 400 and "not on Jellyfin yet" in answer.get_json()["error"]
    assert editor.server.playlists["PL"] == []


def test_a_song_replaced_by_a_renamed_one(editor, monkeypatch):
    import web_server
    old, new = editor.rename("Song 007")
    wrong, other = editor.held("Song 001"), editor.held("Song 002")
    editor.server.playlists["PL"] = [wrong, other]
    monkeypatch.setattr(web_server, "_jellyfin_playlist_tracks_fresh",
                        lambda jf, pid, name: ([_live("", key=i) for i in editor.server.playlists["PL"]], pid))
    monkeypatch.setattr(web_server, "_jellyfin_recreated_playlist_id", lambda name: "PL")
    answer, status = editor.call("replace", old_track_id=wrong, new_track_id=old)
    assert status == 200 and answer.get_json()["success"]
    assert editor.server.playlists["PL"] == [new, other]
