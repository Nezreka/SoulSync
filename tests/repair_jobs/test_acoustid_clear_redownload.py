"""AcoustID "Auto Redownload Clear": only a finding that is clearly another song
by the same artist re-downloads by itself, and only with the switch on."""
from __future__ import annotations

import json
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from core.repair_jobs.acoustid_scanner import AcoustIDScannerJob, clear_rule_from, is_clear_case
from core.repair_worker import RepairWorker

RULE = clear_rule_from({})


def _case(**kw):
    base = dict(fingerprint=0.99, title_sim=0.42, artist_sim=1.0, ambiguous=False, force_imported=False)
    base.update(kw)
    return is_clear_case(RULE, **base)


def test_another_song_by_the_same_artist_is_clear():
    assert _case()


def test_anything_doubtful_waits_for_a_person():
    assert not _case(artist_sim=0.2)          # maybe a wrong library credit
    assert not _case(title_sim=0.65)          # maybe a spelling or a version
    assert not _case(fingerprint=0.90)        # the fingerprint is not sure
    assert not _case(ambiguous=True)          # several recordings
    assert not _case(force_imported=True)
    assert not _case(fingerprint=None)


def test_a_title_with_words_added_is_the_same_song():
    for expected, heard in (("NIGHT CALLS - WITH SOME GUEST", "NIGHT CALLS"),
                            ("Harbour Prod. by Someone Else", "Harbour"),
                            ("Simply Lovely - sung by five singers", "Simply Lovely"),
                            ("Call Me - Live Studio Ver. 2", "Call Me (live studio ver. 2)")):
        assert not _case(title_sim=0.4, expected_title=expected, heard_title=heard)
    for expected, heard in (("La Bruma", "Otra Cosa"), ("HI-LO - Japanese ver.", "KEY"),
                            ("Doors at Dawn - Shadow Remix", "Forecast (reprise)")):
        assert _case(title_sim=0.9, expected_title=expected, heard_title=heard)   # worked out again


def test_no_title_is_never_clear():
    assert not _case(expected_title="La Bruma", heard_title="?")
    assert not _case(expected_title="", heard_title="Otra Cosa")


def test_the_switch_is_off_by_default():
    settings = AcoustIDScannerJob.default_settings
    assert settings['auto_redownload_clear'] is False
    assert clear_rule_from(settings) == {'fingerprint': 0.95, 'artist': 0.6, 'title': 0.5}


