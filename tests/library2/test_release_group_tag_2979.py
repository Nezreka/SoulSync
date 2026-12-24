"""#2979: the MusicBrainz release group id goes into files whenever the
library knows it, so a media server can keep the editions of an album
together. a blank is filled, the file's own is never replaced (unless its
release is)."""
import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from mutagen import File

from core.library2 import retag
from core.metadata.common import get_mutagen_symbols
from core.metadata.musicbrainz_tags import group_goes_in, read_tag, write_tag
from tests.library2.test_retag import _seed_album_with_files

RELEASE, OTHER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
GROUP, OLD = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ID, RG = "MUSICBRAINZ_RELEASE_ID", "MUSICBRAINZ_RELEASEGROUPID"
FORMATS = {"flac": [], "mp3": [], "m4a": ["-c:a", "aac"]}
#: the ways a file is written from the library: Write tags, Re-tag, and Re-tag's
#: "fill missing"
WRITE, RETAG, FILL = None, {"cover_art": "skip"}, {"mode": "fill_missing", "cover_art": "skip"}


@pytest.fixture(scope="module")
def sounds(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg needed for temporary audio")
    folder, made = tmp_path_factory.mktemp("sounds"), {}
    for ext, codec in FORMATS.items():
        made[ext] = folder / f"sound.{ext}"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.2",
                        *codec, str(made[ext])], check=True)
    return made


@pytest.fixture
def lib(imported_conn, legacy_db, tmp_path, sounds, monkeypatch):
    """an album with one song in a real file; ``add`` puts tags in and says
    what the library knows"""
    settings = {}
    cfg = SimpleNamespace(get=lambda key, default=None: settings.get(key, default))
    for place in ("core.metadata.common", "core.metadata.source"):
        monkeypatch.setattr(f"{place}.get_config_manager", lambda: cfg)
    monkeypatch.setattr(retag, "_album_cover_data", lambda *_a: None)

    def add(ext="flac", *, file=(), release=RELEASE, group=GROUP):
        path = tmp_path / f"song.{ext}"
        shutil.copy(sounds[ext], path)
        audio = File(path)
        if audio.tags is None:
            audio.add_tags()
        for tag, value in dict(file).items():
            write_tag(audio, tag, value, get_mutagen_symbols())
        audio.save()
        _artist, album, track = _seed_album_with_files(imported_conn, path=str(path))
        imported_conn.execute("UPDATE lib2_albums SET musicbrainz_id=?, musicbrainz_release_group_id=? WHERE id=?",
                              (release, group, album))
        imported_conn.commit()
        file_id = imported_conn.execute("SELECT id FROM lib2_track_files WHERE track_id=?", (track,)).fetchone()[0]

        def ids():
            read = File(path)
            return {tag: read_tag(read, tag, get_mutagen_symbols()) for tag in (ID, RG)}
        return SimpleNamespace(path=str(path), album=album, track=track, file_id=file_id, ids=ids)
    return SimpleNamespace(add=add, db=legacy_db, conn=imported_conn, settings=settings)


def _rows(lib, song, options=WRITE):
    preview = retag.tag_preview(retag.track_contexts(lib.conn, [song.track]), options=options)
    return {row["file_key"]: row for row in preview[0]["diff"]}


@pytest.mark.parametrize("held,wanted,release,goes", [
    ({}, {RG: GROUP}, None, True),                                                  # a blank
    ({ID: RELEASE}, {ID: RELEASE, RG: GROUP}, RELEASE, True),
    ({ID: OLD.upper()}, {RG: GROUP}, OLD, True),                                    # ids have no case
    ({ID: RELEASE, RG: OLD}, {ID: RELEASE, RG: GROUP}, RELEASE, False),             # the file's own stays
    ({RG: OLD}, {ID: RELEASE, RG: GROUP}, RELEASE, False),
    ({RG: GROUP.upper()}, {RG: GROUP}, None, False),                                # nothing to do
    ({ID: OTHER, RG: OLD}, {ID: RELEASE, RG: GROUP}, RELEASE, True),                # with its release
    ({ID: OTHER}, {ID: RELEASE, RG: GROUP}, RELEASE, True),
    ({ID: OTHER}, {RG: GROUP}, RELEASE, False),                                     # not without it: ids off
    ({ID: OTHER}, {RG: GROUP}, None, False),                                        # whose release is that?
    ({}, {ID: RELEASE}, RELEASE, False),                                            # the library has none
])
def test_when_a_group_goes_into_a_file(held, wanted, release, goes):
    assert group_goes_in(held, wanted, release) is goes


