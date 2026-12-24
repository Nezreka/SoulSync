"""a duplicate review held every file's full subject, metadata contexts and tag
snapshot included, for the two dozen fields it compares. it reads the library a
chunk of albums at a time now and keeps those fields; a run with a file scope
reads only the albums holding its files. what it finds is the same."""

import json
import os
from contextlib import closing

import pytest

from core.library2 import duplicate_review, maintenance_subjects
from core.repair_jobs import native_duplicate_detector as job_module
from core.repair_jobs.base import JobContext
from tests.library2.test_native_duplicate_review import copy, library, review  # noqa: F401


def _sql(library, *statements):
    with closing(library[0]._get_connection()) as conn:
        for sql, args in statements:
            conn.execute(sql, args)
        conn.commit()


def _load(library, **kw):
    return duplicate_review._load_files(library[0], library[1], playlist_membership={}, **kw)


def _count_reads(monkeypatch):
    """the ``file_ids`` of every subject read, under each name it has"""
    reads, real = [], maintenance_subjects.active_file_subjects

    def counting(*args, **kwargs):
        reads.append(kwargs.get("file_ids"))
        return real(*args, **kwargs)
    for module in (maintenance_subjects, duplicate_review, job_module):
        monkeypatch.setattr(module, "active_file_subjects", counting)
    return reads


@pytest.fixture
def songs(library):  # noqa: F811
    """pairs inside an album and across albums, some of them protected, filed
    in another order than the albums'"""
    out = {}
    out["flac"] = copy(library, album="One", track_number=3)
    out["single"] = copy(library, album="Single", fmt="mp3", bitrate=320, primary_manual=1)
    out["mp3"] = copy(library, album="One", fmt="mp3", bitrate=192, track_number=1)
    out["fuzzy"] = copy(library, album="Two", title="Dreaming Tonight", isrc=None, content_hash="h1")
    out["fuzzy2"] = copy(library, album="Three", title="Dreamin Tonight", isrc=None, musicbrainz_id="mb-1")
    out["live"] = copy(library, album="Two", title="Dreaming Tonight (Live)", isrc=None)
    out["alone"] = copy(library, album="One", title="Alone", isrc=None, track_number=2,
                        genius_lyrics="la la la", spotify_id="sp-1")
    out["comp"] = copy(library, artist="Various Artists", album="Now 99", title="Alright", isrc=None)
    out["own"] = copy(library, artist="Kendrick Lamar", album="Butterfly", title="Alright", isrc=None,
                      retention_json='{"keep": true}')
    out["kept"] = copy(library, artist="Kendrick Lamar", album="Butterfly", title="Other", isrc=None,
                       source="companion", derived_from_file_id=out["own"][1])
    _sql(library,
         ("UPDATE lib2_track_files SET tags_json=? WHERE id<>?", ('{"artist": "Artist"}', out["comp"][1])),
         ("UPDATE lib2_track_files SET tags_json=? WHERE id=?", ('{"artist": "Kendrick Lamar"}', out["comp"][1])),
         ("UPDATE lib2_albums SET image_url='cover.jpg', album_type='album' WHERE title='One'", ()),
         ("INSERT INTO lib2_metadata_overrides(entity_type,entity_id,field_name,value_json)"
          " VALUES('track',?,'title','\"x\"')", (out["mp3"][0],)))
    return out


def test_chunks_find_what_one_whole_read_finds(library, songs, monkeypatch):  # noqa: F811
    # a stand-in reader is asked for the whole library at once
    with monkeypatch.context() as patch:
        patch.setattr(duplicate_review, "active_file_subjects",
                      lambda *a, **k: maintenance_subjects.active_file_subjects(*a, **k))
        whole = review(library)
    default = review(library)
    monkeypatch.setattr(maintenance_subjects, "SUBJECT_CHUNK_FILES", 2)
    chunked = review(library)
    assert [{t["file_id"] for t in c["tracks"]} for c in whole] == [
        {songs[name][1] for name in group}
        for group in (("flac", "single", "mp3"), ("fuzzy", "fuzzy2"), ("comp", "own"))]
    assert json.dumps(chunked) == json.dumps(default) == json.dumps(whole)


def test_a_record_is_the_subject_less_what_the_review_never_reads(library, songs, monkeypatch):  # noqa: F811
    fields = duplicate_review._REVIEW_FIELDS
    subjects = maintenance_subjects.active_file_subjects(library[0], library[1])
    monkeypatch.setattr(maintenance_subjects, "SUBJECT_CHUNK_FILES", 2)
    records = _load(library)
    assert len(records) == len(songs) and len(set(fields)) == len(fields)
    assert [[r[key] for key in fields] for r in records] == [[s[key] for key in fields] for s in subjects]