def _worker(tmp_path, settings, cap=25):
    db_path = tmp_path / "f.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE repair_findings(id INTEGER PRIMARY KEY, job_id TEXT, finding_type TEXT,"
                 " status TEXT, details_json TEXT, file_path TEXT)")
    conn.execute("CREATE TABLE lib2_track_files(id INTEGER PRIMARY KEY, path TEXT, size INTEGER,"
                 " file_state TEXT, verification_status TEXT)")
    conn.execute("CREATE TABLE manual_metadata_files(path_key TEXT)")
    music = tmp_path / "music"
    for name, size in (("bruma.m4a", 100), ("other.m4a", 100), ("changed.m4a", 100),
                       ("fourth.m4a", 100), ("seventh.m4a", 100), ("eighth.m4a", 150)):
        (music / name).parent.mkdir(parents=True, exist_ok=True)
        (music / name).write_bytes(b"x" * size)
    conn.executemany("INSERT INTO lib2_track_files VALUES (?,?,?,?,?)", [
        (11, '/srv/bruma.m4a', 100, 'active', 'unverified'),
        (14, '/srv/other.m4a', 100, 'active', 'human_verified'),
        (15, '/srv/changed.m4a', 999, 'active', 'unverified'),
        (16, '/srv/fourth.m4a', 100, 'active', 'unverified'),
        (17, '/srv/eighth.m4a', 100, 'active', 'unverified'),
        (18, '/srv/eighth.m4a', 100, 'active', 'unverified')])
    paths = {1: '/app/bruma.m4a',               # another mount, the same file
             4: '/app/other.m4a', 5: '/app/changed.m4a', 6: '/app/fourth.m4a',
             7: '/app/seventh.m4a',             # the finding names another file than the row
             8: '/app/eighth.m4a'}              # same file, but it grew on disk since the scan
    clear = dict(acoustid_title='Otra Cosa', expected_artist='Artist A', acoustid_artist='Artist A', fingerprint_score=0.994,
                 title_similarity=0.421, artist_similarity=1.0, ambiguous=False)

    def f(fid):
        return {'library_v2': {'file_id': fid}, 'dedup_file': {'id': fid, 'size': 100}}
    rows = [
        (1, dict(clear, expected_title='La Bruma', **f(11))),
        (4, dict(clear, expected_title='Song A', **f(14))),     # a person vouched for it
        (5, dict(clear, expected_title='Song B', **f(15))),     # the file changed since
        (6, dict(clear, expected_title='Song C', **f(16))),
        (7, dict(clear, expected_title='Song D', **f(17))),
        (8, dict(clear, expected_title='Song E', **f(18))),
        (2, dict(expected_title='Christmas Day', acoustid_title='Christmas Day', fingerprint_score=0.99,
                 title_similarity=1.0, artist_similarity=0.21, ambiguous=False)),
        (3, dict(expected_title='Preso', acoustid_title='Geminis', fingerprint_score=0.99,
                 title_similarity=0.33, artist_similarity=0.12, ambiguous=False)),
    ]
    conn.executemany("INSERT INTO repair_findings VALUES (?, 'acoustid_scanner', 'acoustid_mismatch',"
                     " 'pending', ?, ?)", [(i, json.dumps(d), paths.get(i, '')) for i, d in rows])
    conn.commit()
    conn.close()
    worker = RepairWorker.__new__(RepairWorker)
    worker.db = SimpleNamespace(_get_connection=lambda: sqlite3.connect(db_path))
    worker._stop_event = threading.Event()
    fixed = []
    worker.get_job_config = lambda job_id: {'settings': {**AcoustIDScannerJob.default_settings, **settings}}
    worker.fix_finding = lambda fid, fix_action=None, **kw: fixed.append((fid, fix_action)) or {'success': True}
    worker.should_stop = False
    store = {}
    worker._config_manager = SimpleNamespace(get=lambda k, d=None: store.get(k, d),
                                             set=lambda k, v: store.__setitem__(k, v))
    worker.CLEAR_REDOWNLOADS_PER_RUN = cap

    def resolve(p, config_manager=None):
        name = str(p).rsplit('/', 1)[-1]
        real = music / name
        return str(real) if p and real.exists() else None
    import core.library2.paths as paths_mod
    paths_mod_resolve[0] = paths_mod.resolve_lib2_path
    paths_mod.resolve_lib2_path = resolve
    return worker, fixed


paths_mod_resolve = [None]


@pytest.fixture(autouse=True)
def _restore_resolve():
    yield
    if paths_mod_resolve[0] is not None:
        import core.library2.paths as paths_mod
        paths_mod.resolve_lib2_path = paths_mod_resolve[0]
        paths_mod_resolve[0] = None


def test_switch_off_fixes_nothing(tmp_path):
    worker, fixed = _worker(tmp_path, {})
    assert worker._redownload_clear_cases('acoustid_scanner') == 0
    assert fixed == []


def test_switch_on_redownloads_only_the_clear_case(tmp_path, monkeypatch):
    worker, fixed = _worker(tmp_path, {'auto_redownload_clear': True})
    assert worker._redownload_clear_cases('acoustid_scanner') == 2
    assert fixed == [(1, 'redownload'), (6, 'redownload')]


def test_a_failed_fix_counts_and_stops_the_step(tmp_path):
    worker, fixed = _worker(tmp_path, {'auto_redownload_clear': True})
    worker.fix_finding = lambda fid, fix_action=None, **kw: fixed.append(fid) or {'success': False, 'error': 'x'}
    assert worker._redownload_clear_cases('acoustid_scanner') == 0
    assert fixed == [1]
    assert len(worker._config_manager.get('repair.jobs.acoustid_scanner.auto_redownload_log')) == 1


