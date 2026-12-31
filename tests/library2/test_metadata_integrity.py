"""The Metadata Check: what a refresh wrote before it was held to the recording
on disk is found from what the library already knows, and put right."""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from core.library2 import integrity
from core.library2.field_history import adopt_backup, changes, revert, runs, written_by
from core.repair_jobs import metadata_integrity as job
from database.music_database import MusicDatabase


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "music.db"))


def _do(db, *statements):
    with closing(db._get_connection()) as conn:
        for sql, *params in statements:
            conn.execute(sql, params)
        conn.commit()


def _library(db):
    _do(db, ("INSERT INTO lib2_artists(id, name, name_key) VALUES(1, 'Oda Finch', 'oda finch')",),
        ("INSERT INTO lib2_albums(id, primary_artist_id, title, album_type, year, release_date)"
         " VALUES(1, 1, 'Lanterns', 'album', 1981, '1981-03-02')",))


def _song(db, song_id=1, title="Paper Boats", length=244000, *, tags=None, claims=None, ids=None):
    _do(db, ("INSERT INTO lib2_tracks(id, album_id, title, duration, track_number, enrichment, external_ids)"
             " VALUES(?, 1, ?, ?, ?, ?, ?)", song_id, title, length, song_id, json.dumps(claims or {}),
             json.dumps(ids if ids is not None else {s: c["provider_entity_id"] for s, c in (claims or {}).items()})),
        ("INSERT INTO lib2_track_files(track_id, path, tags_json) VALUES(?, ?, ?)", song_id, f"/m/{song_id}.flac",
         json.dumps({"title": title, "artist": "Oda Finch", "duration_ms": length, **(tags or {})})))


DEEZER = {"provider_entity_id": "dz-1", "title": "Paper Boats", "duration_ms": 243000}
REMIX = {"provider_entity_id": "it-1", "title": "Paper Boats (Wren Remix)", "duration_ms": 201000}


def _poison(db, run_id="repair:7", **values):
    """what the re-tag did"""
    with written_by("repair:library_retag", run_id):
        _do(db, *((f"UPDATE lib2_{table}s SET {field}=? WHERE id=?", value, row)
                  for (table, row, field), value in values.pop("rows").items()))


def _look(db, look, row=1):
    with closing(db._get_connection()) as conn:
        return look(conn, row)


def _row(db, table="track", row=1):
    with closing(db._get_connection()) as conn:
        return dict(conn.execute(f"SELECT * FROM lib2_{table}s WHERE id=?", (row,)).fetchone())


def _fix(db, finding_type, entity_id, details):
    with written_by(f"finding:{finding_type}", "finding:1"):
        kind = {job.SONG: "track", job.ALBUM: "album", job.RUN: "run"}[finding_type]
        return job.apply(db, kind, entity_id, details)


# ── songs ────────────────────────────────────────────────────────────────────

def test_the_remix_goes_and_the_song_gets_its_name_back(db):
    _library(db)
    _song(db, claims={"deezer": DEEZER, "itunes": REMIX})
    _poison(db, rows={("track", 1, "title"): REMIX["title"], ("track", 1, "duration"): REMIX["duration_ms"]})
    found = _look(db, integrity.look_at_song)
    assert [s["service"] for s in found["strangers"]] == ["itunes"]
    assert (found["title"]["was"], found["title"]["from"]) == ("Paper Boats", "history")
    assert (found["duration"]["now"], found["duration"]["was"]) == (201000, 244000)

    out = _fix(db, job.SONG, "lib2:1", found)
    assert out["success"] and out["tracks"] == [1]
    row = _row(db)
    assert (row["title"], row["duration"], json.loads(row["external_ids"])) == ("Paper Boats", 244000, {"deezer": "dz-1"})
    assert _look(db, integrity.look_at_song) is None
    assert not _fix(db, job.SONG, "lib2:1", found)["success"], "a second approval has nothing to do"


def test_without_a_history_the_file_says_its_name(db):
    """poisoned before there was a history"""
    _library(db)
    _song(db, claims={"itunes": REMIX}, tags={"title": "Paper Boats"}, title="Paper Boats (Wren Remix)")
    assert _look(db, integrity.look_at_song)["title"] == {
        "now": "Paper Boats (Wren Remix)", "was": "Paper Boats", "from": "file"}


def test_the_title_goes_back_to_the_files_words(db):
    """it is the stranger's, and the file has another"""
    _library(db)
    cut = {**REMIX, "title": "Paper Boats (Extended Harbour Mix)"}
    _song(db, title=cut["title"], tags={"title": "Paper Boats (with Wren)"}, claims={"deezer": DEEZER, "itunes": cut})
    assert _look(db, integrity.look_at_song)["title"]["was"] == "Paper Boats (with Wren)", "the file's words, not a source's"