def test_the_review_never_reads_the_library_at_once(library, songs, monkeypatch):  # noqa: F811
    monkeypatch.setattr(maintenance_subjects, "SUBJECT_CHUNK_FILES", 2)
    reads = _count_reads(monkeypatch)
    assert review(library)
    assert all(reads) and len(reads) > 1
    assert sorted(fid for ids in reads for fid in ids) == sorted(fid for _t, fid, _p in songs.values())
    # an album is never split, so one of three files is a chunk of its own
    assert max(map(len, reads)) == 3


def test_only_a_song_no_credit_names_keeps_its_tags(library, songs):  # noqa: F811
    records = {r["file_id"]: r for r in _load(library)}
    for record in records.values():
        assert not {"provider_lookup_metadata", "genius_lyrics", "spotify_track_id"} & set(record)
    assert [fid for fid, r in records.items() if "tags_json" in r] == [songs["comp"][1]]
    # and it pairs with the performer's own copy through that tag
    assert records[songs["comp"][1]]["artist_names"] == ["kendrick lamar"]
    assert {songs["comp"][1], songs["own"][1]} in [
        {t["file_id"] for t in c["tracks"]} for c in review(library)]


def _file_scope(songs, **more):
    return {**more, "file_paths": [str(songs["flac"][2]), str(songs["mp3"][2])]}


@pytest.mark.parametrize("artist", [{}, {"artist_id": 1, "artist_name": "Artist"}])
def test_a_file_scope_reads_only_its_albums(library, songs, monkeypatch, artist):  # noqa: F811
    monkeypatch.setattr(maintenance_subjects, "SUBJECT_CHUNK_FILES", 2)
    reads = _count_reads(monkeypatch)
    records = _load(library, scope=_file_scope(songs, **artist))
    assert [r["file_id"] for r in records] == [songs["mp3"][1], songs["flac"][1]]
    assert reads == [sorted(songs[name][1] for name in ("flac", "mp3", "alone"))]


def test_a_file_scope_looks_up_only_its_own_files(library, songs):  # noqa: F811
    db = library[0]
    statements, real = [], db._get_connection

    def traced():
        conn = real()
        conn.set_trace_callback(statements.append)
        return conn

    db._get_connection = traced
    try:
        assert len(_load(library, scope=_file_scope(songs))) == 2
    finally:
        db._get_connection = real
    # which albums hold the files is asked of every file, and so is which other
    # row is one of them on disk. nothing else may walk a table
    library_wide = ("SELECT t.album_id, f.id, f.path ", "SELECT id,track_id,path,owner_profile_id,size ")
    selects = [s for s in statements if s.lstrip().upper().startswith(("SELECT", "WITH"))
               and "sqlite_master" not in s]
    narrowed = [s for s in selects if not s.startswith(library_wide)]
    assert len(selects) - len(narrowed) == len(library_wide)
    for table in ("lib2_track_artists", "lib2_metadata_overrides", "lib2_media_server_mappings", "lib2_tracks"):
        assert any(table in s for s in narrowed)
    with closing(real()) as conn:
        for sql in narrowed:
            plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql)]
            assert not [step for step in plan if step.startswith("SCAN ")
                        and not step.startswith("SCAN json_each") and "lib2_" in sql], (sql, plan)


def test_a_file_scope_judges_its_files_like_a_whole_review(library, songs):  # noqa: F811
    _tid, fid, path = songs["flac"]
    # the same file on disk under another name, with another size on record:
    # neither says so, only the disk does
    link = library[2] / "elsewhere.flac"
    os.link(path, link)
    _sql(library,
         ("INSERT INTO lib2_track_files(track_id,path,size,owner_profile_id) VALUES(?,?,999999,9)",
          (songs["alone"][0], str(link))),
         ("UPDATE lib2_track_files SET size=5 WHERE id=?", (fid,)),
         ("UPDATE lib2_tracks SET canonical_track_id=? WHERE id=?", (songs["flac"][0], songs["alone"][0])),
         ("INSERT INTO lib2_media_server_mappings(entity_type,entity_id,server_source,server_id)"
          " VALUES('track',?,'jellyfin','k1')", (songs["mp3"][0],)))
    whole = {r["file_id"]: r for r in _load(library, server_source="plex")}
    scoped = {r["file_id"]: r for r in _load(library, server_source="plex", scope=_file_scope(songs))}
    assert set(scoped) == {fid, songs["mp3"][1]}
    for file_id, record in scoped.items():
        for key in ("protected_reasons", "snapshot", "artist_names"):
            assert record[key] == whole[file_id][key]
    assert whole[fid]["protected_reasons"] == ["canonical_reference", "shared_file_reference"]
    assert whole[songs["mp3"][1]]["protected_reasons"] == ["manual_metadata", "media_server_reference"]


