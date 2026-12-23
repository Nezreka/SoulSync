"""#2074: Use File Tags for the whole library, as a job. One finding per
album whose files say something the Library does not; approving it runs the
album's own Use file tags."""

from __future__ import annotations

import pytest

from core.repair_jobs.base import JobContext
from core.repair_jobs.use_file_tags import UseFileTagsJob, describe_plan
from core.repair_worker import RepairWorker
from tests.library2.test_tags_to_library_2070 import _best_of, lib  # noqa: F401


def _wire(lib, monkeypatch, tags):  # noqa: F811
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path", lambda p, **_k: p)
    monkeypatch.setattr(
        "core.tag_writer.read_file_tags",
        lambda path: tags.get(path.rsplit("/", 1)[-1].removesuffix(".flac"), {}))
    subjects = [
        {"album_id": lib["album"], "track_id": track_id, "file_id": n + 1,
         "path": f"/m/{title}.flac", "album_title": "The Very Best of Aerosmith",
         "album_artist_name": "Aerosmith", "artist_name": "Aerosmith",
         "artist_id": lib["artist"], "owner_profile_id": None}
        for n, (title, track_id) in enumerate(lib["tracks"].items())]
    monkeypatch.setattr(
        "core.library2.maintenance_subjects.active_file_subjects", lambda *_a, **_k: subjects)


def _scan(lib):  # noqa: F811
    findings = []
    result = UseFileTagsJob().scan(JobContext(
        db=lib["db"], config_manager=None, transfer_folder="/m",
        create_finding=lambda **kw: findings.append(kw) or True))
    return result, findings


def _worker(lib):  # noqa: F811
    worker = object.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = lib["db"], None, "/m"
    return worker


SAME = {name: _best_of(title=name, track_number=str(n))
        for n, name in ((1, "Pink"), (2, "Dream On"), (3, "Crazy"))}


def test_an_album_that_already_matches_its_files_is_not_reported(lib, monkeypatch):  # noqa: F811
    _wire(lib, monkeypatch, SAME)
    result, findings = _scan(lib)
    assert findings == []
    assert result.scanned == 1 and result.skipped == 1 and result.errors == 0


def test_a_differing_album_is_one_finding_that_says_what_would_change(lib, monkeypatch):  # noqa: F811
    tags = {name: {**value, "year": "2005"} for name, value in SAME.items()}
    tags["Pink"] = {**tags["Pink"], "title": "Pink (Remastered)"}
    _wire(lib, monkeypatch, tags)
    result, findings = _scan(lib)
    assert result.findings_created == 1
    finding = findings[0]
    assert finding["finding_type"] == "file_tags_differ"
    assert finding["entity_id"] == f"lib2:{lib['album']}"
    assert finding["title"] == "File tags differ: The Very Best of Aerosmith by Aerosmith"
    assert 'Year becomes "2005"' in finding["description"]
    assert '"Pink": title becomes "Pink (Remastered)"' in finding["details"]["changes"]


def test_approving_it_makes_the_library_say_what_the_files_say(lib, monkeypatch):  # noqa: F811
    tags = {name: {**value, "year": "2005"} for name, value in SAME.items()}
    tags["Pink"] = {**tags["Pink"], "title": "Pink (Remastered)"}
    _wire(lib, monkeypatch, tags)
    _, findings = _scan(lib)
    out = _worker(lib)._fix_file_tags_differ(
        "album", findings[0]["entity_id"], None, findings[0]["details"])
    assert out["success"], out
    assert out["action"] == "used_file_tags"
    # the second look finds nothing left to say, and so does the second approve
    assert _scan(lib)[1] == []
    again = _worker(lib)._fix_file_tags_differ(
        "album", findings[0]["entity_id"], None, findings[0]["details"])
    assert again["action"] == "already_matching"


def test_a_legacy_finding_is_refused(lib):  # noqa: F811
    assert not _worker(lib)._fix_file_tags_differ("album", "41", None, {})["success"]


def test_describe_plan_leads_with_the_album_then_moves_then_tracks():
    plan = {
        "albums": [{"rename": "Nine Lives",
                    "changes": [{"field": "genres", "label": "Genre", "file": ["Rock", "Hard Rock"]}]}],
        "tracks": [
            {"title": "Pink", "move": {"album_title": "Nine Lives"}, "changes": []},
            {"title": "Crazy", "move": None,
             "changes": [{"field": "track_number", "label": "Track #", "file": 3}]}],
    }
    assert describe_plan(plan) == [
        'album title becomes "Nine Lives"', 'genre becomes "Rock, Hard Rock"',
        '1 track moves to "Nine Lives"', '"Crazy": track # becomes "3"']
    assert describe_plan({"albums": [], "tracks": []}) == []