def test_a_file_called_a_remix_with_the_songs_length_is_nobodys_to_rename(db):
    """a wrong download, or a remix as long as the song: the plain song's
    length proves neither. only the history could tell"""
    _library(db)
    _song(db, title="Paper Boats (Wren Remix)", claims={"deezer": DEEZER, "itunes": REMIX})
    assert _look(db, integrity.look_at_song) is None
    _song(db, 2, title="Paper Boats", claims={"deezer": DEEZER, "itunes": REMIX})
    _poison(db, rows={("track", 2, "title"): REMIX["title"]})
    _do(db, ("UPDATE lib2_track_files SET tags_json=json_set(tags_json, '$.title', ?) WHERE track_id=2", REMIX["title"]))
    assert _look(db, integrity.look_at_song, 2)["title"]["was"] == "Paper Boats", "here it does"


@pytest.mark.parametrize("journal", [True, False], ids=["history", "file"])
def test_a_heal_is_final(db, journal):
    """whatever it was put right from: the next look finds nothing, the wrong
    values are not written again, and not a "before" to go back to"""
    from core.library2.field_history import refused
    _library(db)
    wrong = {"title": REMIX["title"], "length": REMIX["duration_ms"]}
    _song(db, claims={"deezer": DEEZER, "itunes": REMIX}, tags={"title": "Paper Boats", "duration_ms": 244000},
          **({} if journal else wrong))
    if journal:
        _poison(db, rows={("track", 1, "title"): wrong["title"], ("track", 1, "duration"): wrong["length"]})
    done = _fix(db, job.SONG, "lib2:1", _look(db, integrity.look_at_song))
    assert done["success"] and (_row(db)["title"], _row(db)["duration"]) == ("Paper Boats", 244000)
    assert _look(db, integrity.look_at_song) is None
    with closing(db._get_connection()) as conn:
        assert refused(conn, "track", 1, "title", wrong["title"]) and refused(conn, "track", 1, "duration", wrong["length"])
        assert not revert(conn, entity=("track", 1), dry_run=True)["reverted"]
        revert(conn, run_id="finding:1", fields=["title", "duration"])   # but somebody can take the heal back
        conn.commit()
    assert (_row(db)["title"], _row(db)["duration"]) == (wrong["title"], wrong["length"])
    found = _look(db, integrity.look_at_song)
    assert not found or not {"title", "duration"} & set(found), "and it stays taken back"


def test_a_remix_that_is_a_remix(db):
    _library(db)
    _song(db, title="Paper Boats (Wren Remix)", length=201000,
          claims={"itunes": REMIX, "deezer": {**DEEZER, "title": "Paper Boats", "duration_ms": 201000}})
    assert _look(db, integrity.look_at_song) is None


def test_a_file_none_of_its_sources_has_is_left_alone(db):
    _library(db)
    _song(db, length=260000, claims={"deezer": DEEZER, "itunes": {**DEEZER, "provider_entity_id": "it-1"}})
    assert _look(db, integrity.look_at_song) is None


def test_a_match_made_by_hand_is_not_a_finding(db):
    from core.library2.match_status import set_library_v2_match
    _library(db)
    _song(db, claims={"deezer": DEEZER, "itunes": REMIX})
    with closing(db._get_connection()) as conn:
        set_library_v2_match(conn, "track", 1, "itunes", "it-1", actor="user", origin="manual")
        conn.commit()
    assert _look(db, integrity.look_at_song) is None


def test_a_match_that_left_only_its_id_is_looked_up(db):
    """a worker's match by name stores the id alone. what the source said is in
    the cache, and an id nobody knows anything about stays"""
    _library(db)
    for song in (1, 2, 3):
        _song(db, song, claims={"deezer": {**DEEZER, "provider_entity_id": f"dz-{song}"}},
              ids={"deezer": f"dz-{song}", "musicbrainz": f"mb-{song}", "spotify": f"sp-{song}"})
    _do(db, *(("INSERT INTO musicbrainz_cache(entity_type, entity_name, artist_name, musicbrainz_id, metadata_json)"
               " VALUES('recording', 'Paper Boats', ?, ?, ?)", str(song), f"mb-{song}",
               json.dumps({"title": "Paper Boats", "length": length})) for song, length in ((1, 262000), (2, 244500))),
        ("INSERT INTO metadata_cache_entities(source, entity_type, entity_id, name, duration_ms, raw_json)"
         " VALUES('spotify', 'track', 'sp-2', 'Paper Boats - Wren Remix', 244000, '{}')",))
    assert [(s["service"], s["id"]) for s in _look(db, integrity.look_at_song)["strangers"]] == [("musicbrainz", "mb-1")]
    assert [s["service"] for s in _look(db, integrity.look_at_song, 2)["strangers"]] == ["spotify"]
    assert _look(db, integrity.look_at_song, 3) is None

    _fix(db, job.SONG, 1, _look(db, integrity.look_at_song))
    assert _look(db, integrity.look_at_song) is None
    assert json.loads(_row(db)["external_ids"]) == {"deezer": "dz-1", "spotify": "sp-1"}