def test_a_file_scope_pairs_by_a_guest_and_by_a_performer(library):  # noqa: F811
    # beside the title, all a pair shares is a name: a guest's credit, or the performer
    # a compilation's song has on its row, with no artist tag in the file
    out = {
        "with": copy(library, artist="Lena Horne", album="Duets", title="Together", isrc=None, credit="Lena Horne"),
        "guest": copy(library, artist="Robyn", album="Solo", title="Together", isrc=None),
        "comp": copy(library, artist="Various Artists", album="Now 99", title="Alright", isrc=None,
                     track_artist="Kendrick Lamar"),
        "own": copy(library, artist="Kendrick Lamar", album="Butterfly", title="Alright", isrc=None)}
    _sql(library, ("INSERT INTO lib2_track_artists(track_id,artist_id,role,position)"
                   " SELECT ?,id,'featured',1 FROM lib2_artists WHERE name='Robyn'", (out["with"][0],)))
    found = review(library, scope={"file_paths": [str(path) for _t, _f, path in out.values()]})
    assert [{t["file_id"] for t in c["tracks"]} for c in found] == [
        {out[name][1] for name in pair} for pair in (("with", "guest"), ("comp", "own"))]


def test_an_empty_file_scope_reads_nothing(library, songs, monkeypatch):  # noqa: F811
    reads, loaded = _count_reads(monkeypatch), []
    with monkeypatch.context() as patch:
        patch.setattr(library[0], "_get_connection", lambda: pytest.fail("asked the library"))
        assert _load(library, scope={"file_paths": []}) == []
    assert review(library, scope={"file_paths": []}, on_files=loaded.append) == []
    assert reads == [] and loaded == [[]]


def test_the_files_are_reported_once_before_they_are_compared(library, songs, monkeypatch):  # noqa: F811
    loaded, compared, real = [], [], duplicate_review._review_files

    def comparing(database, config_manager, files, *args, **kwargs):
        compared.append((files, len(loaded)))
        return real(database, config_manager, files, *args, **kwargs)
    monkeypatch.setattr(duplicate_review, "_review_files", comparing)
    assert review(library, on_files=loaded.append) == review(library)
    assert len(loaded) == 1 and loaded[0] is compared[0][0] and compared[0][1] == 1
    assert {f["file_id"] for f in loaded[0]} == {fid for _t, fid, _p in songs.values()}


def _scan(library, scope=None, **kw):
    """(result, duplicate findings, release findings, progress calls) of one run"""
    findings, progress = [], []
    context = JobContext(
        db=library[0], config_manager=library[1], transfer_folder=str(library[3]), scope=scope,
        create_finding=lambda **f: findings.append(f) or True, playlist_membership=lambda: {},
        report_progress=lambda **p: progress.append((p["phase"], p["total"])),
        update_progress=lambda *done: progress.append(done), **kw)
    result = job_module.NativeDuplicateDetectorJob().scan(context)
    tracks = [f for f in findings if f["finding_type"] == "native_duplicate_tracks"]
    return result, tracks, [f for f in findings if f not in tracks], progress


def _groups(songs, tracks):
    names = {fid: name for name, (_t, fid, _p) in songs.items()}
    return [{names[t["file_id"]] for t in f["details"]["tracks"]} for f in tracks]


@pytest.mark.parametrize("by, files, groups", [
    ("library", 10, [{"flac", "single", "mp3"}, {"fuzzy", "fuzzy2"}, {"comp", "own"}]),
    ("files", 2, [{"flac", "mp3"}]),
    ("name", 7, [{"flac", "single", "mp3"}, {"fuzzy", "fuzzy2"}])])
def test_the_job_never_reads_the_library_at_once(library, songs, monkeypatch, by, files, groups):  # noqa: F811
    scope = {"library": None, "files": _file_scope(songs), "name": {"artist_name": "artist"}}[by]
    monkeypatch.setattr(maintenance_subjects, "SUBJECT_CHUNK_FILES", 2)
    reads = _count_reads(monkeypatch)
    result, tracks, releases, progress = _scan(library, scope)
    assert reads and all(reads) and max(map(len, reads)) == 3
    if by != "name":  # the files behind a name take a pass of their own
        assert len({fid for ids in reads for fid in ids}) == sum(map(len, reads))
    assert _groups(songs, tracks) == groups and result.errors == 0
    assert result.scanned == files + len(releases) and result.findings_created == len(tracks) + len(releases)
    assert progress == [(f"Reviewing {files} native files for duplicates...", files), (0, files), (files, files)]


