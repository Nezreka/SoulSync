"""The native scan reports stable, approvable reviews without file writes."""

from contextlib import closing

from core.repair_jobs.base import JobContext
from tests.library2.test_native_duplicate_review import library, copy, states  # noqa: F401


def test_job_creates_native_reviews_with_file_ids_and_never_applies(library):
    from core.repair_jobs.native_duplicate_detector import NativeDuplicateDetectorJob

    _a, af, pa = copy(library, album="Single", fmt="mp3")
    _b, bf, pb = copy(library, album="Album", fmt="flac")
    findings = []
    def create(**finding):
        findings.append(finding)
        return True
    context = JobContext(db=library[0], config_manager=library[1],
                         transfer_folder=str(library[3]), create_finding=create,
                         playlist_membership=lambda: {})
    result = NativeDuplicateDetectorJob().scan(context)
    assert result.scanned == 2
    assert result.findings_created == 1 and result.auto_fixed == 0
    assert pa.exists() and pb.exists()
    assert set(states(library).values()) == {"active"}
    finding = findings[0]
    assert finding["entity_id"].startswith("lib2:")
    assert finding["finding_type"] == "native_duplicate_tracks"
    assert finding["details"]["recommended_file_id"] == bf
    assert {row["file_id"] for row in finding["details"]["tracks"]} == {af, bf}


def test_job_reports_dedup_stop_and_scope_without_touching_other_artists(library):
    from core.repair_jobs.native_duplicate_detector import NativeDuplicateDetectorJob

    _a, _af, pa = copy(library)
    _b, _bf, pb = copy(library, album="Other")
    copy(library, artist="Someone Else", album="One")
    copy(library, artist="Someone Else", album="Two")
    context = JobContext(db=library[0], config_manager=library[1], transfer_folder=str(library[3]),
                         scope={"file_paths": [str(pa), str(pb)]}, create_finding=lambda **_: False,
                         playlist_membership=lambda: {})
    job = NativeDuplicateDetectorJob()
    assert job.estimate_scope(context) == 2
    result = job.scan(context)
    assert result.scanned == 2 and result.findings_skipped_dedup == 1
    context.should_stop = lambda: True
    result = job.scan(context)
    assert result.scanned == result.findings_created == 0


def _link_albums(library):
    """as the importer does, which the seed leaves out"""
    with closing(library[0]._get_connection()) as conn:
        conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id) SELECT id, primary_artist_id FROM lib2_albums")
        conn.commit()


def test_a_run_on_one_album_or_song_compares_it_with_the_artists_others(library):
    """the other copy sits on another album; two copies that have nothing to
    do with the asked one are not its business"""
    from core.repair_jobs.base import build_release_file_scope
    from core.repair_jobs.native_duplicate_detector import NativeDuplicateDetectorJob

    song, first, _ = copy(library)
    _, second, _ = copy(library, album="Other")
    for album in ("Third", "Fourth"):
        copy(library, album=album, title="Another", isrc="CHABC7654321", duration=99000)
    alone, _, _ = copy(library, album="Fifth", title="Only once", isrc="CHABC0000001", duration=55000)
    _link_albums(library)

    def found(kind, entity):
        findings = []
        NativeDuplicateDetectorJob().scan(JobContext(
            db=library[0], config_manager=library[1], transfer_folder=str(library[3]),
            scope=build_release_file_scope(library[0], kind, entity)[1],
            create_finding=lambda **f: findings.append(f) or True, playlist_membership=lambda: {}))
        return [{row["file_id"] for row in f["details"]["tracks"]} for f in findings if "tracks" in f["details"]]

    with closing(library[0]._get_connection()) as conn:
        album, = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (song,)).fetchone()
    assert found("track", song) == found("album", album) == [{first, second}]
    assert found("track", alone) == []


def test_a_run_on_one_album_finds_the_catalogues_second_row_of_it(library):
    from core.repair_jobs.base import build_release_file_scope
    from core.repair_jobs.native_duplicate_detector import NativeDuplicateDetectorJob

    copy(library, album="Twice", title="One", isrc=None)
    copy(library, album="Apart", title="Two", isrc=None)
    with closing(library[0]._get_connection()) as conn:
        artist, = conn.execute("SELECT id FROM lib2_artists").fetchone()
        for title in ("Twice", "Apart"):
            conn.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, ?)", (artist, title + " "))
        conn.commit()
        ids = {row[1].strip(): row[0] for row in conn.execute("SELECT id, title FROM lib2_albums ORDER BY id DESC")}
    _link_albums(library)
    findings = []
    NativeDuplicateDetectorJob().scan(JobContext(
        db=library[0], config_manager=library[1], transfer_folder=str(library[3]),
        scope=build_release_file_scope(library[0], "album", ids["Twice"])[1],
        create_finding=lambda **f: findings.append(f) or True, playlist_membership=lambda: {}))
    assert [{a["title"].strip() for a in f["details"]["albums"]} for f in findings] == [{"Twice"}]