def test_a_title_the_scan_took_from_the_file_is_meant(db):
    """#2549 the other way round: the plain title was wrong, the scan healed it"""
    _library(db)
    _song(db, title="Paper Boats", tags={"title": "Paper Boats (Instrumental)"})
    _do(db, ("INSERT INTO lib2_title_heals(track_id, old_title, new_title)"
             " VALUES(1, 'Paper Boats', 'Paper Boats (Instrumental)')",),
        ("UPDATE lib2_tracks SET title='Paper Boats (Instrumental)' WHERE id=1",))
    assert _look(db, integrity.look_at_song) is None


def test_a_title_the_scan_brought_back_is_not(db):
    """the wrong name was taken back and the scan took it from the file again"""
    _library(db)
    _song(db)
    wrong = "Paper Boats (Speed Up)"
    _poison(db, rows={("track", 1, "title"): wrong})
    with closing(db._get_connection()) as conn, conn:
        revert(conn, entity=("track", 1), fields=["title"])
    _do(db, ("UPDATE lib2_track_files SET tags_json=json_set(tags_json, '$.title', ?)", wrong),
        ("UPDATE lib2_tracks SET title=? WHERE id=1", wrong),
        ("INSERT INTO lib2_title_heals(track_id, old_title, new_title) VALUES(1, 'Paper Boats', ?)", wrong))
    found = _look(db, integrity.look_at_song)
    assert found["title"]["was"] == "Paper Boats"
    _fix(db, job.SONG, "lib2:1", found)
    assert _row(db)["title"] == "Paper Boats" and _look(db, integrity.look_at_song) is None


def test_somebody_approves_what_they_saw(db):
    _library(db)
    _song(db, claims={"deezer": DEEZER, "itunes": REMIX})
    _poison(db, rows={("track", 1, "title"): REMIX["title"]})
    seen = _look(db, integrity.look_at_song)
    out = _fix(db, job.SONG, "lib2:1", {**seen, "title": {**seen["title"], "was": "Paper Planes"}})
    assert not out["success"] and _row(db)["title"] == REMIX["title"]


# ── albums ───────────────────────────────────────────────────────────────────

def test_an_albums_year_that_moved_later(db):
    _library(db)
    _song(db)
    _poison(db, rows={("album", 1, "year"): 2026, ("album", 1, "release_date"): "2026-01-28",
                      ("album", 1, "label"): "Saltworks"})
    found = _look(db, integrity.look_at_album)
    assert {c["field"]: c["was"] for c in found["changes"]} == {"year": 1981, "release_date": "1981-03-02"}
    out = _fix(db, job.ALBUM, "lib2:1", found)
    assert out["success"] and out["tracks"] == [1]
    row = _row(db, "album")
    assert (row["year"], row["release_date"], row["label"]) == (1981, "1981-03-02", "Saltworks")


@pytest.mark.parametrize("sql", [
    "UPDATE lib2_albums SET year=1980, release_date='1980-11-01'",   # earlier: the original's
    "UPDATE lib2_albums SET release_date='1981-09-02'",              # the same year
    "UPDATE lib2_albums SET title='lanterns'",                       # spelled another way
    "UPDATE lib2_albums SET year=2026, canonical_locked=1",          # pinned to that release by hand
])
def test_album_changes_that_are_fine(db, sql):
    _library(db)
    _song(db)
    _do(db, (sql,))
    assert _look(db, integrity.look_at_album) is None


# ── runs ─────────────────────────────────────────────────────────────────────

def _many(db, count, run_id, title="Song {} (Live)"):
    for i in range(1, count + 1):
        _song(db, i, f"Song {i}")
    _poison(db, run_id, rows={("track", i, "title"): title.format(i) for i in range(1, count + 1)})


