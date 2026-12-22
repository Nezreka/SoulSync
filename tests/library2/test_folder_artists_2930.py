"""#2930: "[1984] Forever Young", an album's folder, became the artist: in the
library, in every file's album artist tag, with a stranger's biography. It is
never read as one now, and the albums filed that way go back to their artist."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from core.imports.folder_artist import resolve_folder_artist
from core.library2 import folder_artists
from core.repair_jobs import get_all_jobs
from core.repair_jobs.base import JobContext
from core.repair_worker import RepairWorker
from core.text.release_folder import names_a_release, names_a_release_sql
from database.music_database import MusicDatabase
from tests import lib2_seed

NAMES = {
    "[1984] Forever Young": True, "[2011] Avicii Presents Strictly Miami": True, "(2003) Trouble": True,
    " [1996]All Eyez on Me": True, "[2003] - Trouble": True,
    "Alphaville": False, "1984": False, "[1984]": False, "[1984] ": False, "The 1975": False, "2Pac": False,
    "Air [FR]": False, "[Unknown Artist]": False, "Genesis (1967)": False, "[re:jazz]": False, "(+44)": False,
    "[1350] Early Music": False, "1999 - The Band": False, "": False, None: False,
}


@pytest.mark.parametrize("name, wanted", NAMES.items())
def test_which_names_are_an_albums_folder(name, wanted, tmp_path):
    assert names_a_release(name) is wanted
    db = MusicDatabase(str(tmp_path / "m.db"))
    with db._get_connection() as conn:
        said = conn.execute(f"SELECT {names_a_release_sql('n')} FROM (SELECT ? AS n)", (name,)).fetchone()[0]
    assert bool(said) is wanted


# ── the import ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", [
    "[1984] Forever Young/Digital Media 01", "[1984] Forever Young/Disc One", "[1984] Forever Young/CD-1",
    "[1984] Forever Young/Bonus Disc", "[1984] Forever Young/Extras", "1984 - Forever Young/Extras",
    "[1984] Forever Young/Forever Young (Super Deluxe Edition)/Disc 1", "Forever Young [FLAC]/Extras",
    "[1984] Forever Young/Album/x",
])
def test_an_album_folder_is_never_the_artist(path):
    assert resolve_folder_artist(path, "Alphaville", True, album="Forever Young") is None


@pytest.mark.parametrize("path", [
    "Alphaville/[1984] Forever Young/Digital Media 01", "Alphaville/Album/[1984] Forever Young/Extras",
    "Alphaville/Forever Young/Disc Two", "music/Alphaville/Forever Young/CD2 - Live"])
def test_the_artist_above_the_album_folder_still_wins(path):
    assert resolve_folder_artist(path, "Somebody", True, album="Forever Young") == "Alphaville"


def test_a_disc_shaped_album_name_keeps_its_artist():
    assert resolve_folder_artist("Rock/Discovery", "x", True) == "Rock"
    assert resolve_folder_artist("Rock/Nas/Disco Volante", "x", True) == "Nas"
    assert resolve_folder_artist("Rock/Nas/CDs", "x", True) == "Nas"


def test_a_tag_naming_the_folder_is_not_read_as_the_artist(monkeypatch):
    from core.imports import staging
    tags = {"title": ["Big in Japan"], "artist": ["Alphaville"], "albumartist": ["[1984] Forever Young"],
            "album": ["Forever Young"]}
    monkeypatch.setattr("core.metadata.easy_tags.open_easy", lambda path: tags)
    assert staging.read_staging_file_metadata("/x/a.mp3")["albumartist"] == "Alphaville"


def _tagged(monkeypatch, **tags):
    """a file with these tags, whoever opens it"""
    easy = {key: [value] for key, value in tags.items()}
    monkeypatch.setattr("core.metadata.easy_tags.open_easy", lambda path: easy)


def test_a_downloads_file_that_names_the_folder_is_filed_under_its_artist(monkeypatch):
    from core.library2 import autolink
    _tagged(monkeypatch, albumartist="[1984] Forever Young", artist="Alphaville")
    assert autolink._release_artist_name("/x/a.mp3", {}, "Alphaville") is None    # the song's own artist's
    _tagged(monkeypatch, albumartist="Various Artists", artist="Alphaville")
    assert autolink._release_artist_name("/x/a.mp3", {}, "Alphaville") == "Various Artists"
    monkeypatch.setattr(autolink, "read_tag_snapshot", lambda path: {
        "title": "Big in Japan", "artist": "Alphaville", "album_artist": "[1984] Forever Young", "album": "x"})
    found = autolink._fallback_identity({}, "/x/a.mp3")
    assert (found["artist"], found["album_artist"]) == ("Alphaville", None)


ROOTS = {os.path.normpath("/music") + os.sep: 0}


def _at(*parts):
    return os.path.join(os.path.normpath("/music"), *parts)


def test_a_library_scan_reads_the_songs_artist_instead(monkeypatch):
    from core.library2 import autolink, media_server_sync, tag_cache
    linked = []
    monkeypatch.setattr(autolink, "link_download_into_library_v2", lambda ctx, **kw: linked.append(ctx) or 1)
    monkeypatch.setattr("core.library2.library_roots.load_roots", lambda cur: ROOTS)
    monkeypatch.setattr(media_server_sync.os.path, "isfile", lambda p: True)
    monkeypatch.setattr("core.library2.unmapped_trigger.schedule_unmapped_artist_reconcile", lambda cm: None)
    monkeypatch.setattr("core.library.release_identity.read_release_identity", lambda p: (None,))
    monkeypatch.setattr(tag_cache, "read_tag_snapshot", lambda p: {
        "title": "Big in Japan", "artist": "Alphaville", "album_artist": "[1984] Forever Young", "album": "x"})
    cursor = SimpleNamespace(execute=lambda *_a, **_k: SimpleNamespace(fetchone=lambda: None))
    assert media_server_sync.adopt_scanned_file(cursor, _at("[1984] Forever Young", "a.mp3"), None, "plex")
    assert linked[0]["track_info"]["artist"] == "Alphaville"


def test_folders_that_name_no_artist_leave_an_untagged_file_out():
    from core.library2.media_server_sync import identity_from_folders as f
    assert f(_at("[1984] Forever Young", "Disc 1", "01 - Big in Japan.mp3"), ROOTS) == {}
    assert f(_at("[1984] Forever Young", "Extras", "01 - Big in Japan.mp3"), ROOTS) == {}
    got = f(_at("Alphaville", "[1984] Forever Young", "Disc 1", "01 - Big in Japan.mp3"), ROOTS)
    assert (got["artist"], got["album"], got["year"]) == ("Alphaville", "Forever Young", "1984")


def test_a_server_that_names_the_folder_is_asked_for_the_songs_artist():
    from core.library2.media_server_sync import server_track_names
    plex = SimpleNamespace(grandparentTitle="[1984] Forever Young", originalTitle="Alphaville", title="x")
    assert server_track_names(plex)["artist"] == "Alphaville"
    jellyfin = SimpleNamespace(data={"AlbumArtist": "[1984] Forever Young", "Artists": ["Alphaville"]}, title="x")
    assert server_track_names(jellyfin)["artist"] == "Alphaville"
    assert server_track_names(SimpleNamespace(grandparentTitle="ABBA", originalTitle="Agnetha"))["artist"] == "ABBA"


def test_the_writer_never_puts_it_over_a_real_name():
    from core.metadata.tag_guards import is_placeholder_value
    from core.tag_writer import guard_placeholder_overwrite
    assert is_placeholder_value("album_artist", "[1984] Forever Young")
    assert not is_placeholder_value("title", "[1984] Forever Young")
    assert not is_placeholder_value("album_artist", "Alphaville")
    assert guard_placeholder_overwrite("[1984] Forever Young", "Alphaville") is None
    assert guard_placeholder_overwrite("Alphaville", "[1984] Forever Young") == "Alphaville"
    # a compilation's file that names the folder still gets its real credit
    assert guard_placeholder_overwrite("Various Artists", "[2011] Strictly Miami") == "Various Artists"


def test_no_worker_looks_the_name_up(tmp_path):
    from core.library2.artist_credit_gate import held_from_workers_sql
    db = MusicDatabase(str(tmp_path / "m.db"))
    with db._get_connection() as conn:
        conn.executemany("INSERT INTO lib2_artists(name) VALUES(?)", [("[2011] Until the End of Time",), ("2Pac",)])
        held = [r[0] for r in conn.execute(f"SELECT a.name FROM lib2_artists a WHERE {held_from_workers_sql('a')}")]
    assert held == ["[2011] Until the End of Time"]


# ── the repair ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("leads, want", [
    (["2Pac"] * 3, "2Pac"), (["2Pac", "2pac", "Snoop Dogg"], "2Pac"), (["A", "B"], None), ([], None),
    (["A", "B", "C"], "Various Artists"), (["A", "A", "B", "C", "D"], "Various Artists")])
def test_whose_album(leads, want):
    assert folder_artists.whose_album(leads) == want


def _album(conn, tmp_path, artist, album, songs):
    """an album under ``artist`` whose songs each name their own performer"""
    ids = {}
    for title, performer in songs:
        path = tmp_path / f"{album}-{title}.mp3"
        path.write_bytes(b"audio")
        ids[title] = lib2_seed.track(conn, artist, album, title, path=str(path))
        conn.execute("DELETE FROM lib2_track_artists WHERE track_id=?", (ids[title],))
        row = conn.execute("SELECT id FROM lib2_artists WHERE name=?", (performer,)).fetchone()
        performer_id = row[0] if row else conn.execute(
            "INSERT INTO lib2_artists(name) VALUES(?)", (performer,)).lastrowid
        conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES(?,?,'primary',0)",
                     (ids[title], performer_id))
    return ids


@pytest.fixture()
def world(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "music.db"))
    with db._get_connection() as conn:
        _album(conn, tmp_path, "[1984] Forever Young", "Forever Young (Super Deluxe Edition)",
               [("Big in Japan", "Alphaville"), ("Sounds Like a Melody", "Alphaville"), ("Fallen Angel", "Alphaville")])
        _album(conn, tmp_path, "[2011] Avicii Presents Strictly Miami", "Strictly Miami",
               [("Sinfonia", "Dennis Ferrer"), ("Street Dancer", "Avicii"), ("Hey Hey", "Chris Lake")])
        _album(conn, tmp_path, "[2003] Trouble", "Trouble", [("Locked Up", "[2003] Trouble"), ("Lonely", "Akon")])
        _album(conn, tmp_path, "Portishead", "Dummy", [("Roads", "Portishead")])
        conn.execute("UPDATE lib2_albums SET image_url='https://cdn.example/fy.jpg', spotify_id='sp-fy'"
                     " WHERE title LIKE 'Forever Young%'")
        conn.commit()
    monkeypatch.setattr("core.tag_writer.read_file_tags", lambda path: {
        "artist": "Akon", "album": "Trouble", "title": "Locked Up", "album_artist": "[2003] Trouble"}
        if "Locked Up" in str(path) else {})
    written = []
    monkeypatch.setattr("core.library2.retag.write_approved",
                        lambda _db, ids, fields, cover=False: written.append((sorted(ids), tuple(fields))) or {})
    monkeypatch.setattr("core.library2.reorganize_bridge.enqueue_album_reorganize", lambda *_a: None)
    return db, written


def _context(db, findings=None, dry_run=True, changes=None):
    cfg = SimpleNamespace(get=lambda key, default=None: (
        {"dry_run": dry_run} if key.endswith(".settings") else default))
    return JobContext(db=db, transfer_folder="", config_manager=cfg,
                      create_finding=lambda **kw: findings.append(kw) or True,
                      report_change=(lambda **kw: changes.append(kw)) if changes is not None else None)


def _filed(db):
    with db._get_connection() as conn:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT al.title, ar.name FROM lib2_albums al JOIN lib2_artists ar ON ar.id=al.primary_artist_id")}


def _artists(db):
    with db._get_connection() as conn:
        return {r[0] for r in conn.execute("SELECT name FROM lib2_artists")}


def _credits(db):
    with db._get_connection() as conn:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT t.title, ar.name FROM lib2_tracks t JOIN lib2_track_artists ta ON ta.track_id=t.id"
            " JOIN lib2_artists ar ON ar.id=ta.artist_id")}


def test_each_album_is_proposed_and_nothing_changes_before_a_yes(world):
    db, written = world
    before, findings = _filed(db), []
    result = get_all_jobs()["unknown_artist_fixer"]().scan(_context(db, findings))
    assert result.findings_created == 3 and not result.errors
    assert {(f["details"]["current_artist"], f["details"]["corrected_artist"]) for f in findings} == {
        ("[1984] Forever Young", "Alphaville"), ("[2011] Avicii Presents Strictly Miami", "Various Artists"),
        ("[2003] Trouble", "Akon")}
    assert all(f["entity_type"] == "album" for f in findings)
    assert _filed(db) == before and written == []


def test_a_yes_files_the_album_and_the_false_artist_goes(world):
    db, written = world
    findings = []
    get_all_jobs()["unknown_artist_fixer"]().scan(_context(db, findings))
    worker = RepairWorker(db)
    for finding in findings:
        outcome = worker._execute_fix("unknown_artist", finding["entity_type"], finding["entity_id"],
                                      finding["file_path"], finding["details"])
        assert outcome["success"], outcome
    assert _filed(db) == {"Forever Young (Super Deluxe Edition)": "Alphaville", "Strictly Miami": "Various Artists",
                          "Trouble": "Akon", "Dummy": "Portishead"}
    assert not [name for name in _artists(db) if names_a_release(name)]
    # every song keeps its own artist; the one that named the folder got its own
    assert _credits(db) == {"Big in Japan": "Alphaville", "Sounds Like a Melody": "Alphaville",
                            "Fallen Angel": "Alphaville", "Sinfonia": "Dennis Ferrer", "Street Dancer": "Avicii",
                            "Hey Hey": "Chris Lake", "Locked Up": "Akon", "Lonely": "Akon", "Roads": "Portishead"}
    with db._get_connection() as conn:
        kept = conn.execute("SELECT image_url, spotify_id FROM lib2_albums WHERE title LIKE 'Forever%'").fetchone()
        assert tuple(kept) == ("https://cdn.example/fy.jpg", "sp-fy")   # the album's own row moved
        roles = conn.execute("SELECT ar.name, aa.role FROM lib2_album_artists aa JOIN lib2_artists ar"
                             " ON ar.id=aa.artist_id JOIN lib2_albums al ON al.id=aa.album_id"
                             " WHERE al.title LIKE 'Forever%'").fetchall()
        assert [tuple(r) for r in roles] == [("Alphaville", "primary")]
    # the files: the album artist only, and the artist where that was wrong too
    assert sorted((len(ids), fields) for ids, fields in written) == [
        (2, ("album_artist", "artist")), (3, ("album_artist",)), (3, ("album_artist",))]
    # asked again, it answers and changes nothing
    again = worker._execute_fix("unknown_artist", "album", findings[0]["entity_id"],
                                findings[0]["file_path"], findings[0]["details"])
    assert again["success"]
    findings.clear()
    assert get_all_jobs()["unknown_artist_fixer"]().scan(_context(db, findings)).findings_created == 0


def test_an_album_the_artist_already_has_becomes_one(world, tmp_path):
    db, written = world
    with db._get_connection() as conn:
        mine = _album(conn, tmp_path, "Alphaville", "Forever Young (Super Deluxe Edition)", [("Lies", "Alphaville")])
        conn.commit()
    findings = []
    get_all_jobs()["unknown_artist_fixer"]().scan(_context(db, findings))
    finding = next(f for f in findings if f["details"]["corrected_artist"] == "Alphaville")
    assert RepairWorker(db)._execute_fix("unknown_artist", "album", finding["entity_id"], None,
                                         finding["details"])["success"]
    with db._get_connection() as conn:
        rows = conn.execute("SELECT al.id, COUNT(t.id) FROM lib2_albums al JOIN lib2_tracks t ON t.album_id=al.id"
                            " WHERE al.title LIKE 'Forever%' GROUP BY al.id").fetchall()
    assert [r[1] for r in rows] == [4]
    assert mine and len(written[-1][0]) == 3


def test_with_dry_run_off_the_run_does_it(world):
    db, _written = world
    changes = []
    result = get_all_jobs()["unknown_artist_fixer"]().scan(_context(db, [], dry_run=False, changes=changes))
    assert result.auto_fixed == 3 and not result.errors
    assert not [name for name in _artists(db) if names_a_release(name)]
    assert {c["entity_type"] for c in changes} == {"album"}


def test_two_artists_half_each_is_left_for_a_person(tmp_path):
    db = MusicDatabase(str(tmp_path / "m.db"))
    with db._get_connection() as conn:
        _album(conn, tmp_path, "[2001] Split", "Split", [("a", "One"), ("b", "Two")])
        conn.commit()
    findings = []
    get_all_jobs()["unknown_artist_fixer"]().scan(_context(db, findings))
    assert findings == [] and _filed(db) == {"Split": "[2001] Split"}


def test_a_failed_move_leaves_the_album_as_it_was(world, monkeypatch):
    db, written = world
    before, credits = _filed(db), _credits(db)
    monkeypatch.setattr("core.library2.release_artist_repair._rehome",
                        lambda *_a: (_ for _ in ()).throw(RuntimeError("no")))
    findings = []
    get_all_jobs()["unknown_artist_fixer"]().scan(_context(db, findings))
    outcome = RepairWorker(db)._execute_fix("unknown_artist", "album", findings[0]["entity_id"], None,
                                            findings[0]["details"])
    assert not outcome["success"]
    assert _filed(db) == before and _credits(db) == credits and written == []