def test_worker_rejects_legacy_ids_and_honors_exact_file_selection(library, monkeypatch):
    from core.repair_worker import RepairWorker
    from core.library2.duplicate_review import find_duplicate_candidates

    a, af, pa = copy(library)
    _b, bf, pb = copy(library, album="Other", bit_depth=24)
    with closing(library[0]._get_connection()) as conn:
        conn.execute("UPDATE lib2_track_files SET track_id=? WHERE id=?", (a, bf))
        conn.commit()
    candidate = find_duplicate_candidates(library[0], library[1], playlist_membership={})[0]
    worker = RepairWorker.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = library[0], library[1], str(library[3])
    # Prevent optional media-server discovery; all other apply behavior is real.
    import core.library.playlist_membership as playlists
    monkeypatch.setattr(playlists, "_active_server_and_client", lambda: (None, None))
    assert not worker._execute_fix("native_duplicate_tracks", "track", str(a), str(pa),
                                   {"tracks": [{"id": a}], "_fix_action": f"file-{af}"})["success"]
    result = worker._execute_fix("native_duplicate_tracks", "track", f"lib2:{a}", str(pa),
                                 {**candidate, "_fix_action": f"file-{af}"})
    assert result["success"] is True
    assert result["kept_file_id"] == af
    assert pa.exists() and not pb.exists()


def test_worker_confirmed_action_applies_fuzzy_review_and_unknown_ids_fail(library, monkeypatch):
    from core.repair_worker import RepairWorker
    from core.library2.duplicate_review import find_duplicate_candidates

    a, af, pa = copy(library, isrc=None)
    _b, _bf, pb = copy(library, album="Other", isrc=None)
    candidate = find_duplicate_candidates(library[0], library[1], playlist_membership={})[0]
    worker = RepairWorker.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = library[0], library[1], str(library[3])
    import core.library.playlist_membership as playlists
    monkeypatch.setattr(playlists, "_active_server_and_client", lambda: (None, None))
    for action in ("file-99999", "track-99999", "keep_best"):
        result = worker._execute_fix("native_duplicate_tracks", "track", f"lib2:{a}", str(pa),
                                     {**candidate, "_fix_action": action})
        assert result["success"] is False
        assert pa.exists() and pb.exists()
    result = worker._execute_fix("native_duplicate_tracks", "track", f"lib2:{a}", str(pa),
                                 {**candidate, "_fix_action": f"file-{af}:confirmed"})
    assert result["success"] is True and pa.exists() and not pb.exists()


def test_registry_and_saved_duplicate_settings_resolve_to_native_review_job():
    from core.repair_jobs import get_all_jobs, JOB_ID_MIGRATIONS
    from core.repair_worker import RepairWorker

    jobs = get_all_jobs()
    cls = jobs[JOB_ID_MIGRATIONS['duplicate_detector']]
    assert cls.data_basis == 'lib2'
    assert cls.library_v2_effects == frozenset({'observe', 'metadata', 'delete', 'wanted'})
    assert cls.auto_fix is False
    class SavedConfig:
        def __init__(self):
            self.values = {'repair.jobs.duplicate_detector': {
                'enabled': True, 'interval_hours': 48,
                'settings': {'title_similarity': 0.9, 'artist_similarity': 0.75, 'ignore_cross_album': True},
            }}
        def get(self, key, default=None):
            return self.values.get(key, default)
        def set(self, key, value):
            self.values[key] = value
    config = SavedConfig()
    RepairWorker.__new__(RepairWorker)._migrate_legacy_job_configs(config)
    assert config.values['repair.jobs.native_duplicate_detector'] == config.values['repair.jobs.duplicate_detector']


