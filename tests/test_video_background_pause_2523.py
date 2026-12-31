"""#2523: "music only" kept scanning the jellyfin video libraries.

the video side inherits the music server's plex/jellyfin address, so a
jellyfin connected for music made video "configured": the library scan read
9,508 titles, preview thumbnails and skip markers ran, though setup was told
music only and every video page was hidden.

video joins the #1909 switch podcasts and audiobooks already had: an admin
pauses a part's jobs once every profile hides it, and setup pauses what it
wasn't picked for. every video job and the video server lookup ask
core.video.background_gate."""

import json

import pytest

from core import ui_features as uf
from core.video import background_gate


class _Db:
    def __init__(self, profiles, off=None, paused=None):
        self.rows = {}
        self.profiles = profiles
        for pid, feats in (off or {}).items():
            self.rows[f'ui_features_off:{pid}'] = json.dumps(feats)
        if paused is not None:
            self.rows['ui_features_paused'] = json.dumps(paused)

    def get_metadata(self, k):
        return self.rows.get(k)

    def set_metadata(self, k, v):
        self.rows[k] = v

    def get_all_profiles(self):
        return self.profiles


ADMIN = {'id': 1, 'is_admin': True, 'allowed_pages': None}
KID = {'id': 3, 'is_admin': False, 'allowed_pages': None}


@pytest.fixture(autouse=True)
def _no_gate():
    background_gate.set_check(None)
    yield
    background_gate.set_check(None)


# ── the switch ───────────────────────────────────────────────────────────────

def test_video_automations_belong_to_video():
    for action in ('video_scan_library', 'video_rss_sync', 'video_process_movie_wishlist',
                   'video_sync_collections', 'video_run_repair_job'):
        assert uf.feature_for_automation({'action_type': action}) == 'video'
    assert uf.feature_for_automation({'trigger_type': 'video_download_completed'}) == 'video'
    assert uf.feature_for_automation({'action_type': 'process_wishlist'}) == 'music'


def test_video_pauses_only_while_every_profile_hides_it():
    db = _Db([ADMIN, KID], off={1: ['video'], 3: ['video']})
    assert uf.set_paused(db, 'video', True) == ['video']
    assert uf.background_paused(db, 'video')
    # once off for the server, the kid showing it again only changes their
    # view (#2783 review M1): the admin's switch turns it back on
    db.rows['ui_features_off:3'] = json.dumps([])
    assert uf.background_paused(db, 'video')
    uf.set_paused(db, 'video', False)
    assert not uf.background_paused(db, 'video')
    # paused again while the kid uses it: it keeps running
    uf.set_paused(db, 'video', True)
    assert not uf.background_paused(db, 'video')


def test_setup_music_only_pauses_video_and_nothing_else():
    db = _Db([ADMIN], off={1: ['video']})
    assert uf.pause_from_setup(db, ['music'], force=True) == ['video']
    assert uf.load_paused(db) == ['video']          # podcasts and audiobooks untouched


def test_setup_with_video_or_youtube_keeps_video_running():
    for picked in (['music', 'video'], ['music', 'youtube']):
        db = _Db([ADMIN], off={1: ['video']})
        assert uf.pause_from_setup(db, picked, force=True) == []
        assert 'video' not in uf.load_paused(db)


def test_video_in_use_is_never_paused_from_setup():
    db = _Db([ADMIN], off={1: ['video']})
    assert uf.pause_from_setup(db, ['music'], video_in_use=True) == []
    assert uf.load_paused(db) == []


def test_an_admin_who_shows_video_is_never_paused_from_setup():
    db = _Db([ADMIN])                                # Movies & TV still on for the admin
    assert uf.pause_from_setup(db, ['music']) == []
    assert uf.load_paused(db) == []


