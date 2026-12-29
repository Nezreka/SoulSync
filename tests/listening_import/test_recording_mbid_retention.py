"""Recording-MBID retention for imported plays (DESIGN-LISTEN-TRACK-SIGNALS §4).

Until now an imported play's MusicBrainz recording id survived only
inside ``track_id``, where nothing could key on it, so a play of a
song the install does not own was invisible to the listen_track
signal. The importers now carry it as an id in its own right, and the
shared insert path stores it — validated, first attested id wins.
"""

from __future__ import annotations

import pytest

from core.listening_import.dedup import insert_import_events
from core.listening_import.lastfm import normalize_lastfm_scrobble
from core.listening_import.listenbrainz import normalize_listenbrainz_listen
from database.music_database import MusicDatabase

REC_LB = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
REC_FM = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
REC_OTHER = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "mbid_retention.db"))


def _lb_listen(mbid=None, msid=None, ts=1760000000):
    item = {
        "listened_at": ts,
        "recording_msid": msid or "msid-1",
        "track_metadata": {
            "track_name": "A Song",
            "artist_name": "The Testers",
            "release_name": "An Album",
            "additional_info": {},
        },
    }
    if mbid:
        item["track_metadata"]["additional_info"]["recording_mbid"] = mbid
    return item


def _fm_track(mbid=None, uts=1760000000):
    track = {
        "name": "A Song",
        "artist": {"#text": "The Testers"},
        "album": {"#text": "An Album"},
        "date": {"uts": uts},
    }
    if mbid:
        track["mbid"] = mbid
    return track


def test_listenbrainz_listen_keeps_its_recording_mbid():
    event = normalize_listenbrainz_listen(_lb_listen(mbid=REC_LB))
    assert event["musicbrainz_recording_id"] == REC_LB


def test_listenbrainz_msid_is_not_a_recording_mbid():
    # recording_msid is a MessyBrainz id: a different id space, never
    # stored as a MusicBrainz recording id.
    event = normalize_listenbrainz_listen(_lb_listen(msid="some-msid"))
    assert event["musicbrainz_recording_id"] is None


def test_lastfm_scrobble_keeps_its_mbid_where_present():
    assert normalize_lastfm_scrobble(_fm_track(mbid=REC_FM))[
        "musicbrainz_recording_id"] == REC_FM
    assert normalize_lastfm_scrobble(_fm_track())[
        "musicbrainz_recording_id"] is None


def _stored_mbid(db, title="A Song"):
    conn = db._get_connection()
    row = conn.execute(
        "SELECT musicbrainz_recording_id FROM listening_history WHERE title = ?",
        (title,)).fetchone()
    return row[0] if row else None


def test_insert_stores_the_attested_id(db):
    event = normalize_listenbrainz_listen(_lb_listen(mbid=REC_LB))
    insert_import_events(db, [event], "listenbrainz")
    assert _stored_mbid(db) == REC_LB


def test_a_later_copy_fills_the_id_a_first_copy_lacked(db):
    # The same play heard first from a media server (no id), then from
    # ListenBrainz (attested id): the row learns the id.
    server_event = {
        "track_id": "plex-1", "title": "A Song", "artist": "The Testers",
        "album": "An Album", "played_at": "2025-10-09 08:53:20",
        "duration_ms": 0, "db_track_id": 42,
    }
    insert_import_events(db, [server_event], "plex")
    assert _stored_mbid(db) is None
    lb_event = normalize_listenbrainz_listen(_lb_listen(mbid=REC_LB))
    insert_import_events(db, [lb_event], "listenbrainz")
    assert _stored_mbid(db) == REC_LB


def test_the_first_attested_id_wins(db):
    insert_import_events(
        db, [normalize_listenbrainz_listen(_lb_listen(mbid=REC_LB))],
        "listenbrainz")
    insert_import_events(
        db, [normalize_lastfm_scrobble(_fm_track(mbid=REC_OTHER))], "lastfm")
    assert _stored_mbid(db) == REC_LB


def test_a_malformed_mbid_is_dropped_not_stored(db):
    event = normalize_listenbrainz_listen(_lb_listen(mbid=REC_LB))
    event["musicbrainz_recording_id"] = "not-a-uuid"
    insert_import_events(db, [event], "listenbrainz")
    assert _stored_mbid(db) is None
