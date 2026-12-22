"""Tests for core/downloads/candidates.py — candidate fallback download logic."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import pytest

from core.downloads import candidates as dc
from core.runtime_state import (
    download_tasks,
    matched_context_lock,
    matched_downloads_context,
    tasks_lock,
)


# ---------------------------------------------------------------------------
# Fixtures + fakes
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_state():
    download_tasks.clear()
    matched_downloads_context.clear()
    yield
    download_tasks.clear()
    matched_downloads_context.clear()


@dataclass
class _Candidate:
    username: str = "user1"
    filename: str = "song.flac"
    confidence: float = 0.9
    size: int = 1000
    title: str = "Song"
    artist: str = "Artist"
    album: str = "Album"
    quality_score: float = 0.0
    upload_speed: int = 0
    queue_length: int = 0
    free_upload_slots: int = 0


@dataclass
class _Track:
    name: str = "Song Title"
    album: str = "Album Name"
    artists: list = None
    id: str = "spt-1"

    def __post_init__(self):
        if self.artists is None:
            self.artists = ["Artist Name"]


class _FakeSoulseek:
    def __init__(self, download_id="dl-1"):
        self._download_id = download_id
        self.download_calls = []
        self.download_profile_calls = []
        self.cancel_calls = []

    async def download(self, username, filename, size, *, quality_profile_id=None):
        self.download_calls.append((username, filename, size))
        self.download_profile_calls.append(quality_profile_id)
        return self._download_id

    async def cancel_download(self, download_id, username, remove=True):
        self.cancel_calls.append((download_id, username, remove))


class _FakeSpotify:
    def __init__(self, track_details=None):
        self._track_details = track_details

    def get_track_details(self, track_id):
        return self._track_details


class _FakeDB:
    def __init__(self, blacklisted=None):
        self._blacklisted = blacklisted or set()

    def is_blacklisted(self, username, filename):
        return (username, filename) in self._blacklisted


def _run_async(coro):
    """Drive async functions synchronously for tests."""
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _build_deps(
    *,
    soulseek=None,
    spotify=None,
    db=None,
    update_status=None,
    on_complete=None,
):
    deps = dc.CandidatesDeps(
        download_orchestrator=soulseek or _FakeSoulseek(),
        spotify_client=spotify or _FakeSpotify(),
        run_async=_run_async,
        get_database=lambda: db or _FakeDB(),
        update_task_status=update_status or (lambda task_id, status: None),
        make_context_key=lambda u, f: f"{u}::{f}",
        on_download_completed=on_complete or (lambda *a, **kw: None),
    )
    return deps


def _seed_task(task_id, *, status="pending", track_info=None, used_sources=None,
               download_id=None, profile_id=1):
    download_tasks[task_id] = {
        "status": status,
        "track_info": track_info or {},
        "used_sources": used_sources or set(),
        "download_id": download_id,
        "profile_id": profile_id,
    }


# ---------------------------------------------------------------------------
# Happy path — first candidate succeeds
# ---------------------------------------------------------------------------

def test_first_candidate_starts_download_and_returns_true():
    """High-confidence candidate accepts → download_id stored, context populated, returns True."""
    deps = _build_deps()
    _seed_task("t1")
    candidates = [_Candidate(filename="best.flac", confidence=0.95)]
    track = _Track()

    result = dc.attempt_download_with_candidates("t1", candidates, track, batch_id="b1", deps=deps)

    assert result is True
    assert deps.download_orchestrator.download_calls == [("user1", "best.flac", 1000)]
    assert download_tasks["t1"]["download_id"] == "dl-1"
    assert "user1::best.flac" in matched_downloads_context


def test_retry_context_preserves_exact_library_entity_from_track_info():
    deps = _build_deps()
    entity = {"track_id": 42, "album_id": 7, "quality_profile_id": 3}
    _seed_task("t_lib2", track_info={
        "name": "Song Title",
        "artists": [{"name": "Artist Name"}],
        "album": {"name": "Album Name"},
        "lib2_entity": entity,
        "_acquisition_import_id": "aim1-test",
    })

    result = dc.attempt_download_with_candidates(
        "t_lib2",
        [_Candidate(filename="retry.flac")],
        _Track(),
        deps=deps,
    )

    assert result is True
    context = matched_downloads_context["user1::retry.flac"]
    assert context["track_info"]["lib2_entity"] == entity
    assert context["track_info"]["_acquisition_import_id"] == "aim1-test"


def test_item_quality_profile_reaches_download_dispatch():
    deps = _build_deps()
    _seed_task("t-profile", track_info={'quality_profile_id': 42})

    result = dc.attempt_download_with_candidates(
        "t-profile",
        [_Candidate(username='usenet', filename='release.nzb')],
        _Track(),
        batch_id="b1",
        deps=deps,
    )

    assert result is True
    assert deps.download_orchestrator.download_profile_calls == [42]


def test_candidates_tried_in_confidence_order():
    """Multiple candidates → tried highest-confidence first."""
    deps = _build_deps()
    _seed_task("t2")
    candidates = [
        _Candidate(filename="low.flac", confidence=0.5),
        _Candidate(filename="high.flac", confidence=0.95),
        _Candidate(filename="mid.flac", confidence=0.7),
    ]
    track = _Track()

    dc.attempt_download_with_candidates("t2", candidates, track, batch_id=None, deps=deps)

    # First call should be the highest-confidence one
    assert deps.download_orchestrator.download_calls[0][1] == "high.flac"


def test_observed_speed_fallback_is_retried_only_after_alternatives():
    class _SequentialSoulseek(_FakeSoulseek):
        async def download(self, username, filename, size, *, quality_profile_id=None):
            self.download_calls.append((username, filename, size))
            self.download_profile_calls.append(quality_profile_id)
            return 'dl-slow' if filename == 'slow.flac' else None

    soulseek = _SequentialSoulseek()
    deps = _build_deps(soulseek=soulseek)
    _seed_task('slow-fallback', used_sources={'slow_slow.flac'})
    download_tasks['slow-fallback']['_slow_fallback_source_key'] = 'slow_slow.flac'
    download_tasks['slow-fallback']['_slow_fallback_speed_bps'] = 100_000
    candidates = [
        _Candidate(username='slow', filename='slow.flac', confidence=0.99),
        _Candidate(username='alternative', filename='alternative.flac', confidence=0.5),
    ]

    result = dc.attempt_download_with_candidates(
        'slow-fallback', candidates, _Track(), batch_id='b1', deps=deps,
    )

    assert result is True
    assert [call[1] for call in soulseek.download_calls] == [
        'alternative.flac',
        'slow.flac',
    ]
    assert download_tasks['slow-fallback']['download_id'] == 'dl-slow'
    assert download_tasks['slow-fallback']['_observed_speed_exempt'] is True
    assert '_slow_fallback_source_key' not in download_tasks['slow-fallback']


# ---------------------------------------------------------------------------
# used_sources dedupe
# ---------------------------------------------------------------------------

def test_already_tried_source_skipped():
    """Source in used_sources is skipped (no duplicate download attempt)."""
    deps = _build_deps()
    _seed_task("t3", used_sources={"user1_already.flac"})
    candidates = [
        _Candidate(filename="already.flac", confidence=0.9),
        _Candidate(filename="fresh.flac", confidence=0.85),
    ]
    track = _Track()

    dc.attempt_download_with_candidates("t3", candidates, track, batch_id=None, deps=deps)

    # First candidate skipped (already used), second one tried
    assert len(deps.download_orchestrator.download_calls) == 1
    assert deps.download_orchestrator.download_calls[0][1] == "fresh.flac"


# ---------------------------------------------------------------------------
# Blacklist
# ---------------------------------------------------------------------------

def test_blacklisted_source_skipped():
    """Blacklisted candidate is skipped."""
    db = _FakeDB(blacklisted={("user1", "blacklisted.flac")})
    deps = _build_deps(db=db)
    _seed_task("t4")
    candidates = [
        _Candidate(filename="blacklisted.flac", confidence=0.95),
        _Candidate(filename="ok.flac", confidence=0.85),
    ]
    track = _Track()

    dc.attempt_download_with_candidates("t4", candidates, track, batch_id=None, deps=deps)

    assert deps.download_orchestrator.download_calls[0][1] == "ok.flac"


# ---------------------------------------------------------------------------
# Cancellation paths
# ---------------------------------------------------------------------------

def test_cancellation_before_attempt_returns_false():
    """status=cancelled at top of loop → return False, no download attempted."""
    deps = _build_deps()
    _seed_task("t5", status="cancelled")
    candidates = [_Candidate()]
    track = _Track()

    result = dc.attempt_download_with_candidates("t5", candidates, track, batch_id=None, deps=deps)

    assert result is False
    assert deps.download_orchestrator.download_calls == []


def test_task_deleted_returns_false():
    """Task removed from download_tasks mid-loop → return False."""
    deps = _build_deps()
    # Task NOT seeded — looks deleted
    candidates = [_Candidate()]
    track = _Track()

    result = dc.attempt_download_with_candidates("missing", candidates, track, batch_id=None, deps=deps)

    assert result is False


def test_active_download_id_skips_new_download():
    """If task already has download_id, candidate skipped (race protection)."""
    deps = _build_deps()
    _seed_task("t6", download_id="existing-dl")
    candidates = [_Candidate(), _Candidate(filename="other.flac")]
    track = _Track()

    dc.attempt_download_with_candidates("t6", candidates, track, batch_id=None, deps=deps)

    # Both candidates skipped (download_id already present)
    assert deps.download_orchestrator.download_calls == []


def test_cancellation_after_download_starts_calls_cancel_and_lifecycle(monkeypatch):
    """If task is cancelled after download_id assigned, cancel_download fires + on_complete(False)."""
    completion_calls = []
    acquisition_cancels = []
    from core.acquisition import pipeline_callback
    monkeypatch.setattr(
        pipeline_callback,
        "notify_correlated_grab_cancelled",
        lambda download_id: acquisition_cancels.append(download_id),
    )
    deps = _build_deps(on_complete=lambda batch_id, task_id, success=None: completion_calls.append((batch_id, task_id, success)))
    _seed_task("t7")
    candidates = [_Candidate()]
    track = _Track()

    # Simulate cancel happening between download_id assignment and final lock check.
    # update_task_status is the callback that runs RIGHT after the download starts.
    # We use it to flip status to cancelled.
    def cancel_mid_flight(task_id, status):
        if status == "downloading":
            with tasks_lock:
                if task_id in download_tasks:
                    pass  # status set legitimately
            # No-op here; we'll cancel via the lock directly below
            download_tasks[task_id]["status"] = "cancelled"

    deps.update_task_status = cancel_mid_flight

    result = dc.attempt_download_with_candidates("t7", candidates, track, batch_id="b7", deps=deps)

    assert result is False
    # cancel_download was called for the in-flight transfer
    assert deps.download_orchestrator.cancel_calls
    assert acquisition_cancels == ["dl-1"]
    # on_download_completed fired with success=False to free the worker slot
    assert completion_calls == [("b7", "t7", False)]


def test_cancel_after_download_frees_slot_outside_tasks_lock():
    """Regression: the mid-download-cancel completion callback MUST run outside
    tasks_lock. on_download_completed re-acquires it and tasks_lock is
    non-reentrant, so an in-lock call deadlocked the worker WHILE HOLDING the
    global lock, freezing all downloads. Prove the lock is free when the callback
    fires by having it acquire the lock (times out on the buggy in-lock version)."""
    acquired = []

    def _cb(batch_id, task_id, success=None):
        got = tasks_lock.acquire(timeout=2)
        acquired.append(got)
        if got:
            tasks_lock.release()

    deps = _build_deps(on_complete=_cb)
    _seed_task("t8")

    def cancel_mid_flight(task_id, status):
        if status == "downloading":
            download_tasks[task_id]["status"] = "cancelled"

    deps.update_task_status = cancel_mid_flight

    result = dc.attempt_download_with_candidates("t8", [_Candidate()], _Track(), batch_id="b8", deps=deps)
    assert result is False
    assert acquired == [True]   # lock was free when the callback ran


# ---------------------------------------------------------------------------
# Failure path — all candidates exhausted
# ---------------------------------------------------------------------------

def test_all_candidates_failed_returns_false():
    """If download_orchestrator.download returns None (failure) for all candidates, returns False."""
    soulseek = _FakeSoulseek(download_id=None)
    deps = _build_deps(soulseek=soulseek)
    _seed_task("t8")
    candidates = [_Candidate(filename="c1.flac"), _Candidate(filename="c2.flac")]
    track = _Track()

    result = dc.attempt_download_with_candidates("t8", candidates, track, batch_id=None, deps=deps)

    assert result is False
    # Both candidates were tried
    assert len(soulseek.download_calls) == 2


def test_exception_during_download_continues_to_next_candidate():
    """An exception on one candidate → continue to the next."""
    call_count = [0]

    class _FlakySoulseek(_FakeSoulseek):
        async def download(self, username, filename, size):
            call_count[0] += 1
            if call_count[0] == 1:
                raise RuntimeError("network blip")
            return "dl-2"

    soulseek = _FlakySoulseek()
    deps = _build_deps(soulseek=soulseek)
    _seed_task("t9")
    candidates = [_Candidate(filename="c1.flac"), _Candidate(filename="c2.flac")]
    track = _Track()

    result = dc.attempt_download_with_candidates("t9", candidates, track, batch_id=None, deps=deps)

    assert result is True
    assert download_tasks["t9"]["download_id"] == "dl-2"


# ---------------------------------------------------------------------------
# Context payload
# ---------------------------------------------------------------------------

def test_explicit_album_context_uses_real_album_data():
    """track_info with _is_explicit_album_download=True copies real album/artist context."""
    deps = _build_deps()
    explicit_album = {
        "id": "alb-real",
        "name": "Real Album",
        "release_date": "2024-05-05",
        "total_tracks": 12,
        "total_discs": 2,
        "album_type": "album",
        "image_url": "http://img/a.jpg",
    }
    explicit_artist = {"id": "art-real", "name": "Real Artist"}
    _seed_task("t10", track_info={
        "_is_explicit_album_download": True,
        "_explicit_album_context": explicit_album,
        "_explicit_artist_context": explicit_artist,
        "track_number": 5,
        "disc_number": 2,
    })
    candidates = [_Candidate(filename="explicit.flac")]
    track = _Track(album="Real Album", artists=["Real Artist"])

    dc.attempt_download_with_candidates("t10", candidates, track, batch_id=None, deps=deps)

    ctx = matched_downloads_context["user1::explicit.flac"]
    assert ctx["spotify_album"]["id"] == "alb-real"
    assert ctx["spotify_album"]["total_discs"] == 2
    assert ctx["spotify_artist"]["id"] == "art-real"
    assert ctx["is_album_download"] is True


def test_track_number_from_track_info_preferred_over_api():
    """track_number from track_info wins over track object and API."""
    api_track = {"track_number": 99, "disc_number": 9, "album": {}}
    deps = _build_deps(spotify=_FakeSpotify(track_details=api_track))
    _seed_task("t11", track_info={"track_number": 5, "disc_number": 1})
    candidates = [_Candidate()]
    track = _Track()

    dc.attempt_download_with_candidates("t11", candidates, track, batch_id=None, deps=deps)

    enhanced = matched_downloads_context["user1::song.flac"]["original_search_result"]
    assert enhanced["track_number"] == 5
    assert enhanced["disc_number"] == 1


def test_api_backfills_album_context_when_missing():
    """When local album context is incomplete, Spotify API backfills release_date / album_type."""
    api_track = {
        "track_number": 7,
        "disc_number": 1,
        "album": {
            "id": "alb-from-api",
            "release_date": "2025-01-01",
            "album_type": "album",
            "total_tracks": 10,
            "images": [{"url": "http://api/img.jpg"}],
        },
    }
    deps = _build_deps(spotify=_FakeSpotify(track_details=api_track))
    # No track_info track_number → triggers API fallback
    _seed_task("t12")
    candidates = [_Candidate()]
    track = _Track(album="Album Name")  # truthy but no detailed metadata locally

    dc.attempt_download_with_candidates("t12", candidates, track, batch_id=None, deps=deps)

    ctx = matched_downloads_context["user1::song.flac"]
    # release_date defaults to '' in the fallback context, so backfill fires.
    assert ctx["spotify_album"]["release_date"] == "2025-01-01"
    # Note: id stays "from_sync_modal" because the fallback assigns a non-empty
    # placeholder, and the backfill only fires when `not spotify_album_context.get('id')`.
    # The current behavior is what production does — assertion documents that.
    assert ctx["spotify_album"]["id"] == "from_sync_modal"


def _patch_primary_source(monkeypatch, source, album):
    from core.metadata import album_tracks, registry
    monkeypatch.setattr(registry, "get_primary_source", lambda: source)
    monkeypatch.setattr(album_tracks, "get_album_for_source", lambda *_a, **_k: album)


def test_playlist_track_gets_the_albums_own_credit_not_the_singer(monkeypatch):
    """#1385: 'Let It Go' from a playlist was filed under Idina Menzel/Frozen.
    the track's album had no artists, so the track artist was made the album
    artist before the source backfill could supply the real one."""
    _patch_primary_source(monkeypatch, "itunes", {
        "id": "it-frozen", "release_date": "2013-11-25", "total_tracks": 32,
        "album_type": "album", "artists": [{"name": "Various Artists", "id": "va"}],
    })
    deps = _build_deps()
    _seed_task("t20", track_info={
        "track_number": 5,
        "album": {"id": "it-frozen", "name": "Frozen (Original Motion Picture Soundtrack)"},
    })
    track = _Track(album="Frozen (Original Motion Picture Soundtrack)", artists=["Idina Menzel"])

    dc.attempt_download_with_candidates("t20", [_Candidate()], track, batch_id=None, deps=deps)

    album = matched_downloads_context["user1::song.flac"]["spotify_album"]
    assert album["artists"] == [{"name": "Various Artists", "id": "va"}]


def test_playlist_track_falls_back_to_its_artist_when_the_source_has_no_credit(monkeypatch):
    _patch_primary_source(monkeypatch, "itunes", None)
    deps = _build_deps()
    _seed_task("t21", track_info={"track_number": 5, "album": {"id": "it-x", "name": "Some Album"}})
    track = _Track(album="Some Album", artists=["Solo Artist"])

    dc.attempt_download_with_candidates("t21", [_Candidate()], track, batch_id=None, deps=deps)

    album = matched_downloads_context["user1::song.flac"]["spotify_album"]
    assert album["artists"] == [{"name": "Solo Artist"}]


def test_deezer_search_track_gets_its_albums_artist_and_count(monkeypatch):
    """#1605 (cremonies): 'How Far I'll Go' downloaded alone from deezer search
    on a spotify-primary install came out as Auli'i Cravalho, 4/1. the search
    now sends the track's own album id and the backfill asks deezer for it."""
    from core.metadata import album_tracks, registry
    calls = []
    monkeypatch.setattr(registry, "get_primary_source", lambda: "spotify")
    monkeypatch.setattr(album_tracks, "get_album_for_source", lambda s, a, **_k: calls.append((s, a)) or {
        "id": "14582002", "release_date": "2016-11-18", "total_tracks": 59, "album_type": "album",
        "artists": [{"name": "Lin-Manuel Miranda", "id": "1545788"}],
    })
    deps = _build_deps()
    _seed_task("t22", track_info={
        "id": "136340808", "source": "deezer", "track_number": 4,
        "album": {"id": "14582002", "name": "Moana (Deluxe)", "images": [], "release_date": None},
    })
    track = _Track(album="Moana (Deluxe)", artists=["Auli'i Cravalho"])

    dc.attempt_download_with_candidates("t22", [_Candidate()], track, batch_id=None, deps=deps)

    assert calls == [("deezer", "14582002")]
    album = matched_downloads_context["user1::song.flac"]["spotify_album"]
    assert album["artists"] == [{"name": "Lin-Manuel Miranda", "id": "1545788"}]
    assert album["total_tracks"] == 59


