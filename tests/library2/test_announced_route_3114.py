"""#3114: wanting an announced release over the api, and an artist's page saying what's coming."""

from datetime import date, timedelta

import pytest

from core.library2.release_sweep import ensure_table
from tests.library2.test_api_routes import api  # noqa: F401  the seeded client

DRAKE = "9fff2f8a-21e6-47de-a2b8-7f449929d43f"
SOON = "11111111-1111-4111-8111-111111111111"
WANT = "/api/library/v2/release-calendar/want"


@pytest.fixture
def soon(api):  # noqa: F811
    _client, db, ids = api
    day = (date.today() + timedelta(days=14)).isoformat()
    conn = db._get_connection()
    ensure_table(conn)
    conn.execute("UPDATE lib2_artists SET musicbrainz_id = ? WHERE id = ?", (DRAKE, ids["artist"]))
    conn.execute("INSERT INTO music_release_calendar VALUES (?, ?, 'Iceman', 'album', NULL, ?, 'x')", (SOON, DRAKE, day))
    conn.commit()
    conn.close()
    return api


def _coming(client, ids):
    return client.get(f"/api/library/v2/artists/{ids['artist']}").get_json()["artist"]["coming"]


def test_wanting_an_announced_release_files_it_and_the_artist_page_knows(soon):
    client, _db, ids = soon
    assert [(r["title"], r["state"]) for r in _coming(client, ids)] == [("Iceman", "upcoming")]
    answer = client.post(WANT, json={"release_group_mbid": SOON}).get_json()
    assert answer["success"] is True
    now = _coming(client, ids)
    assert [(r["id"], r["title"], r["state"]) for r in now] == [(answer["album_id"], "Iceman", "wanted")]
    # asked twice is one release
    assert client.post(WANT, json={"release_group_mbid": SOON}).get_json()["album_id"] == answer["album_id"]


@pytest.mark.parametrize("body", [{}, {"release_group_mbid": "nope"},
                                  {"release_group_mbid": "22222222-2222-4222-8222-222222222222"}])
def test_a_release_the_calendar_does_not_have_is_a_404(soon, body):
    client, _db, _ids = soon
    assert client.post(WANT, json=body).status_code == 404
