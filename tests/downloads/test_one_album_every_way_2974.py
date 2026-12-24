"""One release, every way in, one library (#2974).

The songs of an album credited to two artists come in one after the other: from
the album window, a deezer playlist, a spotify link, a CSV, the wishlist after a
failed try, out of quarantine, and found by the media server. Each goes from the
request to the folder, the tags and the library's rows with the real code. It
stays one album of one artist, whichever way came first.
"""

from __future__ import annotations

import copy
import shutil
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from mutagen import File as MutagenFile

from core.automation.handlers.sync_playlist import auto_sync_playlist
from core.discovery import playlist as discovery
from core.downloads import candidates
from core.imports import guards
from core.imports.context import normalize_import_context
from core.imports.quarantine import approve_quarantine_entry, list_quarantine_entries
from core.library2 import autolink, bootstrap
from core.library2.artist_lookup import credit_knowledge
from core.runtime_state import download_batches, download_tasks, matched_downloads_context
from core.sync.wishlist_readd import build_original_tracks_map
from core.wishlist.payloads import ensure_wishlist_track_format
from tests.discovery import test_discovery_playlist as matching
from tests.downloads import test_downloads_candidates as transfer
from tests.downloads import test_one_album_one_answer_2974 as one
from tests.downloads.test_one_album_one_answer_2974 import (  # noqa: F401 - fixtures
    ALBUM_ID,
    CREDIT,
    FIRST,
    SECOND,
    TITLE,
    clean_state,
    empty_library,
    library,
)
from tests.lib2_seed import track as lib2_track
from tests.library2.test_release_credit import _tracklist
from tests.library2.test_scan_adopts_new_files import _Track as ServerTrack

SILENCE = Path(__file__).resolve().parents[1] / "fixtures" / "audio" / "silence.flac"
SONGS = [("All Is Found", "Evan Rachel Wood"), ("Into the Unknown", "Idina Menzel"),
         ("Lost in the Woods", "Jonathan Groff"), ("Show Yourself", "Idina Menzel"),
         ("Some Things Never Change", "Kristen Bell"), ("The Next Right Thing", "Kristen Bell"),
         ("When I Am Older", "Josh Gad")]
SPOTIFY = {"id": "4GqzRMuPrvYLTlfuTn3G5I", "name": TITLE, "album_type": "album", "total_tracks": 11,
           "release_date": "2019-11-15", "images": [],
           "artists": [{"id": "sp-first", "name": FIRST}, {"id": "sp-second", "name": SECOND}]}


