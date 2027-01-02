"""#3218: an isrc or a source id the library learned after the import was a
finding somebody had to click, though filling a blank loses nothing."""

import json
from contextlib import closing

import pytest

from core.library2 import tag_fill
from core.tag_writer import write_tag_fields
from tests.library2.test_tag_fill import (  # noqa: F401 - the last one is a fixture
    FORMATS, _age, _build, _no_locks_left_over, _settings, findings, fills, observe, tags)

SONG, ALBUM, ARTIST = (f"{n}{n}{n}{n}{n}{n}{n}{n}-1111-4111-8111-111111111111" for n in "abc")
GROUP = "dddddddd-1111-4111-8111-111111111111"
KNOWN = {"isrc": "USUM72120989", "MUSICBRAINZ_RECORDING_ID": SONG, "MUSICBRAINZ_RELEASE_ID": ALBUM,
         "MUSICBRAINZ_ARTIST_ID": ARTIST, "MUSICBRAINZ_RELEASEGROUPID": GROUP,
         "DEEZER_TRACK_ID": "537432302", "DEEZER_ALBUM_ID": "77", "DEEZER_ARTIST_ID": "9",
         "SPOTIFY_TRACK_ID": "sp7"}


def _learn(lib):
    with closing(lib.db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_tracks SET isrc=?, musicbrainz_id=?, spotify_id='sp7', external_ids=? WHERE id=7",
                     (KNOWN["isrc"], SONG, json.dumps({"deezer": "537432302"})))
        conn.execute("UPDATE lib2_albums SET musicbrainz_id=?, musicbrainz_release_group_id=?, external_ids=?",
                     (ALBUM, GROUP, json.dumps({"deezer": "77"})))
        conn.execute("UPDATE lib2_artists SET musicbrainz_id=?, external_ids=?", (ARTIST, json.dumps({"deezer": "9"})))
        conn.execute("UPDATE lib2_release_editions SET musicbrainz_id=?, external_ids=?",
                     (ALBUM, json.dumps({"deezer": "77"})))


def _in_file(lib):
    """what the file holds of ``KNOWN``"""
    now = tags(lib)
    have = {**(now.get("source_ids") or {}), "isrc": now.get("isrc")}
    return {key: have[key] for key in KNOWN if have.get(key)}


def _fill(lib, **how):
    _age(lib.path)
    return tag_fill.fill_file(lib.db, 1, config=lib.config, **how)


@pytest.mark.parametrize("ext", FORMATS)
def test_what_the_library_knows_goes_in_and_comes_out_again(tmp_path, monkeypatch, ext):
    lib = _build(tmp_path, monkeypatch, ext)
    observe(lib)
    _learn(lib)
    assert not _fill(lib).get("error")
    assert _in_file(lib) == KNOWN
    assert _fill(lib) == {"skip": "nothing"}
    (row,) = fills(lib)
    assert set(KNOWN) <= {f["key"] for f in row["fields"]}

    done = tag_fill.undo_fill(lib.db, row["id"], lib.config)
    assert done["success"] and set(KNOWN) <= set(done["restored"]), done
    assert _in_file(lib) == {}
    assert _fill(lib) == {"skip": "held"} and _in_file(lib) == {}


@pytest.mark.parametrize("mode", ["fill", "update"])
def test_one_that_is_there_stays(tmp_path, monkeypatch, mode):
    """a different id is for a person to decide"""
    lib = _build(tmp_path, monkeypatch)
    theirs = {"isrc": "DEXX00000001", "DEEZER_TRACK_ID": "140342031"}
    assert write_tag_fields(str(lib.path), theirs)["success"]
    _age(lib.path)
    observe(lib)
    _learn(lib)
    _fill(lib, mode=mode)
    assert _in_file(lib) == {**KNOWN, **theirs}


def test_the_tag_settings_decide(tmp_path, monkeypatch):
    lib = _build(tmp_path, monkeypatch, settings=_settings(**{
        "deezer.embed_tags": False, "musicbrainz.tags.artist_id": False, "spotify.tags.track_id": False,
        **{f"{source}.tags.isrc": False for source in ("musicbrainz", "deezer", "tidal", "hifi", "qobuz")}}))
    monkeypatch.setattr("core.metadata.source.get_config_manager", lambda: lib.config)
    observe(lib)
    _learn(lib)
    _fill(lib)
    assert set(_in_file(lib)) == {"MUSICBRAINZ_RECORDING_ID", "MUSICBRAINZ_RELEASE_ID", "MUSICBRAINZ_RELEASEGROUPID"}


def test_one_somebody_took_out_stays_out(tmp_path, monkeypatch):
    lib = _build(tmp_path, monkeypatch)
    observe(lib)
    _learn(lib)
    _fill(lib)
    from mutagen.flac import FLAC
    audio = FLAC(str(lib.path))
    del audio["isrc"]
    audio.save()
    observe(lib)
    assert _fill(lib) == {"skip": "held"}
    assert _in_file(lib) == {k: v for k, v in KNOWN.items() if k != "isrc"}


def test_the_release_waits_until_it_is_known_which(tmp_path, monkeypatch):
    lib = _build(tmp_path, monkeypatch)
    observe(lib)
    _learn(lib)
    with closing(lib.db._get_connection()) as conn:
        args = (conn, 7, {"source_ids": {}})
        every = set(tag_fill._ids_to_fill(*args, {"edition": "correct"}))
        assert every == set(KNOWN)
        assert every - set(tag_fill._ids_to_fill(*args, {"edition": "unknown"})) \
            == {"MUSICBRAINZ_RELEASE_ID", "DEEZER_ALBUM_ID"}


def test_tags_read_before_the_ids_were_kept_say_nothing_about_them(tmp_path, monkeypatch):
    lib = _build(tmp_path, monkeypatch)
    _learn(lib)
    with closing(lib.db._get_connection()) as conn:
        assert tag_fill._ids_to_fill(conn, 7, {"title": "Track 7"}, {}) == ["isrc"]


def test_the_queue_does_it_and_the_finding_closes(tmp_path, monkeypatch):
    """the finding the Re-tag job filed before"""
    lib = _build(tmp_path, monkeypatch)
    observe(lib)
    _fill(lib)
    _learn(lib)
    observe(lib)
    with closing(lib.db._get_connection()) as conn, conn:
        conn.execute("DELETE FROM repair_findings")
        conn.execute(
            "INSERT INTO repair_findings(job_id,finding_type,entity_type,entity_id,file_path,title,details_json)"
            " VALUES('library_retag','library_retag','track','lib2:7',?,'Tags out of date',?)",
            (str(lib.path), json.dumps({"track_id": 7, "file_ids": [1], "diff": [
                {"field": "ISRC", "file_key": "isrc", "file_value": "", "db_value": KNOWN["isrc"], "changed": True}]})))
    _age(lib.path)
    stats = tag_fill.drain(lib.db, lib.config, pause=0)
    assert stats["files"] == 1 and stats["fields"] == len(KNOWN), stats
    assert _in_file(lib) == KNOWN
    assert [f["status"] for f in findings(lib)] == ["resolved"]