def test_deezer_search_single_keeps_its_real_single_type(monkeypatch):
    """#1605: the search no longer calls every track a single, so a real
    single has to get its type from the lookup, not the 'album' default."""
    from core.metadata import album_tracks, registry
    monkeypatch.setattr(registry, "get_primary_source", lambda: "spotify")
    monkeypatch.setattr(album_tracks, "get_album_for_source", lambda *_a, **_k: {
        "id": "9", "release_date": "2024-01-01", "total_tracks": 1, "album_type": "single",
        "artists": [{"name": "Solo"}],
    })
    deps = _build_deps()
    _seed_task("t23", track_info={"source": "deezer", "track_number": 1,
                                  "album": {"id": "9", "name": "Hit"}})
    dc.attempt_download_with_candidates("t23", [_Candidate()], _Track(album="Hit", artists=["Solo"]),
                                        batch_id=None, deps=deps)
    assert matched_downloads_context["user1::song.flac"]["spotify_album"]["album_type"] == "single"


def test_album_type_still_defaults_to_album_when_nothing_names_one(monkeypatch):
    _patch_primary_source(monkeypatch, "itunes", None)
    deps = _build_deps()
    _seed_task("t24", track_info={"track_number": 1, "album": {"id": "it-y", "name": "Some Album"}})
    dc.attempt_download_with_candidates("t24", [_Candidate()], _Track(album="Some Album"),
                                        batch_id=None, deps=deps)
    assert matched_downloads_context["user1::song.flac"]["spotify_album"]["album_type"] == "album"