def _library(lib, **values):  # noqa: F811
    lib["conn"].execute(f"UPDATE lib2_albums SET {', '.join(f'{k}=?' for k in values)} WHERE id=?",
                        (*values.values(), lib["album"]))
    lib["conn"].commit()


@pytest.mark.parametrize("library,said", [
    # one genre whose name has a slash, and the same genres in another order
    ({"genres": '["Rap/Hip Hop"]'}, {"genre": "Rap/Hip Hop"}),
    ({"genres": '["Rock", "Hard Rock"]'}, {"genre": "Hard Rock, Rock"}),
    # Re-tag leaves the file its extra genres, so the two agree
    ({"genres": '["Rock"]'}, {"genre": "Rock; Glam Rock"}),
    # the file names the first release, which the library knows as such
    ({"year": 2024, "release_date": "2024-02-09", "original_release_date": "2021-02-05"}, {"year": "2021-02-05"}),
    ({"year": 2024, "release_date": "2024-02-09", "original_release_date": "2021-02-05"}, {"year": "2021"}),
    ({"year": 2024, "album_type": "compilation", "original_release_date": "2021-02-05"}, {"year": "2021"}),
    # a year padded to the first of January says no day
    ({"year": 2009, "release_date": "2009-06-16"}, {"year": "2009-01-01"}),
])
def test_what_retag_calls_settled_is_no_finding_the_other_way(lib, monkeypatch, library, said):  # noqa: F811
    """both jobs compare the same file with the same album: a file Re-tag has
    just written, or leaves alone, must not come back as "file tags differ\""""
    _library(lib, **library)
    _wire(lib, monkeypatch, {name: {**value, **said} for name, value in SAME.items()})
    assert _scan(lib)[1] == []


@pytest.mark.parametrize("library,said,change", [
    ({"genres": '["Pop"]'}, {"genre": "Rap/Hip Hop"}, 'genre becomes "Rap/Hip Hop"'),
    ({"genres": "[]"}, {"genre": "Rock"}, 'genre becomes "Rock"'),
    ({"year": 2009, "release_date": "2009-01-01"}, {"year": "2009-06-16"}, 'release date becomes "2009-06-16"'),
    ({"year": 2001, "release_date": "2001-09-03"}, {"year": "2002-01-01"}, 'year becomes "2002"'),
    ({"year": 2024, "release_date": "2024-02-09", "original_release_date": "2021-02-05"}, {"year": "2019-05-05"},
     'release date becomes "2019-05-05"'),
])
def test_what_really_differs_stays_a_finding(lib, monkeypatch, library, said, change):  # noqa: F811
    _library(lib, **library)
    _wire(lib, monkeypatch, {name: {**value, **said} for name, value in SAME.items()})
    lines = _scan(lib)[1][0]["details"]["changes"]
    assert change in lines and not any("-01-01" in line for line in lines)


def test_the_albums_own_action_still_takes_every_genre_and_the_finding_only_what_it_showed(lib, monkeypatch):  # noqa: F811
    from core.library2 import tags_to_library
    _library(lib, genres='["Rock"]')
    _wire(lib, monkeypatch, {name: {**value, "year": "2005", "genre": "Rock; Glam Rock"}
                             for name, value in SAME.items()})
    ids = list(lib["tracks"].values())
    assert [c["field"] for c in tags_to_library.plan(lib["db"], ids)["albums"][0]["changes"]] == ["year", "genres"]
    finding = _scan(lib)[1][0]
    assert finding["details"]["changes"] == ['year becomes "2005"']
    assert _worker(lib)._fix_file_tags_differ("album", finding["entity_id"], None, finding["details"])["success"]
    from core.library2.metadata_overrides import get_field_overrides
    assert set(get_field_overrides(lib["conn"], entity_type="release_group", entity_id=lib["album"])) == {"year"}


def test_a_finding_whose_difference_is_gone_is_closed(lib, monkeypatch):  # noqa: F811
    conn = lib["conn"]
    conn.execute("CREATE TABLE IF NOT EXISTS repair_findings(id INTEGER PRIMARY KEY, job_id TEXT, finding_type TEXT,"
                 " entity_type TEXT, entity_id TEXT, status TEXT, user_action TEXT, resolved_at TEXT, updated_at TEXT)")
    conn.executemany("INSERT INTO repair_findings(job_id,finding_type,entity_type,entity_id,status)"
                     " VALUES('use_file_tags','file_tags_differ','album',?,'pending')",
                     [(f"lib2:{lib['album']}",), ("lib2:999",)])
    conn.commit()
    status = lambda: [r[0] for r in conn.execute("SELECT status FROM repair_findings ORDER BY id")]  # noqa: E731
    _wire(lib, monkeypatch, {**SAME, "Crazy": {"error": "unreadable"}})
    _scan(lib)
    assert status() == ["pending", "pending"]
    _wire(lib, monkeypatch, SAME)
    _scan(lib)
    assert status() == ["resolved", "pending"]
