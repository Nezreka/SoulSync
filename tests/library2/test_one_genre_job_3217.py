"""#3217: the optional tool for the albums from before. it shows both genres and
a new one, writes nothing until somebody applies it, and can be undone."""

import json
from contextlib import closing

import pytest

from core.repair_jobs import get_all_jobs
from core.repair_jobs.base import JobContext
from core.repair_jobs.one_genre import FINDING, OneGenreJob
from core.repair_worker import RepairWorker
from tests.library2.test_one_genre_3217 import (
    PREFER_ITUNES, _age, _album, _another, _genre, _lib, _no_locks_left_over, _say, _scan)  # noqa: F401

BROAD, FINE = ["Metal"], "Nu Metal, Rap Rock"


class MusicBrainz:
    def __init__(self, group=(), release=(), down=False):
        self.group, self.release, self.down, self.asked = list(group), list(release), down, 0

    def _answer(self, **data):
        self.asked += 1
        if self.down:
            from core.lookup_failures import report_lookup_failure
            report_lookup_failure()
            return None
        return data

    def get_release_group(self, mbid, includes=None):
        assert includes == ["genres"]
        return self._answer(genres=self.group)

    def get_release(self, mbid, includes=None):
        assert includes == ["release-groups", "genres"]
        return self._answer(genres=self.release, **{"release-group": {"genres": self.group}})


def _votes(*names):
    return [{"name": name, "count": count} for count, name in enumerate(reversed(names), 1)]


def _before(tmp_path, monkeypatch, genres=BROAD, source="itunes", in_file=FINE, **settings):
    """an album from before: one genre here, another in its file"""
    lib = _lib(tmp_path, monkeypatch, genre=in_file, **settings)
    _say(lib, genres, source)
    _scan(lib)
    return lib


def _sql(lib, *statements):
    with closing(lib.db._get_connection()) as conn, conn:
        for statement in statements:
            conn.execute(statement)


def _run(lib, mb=None, cache=None):
    found = []
    context = JobContext(db=lib.db, transfer_folder=str(lib.path.parent), config_manager=lib.config,
                         mb_client=mb, metadata_cache=cache,
                         create_finding=lambda **finding: found.append(finding) or True)
    result = OneGenreJob().scan(context)
    assert result.errors == 0
    return found, result


def _only(lib, **kw):
    (finding,), _ = _run(lib, **kw)
    return finding["details"]


def test_nobody_gets_it_without_asking():
    job = get_all_jobs()["one_genre"]
    assert job.default_enabled is False and job.auto_fix is False


def test_it_shows_both_and_what_both_would_get(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch)
    (finding,), result = _run(lib)
    details = finding["details"]
    assert result.findings_created == 1 and finding["finding_type"] == FINDING
    assert details["library_genres"] == ["Metal"]
    assert details["file_genres"] == [{"genres": ["Nu Metal", "Rap Rock"], "files": 1}]
    # nobody else was asked: the one source that is known to have said it of this album
    assert (details["new_genres"], details["by"]) == (["Metal"], "itunes")
    assert details["library_v2"]["album_id"] == 1 and details["library_v2"]["track_ids"] == [7]
    # and that is all it did
    assert _album(lib) == (["Metal"], "itunes", None) and _genre(lib.path) == FINE


def test_albums_that_agree_are_no_finding(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch, genres=["rap rock", "Nu Metal"])
    mb = MusicBrainz(group=_votes("polka"))
    _sql(lib, "UPDATE lib2_albums SET musicbrainz_release_group_id='g'")
    assert _run(lib, mb)[0] == [] and mb.asked == 0


def test_one_file_that_differs_is_enough(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch, in_file="Metal")
    assert _run(lib)[0] == []
    _another(lib, 8, "Rock")
    _scan(lib)
    said = _only(lib)["file_genres"]
    assert sorted((s["genres"], s["files"]) for s in said) == [(["Metal"], 1), (["Rock"], 1)]


def test_an_album_of_other_peoples_songs_is_a_compilation_too(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch)
    _sql(lib, "INSERT INTO lib2_artists(id,name) VALUES(2,'Somebody Else')",
         "INSERT INTO lib2_track_artists(track_id,artist_id,role,position) VALUES(7,2,'primary',0)")
    assert _run(lib)[0] == []
    _another(lib, 8, "Rock")                      # half of them is not most of them
    _scan(lib)
    assert len(_run(lib)[0]) == 1


def test_what_musicbrainz_says_of_the_album_comes_first(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch, source=None)
    _sql(lib, "UPDATE lib2_albums SET musicbrainz_id='r'")
    # the group is where people vote, and the one with the most votes leads
    said = MusicBrainz(group=[{"name": "rap rock", "count": 1}, {"name": "nu metal", "count": 9}],
                       release=_votes("polka"))
    assert _only(lib, mb=said)["new_genres"] == ["Nu Metal", "Rap Rock"]
    assert _only(lib, mb=MusicBrainz(release=_votes("rapcore")))["new_genres"] == ["Rapcore"]
    _sql(lib, "UPDATE lib2_albums SET musicbrainz_release_group_id='g'")
    assert _only(lib, mb=said)["by"] == "musicbrainz"


def test_the_preferred_source_answers_alone_here_too(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch, **PREFER_ITUNES)
    _sql(lib, "UPDATE lib2_albums SET musicbrainz_id='r'")
    details = _only(lib, mb=MusicBrainz(group=_votes("nu metal")))
    assert (details["new_genres"], details["by"]) == (["Metal"], "itunes")


