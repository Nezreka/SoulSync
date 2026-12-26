"""A refresh by a stored provider id is held to what is on disk.

A scheduled re-tag with depth "full" asked every provider about every song by
the ids stored for it. iTunes had the artist's own remix, instrumental or live
take for hundreds of them: the right artist and the wrong recording. Its title,
its length and its year were written over the song's."""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from core.library2 import retag
from core.library2.field_history import changes, revert, written_by
from core.library2.provider_adapters import DescriptiveMetadataProviderResult as Said
from core.library2.whose import HeldSong, its_recording
from database.music_database import MusicDatabase

ORDER = ("deezer", "itunes", "musicbrainz")


@pytest.fixture
def db(tmp_path, monkeypatch):
    database = MusicDatabase(str(tmp_path / "music.db"))
    monkeypatch.setattr("core.library2.provider_adapters._configured_source_order", lambda: ORDER)
    monkeypatch.setattr("core.library2.album_facts.cover_order", lambda: list(ORDER))
    monkeypatch.setattr("core.library2.match_status.configured_services", lambda: None)
    return database


def _song(db, title="Low Tide", length=244000, *, album="Harbour", album_type="album", year=2013,
          date="2013-06-24", ids=None, tags=None, album_ids=None):
    with closing(db._get_connection()) as conn:
        conn.execute("INSERT INTO lib2_artists(id, name, name_key) VALUES(1, 'Mira Holt', 'mira holt')")
        conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title, album_type, year, release_date, external_ids)"
                     " VALUES(1, 1, ?, ?, ?, ?, ?)", (album, album_type, year, date, json.dumps(album_ids or {})))
        conn.execute("INSERT INTO lib2_tracks(id, album_id, title, duration, track_number, external_ids)"
                     " VALUES(1, 1, ?, ?, 1, ?)", (title, length, json.dumps(ids or {"itunes": "it-1"})))
        conn.execute("INSERT INTO lib2_track_files(track_id, path, tags_json) VALUES(1, '/music/a.flac', ?)",
                     (json.dumps({"title": title, "artist": "Mira Holt", "duration_ms": length, **(tags or {})}),))
        conn.commit()


def _said_before(db, provider, **facts):
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET enrichment=json_set(COALESCE(enrichment,'{}'), '$.' || ?, json(?))",
                     (provider, json.dumps(facts)))
        conn.commit()


def _refresh(db, monkeypatch, said, **options):
    """``said``: (kind, provider) -> what it answers"""
    def fetch(kind, source_ids, **_kwargs):
        (provider, its_id), = source_ids.items()
        facts = said.get((kind, provider))
        return Said(provider, its_id, **facts) if facts is not None else None
    monkeypatch.setattr("core.library2.provider_adapters.fetch_descriptive_metadata", fetch)
    with written_by("repair:library_retag", "repair:1"):
        out = retag.refresh_metadata(db, [1], **options)
    assert not out["errors"]
    return out


def _track(db):
    with closing(db._get_connection()) as conn:
        row = dict(conn.execute("SELECT * FROM lib2_tracks WHERE id=1").fetchone())
    return {**row, "ids": json.loads(row["external_ids"] or "{}")}


def _album(db):
    with closing(db._get_connection()) as conn:
        return dict(conn.execute("SELECT * FROM lib2_albums WHERE id=1").fetchone())


@pytest.mark.parametrize("title, length", [
    ("Low Tide (Kestrel Remix)", 201000),
    ("Low Tide (Instrumental)", 244000),   # as long as the song, to the second
    ("Low Tide - Live at the Pier", 262000),
    ("Low Tide", 190000),                  # says nothing, and is another length
])
def test_the_artists_other_recording_is_not_written_and_not_kept(db, monkeypatch, title, length):
    _song(db)
    _said_before(db, "deezer", title="Low Tide", duration_ms=243000)
    _refresh(db, monkeypatch, {("track", "itunes"): dict(title=title, duration_ms=length, bpm=128, copyright="℗ Kestrel")})
    row = _track(db)
    assert (row["title"], row["duration"], row["bpm"], row["copyright"]) == ("Low Tide", 244000, None, None)
    assert row["ids"] == {}, "a match that is not the song goes, the next search can find it"