def test_full_worker_fix_keeps_keeper_active_and_failed_approval_pending(library, monkeypatch):
    import json
    import wave
    from database.music_database import MusicDatabase
    from core.repair_worker import RepairWorker
    from core.library2.duplicate_review import find_duplicate_candidates

    a, af, pa = copy(library, fmt='wav')
    _b, bf, pb = copy(library, album='Other', fmt='wav')
    for path in (pa, pb):
        with wave.open(str(path), 'wb') as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(8000)
            audio.writeframes(b'\x00\x00' * 8000)
    db = MusicDatabase(library[0].path)
    candidate = find_duplicate_candidates(db, library[1], playlist_membership={})[0]
    with closing(db._get_connection()) as conn:
        fid = conn.execute("INSERT INTO repair_findings(job_id,finding_type,severity,entity_type,entity_id,file_path,title,details_json) VALUES('native_duplicate_detector','native_duplicate_tracks','info','track',?,?,'Duplicate',?)",
                           (f'lib2:{a}', str(pa), json.dumps(candidate))).lastrowid
        conn.commit()
    worker = RepairWorker.__new__(RepairWorker)
    library[1].values['soulseek.transfer_path'] = str(library[3])
    worker.db, worker._config_manager, worker.transfer_folder = db, library[1], str(library[3])
    import core.library.playlist_membership as playlists
    monkeypatch.setattr(playlists, '_active_server_and_client', lambda: (None, None))
    denied = worker.fix_finding(fid)
    assert denied['success'] is False
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings WHERE id=?', (fid,)).fetchone()[0] == 'pending'
    result = worker.fix_finding(fid, f'file-{af}')
    assert result['success'] is True, result
    assert pa.exists() and not pb.exists()
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT file_state FROM lib2_track_files WHERE id=?', (af,)).fetchone()[0] == 'active'
        assert conn.execute('SELECT file_state FROM lib2_track_files WHERE id=?', (bf,)).fetchone()[0] == 'deleted'
        assert conn.execute('SELECT status FROM repair_findings WHERE id=?', (fid,)).fetchone()[0] == 'resolved'


class _Saved:
    def __init__(self, values):
        self.values = dict(values)

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


def test_single_album_dedup_users_keep_a_running_dedup():
    """found in the second #1062 review: 3.6.1's Single/Album Dedup was
    retired with no successor, so a user who ran it weekly got no dedup at
    all after the upgrade and its automation was skipped as "retired"."""
    from core.repair_jobs import JOB_ID_MIGRATIONS
    from core.repair_worker import RepairWorker
    assert JOB_ID_MIGRATIONS['single_album_dedup'] == 'native_duplicate_detector'

    only_single = _Saved({'repair.jobs.single_album_dedup': {
        'enabled': True, 'interval_hours': 168, 'settings': {'title_similarity': 0.9}}})
    RepairWorker.__new__(RepairWorker)._migrate_legacy_job_configs(only_single)
    assert only_single.values['repair.jobs.native_duplicate_detector']['enabled'] is True


def test_a_second_retired_job_switches_the_successor_on_once_and_keeps_its_settings():
    from core.repair_worker import RepairWorker
    both = _Saved({
        'repair.jobs.duplicate_detector': {'enabled': False, 'settings': {'artist_similarity': 0.7}},
        'repair.jobs.single_album_dedup': {'enabled': True, 'settings': {'title_similarity': 0.9}},
    })
    worker = RepairWorker.__new__(RepairWorker)
    worker._migrate_legacy_job_configs(both)
    native = both.values['repair.jobs.native_duplicate_detector']
    assert native['enabled'] is True and native['settings'] == {'artist_similarity': 0.7}

    # the user switches it off later: the next start leaves it off
    both.values['repair.jobs.native_duplicate_detector'] = {**native, 'enabled': False}
    worker._migrate_legacy_job_configs(both)
    assert both.values['repair.jobs.native_duplicate_detector']['enabled'] is False


def test_an_automation_running_single_album_dedup_runs_its_successor():
    """a saved "Run Maintenance Job: single_album_dedup" automation queues the
    detector instead of being skipped as retired"""
    from core.automation.handlers.run_repair import auto_run_repair_job
    queued = []

    class Deps:
        def update_progress(self, *a, **k):
            pass

        def run_repair_job_now(self, job_id, respect_enabled=True):
            queued.append(job_id)
            return True

    result = auto_run_repair_job({"job_id": "single_album_dedup"}, Deps())
    assert result["status"] == "completed" and queued == ["native_duplicate_detector"]


def test_a_weekly_quality_check_user_gets_the_quality_audit():
    """3.6.1's Quality Check flagged every library track below its profile.
    its successor, Quality Profile Audit, ships off, so someone who had the
    check on lost it with no notice. it is switched on once in its place."""
    from core.repair_worker import RepairWorker
    saved = _Saved({'repair.jobs.quality_upgrade_scanner': {'enabled': True, 'interval_hours': 72}})
    worker = RepairWorker.__new__(RepairWorker)
    worker._migrate_legacy_job_configs(saved)
    audit = saved.values['repair.jobs.quality_profile_audit']
    assert audit['enabled'] is True and audit['interval_hours'] == 72

    # switched off afterwards: it stays off
    saved.values['repair.jobs.quality_profile_audit'] = {**audit, 'enabled': False}
    worker._migrate_legacy_job_configs(saved)
    assert saved.values['repair.jobs.quality_profile_audit']['enabled'] is False


