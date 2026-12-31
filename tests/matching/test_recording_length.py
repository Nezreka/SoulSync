"""One rule for "is this as long as that recording?", in one place."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from core.matching.recording_length import SAME_RECORDING_MS, durations_compatible, same_length

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(("one", "other", "same"), [
    (200_000, 203_000, True), (203_000, 200_000, True), (200_000, 203_001, False),
    (1_800_000, 1_804_000, False),        # a long mix gets no more room
    ("200500", 200_000, True),
    (None, 200_000, None), (200_000, 0, None), (-5, 200_000, None), ("n/a", 200_000, None),
    (True, 200_000, None), (float("nan"), 200_000, None), (float("inf"), 200_000, None),
])
def test_the_rule(one, other, same):
    assert same_length(one, other) is same
    assert durations_compatible(one, other) is (same is not False)


#: they ask something else, each with the reason
OTHER_QUESTIONS = {
    "core/matching_engine.py": "how much a search result's score loses, and is it a clip or a mix of many songs",
    "core/discovery/scoring.py": "is a search result far too long to be scored at all",
    "core/matching/acoustid_candidates.py": "is the fingerprint itself a coincidence (a 17 minute mix for a song)",
    "core/imports/album_matching.py": "which of an album's songs is this file, together with title and number",
    "core/imports/reassign_album.py": "is it another song in the same place, not another cut",
    "core/imports/file_integrity.py": "is the download whole. the user can set it",
    "core/imports/decode_check.py": "does the file play to its end",
    "core/audio_length.py": "is the length in an mp3's header wrong",
    "core/acquisition/bundle_matching.py": "does a file of a bundle look cut off",
    "core/library2/album_upgrade.py": "may the better file take the place of the one here",
    "core/library2/duplicate_review.py": "is it the very same file, and has it changed since the review",
    "core/lyrics_providers.py": "do timed lyrics fit",
    "core/repair_jobs/lyrics_files.py": "do timed lyrics fit",
    "core/repair_jobs/short_preview_track.py": "is it a 30 second preview",
}

_OWN_VALUE = re.compile(
    r"abs\([^\n]*(?:dur|length|_ms\b)[^\n]* - [^\n]*\)\s*(?:<=?|>=?)\s*[\d_]{4,}"   # abs(a_ms - b_ms) > 5000
    r"|^_?[A-Z_]*(?:DURATION|LENGTH)[A-Z_]*(?:TOLERANCE|SLACK|FAR|DRIFT)[A-Z_]*\s*=\s*[\d._]+",
    re.M)


def test_nobody_keeps_a_rule_of_their_own():
    """25 places had one, from 2 to 30 seconds, and MusicBrainz's 30 let the
    single through for the album cut"""
    own = {path.relative_to(ROOT).as_posix()
           for folder in ("core", "api", "services")
           for path in (ROOT / folder).rglob("*.py")
           if not {"video", "podcasts", "audiobooks", "listening_import"} & set(path.parts)
           and _OWN_VALUE.search(path.read_text(encoding="utf-8"))}
    assert own <= set(OTHER_QUESTIONS), (
        f"{sorted(own - set(OTHER_QUESTIONS))}: ask core/matching/recording_length, "
        f"the most is {SAME_RECORDING_MS} ms")
