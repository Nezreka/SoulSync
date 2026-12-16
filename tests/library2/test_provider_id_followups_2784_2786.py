"""#2784, #2785, #2786: the follow-ups to #2762, from the same reporter.

#2784: an album download from search (Deezer's "The Little Mermaid Special
Edition", album 15766664, by Alan Menken 2912) made the library artist for
track 1's artist ("Ship's Chorus", named without an id) and gave it the
album artist's id. Every Alan Menken credit was then renamed Ship's Chorus.

#2785: an album download's songs took the album artist as ARTIST, and a
single song's download built a one-track album by the singer.

#2786: Unmatch has to keep a wrong id off, and a repair job compares each
stored id with the provider's name for it.
"""

from __future__ import annotations

import json

import pytest

from core.library2 import autolink as A

MENKEN = "2912"
ALBUM_ID = "15766664"
ALBUM = "The Little Mermaid Special Edition"


def _deezer(conn, name):
    return [json.loads(r[0] or "{}").get("deezer") for r in conn.execute(
        "SELECT external_ids FROM lib2_artists WHERE name=? ORDER BY id", (name,))]


@pytest.fixture(autouse=True)
def _no_artwork(monkeypatch):
    monkeypatch.setattr(A, "_warm_new_artwork", lambda *_a, **_k: None)


# --- #2784 -------------------------------------------------------------------------

def _album_download_tracks():
    """deezer's album track list as the search's Download album sends it:
    each song's artist by name only, the album with its artist and id"""
    album = {"id": ALBUM_ID, "name": ALBUM, "album_type": "album", "total_tracks": 24,
             "artists": [{"name": "Alan Menken", "id": MENKEN}]}
    return album, [
        {"id": "145187386", "name": "Fathoms Below", "source": "deezer", "track_number": 1,
         "artists": [{"name": "Ship's Chorus"}], "album": album},
        {"id": "145187390", "name": "Part of Your World", "source": "deezer", "track_number": 5,
         "artists": [{"name": "Jodi Benson"}], "album": album},
    ]


def test_the_album_artists_id_stays_with_the_album_artist(imported_conn):
    from core.library2.confirmed_intent import materialize_confirmed_search_tracks
    profile = imported_conn.execute(
        "SELECT id FROM quality_profiles ORDER BY is_default DESC, id LIMIT 1").fetchone()[0]
    album, tracks = _album_download_tracks()
    materialize_confirmed_search_tracks(
        imported_conn, tracks, album_context=album,
        artist_context={"name": "Alan Menken", "id": MENKEN, "source": "deezer"},
        explicit_profile_id=profile)
    assert _deezer(imported_conn, "Ship's Chorus") == [None]
    assert _deezer(imported_conn, "Jodi Benson") == [None]
    assert _deezer(imported_conn, "Alan Menken") == [MENKEN]


def test_the_intent_pairs_an_id_only_with_its_own_name():
    from core.library2.confirmed_intent import _intent_fields
    album, tracks = _album_download_tracks()
    context = {"name": "Alan Menken", "id": MENKEN}
    assert _intent_fields(tracks[0], album_context=album, artist_context=context)[
        "artist_provider_id"] is None
    # a song by the album artist, named without an id, keeps theirs
    own = dict(tracks[0], artists=[{"name": "Alan Menken"}])
    assert _intent_fields(own, album_context=album, artist_context=context)[
        "artist_provider_id"] == MENKEN


def test_a_writer_handed_the_pair_anyway_keeps_it_off(imported_conn):
    # whatever pairs them, the album credit in the same intent says whose id it is
    from core.library2.materialize import materialize_track_intent
    materialize_track_intent(
        imported_conn, artist_name="Ship's Chorus", track_title="Fathoms Below",
        artist_provider_id=MENKEN, album_title=ALBUM, album_provider_id=ALBUM_ID,
        source="deezer", album_artist_name="Alan Menken", album_artist_provider_id=MENKEN)
    assert _deezer(imported_conn, "Ship's Chorus") == [None]
    assert _deezer(imported_conn, "Alan Menken") == [MENKEN]


# --- #2785 -------------------------------------------------------------------------

