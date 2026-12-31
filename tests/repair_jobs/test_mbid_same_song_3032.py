"""#3032: right MusicBrainz ids were called wrong because MusicBrainz writes the
title shorter, and the fix takes them out of the library and the files."""

import pytest

from core.repair_jobs.mbid_mismatch_detector import _names_the_track, _title_matches
from tests.repair_jobs.test_mbid_mismatch_catalogue import _db, _scan


@pytest.mark.parametrize("ours, theirs", [
    ("Enemy - From the series Arcane League of Legends", "Enemy"),
    ("モ　ミ　ア　ゲ　ヲ　シ　ャ　カ　ア　ゲ　ヲ feat. ずんだもん", "モ ミ ア ゲ ヲ シ ャ カ ア ゲ ヲ"),
    ("Song feat. Somebody With A Long Name", "Song"),
    ("Dreams - 2004 Remaster", "Dreams"),
    ("Ｒｅａｄｙ", "Ready"),
    ("Rather Be (feat. Jess Glynne) [Cheat Codes Remix]", "Rather Be"),
    ("Intro", ""),
])
def test_the_same_song_written_shorter(ours, theirs):
    assert _title_matches(ours, theirs) and _title_matches(theirs, ours)


@pytest.mark.parametrize("ours, theirs", [
    ("Enemy", "Believer"),
    ("Enemy - From the series Arcane League of Legends", "Believer"),
    ("6 ft deep", "Under the Bridge"),
])
def test_another_song_is_still_one(ours, theirs):
    assert not _title_matches(ours, theirs)


def _track(title, duration, artist="YOASOBI"):
    return {"title": title, "duration": duration, "artist_name": artist}


def test_the_length_speaks_where_the_title_cannot():
    kanji = {"title": "夜に駆ける", "length": 261013, "artist": "幾田りら"}
    assert _names_the_track(_track("Yoru ni Kakeru", 261500), kanji)
    assert not _names_the_track(_track("Yoru ni Kakeru", 240000), kanji)
    assert not _names_the_track(_track("Yoru ni Kakeru", None), kanji)
    # one script, another title: the artist has to be the same too
    other = {"title": "Sinfonie Nr. 5", "length": 261013, "artist": "Yoasobi"}
    assert _names_the_track(_track("Allegro con brio", 261500), other)
    assert not _names_the_track(_track("Allegro con brio", 261500, "Somebody"), other)
    assert not _names_the_track(_track("Allegro con brio", 270000), other)


def test_a_finding_is_not_filed_for_them(tmp_path):
    db = _db(tmp_path, ids=(None, None, None))
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET title='Another Song - From the series X' WHERE id=1")
        conn.commit()
    assert _scan(db, [], {"title": "Another Song", "artist-credit": [{"artist": {"name": "B"}}]}) == []


def test_an_answer_from_before_the_length_was_kept_is_asked_again(tmp_path):
    from core.library2.mb_recordings import SCOPE, PARSER_VERSION
    from core.library2.provider_snapshots import record_provider_snapshot
    db = _db(tmp_path, ids=(None, None, None))
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET title='Yoru ni Kakeru', duration=261500 WHERE id=1")
        record_provider_snapshot(conn, provider="musicbrainz", entity_type="track", entity_id=1,
                                 scope=SCOPE, parser_version=PARSER_VERSION, is_complete=True,
                                 provider_entity_id="r" * 36,
                                 payload={"found": True, "title": "夜に駆ける", "artist": "YOASOBI"})
        conn.commit()
    lookups = []
    answer = {"title": "夜に駆ける", "length": 261013, "artist-credit": [{"artist": {"name": "YOASOBI"}}]}
    assert _scan(db, lookups, answer) == [] and lookups == ["r" * 36]
    assert _scan(db, lookups, answer) == [] and lookups == ["r" * 36]