def test_a_run_that_rewrote_the_library_is_named_and_taken_back(db):
    _library(db)
    _many(db, 12, "repair:9", title="SONG {}")   # every single one looks harmless
    with closing(db._get_connection()) as conn:
        assert not list(integrity.mass_changes(conn, least=13))
        run, = integrity.mass_changes(conn, least=12)
    assert (run["run_id"], run["writer"], run["replaced"]) == ("repair:9", "repair:library_retag", {"track title": 12})
    _do(db, ("UPDATE lib2_tracks SET title='Mine' WHERE id=3",))
    out = _fix(db, job.RUN, "repair:9", run)
    assert out["success"] and "11 values put back" in out["message"] and "1 have changed since" in out["message"]
    assert (_row(db, row=1)["title"], _row(db, row=3)["title"]) == ("Song 1", "Mine")
    with closing(db._get_connection()) as conn:
        assert not list(integrity.mass_changes(conn, least=2)), "neither the run nor its rollback is one now"


def test_filling_in_is_no_mass_change(db):
    _library(db)
    for i in range(1, 6):
        _song(db, i, f"Song {i}")
    _do(db, ("UPDATE lib2_tracks SET duration=NULL",))
    _poison(db, "repair:3", rows={("track", i, "duration"): 200000 for i in range(1, 6)})
    with closing(db._get_connection()) as conn:
        assert [r["run_id"] for r in runs(conn) if r["run_id"] == "repair:3"]
        assert not list(integrity.mass_changes(conn, least=3))


# ── the job ──────────────────────────────────────────────────────────────────

class _Context:
    scope = None

    def __init__(self, db):
        self.db, self.found = db, []

    def check_stop(self):
        return False

    wait_if_paused = check_stop
    update_progress = None

    def create_finding(self, **finding):
        json.dumps(finding["details"])
        self.found.append(finding)
        return True


def test_the_job_reads_and_changes_nothing(db):
    _library(db)
    _song(db, claims={"deezer": DEEZER, "itunes": REMIX})
    _song(db, 2, "Harbour Lights")
    _poison(db, rows={("track", 1, "title"): REMIX["title"], ("album", 1, "year"): 2026})
    with closing(db._get_connection()) as conn:
        before = "\n".join(conn.iterdump())
    context = _Context(db)
    result = job.MetadataIntegrityJob().scan(context)
    with closing(db._get_connection()) as conn:
        assert "\n".join(conn.iterdump()) == before
    assert (result.scanned, result.findings_created) == (2, 2)
    song, album = context.found
    assert (song["finding_type"], song["entity_id"], album["finding_type"]) == (job.SONG, "lib2:1", job.ALBUM)
    assert 'goes back to "Paper Boats"' in song["description"] and "was 1981 and became 2026" in album["description"]


def test_a_backup_tells_what_was_there_before_the_history(db, tmp_path):
    """the wave came first, the history after: one old backup is enough"""
    import shutil
    import sqlite3
    _library(db)
    _song(db)
    backup = str(tmp_path / "old.db")
    with closing(db._get_connection()) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    shutil.copy(db.database_path, backup)
    raw = sqlite3.connect(db.database_path)
    raw.execute("DROP TRIGGER trg_lib2_fieldhist_album_year")
    raw.execute("UPDATE lib2_albums SET year=2026")
    raw.commit()
    raw.close()
    assert _look(db, integrity.look_at_album) is None
    with closing(db._get_connection()) as conn:
        adopt_backup(conn, backup, label="old")
        conn.commit()
    found = _look(db, integrity.look_at_album)
    assert [(c["field"], c["was"], c["now"]) for c in found["changes"]] == [("year", 1981, 2026)]
    assert _fix(db, job.ALBUM, "lib2:1", found)["success"] and _row(db, "album")["year"] == 1981


def test_a_heal_can_be_taken_back_like_anything_else(db):
    _library(db)
    _song(db, claims={"deezer": DEEZER, "itunes": REMIX})
    _poison(db, rows={("track", 1, "title"): REMIX["title"]})
    _fix(db, job.SONG, "lib2:1", _look(db, integrity.look_at_song))
    with closing(db._get_connection()) as conn:
        healed = changes(conn, entity_type="track", entity_ids=[1], fields=["title"])[0]
        assert (healed["run_id"], healed["new_value"]) == ("finding:1", "Paper Boats")
        revert(conn, run_id="finding:1", fields=["title"])
        conn.commit()
    assert _row(db)["title"] == REMIX["title"]
    assert _look(db, integrity.look_at_song) is None, "and it isn't found again: somebody meant it"