def test_the_artist_page_section_lock_reaches_the_album_context():
    """an artist-page download locks the release type to its section; the
    context the path builder reads has to keep that lock"""
    deps = _build_deps()
    _seed_task("t30", track_info={
        "_is_explicit_album_download": True,
        "_explicit_album_context": {"id": "fs1", "name": "Flow State Sampler", "album_type": "album",
                                    "album_type_locked": True, "release_date": "2021-01-01",
                                    "total_tracks": 3},
        "_explicit_artist_context": {"id": "ab", "name": "Above & Beyond"},
        "track_number": 1,
    })
    dc.attempt_download_with_candidates("t30", [_Candidate()], _Track(album="Flow State Sampler"),
                                        batch_id=None, deps=deps)
    album = matched_downloads_context["user1::song.flac"]["spotify_album"]
    assert album["album_type"] == "album" and album["album_type_locked"] is True


def test_the_lock_also_survives_the_playlist_fallback_context():
    deps = _build_deps()
    _seed_task("t31", track_info={"track_number": 1, "album": {
        "id": "fs1", "name": "Flow State Sampler", "album_type": "album", "album_type_locked": True,
        "release_date": "2021-01-01", "total_tracks": 3, "artists": [{"name": "Above & Beyond"}]}})
    dc.attempt_download_with_candidates("t31", [_Candidate()], _Track(album="Flow State Sampler"),
                                        batch_id=None, deps=deps)
    assert matched_downloads_context["user1::song.flac"]["spotify_album"]["album_type_locked"] is True