def test_setup_never_unpauses_or_newly_pauses_the_other_parts():
    db = _Db([ADMIN], off={1: ['video']}, paused=['podcasts'])
    uf.pause_from_setup(db, ['music', 'podcasts'], force=True)
    assert sorted(uf.load_paused(db)) == ['podcasts', 'video']   # the admin's pause stands


def test_the_boot_pass_runs_once_and_never_undoes_an_admin_unpause():
    db = _Db([ADMIN], off={1: ['video']})
    uf.pause_from_setup(db, ['music'])                     # first boot after the update
    assert 'video' in uf.load_paused(db)
    uf.set_paused(db, 'video', False)                      # the admin wants video
    uf.pause_from_setup(db, ['music'])                     # next boot
    assert 'video' not in uf.load_paused(db)


def test_no_setup_answer_pauses_nothing():
    db = _Db([ADMIN], off={1: ['video']})
    assert uf.pause_from_setup(db, None) == []
    assert uf.load_paused(db) == []


# ── the guest and disabled profiles ──────────────────────────────────────────

def test_the_guest_and_disabled_profiles_dont_keep_a_part_running():
    guest = {'id': 9, 'is_admin': False, 'allowed_pages': None, 'is_guest': True}
    gone = {'id': 4, 'is_admin': False, 'allowed_pages': None, 'disabled': True}
    db = _Db([ADMIN, guest, gone], off={1: ['video']}, paused=['video'])
    assert uf.background_paused(db, 'video')
    uf.set_paused(db, 'video', False)                      # the admin turns video on
    assert not uf.background_paused(db, 'video')


def test_a_real_guest_row_doesnt_block_the_pause(tmp_path):
    from core import guest
    from database.music_database import MusicDatabase

    db = MusicDatabase(str(tmp_path / 'music.db'))
    assert guest.ensure_guest(db, login_required=False)
    guest.forget()
    profiles = db.get_all_profiles()
    assert any(p.get('is_guest') for p in profiles)
    admin = next(p for p in profiles if p.get('is_admin'))
    uf.save_off(db, admin['id'], ['video', 'podcasts'])
    uf.set_paused(db, 'video', True)
    uf.set_paused(db, 'podcasts', True)
    assert uf.background_paused(db, 'video')
    assert uf.background_paused(db, 'podcasts')             # #1909's pause works again too


def test_in_use_reads_settings_and_wishes_not_watch_state(tmp_path):
    from core.video.background_gate import video_in_use
    from database.video_database import VideoDatabase

    vdb = VideoDatabase(database_path=str(tmp_path / 'video.db'))
    assert video_in_use(vdb) is False
    vdb.set_setting('video_jellyfin_url', 'http://jf:8096')
    assert video_in_use(vdb) is True
    vdb.set_setting('video_jellyfin_url', '')
    assert video_in_use(vdb) is False
    assert video_in_use(None) is True                       # unknown: never pause on a guess


# ── the gate core/video reads ────────────────────────────────────────────────

def test_the_gate_is_open_until_a_check_is_wired():
    assert background_gate.paused() is False


def test_the_gate_follows_the_check_and_caches_it():
    calls = []
    now = [100.0]
    background_gate.set_check(lambda: calls.append(1) or True)
    assert background_gate.paused(clock=lambda: now[0]) is True
    assert background_gate.paused(clock=lambda: now[0] + 1) is True
    assert len(calls) == 1                                  # cached
    now[0] += background_gate.CACHE_S + 1
    background_gate.paused(clock=lambda: now[0])
    assert len(calls) == 2
    background_gate.forget()
    background_gate.paused(clock=lambda: now[0])
    assert len(calls) == 3


def test_a_failing_check_never_pauses_video():
    background_gate.set_check(lambda: (_ for _ in ()).throw(RuntimeError('db locked')))
    assert background_gate.paused() is False


# ── what it stops ────────────────────────────────────────────────────────────