def test_a_match_made_by_hand_stays_and_renames_nothing(db, monkeypatch):
    _song(db)
    with closing(db._get_connection()) as conn:
        from core.library2.match_status import set_library_v2_match
        set_library_v2_match(conn, "track", 1, "itunes", "it-9", actor="user", origin="manual")
        conn.commit()
    _refresh(db, monkeypatch, {("track", "itunes"): dict(title="Low Tide (Kestrel Remix)", duration_ms=201000, bpm=128)})
    row = _track(db)
    assert (row["title"], row["ids"]["itunes"], row["bpm"]) == ("Low Tide", "it-9", 128)


def test_a_file_that_none_of_its_sources_has(db, monkeypatch):
    """three services with 3:34 for a file of 4:04 are not three wrong matches:
    the file may be the odd one. nobody loses its id, nothing is overwritten"""
    _song(db, ids={"itunes": "it-1", "deezer": "dz-1"})
    said = dict(title="Low Tide", duration_ms=214000, bpm=128)
    _refresh(db, monkeypatch, {("track", "deezer"): said, ("track", "itunes"): said})
    row = _track(db)
    assert (row["ids"], row["duration"], row["bpm"]) == ({"itunes": "it-1", "deezer": "dz-1"}, 244000, 128)


def test_the_same_song_is_spelled_the_providers_way(db, monkeypatch):
    _song(db, "low tide")
    _refresh(db, monkeypatch, {("track", "itunes"): dict(title="Low Tide", duration_ms=245000, bpm=128)})
    row = _track(db)
    assert (row["title"], row["duration"], row["bpm"]) == ("Low Tide", 244000, 128)


def test_a_live_albums_song_without_its_live(db, monkeypatch):
    _song(db, "Low Tide (Live)", album="Live at the Pier", album_type="live", ids={"musicbrainz": "mb-1"})
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET musicbrainz_id='mb-1'")
        conn.commit()
    _refresh(db, monkeypatch, {("track", "musicbrainz"): dict(title="Low Tide", duration_ms=244500, bpm=128)})
    row = _track(db)
    assert (row["title"], row["musicbrainz_id"], row["bpm"]) == ("Low Tide (Live)", "mb-1", 128)


def test_what_cannot_be_told_only_fills(db, monkeypatch):
    _song(db)
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET bpm=90")
        conn.commit()
    _refresh(db, monkeypatch, {("track", "itunes"): dict(title="Low Tide!", bpm=128, copyright="℗ Saltworks")})
    row = _track(db)
    assert (row["title"], row["bpm"], row["copyright"]) == ("Low Tide", 90, "℗ Saltworks")


def test_every_field_is_written_once_by_the_first_who_knows_it(db, monkeypatch):
    _song(db, "low tide", ids={"itunes": "it-1", "deezer": "dz-1"})
    _refresh(db, monkeypatch, {("track", "deezer"): dict(title="Low Tide", duration_ms=244000),
                               ("track", "itunes"): dict(title="LOW TIDE", duration_ms=244000, bpm=128)})
    with closing(db._get_connection()) as conn:
        written = [(c["field"], c["source"], c["new_value"]) for c in changes(conn, entity_type="track", entity_ids=[1])]
    assert sorted(written) == [("bpm", "itunes", 128), ("title", "deezer", "Low Tide")]


def test_an_upload_is_no_release(db, monkeypatch):
    """the main source, by the album's own id, on every weekly run"""
    _song(db, album_ids={"deezer": "al-1"}, year=1977, date="1977-02-04")
    _refresh(db, monkeypatch, {("album", "deezer"): dict(title="Harbour", year=2026, release_date="2026-01-28", label="Saltworks")})
    row = _album(db)
    assert (row["year"], row["release_date"], row["label"]) == (1977, "1977-02-04", "Saltworks")


def test_a_year_and_a_date_that_disagree(db, monkeypatch):
    _song(db, album_ids={"deezer": "al-1"}, year=2015, date="2021-03-05")
    _refresh(db, monkeypatch, {("album", "deezer"): dict(year=2021, release_date="2021-03-05")})
    assert _album(db)["year"] == 2015


def test_the_genres_are_the_first_providers_too(db, monkeypatch):
    """no genre order set: the metadata order counts, and nothing flaps"""
    _song(db, album_ids={"deezer": "al-1", "itunes": "al-2"})
    _refresh(db, monkeypatch, {("album", "deezer"): dict(genres=("Electro",)),
                               ("album", "itunes"): dict(genres=("Electronic",), label="Saltworks")})
    row = _album(db)
    assert (json.loads(row["genres"]), row["genres_source"], row["label"]) == (["Electro"], "deezer", "Saltworks")


