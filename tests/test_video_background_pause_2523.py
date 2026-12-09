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
    assert uf.feature_for_automation({'action_type': 'process_wishlist'}) is None


def test_video_pauses_only_while_every_profile_hides_it():
    db = _Db([ADMIN, KID], off={1: ['video'], 3: ['video']})
    assert uf.set_paused(db, 'video', True) == ['video']
    assert uf.background_paused(db, 'video')
    db.rows['ui_features_off:3'] = json.dumps([])          # the kid uses video
    assert not uf.background_paused(db, 'video')


def test_setup_music_only_pauses_video_podcasts_and_audiobooks():
    db = _Db([ADMIN])
    assert sorted(uf.pause_from_setup(db, ['music'], force=True)) == ['audiobooks', 'podcasts', 'video']
    assert sorted(uf.load_paused(db)) == ['audiobooks', 'podcasts', 'video']


def test_setup_with_video_or_youtube_keeps_video_running():
    for picked in (['music', 'video'], ['music', 'youtube']):
        db = _Db([ADMIN])
        uf.pause_from_setup(db, picked, force=True)
        assert 'video' not in uf.load_paused(db)


def test_the_boot_pass_runs_once_and_never_undoes_an_admin_unpause():
    db = _Db([ADMIN])
    uf.pause_from_setup(db, ['music'])                     # first boot after the update
    assert 'video' in uf.load_paused(db)
    uf.set_paused(db, 'video', False)                      # the admin wants video
    uf.pause_from_setup(db, ['music'])                     # next boot
    assert 'video' not in uf.load_paused(db)


def test_no_setup_answer_pauses_nothing():
    db = _Db([ADMIN])
    assert uf.pause_from_setup(db, None) == []
    assert uf.load_paused(db) == []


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

def test_no_video_server_while_paused_even_with_the_music_jellyfin(monkeypatch):
    from core.video import sources
    monkeypatch.setattr(sources, 'video_jellyfin_config', lambda db=None: {'base_url': 'http://jf:8096'})
    monkeypatch.setattr(sources, 'video_plex_config', lambda db=None: {})
    monkeypatch.setattr(sources, '_vdb', lambda db: None)
    assert sources.resolve_video_server() == 'jellyfin'      # inherited from music
    background_gate.set_check(lambda: True)
    assert sources.resolve_video_server() is None


def test_the_skip_marker_job_waits_while_paused():
    from core.video.markers.job import MarkerJob

    class _VDb:
        def get_setting(self, key):
            return None

    job = MarkerJob(_VDb(), busy_check=lambda: None, idle_check=lambda: True)
    background_gate.set_check(lambda: True)
    assert job.tick() is False
    assert job.waiting == 'switched off'


def test_the_engine_skips_video_automations_while_paused():
    from core.automation_engine import AutomationEngine

    db = _Db([ADMIN], off={1: ['video']}, paused=['video'])
    eng = AutomationEngine(db)
    assert eng.feature_paused({'action_type': 'video_scan_library'})
    assert eng.feature_paused({'action_type': 'process_wishlist'}) is None