@pytest.mark.parametrize("ext", FORMATS)
@pytest.mark.parametrize("options", [WRITE, RETAG, FILL])
def test_a_file_without_a_group_gets_the_librarys(lib, ext, options):
    song = lib.add(ext, file={ID: RELEASE})
    row = _rows(lib, song, options)[RG]
    assert (row["field"], row["file_value"], row["db_value"]) == ("MUSICBRAINZ RELEASE GROUP ID", "", GROUP)
    assert retag.write_tags(lib.db, [song.track], embed_cover=False, options=options)["written"] == 1
    assert song.ids() == {ID: RELEASE, RG: GROUP}
    assert RG not in _rows(lib, song, options)


@pytest.mark.parametrize("options", [WRITE, RETAG, FILL])
def test_the_files_own_group_is_never_replaced(lib, options):
    song = lib.add(file={ID: RELEASE, RG: OLD})
    assert RG not in _rows(lib, song, options)
    retag.write_tags(lib.db, [song.track], embed_cover=False, options=options)
    assert song.ids() == {ID: RELEASE, RG: OLD}


@pytest.mark.parametrize("own", [{ID: OTHER, RG: OLD}, {ID: OTHER}])
def test_a_group_goes_with_its_release(lib, own):
    """the file is given the library's release: the group of the one it had
    would name another album"""
    for options in (WRITE, RETAG):
        song = lib.add(file=own)
        assert retag.write_tags(lib.db, [song.track], embed_cover=False, options=options)["written"] == 1
        assert song.ids() == {ID: RELEASE, RG: GROUP}


@pytest.mark.parametrize("own", [{ID: OTHER, RG: OLD}, {ID: OTHER}])
def test_a_file_that_keeps_its_release_keeps_its_group(lib, own):
    song = lib.add(file=own)
    assert RG not in _rows(lib, song, FILL)
    retag.write_tags(lib.db, [song.track], embed_cover=False, options=FILL)
    assert song.ids() == {ID: OTHER, RG: own.get(RG)}


@pytest.mark.parametrize("fields,own,after", [
    (["title"], {ID: RELEASE}, {ID: RELEASE, RG: None}),            # not asked for
    ([ID], {ID: OTHER, RG: OLD}, {ID: RELEASE, RG: GROUP}),         # a fix for the release brings its group
    ([RG], {}, {ID: None, RG: GROUP}),                              # only the group
    ([RG], {ID: OTHER}, {ID: OTHER, RG: None}),                     # not beside another release
    ([RG], {ID: OTHER, RG: OLD}, {ID: OTHER, RG: OLD}),
])
def test_an_approved_fix_writes_what_it_said(lib, fields, own, after):
    song = lib.add(file=own)
    retag.write_approved(lib.db, [song.track], fields)
    assert song.ids() == after


def test_the_group_alone_is_enough(lib):
    """a group found by browsing the artist: no release id, no other id"""
    song = lib.add(release=None)
    lib.conn.execute("UPDATE lib2_tracks SET spotify_id=NULL WHERE id=?", (song.track,))
    lib.conn.commit()
    for options in (RETAG, WRITE):
        assert _rows(lib, song, options)[RG]["db_value"] == GROUP
    assert retag.write_tags(lib.db, [song.track], options=RETAG)["written"] == 1
    assert song.ids() == {ID: None, RG: GROUP}


@pytest.mark.parametrize("setting", ["musicbrainz.tags.release_group_id", "musicbrainz.embed_tags"])
def test_switched_off_it_is_not_written(lib, setting):
    lib.settings[setting] = False
    song = lib.add(file={ID: RELEASE})
    for options in (WRITE, RETAG):
        assert RG not in _rows(lib, song, options)
        retag.write_tags(lib.db, [song.track], embed_cover=False, options=options)
    assert song.ids()[RG] is None