# ---------------------------------------------------------------------------
# Sort by confidence is stable for equal scores
# ---------------------------------------------------------------------------

def test_candidates_with_equal_confidence_both_tried():
    """Equal-confidence candidates are tried in their existing order."""
    deps = _build_deps()
    _seed_task("t13")
    candidates = [
        _Candidate(filename="a.flac", confidence=0.9),
        _Candidate(filename="b.flac", confidence=0.9),
    ]
    track = _Track()

    dc.attempt_download_with_candidates("t13", candidates, track, batch_id=None, deps=deps)

    # First one wins — second never tried because download succeeded
    assert len(deps.download_orchestrator.download_calls) == 1
    assert deps.download_orchestrator.download_calls[0][1] == "a.flac"


def test_user_manual_pick_injects_acoustid_bypass_into_post_process_context():
    """Issue #701: when the user picks a specific candidate via the
    candidates modal, the download_selected_candidate endpoint sets
    `_user_manual_pick=True` on the task. The candidates helper must
    propagate that into the stored post-process context as
    `_skip_quarantine_check='acoustid'`; without it the manual pick
    loops straight back into quarantine whenever AcoustID disagrees
    with the user's selection."""
    deps = _build_deps()
    _seed_task("t_manual_pick")
    download_tasks["t_manual_pick"]["_user_manual_pick"] = True

    candidates = [_Candidate(filename="picked.flac", confidence=0.99)]
    track = _Track()

    result = dc.attempt_download_with_candidates("t_manual_pick", candidates, track, batch_id="b1", deps=deps)

    assert result is True
    ctx = matched_downloads_context["user1::picked.flac"]
    assert ctx["_skip_quarantine_check"] == "acoustid"
    assert ctx["_user_manual_pick"] is True


def _with_blocklist(monkeypatch, blocked):
    from core.downloads import failed_blocklist
    monkeypatch.setattr(failed_blocklist, "is_blocked",
                        lambda db, **who: failed_blocklist.fingerprint(**who) in blocked)
    monkeypatch.setattr(failed_blocklist, "remove", lambda db, fp: blocked.discard(fp) or True)


def test_a_file_that_failed_for_good_is_only_downloaded_when_picked_by_hand(monkeypatch):
    from core.downloads import failed_blocklist
    failed = _Candidate(filename="Artist - Song.flac", confidence=0.99)
    failed.artist, failed.title = "Artist", "Song"
    blocked = {failed_blocklist.fingerprint("soulseek", "Artist", "Song", failed.size)}
    _with_blocklist(monkeypatch, blocked)

    _seed_task("t_auto")
    deps = _build_deps()
    assert dc.attempt_download_with_candidates("t_auto", [failed], _Track(), batch_id="b1", deps=deps) is False
    assert deps.download_orchestrator.download_calls == [] and blocked

    _seed_task("t_hand")
    download_tasks["t_hand"]["_user_manual_pick"] = True
    assert dc.attempt_download_with_candidates("t_hand", [failed], _Track(), batch_id="b1", deps=deps) is True
    assert not blocked, "the retry takes the block off, so the next search finds the file too"
    # what a give-up blocks the file by
    picked = download_tasks["t_hand"]["picked_candidate"]
    assert (picked["artist"], picked["title"]) == ("Artist", "Song")