class Way:
    """one import after the other, into one music folder and one library"""

    def __init__(self, monkeypatch, tmp_path, library):  # noqa: F811
        self.m, self.tmp, self.db = monkeypatch, tmp_path, library
        self.music = tmp_path / "music"
        self.music.mkdir()

    def song(self, number, album, source="deezer"):
        title, singer = SONGS[number]
        return {"id": f"{source}-{number}", "name": title, "artists": [{"name": singer}], "album": album,
                "track_number": number + 1, "disc_number": 1, "duration_ms": 125000, "source": source}

    def downloaded(self, playlist_id, song, **batch):
        """the batch worker's task, and the context its transfer leaves"""
        for state in (download_tasks, download_batches, matched_downloads_context):
            state.clear()
        task = one._task(self.m, playlist_id, [song], **batch)
        track = transfer._Track(name=song["name"], album=song["album"]["name"],
                                artists=[song["artists"][0]["name"]], id=song["id"])
        assert candidates.attempt_download_with_candidates(
            task, [transfer._Candidate(filename="a.flac")], track, batch_id="B",
            deps=transfer._build_deps(db=self.db))
        return matched_downloads_context["user1::a.flac"]

    def wished(self, song):
        return self.downloaded("wishlist", {**song, "spotify_data": copy.deepcopy(song)})

    def matched_line(self, number, source, album):
        """a line that only names song, singer and album: matched at the main
        source, synced, not on the server, so it goes on the wishlist"""
        title, singer = SONGS[number]
        playlist = self.db.mirror_playlist(source="file", source_playlist_id=f"csv-{number}", name="Mix", tracks=[
            {"track_name": title, "artist_name": singer, "album_name": TITLE, "duration_ms": 125000}])
        match = matching._FakeMatch(id=f"{source}-{number}", name=title, artists=[singer], album=TITLE,
                                    duration_ms=125000, release_date="")
        deps = matching._build_deps(discovery_source=source, spotify_auth=source == "spotify",
                                    spotify_results=[match], itunes_results=[match], score_result=(match, 0.95, 0))
        deps.get_database = lambda: self.db
        deps.get_metadata_cache = lambda: MagicMock(get_entity=lambda *_a: {
            "id": match.id, "title": title, "track_number": number + 1, "disc_number": 1, "album": album})
        discovery.run_playlist_discovery_worker([{"id": playlist, "name": "Mix", "source": "file"}], deps=deps)

        sync, sent = MagicMock(), []
        started = threading.Event()
        sync.get_database.return_value = self.db
        sync.load_sync_status_file.return_value = {}
        sync.config_manager.get.side_effect = lambda key, default=None: default
        sync.config_manager.get_active_media_server.return_value = "plex"
        sync.run_sync_task.side_effect = lambda *a, **k: (sent.extend([*a, *k.values()]), started.set())
        auto_sync_playlist({"playlist_id": str(playlist)}, sync)
        assert started.wait(10)
        rows = next(a for a in sent if isinstance(a, list) and a and isinstance(a[0], dict))
        [wish] = build_original_tracks_map(rows).values()
        return self.wished(wish)

    # --- the ways in ---------------------------------------------------------

    def album_window(self, number):
        album = one._album()
        return self.downloaded("artist_album_1", self.song(number, album), is_album_download=True,
                               album_context=copy.deepcopy(album), artist_context={"id": "22", "name": SECOND})

    def deezer_playlist(self, number):
        return self.downloaded("deezer_1", self.song(number, one._album(None)))

    def spotify_link(self, number):
        return self.matched_line(number, "spotify", copy.deepcopy(SPOTIFY))

    def csv(self, number):
        return self.matched_line(number, "deezer", {"id": ALBUM_ID, "title": TITLE})

    def wishlist_after_a_failed_try(self, number):
        self.album_window(number)
        [failed] = [task["track_info"] for task in download_tasks.values()]
        return self.wished(ensure_wishlist_track_format(failed))

    def quarantine(self, number):
        context = self.album_window(number)
        held = self.tmp / "downloads" / f"{number}.flac"
        held.parent.mkdir(exist_ok=True)
        shutil.copyfile(SILENCE, held)
        self.m.setattr(guards, "_get_config_manager", lambda: MagicMock(
            get=lambda key, default=None: str(held.parent) if key == "soulseek.download_path" else default))
        guards.move_to_quarantine(str(held), context, "the length is off", trigger="integrity")
        folder = str(held.parent / "ss_quarantine")
        [entry] = list_quarantine_entries(folder)
        _path, again, _trigger = approve_quarantine_entry(folder, entry["id"], str(self.tmp / "back"))
        return again

    def media_server(self, number, album_artist=FIRST):
        """it lies in the album's folder, tagged by another program"""
        title, singer = SONGS[number]
        path = self.music / FIRST / "2019 - Frozen II" / f"{number + 1:02d} - {title}.flac"
        self._file(path, title=title, artist=singer, album=TITLE, albumartist=album_artist, date="2019",
                   tracknumber=str(number + 1))
        found = ServerTrack(path, f"srv-{number}")
        found.title, found.trackNumber = title, number + 1
        assert self.db.insert_or_update_media_track(found, "srv-al", "srv-ar", server_source="plex") == "inserted"

    # --- and what the import makes of it -------------------------------------

    @staticmethod
    def _file(path, **tagged):
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SILENCE, path)
        audio = MutagenFile(str(path), easy=True)
        audio.delete()
        audio.update({name: [value] for name, value in tagged.items()})
        audio.save()

    def imported(self, context, number):
        title, singer = SONGS[number]
        context = normalize_import_context(copy.deepcopy(context))
        place, album_artist, everyone, album = one._file(self.m, self.music, context, knows=credit_knowledge)
        self._file(self.music / place, title=title, artist=singer, album=album, albumartist=album_artist,
                   tracknumber=str(number + 1))
        context["_final_processed_path"] = str(self.music / place)
        assert autolink.link_download_into_library_v2(context, raise_on_error=True)
        return Path(place).parts[:2], album_artist, everyone, album

    def lists_its_songs(self):
        """what a source adds right after the first song: the album's others"""
        with self.db._get_connection() as conn:
            for number, (title, singer) in enumerate(SONGS[1:], 2):
                lib2_track(conn, FIRST, TITLE, title, owned=False, credit=singer, track_number=number)
            conn.commit()

    def albums(self):
        with self.db._get_connection() as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT ar.name, al.title, COUNT(DISTINCT f.track_id) FROM lib2_albums al"
                "  JOIN lib2_artists ar ON ar.id=al.primary_artist_id LEFT JOIN lib2_tracks t ON t.album_id=al.id"
                "  LEFT JOIN lib2_track_files f ON f.track_id=t.id GROUP BY al.id ORDER BY al.id")]

    def artists(self):
        with self.db._get_connection() as conn:
            return {name for (name,) in conn.execute("SELECT name FROM lib2_artists")}