def _answers(worker, fixed, **by_id):
    def fix(fid, fix_action=None, **kw):
        fixed.append(fid)
        return by_id.get(f'f{fid}') or {'success': True}
    worker.fix_finding = fix


@pytest.mark.parametrize("answer", [{'locked': True}, {'skipped_by_design': True}])
def test_a_locked_album_in_front_doesnt_hold_up_the_others(tmp_path, answer):
    worker, fixed = _worker(tmp_path, {'auto_redownload_clear': True}, cap=1)
    _answers(worker, fixed, f1={'success': False, 'error': 'locked', **answer})
    assert worker._redownload_clear_cases('acoustid_scanner') == 1
    assert fixed == [1, 6]
    # and it cost nothing of the day
    assert len(worker._config_manager.get('repair.jobs.acoustid_scanner.auto_redownload_log')) == 1


def test_one_that_failed_isnt_first_in_line_again(tmp_path):
    worker, fixed = _worker(tmp_path, {'auto_redownload_clear': True})
    _answers(worker, fixed, f1={'success': False, 'error': 'the disk is full'})
    assert worker._redownload_clear_cases('acoustid_scanner') == 0
    assert worker._redownload_clear_cases('acoustid_scanner') == 1
    assert fixed == [1, 6]
    # a week later it gets another try
    key = 'repair.jobs.acoustid_scanner.auto_redownload_failed'
    (fid, when), = worker._config_manager.get(key).items()
    worker._config_manager.set(key, {fid: when - worker.CLEAR_RETRY_AFTER_S})
    worker._redownload_clear_cases('acoustid_scanner')
    assert fixed[2] == 1


def test_an_unreadable_hand_tag_list_stops_the_step(tmp_path):
    worker, fixed = _worker(tmp_path, {'auto_redownload_clear': True})
    conn = sqlite3.connect(tmp_path / "f.db")
    conn.execute("DROP TABLE manual_metadata_files")
    conn.execute("CREATE TABLE manual_metadata_files(other TEXT)")   # no path_key: unreadable
    conn.commit()
    conn.close()
    assert worker._redownload_clear_cases('acoustid_scanner') == 0 and fixed == []


def test_the_limit_is_per_day_not_per_run(tmp_path, monkeypatch):
    worker, fixed = _worker(tmp_path, {'auto_redownload_clear': True}, cap=1)
    assert worker._redownload_clear_cases('acoustid_scanner') == 1
    assert worker._redownload_clear_cases('acoustid_scanner') == 0     # next turn, same day
    assert fixed == [(1, 'redownload')]


def test_the_scan_marks_the_clear_case(monkeypatch):
    from tests.test_acoustid_scanner import JobResultStub, _make_finding_capturing_context
    monkeypatch.setattr("core.acoustid_verification._resolve_expected_artist_aliases", lambda name: [])
    job = AcoustIDScannerJob()
    captured = []
    for expected, heard, artist, clear in (("La Bruma", "Otra Cosa", "Artist", True),
                                            ("Christmas Day", "Christmas Day", "Other Singer", False)):
        context = _make_finding_capturing_context(
            track_row=("7", expected, "Artist", "/music/t.m4a", 1, "Album", None, None),
            captured=captured)
        client = SimpleNamespace(fingerprint_and_lookup=lambda fpath, h=heard, a=artist: {
            'best_score': 0.99, 'recordings': [{'title': h, 'artist': a}]})
        job._scan_file('/music/t.m4a', '7', {'title': expected, 'artist': 'Artist'}, client, context,
                       JobResultStub(), fp_threshold=0.8, title_threshold=0.7, artist_threshold=0.6)
        assert captured[-1]['details']['clear_case'] is clear