def test_the_video_server_lookup_is_not_gated(monkeypatch):
    # the apps, seerr and ingest ask for the server: only the background work stops
    from core.video import sources
    monkeypatch.setattr(sources, 'video_jellyfin_config', lambda db=None: {'base_url': 'http://jf:8096'})
    monkeypatch.setattr(sources, 'video_plex_config', lambda db=None: {})
    monkeypatch.setattr(sources, '_vdb', lambda db: None)
    background_gate.set_check(lambda: True)
    assert sources.resolve_video_server() == 'jellyfin'


def test_no_library_is_read_while_paused():
    from core.video import library_scan
    background_gate.set_check(lambda: True)
    assert library_scan.start(None, [('movie', 'Movies')]) is False
    assert not any(v.get('library') == 'Movies' for v in library_scan.status().values())


def test_chapter_thumbnails_wait_while_paused():
    from core.player.chapter_thumbs import ChapterThumbWorker

    w = ChapterThumbWorker.__new__(ChapterThumbWorker)
    w.status = {}
    w._ffmpeg = lambda: (_ for _ in ()).throw(AssertionError('must not start work'))
    background_gate.set_check(lambda: True)
    assert w.run_pass() is False
    assert w.status['state'] == 'paused'


def test_the_collections_refresh_doesnt_start_while_paused(monkeypatch):
    from core.player import collections
    spawned = []
    monkeypatch.setattr(collections, '_spawn', spawned.append)   # its own errors are swallowed
    monkeypatch.setattr(collections, '_refreshing', False)
    background_gate.set_check(lambda: True)
    assert collections.refresh_in_background(object()) is False
    assert spawned == []


def test_the_skip_marker_job_waits_while_paused():
    from core.video.markers.job import MarkerJob

    class _VDb:
        def get_setting(self, key):
            return None

    job = MarkerJob(_VDb(), busy_check=lambda: None, idle_check=lambda: True)
    background_gate.set_check(lambda: True)
    assert job.tick() is False
    assert job.waiting == 'paused'


def test_the_engine_skips_video_automations_while_paused():
    from core.automation_engine import AutomationEngine

    db = _Db([ADMIN], off={1: ['video']}, paused=['video'])
    eng = AutomationEngine(db)
    assert eng.feature_paused({'action_type': 'video_scan_library'})
    assert eng.feature_paused({'action_type': 'process_wishlist'}) is None


def test_the_franchise_backfill_doesnt_start_while_paused():
    from core.video.collections import presets

    class _Db:
        def movies_missing_collection(self, limit=5000):
            raise AssertionError('the backfill ran')

    background_gate.set_check(lambda: True)
    assert presets.kick_franchise_backfill(_Db()) is False


def test_downloads_and_a_custom_library_count_as_video_in_use(tmp_path):
    from core.video.background_gate import video_in_use
    from database.video_database import VideoDatabase

    vdb = VideoDatabase(database_path=str(tmp_path / 'video.db'))
    assert video_in_use(vdb) is False                       # the built-in libraries alone don't count
    conn = vdb._get_connection()
    try:
        conn.execute("INSERT INTO video_libraries (kind, name, path) VALUES ('movie', 'Kids', '/media/kids')")
        conn.commit()
    finally:
        conn.close()
    assert video_in_use(vdb) is True


def test_a_scan_an_admin_starts_by_hand_still_runs_while_paused(monkeypatch):
    from core.video import library_scan
    ran = []
    monkeypatch.setattr(library_scan, '_run', lambda db, build, scanner: ran.append(1))
    monkeypatch.setattr(library_scan, '_worker', None)
    monkeypatch.setattr(library_scan, '_queue', [])
    monkeypatch.setattr(library_scan, '_state', {})
    background_gate.set_check(lambda: True)
    assert library_scan.start(None, [('movie', 'Movies')]) is False
    assert library_scan.start(None, [('movie', 'Movies')], manual=True) is True
    library_scan._worker.join(5)
    assert ran == [1]