WAYS = ["album_window", "deezer_playlist", "spotify_link", "csv", "wishlist_after_a_failed_try", "quarantine",
        "media_server"]


@pytest.fixture
def way(monkeypatch, tmp_path, library):  # noqa: F811
    monkeypatch.setattr(autolink, "_warm_new_artwork", lambda *a, **k: None)
    monkeypatch.setattr("core.library2.unmapped_trigger.schedule_unmapped_artist_reconcile", lambda *a, **k: None)
    return Way(monkeypatch, tmp_path, library)


RIGHT = ((FIRST, "2019 - Frozen II"), FIRST, [FIRST, SECOND], TITLE)


def _service(monkeypatch, answers):
    monkeypatch.setattr("core.metadata.album_tracks.get_album_for_source",
                        lambda source, album_id, **_k: one._album() if answers and source == "deezer" else None)


def _in_this_order(way, ways):
    for number, name in enumerate(ways):
        context = getattr(way, name)(number)
        if context is not None:
            assert way.imported(context, number) == RIGHT, name
        assert way.albums() == [(FIRST, TITLE, number + 1)], name
        yield number
    assert way.artists() <= {FIRST, SECOND, *(singer for _title, singer in SONGS)}


@pytest.mark.parametrize("first", WAYS)
def test_whichever_way_comes_first_it_stays_one_album(way, monkeypatch, first):
    _service(monkeypatch, answers=True)
    start = WAYS.index(first)
    assert list(_in_this_order(way, [*WAYS[start:], *WAYS[:start]])) == list(range(len(WAYS)))


@pytest.mark.parametrize("first", ["album_window", "spotify_link", "wishlist_after_a_failed_try", "quarantine"])
def test_an_outage_after_the_first_song_changes_nothing(way, monkeypatch, first):
    """deezer's songs only name their album's id. the library knows the rest,
    also when it has the album from spotify"""
    _service(monkeypatch, answers=False)
    start = WAYS.index(first)
    for number in _in_this_order(way, [*WAYS[start:], *WAYS[:start]]):
        if not number:
            way.lists_its_songs()


@pytest.mark.parametrize("first", ["deezer_playlist", "csv"])
def test_a_song_that_came_while_nobody_knew_the_album_makes_no_second_one(way, monkeypatch, first):
    _service(monkeypatch, answers=False)
    assert way.imported(getattr(way, first)(0), 0)[1] == SONGS[0][1]     # its singer stands in
    _service(monkeypatch, answers=True)
    for number, name in enumerate(["deezer_playlist", "album_window", "wishlist_after_a_failed_try"], 1):
        assert way.imported(getattr(way, name)(number), number) == RIGHT
    [(_whoever, title, songs)] = way.albums()
    assert (title, songs) == (TITLE, 4)

    # the repair worker looks at what came in, and asks whose release it is
    monkeypatch.setattr(bootstrap, "is_settled", lambda _db: True)
    monkeypatch.setattr("core.library2.provider_credits.ONLINE_REFRESH", True)
    monkeypatch.setattr("core.library2.album_versions.fetch_release_facts",
                        lambda *_release: {"title": TITLE, "artists": CREDIT})
    with way.db._get_connection() as conn:
        [album] = [row[0] for row in conn.execute("SELECT id FROM lib2_albums")]
        _tracklist(conn, album, ALBUM_ID, [(song, [singer]) for song, singer in SONGS])
        conn.commit()
        bootstrap._rehome_track_lead_releases(way.db, conn, changed_only=True, lookups=5)
    assert way.albums() == [(FIRST, TITLE, 4)]
