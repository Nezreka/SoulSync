"""#3039 (PfannkuchenWolf): a "(Radio Edit)" that runs exactly the length the
source gives for the plain title was called the wrong version, at import when
it was the only match and in the library scan always."""

from __future__ import annotations

import json

import pytest

from core.imports.upgrade_intent import attach_upgrade_intent, issue_upgrade_intent
from core.library2.autolink import _pipeline_result_json
from core.matching.audio_verification import Decision, evaluate
from core.repair_jobs.acoustid_scanner import _length_the_source_gave

TITLE, ARTIST = "I'll See You Again (feat. Chi Chi)", "S3RL"


def _rec(label, seconds):
    return {'title': f"I'll See You Again{label}", 'artist': 'S3RL feat Chi Chi',
            'score': 0.99, 'duration': seconds, 'mbid': label or 'plain'}


OTHER = {'title': 'Chi-Chi', 'artist': 'Veeti & the Velvets', 'score': 0.99, 'duration': None, 'mbid': 'b'}


def _judge(*recordings, asked=224.8, file=224.8, title=TITLE):
    return evaluate(title, ARTIST, list(recordings), fingerprint_score=0.99,
                    file_duration_s=file, expected_duration_s=asked)


def test_the_radio_edit_the_source_sells_under_the_plain_title():
    assert _judge(_rec(' (Radio Edit)', 225)).decision == Decision.SKIP
    assert _judge(_rec(' - Radio Version', 225)).decision == Decision.SKIP


def test_the_order_musicbrainz_lists_them_in_changes_nothing():
    dj, radio = _rec(' (DJ edit)', 315), _rec(' (Radio Edit)', 225)
    said = {(o.decision, o.matched_title) for o in (_judge(dj, OTHER, radio), _judge(radio, OTHER, dj))}
    assert said == {(Decision.SKIP, "I'll See You Again (Radio Edit)")}


@pytest.mark.parametrize('label', [
    ' (Instrumental)', ' (Live)', ' (XY Remix)', ' (Clean Edit)', ' (Clean Radio Edit)',
    ' (Instrumental Radio Edit)', ' (XY Remix) [Radio Edit]', ' (Sped Up)'])
def test_every_other_label_stays_strict_at_the_same_length(label):
    # live has its own rule for titles musicbrainz writes without it (#607)
    want = Decision.PASS if label == ' (Live)' else Decision.FAIL
    assert _judge(_rec(label, 225)).decision == want


@pytest.mark.parametrize('asked, file, runs', [
    (None, 224.8, 225),       # nobody said how long it should be
    (315.0, 224.8, 225),      # the long one was asked for, the radio edit came
    (224.8, 224.8, None),     # nobody knows how long the radio edit runs
    (224.8, 224.8, 250),
])
def test_without_all_three_lengths_agreeing_it_still_fails(asked, file, runs):
    assert _judge(_rec(' (Radio Edit)', runs), asked=asked, file=file).decision == Decision.FAIL


def test_another_version_asked_for_is_not_the_radio_edit():
    assert _judge(_rec(' (Radio Edit)', 225), title="I'll See You Again (Instrumental)").decision == Decision.FAIL


# ── the length the library scan holds the file against ───────────────────────

def _context(**over):
    track = {'id': '12345', 'name': TITLE, 'duration_ms': 224800, '_source': 'deezer', **over}
    return {'source': track['_source'], 'track_info': track,
            'original_search_result': {'clean_title': TITLE}, 'has_clean_metadata': True}


def _kept(context):
    return json.loads(_pipeline_result_json(context)).get('asked_for')


def test_the_import_keeps_what_the_source_said():
    assert _kept(_context()) == {'title': TITLE, 'duration_ms': 224800}


def test_a_length_that_may_be_a_files_own_is_not_kept():
    assert _kept(_context(id='', _source='')) is None        # only the file's tags to go by
    assert _kept(_context(duration_ms=0)) is None
    upgrade = _context()
    attach_upgrade_intent(upgrade, issue_upgrade_intent(7, origin='test'))
    assert _kept(upgrade) is None


@pytest.mark.parametrize('title, seconds', [
    (TITLE, 224.8),
    ("I’ll See You Again (feat. Chi Chi)", 224.8),
    ("I'll See You Again (Extended Mix)", None),       # matched to another version since
])
def test_the_scan_uses_it_only_for_the_song_it_was_said_about(title, seconds):
    row = {'title': title, 'pipeline_result_json': _pipeline_result_json(_context())}
    assert _length_the_source_gave(row) == seconds


@pytest.mark.parametrize('stored', [None, '', '{}', '[]', 'null', '{"asked_for": 3}', 'broken'])
def test_a_file_without_one_is_scanned_as_before(stored):
    assert _length_the_source_gave({'title': TITLE, 'pipeline_result_json': stored}) is None