def test_a_quality_check_that_was_off_changes_nothing():
    from core.repair_worker import RepairWorker
    saved = _Saved({'repair.jobs.quality_upgrade_scanner': {'enabled': False}})
    RepairWorker.__new__(RepairWorker)._migrate_legacy_job_configs(saved)
    assert 'repair.jobs.quality_profile_audit' not in saved.values


def test_an_automation_running_the_quality_check_runs_the_audit():
    from core.automation.handlers.run_repair import auto_run_repair_job
    queued = []

    class Deps:
        def update_progress(self, *a, **k):
            pass

        def run_repair_job_now(self, job_id, respect_enabled=True):
            queued.append(job_id)
            return True

    result = auto_run_repair_job({"job_id": "quality_upgrade_scanner"}, Deps())
    assert result["status"] == "completed" and queued == ["quality_profile_audit"]


def test_the_carried_quality_audit_is_switched_on_in_its_schedule_too():
    """second v2 review (R1): the system schedule rows are seeded before
    this migration, from the config as it was (audit off). switching only the
    config scheduled nothing, and the next start's toggle reconcile read the
    off row as newer and switched the config back off"""
    import json
    from core.automation.migrate_repair_jobs import _SYSTEM_OWNER
    from core.repair_worker import RepairWorker

    class _Db:
        def __init__(self):
            self.updates = []

        def get_automations(self, profile_id):
            return [{"id": 9, "owned_by": _SYSTEM_OWNER, "action_type": "run_repair_job",
                     "action_config": json.dumps({"job_id": "quality_profile_audit"}),
                     "enabled": 0, "trigger_config": json.dumps({"interval": 168, "unit": "hours"})}]

        def update_automation(self, automation_id, **changes):
            self.updates.append((automation_id, changes))
            return True

    saved = _Saved({'repair.jobs.quality_upgrade_scanner': {'enabled': True, 'interval_hours': 72}})
    worker = RepairWorker.__new__(RepairWorker)
    worker.db = _Db()
    worker._migrate_legacy_job_configs(saved)
    assert worker.db.updates == [(9, {"enabled": 1,
                                      "trigger_config": json.dumps({"interval": 72.0, "unit": "hours"})})]


def test_a_full_pass_closes_the_reviews_it_no_longer_files_2890(library, monkeypatch):
    """#2890: a pair filed again under the other copy left the old review
    pending, and it could never be applied"""
    import json
    from database.music_database import MusicDatabase
    from core.repair_jobs.native_duplicate_detector import NativeDuplicateDetectorJob
    from core.library2.duplicate_review import find_duplicate_candidates
    import core.library.playlist_membership as playlists
    monkeypatch.setattr(playlists, '_active_server_and_client', lambda: (None, None))

    a, af, pa = copy(library, album="Single", fmt="mp3")
    b, bf, pb = copy(library, album="Album", fmt="flac")
    _c, cf, _pc = copy(library, title="Gone", album="X", isrc="GBXYZ7654321")
    db = MusicDatabase(library[0].path)
    now = find_duplicate_candidates(db, library[1], playlist_membership={})[0]
    old = dict(now, recommended_file_id=af)
    gone = dict(now, tracks=[dict(now["tracks"][0], file_id=cf), dict(now["tracks"][1], file_id=99)])
    ids = {}
    with closing(db._get_connection()) as conn:
        for name, entity, details in (("now", f"lib2:{b}", now), ("old", f"lib2:{a}", old),
                                      ("gone", f"lib2:{a}", gone)):
            ids[name] = conn.execute(
                "INSERT INTO repair_findings(job_id,finding_type,severity,entity_type,entity_id,file_path,"
                "title,details_json) VALUES('native_duplicate_detector','native_duplicate_tracks','info',"
                "'track',?,?,'Duplicate',?)", (entity, str(pb), json.dumps(details))).lastrowid
        conn.commit()

    def scan(scope=None):
        NativeDuplicateDetectorJob().scan(JobContext(
            db=db, config_manager=library[1], transfer_folder=str(library[3]),
            create_finding=lambda **_: False, playlist_membership=lambda: {}, scope=scope))

    def status():
        with closing(db._get_connection()) as conn:
            return {n: conn.execute("SELECT status FROM repair_findings WHERE id=?", (i,)).fetchone()[0]
                    for n, i in ids.items()}

    scan(scope={"file_paths": [str(pa), str(pb)]})
    assert set(status().values()) == {"pending"}  # a scoped pass never closes
    scan()
    assert status() == {"now": "pending", "old": "resolved", "gone": "resolved"}