def test_a_release_somebody_pinned_has_its_own_date(db, monkeypatch):
    _song(db, album_ids={"deezer": "al-1"}, year=1977, date="1977-02-04")
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_albums SET canonical_locked=1, canonical_source='deezer', canonical_album_id='al-2'")
        conn.commit()
    _refresh(db, monkeypatch, {("album", "deezer"): dict(year=2017, release_date="2017-02-03")})
    assert _album(db)["release_date"] == "2017-02-03"


def test_another_edition_does_not_rename_the_album(db, monkeypatch):
    _song(db, album_ids={"deezer": "al-1"})
    _refresh(db, monkeypatch, {("album", "deezer"): dict(title="Harbour (Live)", label="Saltworks")})
    assert (_album(db)["title"], _album(db)["label"]) == ("Harbour", "Saltworks")


def test_what_was_taken_back_is_not_written_by_the_next_run(db, monkeypatch):
    _song(db, "low tide")
    said = {("track", "itunes"): dict(title="Low  Tide", duration_ms=244000)}
    _refresh(db, monkeypatch, said)
    with closing(db._get_connection()) as conn:
        assert len(revert(conn, run_id="repair:1")["reverted"]) == 1
        conn.commit()
    _refresh(db, monkeypatch, said)
    assert _track(db)["title"] == "low tide"


def test_a_song_nobody_has_yet_takes_what_its_source_says(db, monkeypatch):
    from core.library2.native_enrich import refresh_native_entity_metadata
    _song(db)
    monkeypatch.setattr("core.library2.provider_adapters.fetch_descriptive_metadata",
                        lambda *_a, **_k: Said("itunes", "it-1", title="Low Tide (Reprise)", duration_ms=90000, bpm=64))
    with closing(db._get_connection()) as conn:
        conn.execute("DELETE FROM lib2_track_files")
        refresh_native_entity_metadata(conn, "track", 1, {"itunes": "it-1"}, fill_identity_only=True)
        conn.commit()
    assert _track(db)["ids"] == {"itunes": "it-1"} and _track(db)["bpm"] == 64


# ── the kernel ───────────────────────────────────────────────────────────────

def _held(title, length=200000, code="", album=(), vouched=True):
    return HeldSong(("Mira Holt",), {}, frozenset({code} - {""}), length, title, frozenset(album), vouched)


@pytest.mark.parametrize("held, title, code, length, verdict", [
    (_held("Undertow"), "Undertow", None, 203000, True),
    (_held("Undertow"), "Undertow (feat. Ansel Roe)", None, 200000, True),
    (_held("Undertow (Remastered 2011)"), "Undertow", None, 200000, True),
    (_held("Undertow"), "Undertow (Instrumental)", None, 200000, False),
    (_held("Undertow"), "Undertow (Mira's Version) [Acoustic]", None, 200000, False),
    (_held("Undertow"), "Undertow", None, 240000, False),
    (_held("Undertow", vouched=False), "Undertow", None, 240000, None),
    (_held("Undertow", vouched=False), "Undertow (Slowed)", None, 240000, False),
    # its album speaks of the version, or the file does without brackets
    (_held("Undertow", album=("live", "pier")), "Undertow (Live)", None, 200000, None),
    (_held("Undertow Remix"), "Undertow (Remix)", None, 200000, None),
    # the plain name for a file that says more
    (_held("Undertow (Extended Mix)"), "Undertow", None, 200000, None),
    # the file's own code
    (_held("Undertow", code="X"), "Undertow (Bonus Track)", "X", 200000, True),
    (_held("Undertow", code="X"), "Undertow", "X", 240000, None),
    # a code that came with the wrong match: title and length both say no
    (_held("Undertow", code="X"), "Undertow (Slowed)", "X", 260000, False),
    # nothing on disk, or no length anywhere
    (_held(""), "Undertow (Live)", None, 1, None),
    (_held("Undertow"), "Undertow", None, 0, None),
])
def test_is_it_the_recording_on_disk(held, title, code, length, verdict):
    assert its_recording(held, title, code, length) is verdict


def test_a_search_does_not_pick_the_artists_own_remix_either(db):
    from core.library2.ours import Ours
    _song(db)
    ours = Ours.song(db, 1, "itunes")
    remix = {"id": "it-2", "title": "Low Tide (Kestrel Remix)", "artists": ["Mira Holt"], "duration_ms": 201000}
    song = {"id": "it-3", "title": "Low Tide", "artists": ["Mira Holt"], "duration_ms": 243000}
    assert ours.refuses(remix) and not ours.refuses(song)
    assert ours.pick("Low Tide", [remix, song], lambda title: "low tide" in title.casefold()) is song