def test_an_album_downloads_song_keeps_its_own_artists():
    from core.metadata import source as S
    meta = {"title": "Part of Your World", "artist": "Jodi Benson; Disney",
            "_artists_list": ["Jodi Benson", "Disney"], "album_artist": "Alan Menken",
            "album": ALBUM, "track_number": 5, "disc_number": 1}
    # the library row knew only the album artist for the song
    S._apply_metadata_reference(meta, {"track_artist": "Alan Menken", "artist_name": "Alan Menken",
                                       "title": "Part of Your World", "album_title": ALBUM,
                                       "track_number": 5, "_album_type": "soundtrack"})
    assert meta["_artists_list"] == ["Jodi Benson", "Disney"]
    assert meta["artist"] == "Jodi Benson; Disney"
    assert meta["album_artist"] == "Alan Menken"


def test_a_reference_naming_the_songs_own_artist_still_applies():
    from core.metadata import source as S
    meta = {"title": "x", "artist": "Wrong Match", "_artists_list": ["Wrong Match"],
            "album_artist": "Alan Menken", "track_number": 1, "disc_number": 1}
    S._apply_metadata_reference(meta, {"track_artist": "Jodi Benson", "artist_name": "Alan Menken"})
    assert meta["_artists_list"] == ["Jodi Benson"]


def _aladdin(total=1, artists=None):
    return {"id": "1197498", "name": "Aladdin (Original Motion Picture Soundtrack)",
            "release_date": "1992-11-10", "total_tracks": total, "album_type": "single",
            "artists": artists if artists is not None else [{"name": "Lea Salonga"}]}


def test_a_single_songs_download_looks_up_its_real_album():
    from core.downloads.track_metadata_backfill import backfill_album_context_from_source
    context = _aladdin()
    real = {"id": "1197498", "name": context["name"], "total_tracks": 21, "album_type": "compilation",
            "artists": [{"name": "Various Artists", "id": "5080"}], "genres": ["Soundtrack"],
            "release_date": "1992-11-10"}
    asked = []
    assert backfill_album_context_from_source(
        context, "deezer", lambda source, album_id: asked.append((source, album_id)) or real,
        album_source="deezer")
    assert asked == [("deezer", "1197498")]
    assert context["total_tracks"] == 21
    assert context["album_type"] == "compilation"
    assert context["artists"] == [{"name": "Various Artists", "id": "5080"}]
    assert context["genres"] == ["Soundtrack"]


def test_a_real_single_stays_a_single():
    from core.downloads.track_metadata_backfill import backfill_album_context_from_source
    context = _aladdin()
    real = {"id": "1197498", "total_tracks": 1, "album_type": "single",
            "artists": [{"name": "Someone Else"}]}
    backfill_album_context_from_source(context, "deezer", lambda *_a: real, album_source="deezer")
    assert context["artists"] == [{"name": "Lea Salonga"}]
    assert context["total_tracks"] == 1


# --- #2786 -------------------------------------------------------------------------

def test_unmatch_takes_the_id_off_and_a_download_never_puts_it_back(imported_conn):
    from core.library2.identity_history import list_external_id_history
    from core.library2.match_status import apply_manual_match
    conn = imported_conn
    conn.execute("INSERT INTO lib2_artists(name, name_key, sort_name, external_ids) "
                 "VALUES(\"Ship's Chorus\", \"ship's chorus\", \"Ship's Chorus\", ?)",
                 (json.dumps({"deezer": MENKEN}),))
    artist_id = conn.execute("SELECT id FROM lib2_artists WHERE name=\"Ship's Chorus\"").fetchone()[0]
    apply_manual_match(conn, "artist", artist_id, "deezer", None, actor="profile:1")
    conn.commit()
    assert _deezer(conn, "Ship's Chorus") == [None]
    history = list_external_id_history(conn, entity_type="artist", entity_id=artist_id)
    assert any(MENKEN in str(e.old_value or "") and MENKEN not in str(e.new_value or "")
               for e in history)
    # the next download that pairs the two again leaves it off
    again = A._find_or_create_artist(conn, "Ship's Chorus", spotify_id=MENKEN, source="deezer")
    assert again == artist_id
    assert _deezer(conn, "Ship's Chorus") == [None]