def test_the_artists_genres_lose_to_what_the_files_say(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch, genres=["Chiptune"], source="artist", in_file="Soundtrack")
    assert _only(lib)["new_genres"] == ["Soundtrack"]


def test_musicbrainz_out_of_reach_is_no_answer(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch)
    _sql(lib, "UPDATE lib2_albums SET musicbrainz_id='r'")
    found, result = _run(lib, MusicBrainz(down=True))
    assert found == [] and result.skipped == 1
    lib.config.values["repair.jobs.one_genre.settings"] = {"ask_musicbrainz": False}
    mb = MusicBrainz(down=True)
    assert len(_run(lib, mb)[0]) == 1 and mb.asked == 0


@pytest.mark.parametrize("statement", [
    "UPDATE lib2_albums SET genres_locked=1",
    "UPDATE lib2_artists SET name='Various Artists'",
], ids=["locked", "compilation"])
def test_some_albums_are_left_alone(tmp_path, monkeypatch, statement):
    lib = _before(tmp_path, monkeypatch)
    assert len(_run(lib)[0]) == 1
    _sql(lib, statement)
    assert _run(lib)[0] == []


def test_an_album_somebody_gave_a_genre_or_tagged_by_hand_is_left_alone(tmp_path, monkeypatch):
    from core.library2.metadata_overrides import set_field_override
    from database.music_database import MusicDatabase
    lib = _before(tmp_path, monkeypatch)
    _sql(lib, "INSERT INTO manual_metadata_files(path_key,file_path) "
              f"VALUES('{MusicDatabase.manual_path_key(str(lib.path))}','x')")
    assert _run(lib)[0] == []
    _sql(lib, "DELETE FROM manual_metadata_files")
    assert len(_run(lib)[0]) == 1
    with closing(lib.db._get_connection()) as conn, conn:
        set_field_override(conn, entity_type="release_group", entity_id=1, field_name="genres", value=["Mine"])
    assert _run(lib)[0] == []


# ── applied, and taken back ──────────────────────────────────────────────────

def _worker(lib):
    worker = RepairWorker.__new__(RepairWorker)
    worker.db, worker._config_manager = lib.db, lib.config
    worker.transfer_folder = str(lib.path.parent)
    return worker


def _file(lib, details):
    """the finding as the worker stores it"""
    with closing(lib.db._get_connection()) as conn, conn:
        return conn.execute(
            "INSERT INTO repair_findings(job_id,finding_type,entity_type,entity_id,details_json)"
            " VALUES('one_genre',?,'album','lib2:1',?)", (FINDING, json.dumps(details))).lastrowid


def _apply(lib, **changed):
    worker, details = _worker(lib), {**_only(lib), **changed}
    finding = _file(lib, details)
    done = worker._fix_album_genre_differs("album", "lib2:1", None, details)
    if done["success"]:
        worker._save_applied(finding, done.pop("changes"))
        _sql(lib, f"UPDATE repair_findings SET status='resolved' WHERE id={finding}")
    return worker, finding, done


def test_applying_writes_both_and_undo_puts_both_back(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch)
    other, _ = _another(lib, 8, "Rock")
    _scan(lib)
    worker, finding, done = _apply(lib, new_genres=["Rapcore"], by="musicbrainz")
    assert done["success"] and "2 file(s)" in done["message"]
    assert _album(lib) == (["Rapcore"], "musicbrainz", ["Rapcore"])
    assert [_genre(lib.path), _genre(other)] == ["Rapcore", "Rapcore"]
    assert _run(lib)[0] == []                     # one genre now
    for path in (lib.path, other):
        _age(path)
    assert worker.undo_finding(finding)["success"]
    assert _album(lib) == (["Metal"], "itunes", None)
    assert [_genre(lib.path), _genre(other)] == [FINE, "Rock"]


def test_only_the_library_was_wrong(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch)
    worker, finding, done = _apply(lib, new_genres=["Nu Metal", "Rap Rock"], by="musicbrainz")
    assert done["success"] and _album(lib)[0] == ["Nu Metal", "Rap Rock"]
    assert worker.undo_finding(finding)["success"]
    assert _album(lib) == (["Metal"], "itunes", None) and _genre(lib.path) == FINE


def test_a_genre_somebody_chose_since_wins(tmp_path, monkeypatch):
    from core.library2.metadata_overrides import set_field_override
    lib = _before(tmp_path, monkeypatch)
    details = _only(lib)
    with closing(lib.db._get_connection()) as conn, conn:
        set_field_override(conn, entity_type="release_group", entity_id=1, field_name="genres", value=["Mine"])
    done = _worker(lib)._fix_album_genre_differs("album", "lib2:1", None, details)
    assert not done["success"] and done["skipped_by_design"]
    assert _genre(lib.path) == FINE


def test_no_file_written_means_the_library_stays_too(tmp_path, monkeypatch):
    lib = _before(tmp_path, monkeypatch)
    details = {**_only(lib), "new_genres": ["Rapcore"]}
    lib.path.unlink()
    done = _worker(lib)._fix_album_genre_differs("album", "lib2:1", None, details)
    assert not done["success"]
    assert _album(lib) == (["Metal"], "itunes", None)


def test_it_is_never_part_of_a_run_nobody_watches():
    from core.repair_fix_kinds import DECISION, MUSIC_FIX_NATURE
    assert MUSIC_FIX_NATURE[FINDING] == DECISION