@pytest.mark.parametrize("by", ["files", "name"])
def test_a_scoped_job_runs_where_the_library_is_too_large_to_hold(library, songs, monkeypatch, by):  # noqa: F811
    monkeypatch.setattr(maintenance_subjects, "MAX_WHOLE_READ_FILES", 0)
    scope = _file_scope(songs) if by == "files" else {"artist_name": "Kendrick Lamar"}
    if by == "name":
        copy(library, artist="Kendrick Lamar", album="Single", title="Other", isrc=None)
    result, tracks, _releases, _progress = _scan(library, scope)
    assert result.errors == 0 and len(tracks) == 1


def test_an_estimate_reads_nothing(library, songs, monkeypatch):  # noqa: F811
    for module, name in ((maintenance_subjects, "active_file_subjects"), (duplicate_review, "active_file_subjects"),
                         (job_module, "active_file_subjects"), (job_module, "find_catalogue_duplicates")):
        monkeypatch.setattr(module, name, lambda *_a, **_k: pytest.fail("read the library"))

    def estimate(scope):
        return job_module.NativeDuplicateDetectorJob().estimate_scope(JobContext(
            db=library[0], config_manager=library[1], transfer_folder=str(library[3]), scope=scope))
    assert estimate(_file_scope(songs)) == estimate(_file_scope(songs, artist_name="Artist")) == 2
    assert estimate({"file_paths": []}) == 0
    assert estimate(None) == len(songs)
    assert estimate({"artist_name": "Artist"}) == 0


def test_an_artists_findings_name_the_files_the_run_read(library, songs, monkeypatch):  # noqa: F811
    # asked for in another order than the albums', with one that is gone
    asked = [str(songs[name][2]) for name in ("fuzzy2", "flac", "single", "mp3", "fuzzy")]
    scope = {"artist_id": 1, "artist_name": "Artist", "file_paths": [*asked, str(library[2] / "gone.flac")]}
    given = json.dumps(scope)
    read = [str(songs[name][2]) for name in ("flac", "mp3", "single", "fuzzy", "fuzzy2")]
    subjects = maintenance_subjects.active_file_subjects(library[0], library[1])
    assert sorted(read) == sorted(asked)
    read = [s["path"] for s in subjects if s["path"] in read]
    assert read != asked
    # a merge makes the job search again: that search is asked for the same files
    library[1].values["repair.jobs.native_duplicate_detector.settings"] = {"auto_merge_catalogue": True}
    monkeypatch.setattr(job_module, "auto_merge_proven", lambda *_a, **_k: {"candidates": [], "merged": 1})
    searches, real = [], job_module.find_duplicate_candidates

    def searching(*args, **kwargs):
        found = real(*args, **kwargs)
        searches.append((kwargs["scope"]["file_paths"], found))
        return found
    monkeypatch.setattr(job_module, "find_duplicate_candidates", searching)
    result, tracks, _releases, progress = _scan(library, scope)
    assert _groups(songs, tracks) == [{"flac", "single", "mp3"}, {"fuzzy", "fuzzy2"}] and result.errors == 0
    for finding in tracks:
        assert finding["details"]["scope"] == {"artist_id": 1, "artist_name": "Artist", "file_paths": read}
    assert len(searches) == 2 and searches[0] == searches[1] and searches[0][0] == read
    assert len(progress) == 3 and json.dumps(scope) == given


def test_a_file_scopes_findings_keep_the_scope_as_asked(library, songs):  # noqa: F811
    scope = _file_scope(songs)
    scope["file_paths"].append(str(library[2] / "gone.flac"))
    _result, tracks, _releases, _progress = _scan(library, scope)
    assert [f["details"]["scope"] for f in tracks] == [scope]


def test_a_stop_during_the_search_ends_the_job_there(library, songs, monkeypatch):  # noqa: F811
    stopped = []
    real = duplicate_review._review_files
    monkeypatch.setattr(duplicate_review, "_review_files", lambda *a, **k: stopped.append(1) or real(*a, **k))
    result, tracks, releases, progress = _scan(library, should_stop=lambda: bool(stopped))
    assert stopped and not tracks and not releases and result.scanned == 0 and result.errors == 0
    assert progress == [(f"Reviewing {len(songs)} native files for duplicates...", len(songs)), (0, len(songs))]
