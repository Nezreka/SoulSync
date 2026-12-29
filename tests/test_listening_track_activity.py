"""Listening track activity endpoint — /api/v1/library/listening-track-activity.

Feeds the MetaSync node's opt-in listen_track SIN signal (MetaSync
DESIGN-LISTEN-TRACK-SIGNALS.md). The contract pinned here:

* per-track aggregates keyed by MusicBrainz RECORDING id — plays and
  distinct days only, never titles, play times or profiles;
* a play's id comes from the play itself first (attested at import or
  resolved by the background matcher), then from its library track;
  the stored id wins when both exist;
* an imported play of a song the install does not own counts — the
  coverage the album read cannot have;
* only the SHARED listening pile is read: a profile with its own pile
  is never included;
* plays outside ``[since, until)``, plays with no recording id from
  either source, and library plays whose track is not owned (no live
  file) never appear;
* both bounds are required, and the window is capped.
"""

from __future__ import annotations

import hashlib
from urllib.parse import urlencode

import pytest
from flask import Flask

from api import create_api_blueprint, limiter
from database.music_database import MusicDatabase

RAW_KEY = "sk_listening_track_activity_test_key"
REC_LIB = "11111111-1111-4111-8111-111111111111"      # the library track's id
REC_STORED = "22222222-2222-4222-8222-222222222222"   # a play's own attested id
REC_IMPORT = "33333333-3333-4333-8333-333333333333"   # imported, not owned
REC_HOUSEMATE = "44444444-4444-4444-8444-444444444444"
REC_UNOWNED = "55555555-5555-4555-8555-555555555555"
SHARED = 1
HOUSEMATE = 7

WEEK_START = "2026-10-19T00:00:00"
WEEK_END = "2026-10-26T00:00:00"


class _Config:
    def __init__(self):
        self._keys = [{
            "id": "k1",
            "label": "test",
            "key_hash": hashlib.sha256(RAW_KEY.encode()).hexdigest(),
            "key_prefix": RAW_KEY[:11],
        }]

    def get(self, key, default=None):
        return self._keys if key == "api_keys" else default

    def set(self, *a, **kw):
        return None

    def save_config(self, *a, **kw):
        return None


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "listening_track_activity.db"))


@pytest.fixture
def client(db, monkeypatch):
    import database.music_database as mdb
    monkeypatch.setattr(mdb, "get_database", lambda: db)
    import api.library as lib
    monkeypatch.setattr(lib, "get_database", lambda: db)

    app = Flask(__name__)
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    app.register_blueprint(create_api_blueprint(), url_prefix="/api/v1")
    app.soulsync = {"config_manager": _Config()}
    return app.test_client()


def _seed(db):
    conn = db._get_connection()
    cur = conn.cursor()
    from tests.lib2_seed import track
    # An owned library track carrying a recording id.
    lib_track = track(conn, "The Testers", "Album A", "Library Song",
                      musicbrainz_id=REC_LIB)
    # A catalogue track with a recording id but NO file: not owned, so a
    # play resolved only through it must not count (the album read's rule).
    unowned_track = track(conn, "The Testers", "Album B", "Unowned Song",
                          owned=False, musicbrainz_id=REC_UNOWNED)

    def play(played_at, *, lib2_track_id=None, mbid=None, profile_id=SHARED,
             source="plex", title="Song"):
        cur.execute(
            "INSERT INTO listening_history (track_id, title, artist, album, "
            "played_at, server_source, lib2_track_id, profile_id, "
            "musicbrainz_recording_id) "
            "VALUES (?, ?, 'The Testers', 'X', ?, ?, ?, ?, ?)",
            (f"src-{title}-{played_at}-{profile_id}", title, played_at,
             source, lib2_track_id, profile_id, mbid))

    # Library song, shared pile: 3 plays over 2 days inside the week.
    play("2026-10-19 08:00:00", lib2_track_id=lib_track, title="Library Song")
    play("2026-10-20 21:00:00", lib2_track_id=lib_track, title="Library Song")
    play("2026-10-20 22:00:00", lib2_track_id=lib_track, title="Library Song")
    # Outside the window on both sides: never counted.
    play("2026-10-18 23:59:59", lib2_track_id=lib_track, title="Library Song")
    play("2026-10-26 00:00:00", lib2_track_id=lib_track, title="Library Song")
    # The play's own attested id wins over its library track's id.
    play("2026-10-21 09:00:00", lib2_track_id=lib_track, mbid=REC_STORED,
         source="listenbrainz", title="Library Song")
    # Imported plays of a song the install does not own: no library row
    # at all, only the retained id. 2 plays on 2 days.
    play("2026-10-21 10:00:00", mbid=REC_IMPORT, source="listenbrainz",
         title="Imported Song")
    play("2026-10-23 10:00:00", mbid=REC_IMPORT, source="listenbrainz",
         title="Imported Song")
    # A housemate's own pile: attested id and library plays alike stay out.
    play("2026-10-21 11:00:00", mbid=REC_HOUSEMATE, profile_id=HOUSEMATE,
         source="listenbrainz", title="Housemate Song")
    play("2026-10-21 12:00:00", lib2_track_id=lib_track, profile_id=HOUSEMATE,
         title="Library Song")
    # A play resolved only through an unowned catalogue track.
    play("2026-10-22 08:00:00", lib2_track_id=unowned_track,
         title="Unowned Song")
    # A keyless play: no id anywhere.
    play("2026-10-22 09:00:00", title="Keyless Song")
    conn.commit()