def test_quality_override_on_a_manual_pick_also_skips_the_quality_guard():
    """The inspector's "grab anyway" on a below-profile row: without this
    the file downloads, the import quality guard quarantines it, and the
    override did nothing but waste a download."""
    deps = _build_deps()
    _seed_task("t_override_q")
    download_tasks["t_override_q"]["_user_manual_pick"] = True
    download_tasks["t_override_q"]["_override_quality"] = True

    result = dc.attempt_download_with_candidates(
        "t_override_q", [_Candidate(filename="mp3.mp3", confidence=0.99)], _Track(),
        batch_id="b1", deps=deps)

    assert result is True
    ctx = matched_downloads_context["user1::mp3.mp3"]
    assert ctx["_skip_quarantine_check"] == ["acoustid", "quality", "bit_depth"]


def test_quality_override_flag_is_ignored_without_a_manual_pick():
    deps = _build_deps()
    _seed_task("t_override_auto")
    download_tasks["t_override_auto"]["_override_quality"] = True

    dc.attempt_download_with_candidates(
        "t_override_auto", [_Candidate(filename="auto2.flac", confidence=0.99)], _Track(),
        batch_id="b1", deps=deps)

    assert "_skip_quarantine_check" not in matched_downloads_context["user1::auto2.flac"]


def test_auto_search_pick_does_not_inject_acoustid_bypass():
    """The bypass is ONLY for user-initiated manual picks. Auto-search
    candidate picks (which run during the normal download flow) must
    still get AcoustID verification — they're the canonical guard
    against the wrong-file leak that quarantine exists to catch."""
    deps = _build_deps()
    _seed_task("t_auto_pick")  # No _user_manual_pick flag set

    candidates = [_Candidate(filename="auto.flac", confidence=0.99)]
    track = _Track()

    result = dc.attempt_download_with_candidates("t_auto_pick", candidates, track, batch_id="b1", deps=deps)

    assert result is True
    ctx = matched_downloads_context["user1::auto.flac"]
    assert "_skip_quarantine_check" not in ctx
    assert "_user_manual_pick" not in ctx


def test_skip_acoustid_track_flag_injects_bypass():
    """Issue #797: when the album-download request had the per-request
    'Skip AcoustID verification' toggle on, the master worker stamps
    `_skip_acoustid=True` onto each track's track_info. The candidates
    helper must propagate that into the post-process context as
    `_skip_quarantine_check='acoustid'` so AcoustID never quarantines
    this request's files (e.g. correct downloads of non-English artists
    whose native-script metadata AcoustID can't reconcile)."""
    deps = _build_deps()
    _seed_task("t_skip_aid", track_info={"_skip_acoustid": True})

    candidates = [_Candidate(filename="skip.flac", confidence=0.99)]
    track = _Track()

    result = dc.attempt_download_with_candidates("t_skip_aid", candidates, track, batch_id="b1", deps=deps)

    assert result is True
    ctx = matched_downloads_context["user1::skip.flac"]
    assert ctx["_skip_quarantine_check"] == "acoustid"
    # It's the toggle path, NOT a manual pick.
    assert "_user_manual_pick" not in ctx


def test_no_skip_acoustid_flag_keeps_verification():
    """Without the toggle (no `_skip_acoustid` on track_info), AcoustID
    verification must still run — the bypass is opt-in per request."""
    deps = _build_deps()
    _seed_task("t_no_skip_aid", track_info={})  # no _skip_acoustid

    candidates = [_Candidate(filename="verify.flac", confidence=0.99)]
    track = _Track()

    result = dc.attempt_download_with_candidates("t_no_skip_aid", candidates, track, batch_id="b1", deps=deps)

    assert result is True
    ctx = matched_downloads_context["user1::verify.flac"]
    assert "_skip_quarantine_check" not in ctx


# ---------------------------------------------------------------------------
# Scheduled acquisition correlation (roadmap 3 slice 2): a wishlist-worker
# dispatch whose track_info rides lib2 mirror context correlates into the
# acquisition contract and stamps the grab marker into the post-process
# context. Strictly observational — a failing correlation must never touch
# the download itself.
# ---------------------------------------------------------------------------

_LIB2_SOURCE_INFO = {
    "source": "library_v2",
    "lib2_track_id": 42,
    "lib2_album_id": 7,
    "quality_profile_id": 3,
}


def _capture_scheduled_correlation(monkeypatch, markers=None, order=None):
    calls = []

    def _fake(**kwargs):
        if order is not None:
            order.append("prepare")
        calls.append(kwargs)
        return markers

    from core.acquisition import manual_grab
    monkeypatch.setattr(manual_grab, "try_prepare_scheduled_grab", _fake)
    return calls


def test_wishlist_lib2_dispatch_correlates_and_stamps_grab_marker(monkeypatch):
    order = []
    calls = _capture_scheduled_correlation(
        monkeypatch,
        markers={"download_id": "scheduled-x", "request_id": "arq1-x"},
        order=order,
    )

    class _OrderedSoulseek(_FakeSoulseek):
        async def download(self, username, filename, size):
            order.append("dispatch")
            return await super().download(username, filename, size)

    from core.acquisition import manual_grab
    monkeypatch.setattr(
        manual_grab,
        "bind_correlated_grab_transfer",
        lambda markers, transfer_id: order.append(
            ("bind", markers["download_id"], transfer_id)),
    )
    deps = _build_deps(soulseek=_OrderedSoulseek())
    _seed_task("t_wl", track_info={"source_info": dict(_LIB2_SOURCE_INFO)})

    result = dc.attempt_download_with_candidates(
        "t_wl", [_Candidate(filename="wl.flac")], _Track(), batch_id="b_wl", deps=deps)

    assert result is True
    assert len(calls) == 1
    assert calls[0]["lib2_context"] == {
        "track_id": 42, "album_id": 7, "quality_profile_id": 3}
    assert calls[0]["task_id"] == "t_wl"
    assert calls[0]["batch_id"] == "b_wl"
    assert calls[0]["source"] == "soulseek"
    assert calls[0]["search_result"]["filename"] == "wl.flac"
    assert order == [
        "prepare", "dispatch", ("bind", "scheduled-x", "dl-1")]
    ctx = matched_downloads_context["user1::wl.flac"]
    assert ctx["_acquisition_grab_download_id"] == "scheduled-x"
    assert ctx["track_info"]["source_info"]["lib2_track_id"] == 42


