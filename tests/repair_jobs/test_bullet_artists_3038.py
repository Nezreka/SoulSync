"""#3038: 827 artists like "50 Cent • Nate Dogg" beside the real ones, on
songs credited to all three, and Re-tag wrote them into 913 files."""

from core.library2.native_enrich import heal_combined_artist
from tests.repair_jobs.test_comma_artist_splitter import (  # noqa: F401 - fixtures
    _album_by, _artist_id, _identified, _scan, _settings, _worker, db, no_fetch,
)


def _credits_of(db, track):
    with db._get_connection() as conn:
        return [r[0] for r in conn.execute(
            "SELECT a.name FROM lib2_track_artists ta JOIN lib2_artists a ON a.id=ta.artist_id "
            "WHERE ta.track_id=? ORDER BY ta.position", (track,))]


def _credited_to_all_three(db):
    [track] = _album_by(db, '50 Cent', '21 Questions')
    _identified(db, '50 Cent', 'Nate Dogg')
    with db._get_connection() as conn:
        merged = conn.execute("INSERT INTO lib2_artists(name, name_key) VALUES(?, ?)",
                              ('50 Cent • Nate Dogg', '50 cent • nate dogg')).lastrowid
        lead, guest = (conn.execute("SELECT id FROM lib2_artists WHERE name=?", (n,)).fetchone()[0]
                       for n in ('50 Cent', 'Nate Dogg'))
        conn.executemany("INSERT INTO lib2_track_artists(track_id, artist_id, position) VALUES(?,?,?)",
                         [(track, lead, 0), (track, guest, 1), (track, merged, 2)])
        conn.commit()
    assert _credits_of(db, track) == ['50 Cent', 'Nate Dogg', '50 Cent • Nate Dogg']
    return track, merged


def test_the_merged_credit_goes_where_the_artists_stand_already(db):  # noqa: F811
    track, merged = _credited_to_all_three(db)
    with db._get_connection() as conn:
        heal_combined_artist(conn, merged, ['50 Cent', 'Nate Dogg'])
        conn.commit()
    assert _credits_of(db, track) == ['50 Cent', 'Nate Dogg']
    assert _artist_id(db, '50 Cent • Nate Dogg') is None


def test_the_job_finds_it_and_its_fix_has_the_file_tagged_again(db, no_fetch):  # noqa: F811
    track, _merged = _credited_to_all_three(db)
    _result, findings = _scan(db, _settings(heal_ghosts=False))
    [finding] = findings
    assert not finding['details']['needs_confirmation'] and no_fetch == []
    assert finding['details']['split_artists'] == ['50 Cent', 'Nate Dogg']
    worker = _worker(db)
    done = worker._fix_comma_artist_split('artist', finding['entity_id'], None, finding['details'])
    assert done['success'] is True, done
    assert _credits_of(db, track) == ['50 Cent', 'Nate Dogg']
    assert [ids for ids, _kw in worker.asked] == [[track]]


def test_one_nobody_watches_heals_on_the_jobs_own_run(db, no_fetch, monkeypatch):  # noqa: F811
    track, _merged = _credited_to_all_three(db)
    worker = _worker(db)
    monkeypatch.setattr('core.repair_worker.active_repair_worker', lambda: worker)
    result, findings = _scan(db)
    assert findings == [] and result.auto_fixed >= 1
    assert _credits_of(db, track) == ['50 Cent', 'Nate Dogg']


def test_with_an_artist_the_library_lacks_a_person_decides(db, no_fetch):  # noqa: F811
    _album_by(db, 'Alpha • Omega', 'Song')
    _identified(db, 'Alpha')
    _result, findings = _scan(db)
    assert [f['details']['needs_confirmation'] for f in findings] == [True]