def test_a_shared_word_is_not_the_same_artist_and_a_translation_is_not_another_song():
    from core.repair_jobs.acoustid_scanner import clear_rule_from, is_clear_case
    rule = clear_rule_from({})
    base = dict(fingerprint=0.99, title_sim=0.1, artist_sim=0.65, ambiguous=False, force_imported=False)
    # a library credit that only shares a word with the heard artist
    assert not is_clear_case(rule, **base, expected_title='HI-LO', heard_title='KEY',
                             expected_artist='Lina e Rivers', heard_artist='BIG RIVERS')
    # the same song, its title in another script
    assert not is_clear_case(rule, **base, expected_title='Doll - Live', heard_title='인형',
                             expected_artist='BIG RIVERS', heard_artist='BIG RIVERS')
    # the same artist named with a guest, and another song: still clear
    assert is_clear_case(rule, **base, expected_title='Icarus', heard_title='Burn (Luke Bond remix)',
                         expected_artist='Super8 & Tab', heard_artist='Super8 & Tab feat. Hero Baldwin')
    assert is_clear_case(rule, **base, expected_title='La Bruma', heard_title='Otra Cosa',
                         expected_artist='Some Singer', heard_artist='Some Singer')


@pytest.mark.parametrize("expected, heard, clear", [
    # invented titles shaped like the false clear cases seen on a large library
    ("Lieder: From The River", "River Song, S. 101", False),
    ("Suite in D Minor, HWV 400: I. Allmand", "Suite no. 3 in D minor: I. Allemande", False),
    ("Summer Night, Op. 12", "Rhapsody no. 2, op. 12", False),
    ("Night Ride (Mixed)", "Shine (Some Remix)", False),
    ("Loop One (Locked Groove)", "Other Tune (a cappella)", False),
    ("El Gran Tambor - english version", "Il grande Tambor", False),
    ("Our Song / First Medley Part", "Our Song / Another Part", False),
    # one piece under two names, the words of one in the other's brackets
    ("Harbour Lights: Dance of the Quiet Spirits (Arr. for Violin)",
     "Melody (Dance of the Quiet Spirits) from Harbour Lights", False),
    ("Melody (Dance of the Quiet Spirits) from Harbour Lights",
     "Harbour Lights: Dance of the Quiet Spirits", False),
    # and other songs that stay clear
    ("Little Road (feat. Someone Else)", "Golden Morning", True),
    ("Paper Lights - Night Remix", "Quiet Harbour (reprise)", True),
    ("La Mañana", "Otro Lugar Lejos", True),
    ("Rules (Someone Extended Remix)", "Call Me (Other Person Noir Mix)", True),
])
def test_works_mixes_and_shared_words_are_not_clear(expected, heard, clear):
    from core.repair_jobs.acoustid_scanner import clear_rule_from, is_clear_case
    got = is_clear_case(clear_rule_from({}), fingerprint=0.98, title_sim=0.1, artist_sim=1.0,
                        ambiguous=False, force_imported=False,
                        expected_title=expected, heard_title=heard,
                        expected_artist="Same Artist", heard_artist="Same Artist")
    assert got is clear


def _same_album(tmp_path, ids, album):
    conn = sqlite3.connect(tmp_path / "f.db")
    for fid in ids:
        d = json.loads(conn.execute("SELECT details_json FROM repair_findings WHERE id=?",
                                    (fid,)).fetchone()[0])
        d['library_v2']['album_id'] = album
        conn.execute("UPDATE repair_findings SET details_json=? WHERE id=?", (json.dumps(d), fid))
    conn.commit()
    conn.close()


def test_one_album_heard_as_other_songs_of_its_artist_waits_for_a_person(tmp_path):
    # a live album whose fingerprints AcoustID files one track over: every
    # song is "another song by the same artist", and so is the re-download
    worker, fixed = _worker(tmp_path, {'auto_redownload_clear': True})
    _same_album(tmp_path, (1, 6), 900)
    assert worker._redownload_clear_cases('acoustid_scanner') == 0
    assert fixed == []


def test_a_lone_song_of_an_album_is_still_fixed(tmp_path):
    worker, fixed = _worker(tmp_path, {'auto_redownload_clear': True})
    _same_album(tmp_path, (1,), 900)
    _same_album(tmp_path, (6,), 901)
    assert worker._redownload_clear_cases('acoustid_scanner') == 2