def test_wishlist_source_info_json_string_is_parsed(monkeypatch):
    import json
    calls = _capture_scheduled_correlation(
        monkeypatch, markers={"download_id": "scheduled-y", "request_id": "arq1-y"})
    deps = _build_deps()
    _seed_task("t_wl_json", track_info={
        "source_info": json.dumps(_LIB2_SOURCE_INFO)})

    dc.attempt_download_with_candidates(
        "t_wl_json", [_Candidate(filename="wlj.flac")], _Track(), deps=deps)

    assert len(calls) == 1
    assert calls[0]["lib2_context"]["track_id"] == 42


def test_native_acquisition_dispatch_is_not_double_correlated(monkeypatch):
    calls = _capture_scheduled_correlation(monkeypatch)
    deps = _build_deps()
    _seed_task("t_native", track_info={
        "source_info": dict(_LIB2_SOURCE_INFO),
        "_acquisition_import_id": "aim1-test",
    })

    dc.attempt_download_with_candidates(
        "t_native", [_Candidate(filename="native.flac")], _Track(), deps=deps)

    assert calls == []
    assert "_acquisition_grab_download_id" not in (
        matched_downloads_context["user1::native.flac"])


def test_user_manual_pick_is_not_scheduled_correlated(monkeypatch):
    calls = _capture_scheduled_correlation(monkeypatch)
    deps = _build_deps()
    _seed_task("t_pick", track_info={"source_info": dict(_LIB2_SOURCE_INFO)})
    download_tasks["t_pick"]["_user_manual_pick"] = True

    dc.attempt_download_with_candidates(
        "t_pick", [_Candidate(filename="pick.flac")], _Track(), deps=deps)

    assert calls == []


def test_wishlist_without_lib2_context_uses_legacy_shadow_correlation(monkeypatch):
    calls = _capture_scheduled_correlation(
        monkeypatch, markers={"download_id": "scheduled-shadow", "request_id": "arq1-z"})
    deps = _build_deps()
    _seed_task("t_pl", track_info={
        "id": "spotify-track-123",
        "name": "Song Title",
        "artists": [{"name": "Artist Name"}],
        "source_info": {"playlist_name": "My Playlist"},
    })

    dc.attempt_download_with_candidates(
        "t_pl", [_Candidate(filename="pl.flac")], _Track(), deps=deps)

    assert len(calls) == 1
    assert calls[0]["lib2_context"] is None
    assert calls[0]["target_context"]["id"] == "spotify-track-123"
    assert matched_downloads_context[
        "user1::pl.flac"]["_acquisition_grab_download_id"] == "scheduled-shadow"


def test_nonadmin_wishlist_dispatch_stays_outside_admin_acquisition(monkeypatch):
    calls = _capture_scheduled_correlation(monkeypatch)
    from core.acquisition import manual_grab
    monkeypatch.setattr(
        manual_grab, "correlation_enforcement_enabled", lambda: True)
    deps = _build_deps()
    _seed_task(
        "t_other_profile",
        profile_id=2,
        track_info={"id": "spotify-track-123", "name": "Song Title"},
    )

    result = dc.attempt_download_with_candidates(
        "t_other_profile", [_Candidate(filename="other.flac")], _Track(), deps=deps)

    assert result is True
    assert calls == []


def test_enforcement_blocks_scheduled_dispatch_without_preparation(monkeypatch):
    _capture_scheduled_correlation(monkeypatch, markers=None)
    from core.acquisition import manual_grab
    monkeypatch.setattr(
        manual_grab, "correlation_enforcement_enabled", lambda: True)
    outcomes = []
    from core.acquisition import correlation_coverage
    monkeypatch.setattr(
        correlation_coverage,
        "record_correlation_outcome_fail_open",
        lambda consumer, outcome: outcomes.append((consumer, outcome)),
    )
    soulseek = _FakeSoulseek()
    deps = _build_deps(soulseek=soulseek)
    _seed_task(
        "t_enforced",
        track_info={"id": "spotify-track-e", "name": "Song Title"},
    )

    result = dc.attempt_download_with_candidates(
        "t_enforced", [_Candidate(filename="enforced.flac")], _Track(), deps=deps)

    assert result is False
    assert soulseek.download_calls == []
    assert outcomes == [("scheduled", "blocked")]


def test_failed_correlation_never_blocks_the_download(monkeypatch):
    def _boom(**kwargs):
        raise RuntimeError("correlation exploded")

    from core.acquisition import manual_grab
    monkeypatch.setattr(manual_grab, "try_prepare_scheduled_grab", _boom)
    outcomes = []
    from core.acquisition import correlation_coverage
    monkeypatch.setattr(
        correlation_coverage,
        "record_correlation_outcome_fail_open",
        lambda consumer, outcome: outcomes.append((consumer, outcome)),
    )
    deps = _build_deps()
    _seed_task("t_boom", track_info={"source_info": dict(_LIB2_SOURCE_INFO)})

    result = dc.attempt_download_with_candidates(
        "t_boom", [_Candidate(filename="boom.flac")], _Track(), deps=deps)

    assert result is True
    ctx = matched_downloads_context["user1::boom.flac"]
    assert "_acquisition_grab_download_id" not in ctx
    assert outcomes == [("scheduled", "unprepared_dispatched")]


def test_rejected_scheduled_dispatch_closes_prepared_correlation(monkeypatch):
    markers = {"download_id": "scheduled-rejected", "request_id": "arq1-r"}
    _capture_scheduled_correlation(monkeypatch, markers=markers)
    failures = []
    from core.acquisition import manual_grab
    monkeypatch.setattr(
        manual_grab,
        "fail_prepared_correlated_grab",
        lambda prepared, error: failures.append((prepared, error)),
    )
    deps = _build_deps(soulseek=_FakeSoulseek(download_id=None))
    _seed_task(
        "t_rejected",
        track_info={"id": "spotify-track-r", "name": "Song Title"},
    )

    result = dc.attempt_download_with_candidates(
        "t_rejected", [_Candidate(filename="rejected.flac")], _Track(), deps=deps)

    assert result is False
    assert failures == [(markers, "legacy client rejected the dispatch")]