def _get(client, **params):
    qs = urlencode({k: v for k, v in params.items() if v not in (None, "")})
    return client.get(f"/api/v1/library/listening-track-activity?{qs}",
                      headers={"Authorization": f"Bearer {RAW_KEY}"})


def _rows(client):
    resp = _get(client, since=WEEK_START, until=WEEK_END)
    assert resp.status_code == 200
    return {r["musicbrainz_recording_id"]: r
            for r in resp.get_json()["data"]["tracks"]}


def test_library_plays_aggregate_by_recording_id(db, client):
    _seed(db)
    rows = _rows(client)
    assert rows[REC_LIB] == {
        "musicbrainz_recording_id": REC_LIB, "plays": 3, "distinct_days": 2,
    }


def test_imported_play_of_an_unowned_song_counts(db, client):
    _seed(db)
    rows = _rows(client)
    assert rows[REC_IMPORT] == {
        "musicbrainz_recording_id": REC_IMPORT, "plays": 2, "distinct_days": 2,
    }


def test_the_plays_own_id_wins_over_its_library_tracks(db, client):
    _seed(db)
    rows = _rows(client)
    # The 2026-10-21 play of the library song carried REC_STORED: it
    # counts under its own id, and REC_LIB keeps only the other plays.
    assert rows[REC_STORED]["plays"] == 1
    assert rows[REC_LIB]["plays"] == 3


def test_a_housemates_own_pile_is_never_included(db, client):
    _seed(db)
    rows = _rows(client)
    assert REC_HOUSEMATE not in rows
    # Nor did the housemate's library play inflate the shared counts.
    assert rows[REC_LIB]["plays"] == 3


def test_unowned_and_keyless_plays_never_appear(db, client):
    _seed(db)
    rows = _rows(client)
    assert REC_UNOWNED not in rows
    assert set(rows) == {REC_LIB, REC_STORED, REC_IMPORT}


def test_response_carries_only_the_contract_fields(db, client):
    _seed(db)
    for row in _rows(client).values():
        assert set(row.keys()) == {"musicbrainz_recording_id", "plays", "distinct_days"}


def test_window_bounds_are_instants_with_an_offset(db, client):
    _seed(db)
    resp = _get(client, since="2026-10-19T02:00:00+02:00",
                until="2026-10-26T02:00:00+02:00")
    rows = {r["musicbrainz_recording_id"]: r
            for r in resp.get_json()["data"]["tracks"]}
    assert rows[REC_LIB]["plays"] == 3


def test_both_bounds_are_required_and_the_window_is_capped(db, client):
    _seed(db)
    assert _get(client, since=WEEK_START).status_code == 400
    assert _get(client, until=WEEK_END).status_code == 400
    assert _get(client, since="last-tuesday", until=WEEK_END).status_code == 400
    assert _get(client, since=WEEK_END, until=WEEK_START).status_code == 400
    assert _get(client, since="2026-01-01T00:00:00", until=WEEK_END).status_code == 400


def test_missing_api_key_is_a_401(client):
    assert client.get(
        f"/api/v1/library/listening-track-activity?since={WEEK_START}&until={WEEK_END}"
    ).status_code == 401


def test_no_plays_is_an_empty_list(db, client):
    resp = _get(client, since=WEEK_START, until=WEEK_END)
    assert resp.status_code == 200
    assert resp.get_json()["data"]["tracks"] == []


def test_the_first_question_switches_the_lookups_on(db, client):
    from core.listening_import.mbid_enrichment import ASKED_KEY

    assert not db.get_metadata(ASKED_KEY)
    _rows(client)
    assert db.get_metadata(ASKED_KEY)
