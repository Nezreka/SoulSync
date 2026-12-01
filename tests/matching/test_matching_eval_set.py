"""The matching evaluation set: its harvester, its scorer, and (when the set
is on this machine) the matcher's score on it.

The set is SoulSync's own history (scripts/matching_eval/harvest.py): files
the Soulseek matcher took, labelled by what happened after. It isn't in the
repo; point SOULSYNC_MATCH_EVAL at it (default scrap/matching_eval.jsonl) to
score the matcher. A change that takes fewer right files, or catches fewer
wrong ones, than the floors below fails here.
"""

from __future__ import annotations

import os
import sqlite3
import sys

import pytest

from core.matching import eval_set

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'scripts', 'matching_eval'))
import harvest  # noqa: E402

# measured Dec 1 2026 on the held_out half (dev is for looking at). raise
# these when the matcher gets better, never lower them to make a change pass.
HELD_OUT_MATCH_RATE_FLOOR = 0.980
HELD_OUT_CATCH_RATE_FLOOR = 0.18


def _row(label, title, artist, filename, split='dev'):
    return {'id': title, 'split': split, 'label': label, 'strength': 'acoustid',
            'want': {'title': title, 'artist': artist}, 'file': {'filename': filename}}


# ── the harvester ────────────────────────────────────────────────────────────

def test_paths_keep_four_parts_and_no_peer_disk():
    assert harvest.short_path('@@abcde\\C\\Users\\Someone\\Music\\Bonobo\\Migration\\CD1\\05 - Drift.flac') \
        == 'Bonobo/Migration/CD1/05 - Drift.flac'
    assert harvest.short_path('Bonobo/05 - Drift.flac') == 'Bonobo/05 - Drift.flac'


def test_one_song_always_lands_on_one_side():
    assert harvest.split_of('Bonobo', 'Drift') == harvest.split_of(' bonobo ', 'DRIFT ')
    sides = {harvest.split_of('Artist', f'Song {i}') for i in range(200)}
    assert sides == {'dev', 'held_out'}


def _db():
    conn = sqlite3.connect(':memory:')
    conn.executescript('''
        CREATE TABLE quarantine_source_blocks (username TEXT, filename TEXT, expected_artist TEXT,
            expected_track TEXT, trigger TEXT);
        CREATE TABLE track_downloads (source_service TEXT, status TEXT, source_username TEXT,
            source_filename TEXT, track_artist TEXT, track_title TEXT, source_size INT, audio_quality TEXT);
        CREATE TABLE library_history (source_filename TEXT, acoustid_result TEXT);
    ''')
    conn.executemany('INSERT INTO quarantine_source_blocks VALUES (?,?,?,?,?)', [
        ('peer1', 'Music/JONI/24 I\'ll Walk Alone.mp3', 'JONI', 'Alone', 'acoustid'),
        ('peer1', 'Music/A/01 - Broken.flac', 'A', 'Broken', 'integrity'),     # not about identity
        ('youtube', 'abc||Alone', 'JONI', 'Alone', 'acoustid'),                 # not a file name
    ])
    conn.executemany('INSERT INTO track_downloads VALUES (?,?,?,?,?,?,?,?)', [
        ('soulseek', 'completed', 'peer2', 'Music/Bonobo/05 - Drift.flac', 'Bonobo', 'Drift', 30, 'FLAC'),
        ('soulseek', 'completed', 'peer3', '/data/album_bundle_staging/x/01 - Drift.flac', 'Bonobo', 'Drift', 30, 'FLAC'),
        ('soulseek', 'completed', 'peer1', 'Music/JONI/24 I\'ll Walk Alone.mp3', 'JONI', 'Alone', 5, 'MP3'),
        ('deezer', 'completed', 'deezer_dl', '123||Drift', 'Bonobo', 'Drift', 30, 'FLAC'),
    ])
    conn.execute("INSERT INTO library_history VALUES ('Music/Bonobo/05 - Drift.flac', 'pass')")
    return conn


def test_the_harvest_keeps_only_identity_labels_from_soulseek_files():
    rows = list(harvest.harvest(_db()))
    got = sorted((r['label'], r['want']['title'], r['file']['filename'], r['strength']) for r in rows)
    assert got == [
        ('match', 'Drift', 'Music/Bonobo/05 - Drift.flac', 'acoustid'),
        ('wrong', 'Alone', "Music/JONI/24 I'll Walk Alone.mp3", 'acoustid'),
    ]
    assert all('peer' not in str(r) for r in rows)   # no peer names travel


# ── the scorer ───────────────────────────────────────────────────────────────

def test_a_name_that_says_the_song_is_not_held_against_the_matcher():
    same = _row('wrong', "Dj's Song", 'Quad City DJs', "Quad City DJs/Album/07 - DJs Song.flac")
    other = _row('wrong', 'Alone', 'JONI', "Joni James/Album/24 I'll Walk Alone - Original Mix.mp3")
    assert eval_set.name_agrees(same) and not eval_set.name_agrees(other)


class _Engine:
    def __init__(self, scores):
        self.scores = scores

    def calculate_slskd_match_confidence_enhanced(self, track, result):
        return self.scores[track.name], 'original'


def test_the_report_counts_both_ways():
    rows = [
        _row('match', 'Drift', 'Bonobo', 'Bonobo/A/05 - Drift.flac'),
        _row('match', 'Kiara', 'Bonobo', 'Bonobo/A/06 - Kiara.flac'),
        _row('wrong', 'Alone', 'JONI', "Joni James/A/24 I'll Walk Alone.mp3"),
        _row('wrong', 'Same', 'X', 'X/A/01 - Same.flac'),            # named like the song
        _row('match', 'Other', 'Y', 'Y/A/01 - Other.flac', split='held_out'),
    ]
    engine = _Engine({'Drift': 0.9, 'Kiara': 0.4, 'Alone': 0.7, 'Same': 0.9, 'Other': 0.9})
    report = eval_set.evaluate(rows, engine, split='dev')
    assert (report['match'], report['match_accepted']) == (2, 1)
    assert (report['wrong_name_differs'], report['wrong_name_differs_rejected']) == (1, 0)
    assert report['wrong'] == 2
    assert [why for why, _ in report['misses']] == ['skipped a right file', 'took a wrong file']
    assert 'right files taken 1/2' in eval_set.summary(report)


# ── the matcher on the real set ──────────────────────────────────────────────

def _corpus():
    path = os.environ.get('SOULSYNC_MATCH_EVAL') or os.path.join(
        os.path.dirname(__file__), '..', '..', 'scrap', 'matching_eval.jsonl')
    return path if os.path.isfile(path) else None


@pytest.mark.skipif(_corpus() is None, reason='the matching evaluation set is not on this machine')
def test_the_matcher_holds_its_floors_on_the_held_out_set():
    report = eval_set.evaluate(eval_set.load(_corpus()), split='held_out')
    print(eval_set.summary(report))
    assert report['match_rate'] >= HELD_OUT_MATCH_RATE_FLOOR, eval_set.summary(report)
    assert report['catch_rate'] >= HELD_OUT_CATCH_RATE_FLOOR, eval_set.summary(report)