@pytest.fixture()
def db(tmp_path):
    from database.music_database import MusicDatabase
    db = MusicDatabase(database_path=str(tmp_path / "m.db"))
    conn = db._get_connection()
    for artist_id, name, ids in ((1, "Ship's Chorus", {"deezer": MENKEN}),
                                 (2, "Alan Menken", {}),
                                 (3, "Jodi Benson", {"deezer": "dz-jodi"}),
                                 (4, "Mystery", {"deezer": "dz-unknown"}),
                                 (5, "Tidal Only", {"tidal": "td-1"})):
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) VALUES (?, ?, ?, ?)",
                     (artist_id, name, name.casefold(), json.dumps(ids)))
    for pid, name in ((MENKEN, "Alan Menken"), ("dz-jodi", "Jodi Benson")):
        conn.execute("INSERT INTO metadata_cache_entities(source, entity_type, entity_id, name, raw_json) "
                     "VALUES('deezer', 'artist', ?, ?, '{}')", (pid, name))
    conn.commit()
    conn.close()
    yield db


def _scan(db, fetch=None, monkeypatch=None):
    from core.repair_jobs.base import JobContext
    from core.repair_jobs.provider_id_check import ProviderIdCheckJob
    if monkeypatch is not None:
        monkeypatch.setattr("core.library2.artist_id_names.deezer_artist_name",
                            fetch or (lambda *_a: None))
        monkeypatch.setattr("core.library2.artist_id_names._asked", {})
    findings = []
    ProviderIdCheckJob().scan(JobContext(db=db, config_manager=None, transfer_folder="/music",
                                         create_finding=lambda **kw: findings.append(kw) or True))
    return findings


def test_the_job_finds_the_wrong_id_and_approving_moves_it(db, monkeypatch):
    from core.repair_worker import RepairWorker
    findings = _scan(db, monkeypatch=monkeypatch)
    assert [(f["details"]["artist_name"], f["details"]["provider_name"]) for f in findings] == [
        ("Ship's Chorus", "Alan Menken")]
    finding = findings[0]
    assert finding["finding_type"] == "provider_id_mismatch"
    assert finding["details"]["other_artist_id"] == 2

    worker = object.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = db, None, "/music"
    out = worker._fix_provider_id_mismatch("artist", finding["entity_id"], None, finding["details"])
    assert out["success"], out
    conn = db._get_connection()
    assert _deezer(conn, "Ship's Chorus") == [None]
    assert _deezer(conn, "Alan Menken") == [MENKEN]
    conn.close()
    # applied twice: the id is gone, nothing more to do
    again = worker._fix_provider_id_mismatch("artist", finding["entity_id"], None, finding["details"])
    assert again["success"] is False


def test_approving_with_no_artist_of_that_name_only_takes_it_off(db, monkeypatch):
    from core.repair_worker import RepairWorker
    conn = db._get_connection()
    conn.execute("DELETE FROM lib2_artists WHERE id=2")
    conn.commit()
    conn.close()
    finding = _scan(db, monkeypatch=monkeypatch)[0]
    assert finding["details"]["other_artist_id"] is None
    worker = object.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = db, None, "/music"
    assert worker._fix_provider_id_mismatch("artist", finding["entity_id"], None, finding["details"])["success"]
    conn = db._get_connection()
    assert _deezer(conn, "Ship's Chorus") == [None]
    conn.close()


def test_the_job_asks_deezer_only_about_deezer_ids(db, monkeypatch):
    asked = []

    def fetch(provider, provider_id):
        asked.append((provider, provider_id))
        return "Some Other Artist" if provider_id == "dz-unknown" else None

    findings = _scan(db, fetch, monkeypatch)
    assert asked == [("deezer", "dz-unknown")]
    assert sorted(f["details"]["artist_name"] for f in findings) == ["Mystery", "Ship's Chorus"]


def test_the_job_is_registered():
    from core.repair_jobs import get_all_jobs
    assert get_all_jobs()["provider_id_check"].auto_fix is False
