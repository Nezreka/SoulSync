"""Library Re-tag and File Tags Differ go opposite ways: Re-tag writes
SoulSync's info into the files, File Tags Differ takes the files' tags into
SoulSync. Both fixing themselves would undo each other every run (Discord,
Dec 17: "automations fighting"), so only one direction may, and applying one
settles the other's open findings for the same files."""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from core.repair_fix_kinds import (
    AUTO_FIX_CONFIG_KEY, DIRECTION_WORDS, OPPOSITE_DIRECTIONS, auto_fix_on,
    clean_auto_fix_choices,
)


class _Config:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


def _worker(cfg=None, db=None):
    from core.repair_worker import RepairWorker
    w = RepairWorker.__new__(RepairWorker)
    w._config_manager = cfg
    w.db = db
    return w


def test_the_defaults_write_soulsyncs_info_and_never_take_the_files():
    assert auto_fix_on('library_retag', {}) is True
    assert auto_fix_on('file_tags_differ', {}) is False


@pytest.mark.parametrize("choices", [
    {}, {'library_retag': True}, {'library_retag': False}, {'file_tags_differ': True},
    {'file_tags_differ': False}, {'library_retag': True, 'file_tags_differ': True},
    {'library_retag': False, 'file_tags_differ': True},
])
def test_never_both_directions_at_once(choices):
    clean = clean_auto_fix_choices(choices)
    assert not (auto_fix_on('library_retag', clean) and auto_fix_on('file_tags_differ', clean))


def test_a_person_can_hand_the_files_direction_to_automation_and_retag_stops():
    cfg = _Config()
    w = _worker(cfg)
    out = w.set_auto_fix('file_tags_differ', True)
    assert out['success'] and out['turned_off'] == 'library_retag'
    assert 'Library Re-tag stopped fixing itself' in out['note']
    assert cfg.data[AUTO_FIX_CONFIG_KEY] == {'file_tags_differ': True, 'library_retag': False}
    assert w.auto_fix_types() >= {'file_tags_differ'}
    assert 'library_retag' not in w.auto_fix_types()

    out = w.set_auto_fix('library_retag', True)
    assert out['turned_off'] == 'file_tags_differ'
    assert cfg.data[AUTO_FIX_CONFIG_KEY] == {}, "both back on their defaults"
    assert 'library_retag' in w.auto_fix_types()
    assert 'file_tags_differ' not in w.auto_fix_types()


def test_switching_one_on_when_the_other_is_already_off_says_nothing():
    cfg = _Config({AUTO_FIX_CONFIG_KEY: {'library_retag': False}})
    out = _worker(cfg).set_auto_fix('file_tags_differ', True)
    assert out['success'] and 'turned_off' not in out


def test_the_catalog_says_which_way_each_goes():
    w = _worker(_Config())
    rows = {r['type']: r for r in w.get_finding_type_catalog()}
    assert rows['library_retag']['direction'] == "Writes SoulSync's info into your files."
    assert rows['file_tags_differ']['direction'] == "Takes your files' tags into SoulSync."
    assert rows['library_retag']['auto_fix_opposite'] == 'file_tags_differ'
    assert rows['file_tags_differ']['auto_fix_switch'] is True
    assert rows['file_tags_differ']['auto_fix'] is False
    assert set(DIRECTION_WORDS) == set(OPPOSITE_DIRECTIONS)


@pytest.fixture()
def db(tmp_path):
    from database.music_database import MusicDatabase
    d = MusicDatabase(database_path=str(tmp_path / "m.db"))
    with closing(d._get_connection()) as conn:
        ar = conn.execute("INSERT INTO lib2_artists(name) VALUES('A')").lastrowid
        al = conn.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?, 'B')", (ar,)).lastrowid
        other = conn.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?, 'C')", (ar,)).lastrowid
        tracks = [conn.execute("INSERT INTO lib2_tracks(album_id,title) VALUES(?,?)", (al, f"t{i}")).lastrowid
                  for i in range(3)]
        elsewhere = conn.execute("INSERT INTO lib2_tracks(album_id,title) VALUES(?,'x')", (other,)).lastrowid
        conn.commit()
    d.ids = {"album": al, "other": other, "tracks": tracks, "elsewhere": elsewhere}
    return d


def _finding(db, finding_type, entity_type, entity_id):
    with closing(db._get_connection()) as conn:
        fid = conn.execute(
            "INSERT INTO repair_findings(job_id, finding_type, severity, status, entity_type, entity_id,"
            " title, details_json) VALUES(?,?,'info','pending',?,?,'t',?)",
            ('j', finding_type, entity_type, entity_id, json.dumps({}))).lastrowid
        conn.commit()
    return fid


def _status(db, fid):
    with closing(db._get_connection()) as conn:
        return conn.execute("SELECT status, user_action FROM repair_findings WHERE id=?", (fid,)).fetchone()


def test_a_retagged_track_settles_its_albums_use_file_tags_finding(db):
    ids = db.ids
    album = _finding(db, 'file_tags_differ', 'album', f"lib2:{ids['album']}")
    other = _finding(db, 'file_tags_differ', 'album', f"lib2:{ids['other']}")
    assert _worker(db=db)._settle_opposite_tag_findings('library_retag', f"lib2:{ids['tracks'][0]}") == 1
    assert tuple(_status(db, album)) == ('resolved', 'obsolete')
    assert tuple(_status(db, other)) == ('pending', None), "another album's finding stays"


def test_an_album_that_took_its_files_tags_settles_its_tracks_retag_findings(db):
    ids = db.ids
    mine = [_finding(db, 'library_retag', 'track', f"lib2:{t}") for t in ids['tracks']]
    theirs = _finding(db, 'library_retag', 'track', f"lib2:{ids['elsewhere']}")
    same_way = _finding(db, 'file_tags_differ', 'album', f"lib2:{ids['album']}")
    assert _worker(db=db)._settle_opposite_tag_findings('file_tags_differ', f"lib2:{ids['album']}") == 3
    assert all(_status(db, f)[0] == 'resolved' for f in mine)
    assert _status(db, theirs)[0] == 'pending'
    assert _status(db, same_way)[0] == 'pending', "only the other direction is settled"


def test_fix_finding_settles_the_other_direction_after_a_successful_fix(db, monkeypatch):
    ids = db.ids
    w = _worker(_Config(), db)
    retag = _finding(db, 'library_retag', 'track', f"lib2:{ids['tracks'][0]}")
    album = _finding(db, 'file_tags_differ', 'album', f"lib2:{ids['album']}")
    monkeypatch.setattr(type(w), '_execute_fix', lambda self, *a, **k: {'success': True, 'action': 'applied'})
    monkeypatch.setattr(type(w), '_locked_fix_refusal', lambda self, *a, **k: None)
    monkeypatch.setattr("core.library2.maintenance_sync.sync_repair_change", lambda *a, **k: {})
    monkeypatch.setattr("core.library2.validation.verify_finding_change", lambda *a, **k: None)
    w.fix_finding(retag)
    assert _status(db, album)[0] == 'resolved'
