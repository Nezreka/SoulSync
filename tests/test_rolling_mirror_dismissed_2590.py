"""#2590: a ListenBrainz series mirror (Weekly Jams, Weekly Exploration...)
the user deleted came back after every ListenBrainz refresh, auto refresh
job on or off: the placeholder step re-made it. a deleted one stays deleted;
mirroring it again by hand brings it back."""

from __future__ import annotations

from types import SimpleNamespace

from core.listenbrainz_manager import ListenBrainzManager
from database.music_database import MusicDatabase

TITLE = "Weekly Jams for someone, week of 2026-12-07 Mon"


def _ensure(db, profile_id=1):
    fake = SimpleNamespace(profile_id=profile_id)
    with db._get_connection() as conn:
        cur = conn.cursor()
        ListenBrainzManager._ensure_rolling_series_mirror(fake, cur, TITLE)
        conn.commit()


def _mirrors(db, profile_id=1):
    with db._get_connection() as conn:
        return [tuple(r) for r in conn.execute(
            "SELECT id, source, source_playlist_id FROM mirrored_playlists WHERE profile_id = ?", (profile_id,))]


def test_a_deleted_series_mirror_stays_deleted(tmp_path):
    db = MusicDatabase(str(tmp_path / "m.db"))
    _ensure(db)
    (mid, source, series), = _mirrors(db)
    assert db.delete_mirrored_playlist(mid, profile_id=1)
    _ensure(db)                                    # the next refresh
    _ensure(db)
    assert _mirrors(db) == []


def test_mirroring_it_by_hand_brings_it_back(tmp_path):
    db = MusicDatabase(str(tmp_path / "m.db"))
    _ensure(db)
    (mid, source, series), = _mirrors(db)
    db.delete_mirrored_playlist(mid, profile_id=1)
    db.mirror_playlist(source=source, source_playlist_id=series, name="Weekly Jams", tracks=[], profile_id=1)
    assert len(_mirrors(db)) == 1
    db.delete_mirrored_playlist(_mirrors(db)[0][0], profile_id=1)
    db.mirror_playlist(source=source, source_playlist_id=series, name="Weekly Jams", tracks=[], profile_id=1)
    _mirrors(db)
    # and once mirrored again the refresh may keep its placeholder going
    assert len(_mirrors(db)) == 1


def test_another_profiles_delete_doesnt_hide_yours(tmp_path):
    db = MusicDatabase(str(tmp_path / "m.db"))
    _ensure(db, profile_id=1)
    _ensure(db, profile_id=2)
    db.delete_mirrored_playlist(_mirrors(db, 2)[0][0], profile_id=2)
    _ensure(db, profile_id=1)
    _ensure(db, profile_id=2)
    assert len(_mirrors(db, 1)) == 1 and _mirrors(db, 2) == []