def test_equal_confidence_candidates_prefer_better_peer_quality():
    """Equal-confidence Soulseek candidates use peer quality as the tiebreaker."""
    deps = _build_deps()
    _seed_task("t14")
    candidates = [
        _Candidate(filename="slow.flac", confidence=0.9, quality_score=0.8,
                   upload_speed=100_000, queue_length=0, free_upload_slots=1),
        _Candidate(filename="fast.flac", confidence=0.9, quality_score=1.0,
                   upload_speed=5_000_000, queue_length=0, free_upload_slots=1),
    ]
    track = _Track()

    dc.attempt_download_with_candidates("t14", candidates, track, batch_id=None, deps=deps)

    assert deps.download_orchestrator.download_calls[0][1] == "fast.flac"


@pytest.mark.parametrize('smaller_available', [True, False])
def test_size_limit_skips_oversized_candidate_before_download(monkeypatch, smaller_available):
    from core.downloads import size_limit
    monkeypatch.setattr(size_limit, 'configured_limit', lambda: 10)
    deps = _build_deps()
    _seed_task('size-cap')
    track = _Track()
    track.duration_ms = 210_000
    rows = [_Candidate(filename='huge.flac', size=180_000_000, confidence=0.99)]
    if smaller_available:
        rows.append(_Candidate(filename='small.flac', size=35_000_000, confidence=0.9))
    result = dc.attempt_download_with_candidates('size-cap', rows, track, deps=deps)
    assert result is smaller_available
    assert deps.download_orchestrator.download_calls == ([('user1', 'small.flac', 35_000_000)] if smaller_available else [])


def _release_candidate(indexer, title='Artist-Album-WEB-FLAC-2023-GROUPA'):
    from core.download_plugins.types import TrackResult
    row = TrackResult(username='usenet', filename=f'ssc1-test-{indexer}||{title}',
                      artist='Artist', title='Album', size=1000, bitrate=None,
                      duration=None, quality='flac', free_upload_slots=1,
                      upload_speed=0, queue_length=0,
                      _source_metadata={'protocol': 'usenet', 'release_title': title,
                                        'indexer_id': indexer})
    row.confidence = 0.9
    return row


def test_release_fetch_failure_uses_alternative_before_next_release():
    class Downloader(_FakeSoulseek):
        async def download(self, username, filename, size, **kwargs):
            self.download_calls.append((username, filename, size))
            return None if 'test-1||' in filename else 'dl-alternative'
    downloader = Downloader()
    _seed_task('release')
    first, alternative = _release_candidate(1), _release_candidate(2)
    assert dc.attempt_download_with_candidates('release', [first, alternative], _Track(), 'batch',
                                               _build_deps(soulseek=downloader), quality_first=True)
    assert download_tasks['release']['filename'] == alternative.filename
    assert download_tasks['release']['candidate_count'] == 1
    assert [c[1] for c in downloader.download_calls] == [first.filename, alternative.filename]


def test_retry_can_use_grouped_alternative_after_primary_transfer_error():
    from core.downloads.candidates import dedupe_cross_source_pool
    first, alternative = _release_candidate(1), _release_candidate(2)
    grouped = dedupe_cross_source_pool([first, alternative])
    _seed_task('release', used_sources={f'usenet_{first.filename}'})
    assert dc.attempt_download_with_candidates('release', grouped, _Track(), 'batch', _build_deps(), quality_first=True)
    assert download_tasks['release']['filename'] == alternative.filename


def test_content_retry_skips_release_on_all_indexers_even_after_new_search(monkeypatch):
    from core.downloads import monitor
    from types import SimpleNamespace
    first, alternative = _release_candidate(1), _release_candidate(2)
    _seed_task('release')
    assert dc.attempt_download_with_candidates('release', [first, alternative], _Track(), 'batch', _build_deps(), quality_first=True)
    monkeypatch.setattr(monitor, 'missing_download_executor', SimpleNamespace(submit=lambda *args: None))
    monkeypatch.setattr(monitor, '_download_track_worker', lambda *args: None)
    monkeypatch.setattr(monitor.config_manager, 'get', lambda key, default=None: default)
    assert monitor.requeue_quarantined_task_for_retry('release', 'batch', 'integrity')
    # New tokens/GUIDs for the same release must not bypass content rejection.
    fresh = [_release_candidate(3), _release_candidate(4)]
    different = _release_candidate(5, title='Artist-Album-REPACK-WEB-FLAC-2023-GROUPA')
    downloader = _FakeSoulseek()
    assert dc.attempt_download_with_candidates('release', [*fresh, different], _Track(), 'batch',
                                               _build_deps(soulseek=downloader), quality_first=True)
    assert [c[1] for c in downloader.download_calls] == [different.filename]


@pytest.mark.parametrize('failure_kind,blocked', [('content', True), ('transport', False)])
def test_monitor_release_errors_distinguish_content_from_transport(monkeypatch, failure_kind, blocked):
    import time
    from core.downloads import monitor
    first = _release_candidate(1)
    _seed_task('release')
    assert dc.attempt_download_with_candidates('release', [first], _Track(), 'batch', _build_deps(), quality_first=True)
    monkeypatch.setattr(monitor, '_make_context_key', lambda u, f: f'{u}::{f}')
    monkeypatch.setattr(monitor, '_orphaned_download_keys', set())
    task = download_tasks['release']
    task['status_change_time'] = 0
    task['status'] = 'downloading'
    lookup = {f'usenet::{first.filename}': {'state': 'Completed, Errored', 'failure_kind': failure_kind}}
    monitor.WebUIDownloadMonitor()._should_retry_task('release', task, lookup, time.time(), [])
    assert bool(task.get('failed_release_ids')) is blocked
    assert task['status'] == 'searching'


def test_fresh_signed_token_after_transfer_failure_uses_other_indexer():
    first, alternate = _release_candidate(1), _release_candidate(2)
    _seed_task('release')
    assert dc.attempt_download_with_candidates('release', [first, alternate], _Track(), 'batch', _build_deps(), quality_first=True)
    task = download_tasks['release']
    task.pop('download_id')
    task['status'] = 'searching'
    first.filename = 'ssc1-renewed||Artist-Album-WEB-FLAC-2023-GROUPA'
    downloader = _FakeSoulseek()
    assert dc.attempt_download_with_candidates('release', [first, alternate], _Track(), 'batch',
                                               _build_deps(soulseek=downloader), quality_first=True)
    assert [c[1] for c in downloader.download_calls] == [alternate.filename]


