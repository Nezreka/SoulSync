"""#2868: a heart on a catalogue song wished with deezer's romanised names
("Saishinonana"), so the song landed under a second artist next to the
primary source's 彩糸乃七. the heart now asks the primary source for the
same song and wishes with its names, keeping the wish's id so an unstar
still takes it back."""

from __future__ import annotations

import json
from contextlib import closing

import pytest

import core.metadata.registry as reg
import core.permission_store as PS
import core.search.sources as sources
from api import subsonic as S
from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth

ON = {"music_apps.on_the_fly_enabled": True}
DEEZER_ROW = {"provider": "deezer", "provider_id": "3349323811", "title": "Drunker Tranquilizer",
              "artist": "Saishinonana", "album": "Drunker Tranquilizer", "duration_ms": 196000}


def spotify_hit(artist="彩糸乃七", title="Drunker Tranquilizer", length=196400, album="Drunker Tranquilizer",
                sid="sp-1"):
    return {"name": title, "artists": [artist], "album": {"name": album}, "duration_ms": length,
            "id": sid, "source": "spotify"}


@pytest.fixture
def primary(monkeypatch):
    hits = []
    monkeypatch.setattr(reg, "get_primary_source", lambda *a, **k: "spotify")
    monkeypatch.setattr(reg, "get_client_for_source", lambda src: object())
    monkeypatch.setattr(sources, "search_kind", lambda client, q, kind, src=None, prefer_free=False, limit=10: list(hits))
    return hits


def test_the_twin_is_the_same_song_on_the_primary(primary):
    primary.append(spotify_hit())
    twin = OTF.primary_twin(DEEZER_ROW)
    assert twin["artists"] == ["彩糸乃七"] and twin["album"] == "Drunker Tranquilizer"


def test_a_single_and_its_album_track_are_still_one_twin(primary):
    primary.extend([spotify_hit(sid="sp-1"), spotify_hit(sid="sp-2", album="Other EP")])
    assert OTF.primary_twin(DEEZER_ROW)["artists"] == ["彩糸乃七"]


@pytest.mark.parametrize("hit", [
    spotify_hit(length=205000),                          # another length: another take
    spotify_hit(title="Drunker Tranquilizer (Remix)"),   # another title
    spotify_hit(artist="Someone Else", album="Elsewhere"),  # no artist or album in common
])
def test_no_twin_for_a_different_song(primary, hit):
    primary.append(hit)
    assert OTF.primary_twin(DEEZER_ROW) is None


def test_no_twin_when_two_artists_have_it(primary):
    primary.extend([spotify_hit(), spotify_hit(artist="Other", sid="sp-9")])
    assert OTF.primary_twin(DEEZER_ROW) is None


def test_no_lookup_for_a_song_that_is_not_deezers(primary):
    primary.append(spotify_hit())
    assert OTF.primary_twin({**DEEZER_ROW, "provider": "spotify"}) is None


def test_no_lookup_when_deezer_is_the_primary(primary, monkeypatch):
    primary.append(spotify_hit())
    monkeypatch.setattr(reg, "get_primary_source", lambda *a, **k: "deezer")
    assert OTF.primary_twin(DEEZER_ROW) is None


def _wishes(mdb):
    with closing(mdb._get_connection()) as conn:
        rows = conn.execute("SELECT spotify_track_id, spotify_data FROM wishlist_tracks ORDER BY id").fetchall()
    out = []
    for r in rows:
        data = json.loads(r[1] or "{}")
        out.append((r[0], [a.get("name") for a in data.get("artists") or []], (data.get("album") or {}).get("name")))
    return out


@pytest.fixture
def heart(tmp_path, monkeypatch):
    monkeypatch.setattr(PS, "music_rights", lambda db, p: {"mode": "download"})
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    _pid, auth = _make_auth(mdb)
    row = OTF.register_track(mdb, title="Drunker Tranquilizer", artist="Saishinonana",
                             album="Drunker Tranquilizer", duration_ms=196000,
                             provider="deezer", provider_id="3349323811")

    def run(twin):
        app = _make_app(mdb, ON)
        monkeypatch.setitem(S._hooks, "otf_twin", twin)
        with app.test_client() as c:
            def call(method, **data):
                return c.post(f"/rest/{method}", data={**auth, **data}).get_json()["subsonic-response"]
            return call
    return mdb, "otf-%d" % row["id"], run


def test_a_heart_wishes_with_the_primary_sources_names(heart):
    mdb, sid, run = heart
    call = run(lambda row: {"artists": ["彩糸乃七"], "album": "Drunker Tranquilizer"})
    assert call("star", id=sid)["status"] == "ok"
    assert _wishes(mdb) == [("3349323811", ["彩糸乃七"], "Drunker Tranquilizer")]
    call("unstar", id=sid)
    assert _wishes(mdb) == [], "the wish keeps its id, so the unstar finds it"


def test_no_twin_keeps_the_catalogues_names(heart):
    mdb, sid, run = heart
    call = run(lambda row: None)
    call("star", id=sid)
    assert _wishes(mdb) == [("3349323811", ["Saishinonana"], "Drunker Tranquilizer")]


def test_a_failing_lookup_never_stops_the_heart(heart):
    mdb, sid, run = heart

    def boom(row):
        raise RuntimeError("source down")
    call = run(boom)
    assert call("star", id=sid)["status"] == "ok"
    assert _wishes(mdb)[0][1] == ["Saishinonana"]