def test_with_release_ids_off_a_file_of_another_release_is_left_alone(lib):
    lib.settings["musicbrainz.tags.release_id"] = False
    song = lib.add(file={ID: OTHER})
    for options in (WRITE, RETAG, FILL):
        assert RG not in _rows(lib, song, options)
        retag.write_tags(lib.db, [song.track], embed_cover=False, options=options)
    assert song.ids() == {ID: OTHER, RG: None}


@pytest.mark.parametrize("own,after", [
    ({ID: RELEASE}, GROUP),        # musicbrainz answered for the id and not for the rest
    ({}, GROUP),                   # it didn't answer at all
    ({ID: OTHER}, None),           # another edition than the library's
    ({ID: RELEASE, RG: OLD}, OLD),
])
def test_an_import_takes_it_from_the_library(lib, own, after):
    from core.library2.validation import fill_known_blanks
    song = lib.add(file=own)
    fill_known_blanks(lib.db, [song.file_id])
    assert song.ids() == {ID: own.get(ID), RG: after}


def test_an_import_with_filling_off_leaves_the_file(lib):
    from core.library2.validation import fill_known_blanks
    lib.settings["metadata_enhancement.fill_empty_tags"] = "off"
    song = lib.add(file={ID: RELEASE})
    assert fill_known_blanks(lib.db, [song.file_id]) == 0
    assert song.ids()[RG] is None


def test_a_missing_group_is_no_inconsistency_of_an_album(lib):
    """album tag consistency asks for the release: a file that only lacks the
    group isn't one of its outliers, one with another release still is"""
    song = lib.add(file={ID: RELEASE})
    snapshot = {"source_ids": {ID: RELEASE}}
    assert ID not in retag.stored_differences(lib.conn, song.track, snapshot, [ID])
    other = retag.stored_differences(lib.conn, song.track, {"source_ids": {ID: OTHER}}, [ID])
    assert other[ID] == (OTHER, RELEASE)


def test_the_retag_job_files_it_and_the_fix_writes_it(lib, tmp_path):
    """existing files: one finding, its fix writes the group and nothing is
    left to file"""
    from core.metadata.common import get_config_manager
    from core.repair_jobs.base import JobContext
    from core.repair_jobs.library_retag import LibraryRetagJob
    from core.repair_worker import RepairWorker
    lib.settings["repair.jobs.library_retag.settings"] = {"cover_art": "skip"}
    song = lib.add(file={ID: RELEASE})
    found = []

    def scan():
        found.clear()
        assert LibraryRetagJob().scan(JobContext(
            db=lib.db, config_manager=get_config_manager(), transfer_folder=str(tmp_path),
            create_finding=lambda **kw: found.append(kw) or 1,
            scope={"file_ids": [song.file_id], "file_paths": [song.path]})).errors == 0
        return found
    # everything else already agrees
    retag.write_tags(lib.db, [song.track], embed_cover=False, options={
        "fields": [k for k in _rows(lib, song, RETAG) if k != RG], "cover_art": "skip"})
    assert list(_rows(lib, song, RETAG)) == [RG]
    details = scan()[0]["details"]
    assert [d["file_key"] for d in details["diff"]] == [RG]
    worker = object.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = lib.db, get_config_manager(), None
    assert worker._fix_library_retag("track", f"lib2:{song.track}", song.path, details)["success"]
    assert song.ids() == {ID: RELEASE, RG: GROUP}
    assert scan() == []


@pytest.mark.parametrize("own,wrote", [
    ({ID: RELEASE}, GROUP), ({ID: RELEASE, RG: OLD}, None), ({ID: OTHER, RG: OLD}, GROUP), ({RG: OLD}, None)])
def test_make_it_perfect_goes_by_the_same_rule(lib, own, wrote):
    from core.metadata import make_perfect
    song = lib.add(file=own)
    lib.conn.execute("UPDATE lib2_track_files SET tags_json=? WHERE id=?",
                     (json.dumps({"title": "One Dance", "source_ids": own}), song.file_id))
    row = make_perfect._select_target_tracks(lib.conn, "track", song.track)[0]
    fields = make_perfect._build_track_desired_fields(lib.conn, row, song.path)
    assert fields.get("musicbrainz_releasegroupid") == wrote
    assert fields["musicbrainz_release_id"] == RELEASE