def test_cached_retry_preserves_untried_indexer_inside_group(monkeypatch):
    from core.downloads import task_worker
    from types import SimpleNamespace
    first, alternate = _release_candidate(1), _release_candidate(2)
    grouped = dc.dedupe_cross_source_pool([first, alternate])
    _seed_task('release', used_sources={f'usenet_{first.filename}'})
    download_tasks['release']['cached_candidates'] = grouped
    monkeypatch.setattr(task_worker, '_candidate_ordering', lambda _: (True, []))
    downloader = _FakeSoulseek()
    def attempt(task_id, candidates, track, batch_id, **kwargs):
        return dc.attempt_download_with_candidates(task_id, candidates, track, batch_id,
                                                   _build_deps(soulseek=downloader), **kwargs)
    deps = SimpleNamespace(attempt_download_with_candidates=attempt)
    assert task_worker._try_cached_candidates('release', 'batch', _Track(), deps)
    assert download_tasks['release']['filename'] == alternate.filename


def test_projected_alternative_inherits_validated_root_match_evidence():
    from core.download_plugins.usenet import UsenetDownloadPlugin
    from core.prowlarr_client import ProwlarrClient
    rows = [ProwlarrClient()._parse_result({
        'guid': str(i), 'indexerId': i, 'protocol': 'usenet', 'size': 1000,
        'title': 'Artist-Album-WEB-FLAC-2023-GROUPA',
        'downloadUrl': f'https://indexer-{i}.invalid/release',
    }) for i in (1, 2)]
    tracks, _ = UsenetDownloadPlugin()._project_results(rows)
    assert len(tracks) == 1
    root = tracks[0]
    root.confidence = 0.94
    root.version_type = 'original'
    _seed_task('release', used_sources={f'usenet_{root.filename}'})
    assert dc.attempt_download_with_candidates('release', tracks, _Track(), 'batch', _build_deps(), quality_first=True)
    assert download_tasks['release']['filename'] == root._release_sources[0].filename
    assert download_tasks['release']['picked_candidate']['confidence'] == 0.94



# #1616: a wishlist (sync and download) track whose stored album has no credit
# and no count. master leaves _explicit_artist_context unset and the count at 0

def _wishlist_moana_track_info():
    return {
        "id": "136340808", "source": "deezer", "track_number": 4,
        "_is_explicit_album_download": True,
        "_fallback_album_artist": "Auli'i Cravalho",
        "_explicit_album_context": {"id": "14582002", "name": "Moana (Deluxe)",
                                    "release_date": "2017-01-06", "total_tracks": 0,
                                    "album_type": "album", "artists": []},
    }


def test_wishlist_track_gets_its_albums_artist_and_count(monkeypatch):
    from core.metadata import album_tracks, registry
    calls = []
    monkeypatch.setattr(registry, "get_primary_source", lambda: "spotify")
    monkeypatch.setattr(album_tracks, "get_album_for_source", lambda s, a, **_k: calls.append((s, a)) or {
        "id": "14582002", "release_date": "2017-01-06", "total_tracks": 66, "album_type": "album",
        "artists": [{"name": "Various Artists"}],
    })
    deps = _build_deps()
    _seed_task("t1616a", track_info=_wishlist_moana_track_info())
    dc.attempt_download_with_candidates("t1616a", [_Candidate()],
                                        _Track(album="Moana (Deluxe)", artists=["Auli'i Cravalho"]),
                                        batch_id=None, deps=deps)
    assert calls == [("deezer", "14582002")]
    album = matched_downloads_context["user1::song.flac"]["spotify_album"]
    assert album["artists"] == [{"name": "Various Artists"}]
    assert album["total_tracks"] == 66


def test_wishlist_track_keeps_one_folder_when_the_lookup_fails(monkeypatch):
    from core.metadata import album_tracks, registry
    monkeypatch.setattr(registry, "get_primary_source", lambda: "spotify")
    monkeypatch.setattr(album_tracks, "get_album_for_source", lambda *_a, **_k: None)
    deps = _build_deps()
    _seed_task("t1616b", track_info=_wishlist_moana_track_info())
    # a different singer on the same album still files under the album's one fallback
    dc.attempt_download_with_candidates("t1616b", [_Candidate()],
                                        _Track(album="Moana (Deluxe)", artists=["Dwayne Johnson"]),
                                        batch_id=None, deps=deps)
    album = matched_downloads_context["user1::song.flac"]["spotify_album"]
    assert album["artists"] == [{"name": "Auli'i Cravalho"}]


def test_a_resting_indexer_is_skipped_for_the_same_release_on_another():
    """an indexer that turned down a grab with a 429 rests: the same release
    is taken from the next indexer instead of being asked again."""
    from core import prowlarr_throttle
    from core.download_plugins.usenet import UsenetDownloadPlugin
    from core.prowlarr_client import ProwlarrClient
    prowlarr_throttle._reset_for_tests()
    rows = [ProwlarrClient()._parse_result({
        'guid': str(i), 'indexerId': i, 'protocol': 'usenet', 'size': 1000,
        'title': 'Artist-Album-WEB-FLAC-2023-GROUPA',
        'downloadUrl': f'https://indexer-{i}.invalid/release',
    }) for i in (1, 2)]
    tracks, _ = UsenetDownloadPlugin()._project_results(rows)
    root = tracks[0]
    root.confidence = 0.94
    walk = [root] + list(root._release_sources)
    first_indexer = (root._source_metadata or {}).get('indexer_id')
    try:
        prowlarr_throttle.note_indexer_rate_limited(first_indexer, 600)
        _seed_task('release')
        downloader = _FakeSoulseek()
        assert dc.attempt_download_with_candidates('release', tracks, _Track(), 'batch',
                                                   _build_deps(soulseek=downloader), quality_first=True)
        took = download_tasks['release']['filename']
        other = [c for c in walk if (c._source_metadata or {}).get('indexer_id') != first_indexer]
        assert other and took == other[0].filename
        assert 'its indexer is resting after too many downloads' in download_tasks['release']['start_failures']
    finally:
        prowlarr_throttle._reset_for_tests()


def test_a_lidarr_album_result_is_sent_the_song_the_task_wants():
    """Lidarr's results name only the album, so the song travels beside it."""
    got = {}

    class _Orchestrator(_FakeSoulseek):
        async def download(self, username, filename, size, **kwargs):
            got[username] = kwargs
            return "dl-1"

    deps = _build_deps(soulseek=_Orchestrator())
    _seed_task("t1", track_info={"name": "300 Lire", "artists": [{"name": "Gazebo Penguins"}]})
    candidate = _Candidate(username="lidarr", filename="rg||Gazebo Penguins - Legna")
    assert dc.attempt_download_with_candidates("t1", [candidate], _Track(name="300 Lire"), None, deps)
    assert got["lidarr"]["wanted_track"] == {"title": "300 Lire", "artist": "Gazebo Penguins"}
