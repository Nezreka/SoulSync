"""Staging match on real albums.

tests/fixtures/staging/real_albums.json holds 24 real tracklists, one per way
the whole-title ratio confuses an album's tracks:

  * an edition note on every track -- "(2019 Digital Master)", "(2008
    Remastered Original Mono LP Version)", "[Deluxe Edition]", "(Remasterisé
    en 2004)", "(Backing Track / Remastered 2014)", and both "Too Much Too
    Young" and "Too Much Too Young (2002 Remaster)" on one album;
  * a live venue and date -- "(Live at Rainbow Theatre, London, 12/31/77;
    2019 Remaster)", "(Live at Nippon Budokan, Tokyo, JPN - April 1978)",
    "(Live From MTV Unplugged/1995)", "(Live in Italy) (Live)", studio and
    live tracks on one album;
  * a shared qualifier that is no edition -- "(Platinum Collection Version)";
  * titles that differ by their number -- "Billy 1" / "Billy 4", "2 bit
    Blues" / "3 bit Blues", "Richter: Spring 1 (2012)", "(Take 1)" / "(Take
    2)", "Quelque Part I" ... "VI", "Mellow Mood (Pt. I)" / "(Pt. II)",
    "KV491 ... 2. Larghetto" / "3. Allegretto";
  * titles a few letters apart -- "I'll Be Around" / "Ill Wind", "Sad And
    Lonely" / "(Not So) Sad And Lonely".

Three things must hold on each of them, staged both as an album bundle
(numbered files, private staging) and as a user's untagged staging folder:

  complete  every track staged: each task claims its own file;
  missing   the asked-for track is not staged: no sibling is claimed;
  edition   the metadata leaves out the edition note the file carries
            ("Wilderness" for "Wilderness (2019 Digital Master)"): the task
            still claims its own file instead of downloading it again.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from core.downloads import staging as ds
from core.matching_engine import MusicMatchingEngine
from tests.downloads.test_downloads_staging import (  # noqa: F401 - reset_state is an autouse fixture
    _FakeConfig,
    _seed_task,
    reset_state,
)

ALBUMS = json.loads(
    (Path(__file__).parents[1] / 'fixtures/staging/real_albums.json').read_text(encoding='utf-8'))
ENGINE = MusicMatchingEngine()

# What a title ratio cannot tell apart, whatever is done to it: the same title
# three times on one album, two titles that differ by a word, and a number on
# one side only (left to the track number, which is how an audiobook's "Der
# Fall" claims "Der Fall (Teil 05)"). With the asked-for file missing, these
# still claim a sibling; everything else claims nothing.
_STILL_CONFUSED = [
    # a number on one side only is left to the track number (an audiobook's
    # "Der Fall" must claim "Der Fall (Teil 05)")
    ('Giving Up The Ghost', 'Giving Up The Ghost (2)'),
    ('Letter From Home', 'Letter From Home (2)'),
    # titles that differ by a word, or by a version marker the version
    # detector does not know
    ('Strike One', 'Strike Two'),
    ('Interlude One [Deluxe Edition]', 'Interlude Two [Deluxe Edition]'),
    ('Spend, Spend, Spend (Dub Version)', 'Spend, Spend, Spend (Toast Version)'),
    ('Adventures Close To Home', 'Adventures Close To Home ("Rough Mix")'),
    ('I Heard It Through The Grapevine', 'I Heard It Through The Grapevine ("Rough Mix")'),
    # the same song: two masters of one recording
    ('My Sweet Lord (2000) (Remastered 2014)', 'My Sweet Lord (Remastered 2014)'),
]
# With the asked-for file missing, these still claim their sibling. Every
# other track of these albums claims nothing. Before this change, 492 of the
# 910 tasks claimed a sibling.
STILL_CLAIMED_WHEN_MISSING = {pair for a, b in _STILL_CONFUSED for pair in ((a, b), (b, a))}


@dataclass
class _Track:
    name: str
    artists: list
    album: str
    track_number: int = 0
    disc_number: int = 0


def _stage(root, artist, tracks, *, numbered, skip=None):
    files = []
    for disc, number, title in tracks:
        if (disc, number) == skip:
            continue
        path = Path(root) / 'staging' / f"{disc}-{number:02d} - {artist} - {title.replace('/', '_')}.flac"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x')
        entry = {'full_path': str(path), 'title': title, 'artist': artist}
        if numbered:
            entry.update(track_number=number, disc_number=disc)
        files.append(entry)
    return files


def _claim(root, files, track, *, private):
    transfer = Path(root) / 'transfer'
    transfer.mkdir(parents=True, exist_ok=True)
    handed = []
    deps = ds.StagingDeps(
        config_manager=_FakeConfig(str(transfer)),
        matching_engine=ENGINE,
        get_staging_file_cache=lambda batch_id: files,
        docker_resolve_path=lambda p: p,
        # the copy the import is handed (it waits in the library's hidden
        # staging folder now, never the library root)
        post_process_matched_download_with_verification=lambda *a, **kw: handed.append(a[2]),
        get_batch_field=(lambda batch, field: field == 'album_bundle_private_staging') if private
        else (lambda batch, field: None),
    )
    _seed_task('t1')
    if not ds.try_staging_match('t1', 'b1', track, deps):
        return None
    (moved,) = handed
    assert '.soulsync_atomic_staging' in moved
    return os.path.basename(moved).split(' - ', 2)[-1].rsplit('.', 1)[0]


CASES = [
    pytest.param(album, numbered, private,
                 id=f"{album['artist']}-{'numbered' if numbered else 'untagged'}-"
                    f"{'private' if private else 'staging'}")
    for album in ALBUMS for numbered, private in ((True, True), (False, False))
]


@pytest.mark.parametrize('album, numbered, private', CASES)
def test_complete_album_every_track_claims_its_own_file(tmp_path, album, numbered, private):
    wrong = []
    for i, (disc, number, title) in enumerate(album['tracks']):
        root = tmp_path / str(i)
        files = _stage(root, album['artist'], album['tracks'], numbered=numbered)
        got = _claim(root, files, _Track(title, [album['artist']], album['album'], number, disc),
                     private=private)
        if got != title.replace('/', '_'):
            wrong.append((title, got))
    assert wrong == []


@pytest.mark.parametrize('album, numbered, private', CASES)
def test_a_track_whose_file_is_missing_claims_no_sibling(tmp_path, album, numbered, private):
    claimed = set()
    for i, (disc, number, title) in enumerate(album['tracks']):
        root = tmp_path / str(i)
        files = _stage(root, album['artist'], album['tracks'], numbered=numbered, skip=(disc, number))
        got = _claim(root, files, _Track(title, [album['artist']], album['album'], number, disc),
                     private=private)
        if got is not None:
            claimed.add((title, got))
    assert claimed <= STILL_CLAIMED_WHEN_MISSING


@pytest.mark.parametrize('album, numbered, private', CASES)
def test_a_title_without_its_edition_note_still_claims_its_own_file(tmp_path, album, numbered, private):
    stripped = [ds._strip_edition_annotations(t[2]) for t in album['tracks']]
    wrong = []
    for i, (disc, number, title) in enumerate(album['tracks']):
        asked = stripped[i]
        # nothing to set aside, or nothing left to tell two tracks apart (two
        # live performances of one song, once their venues are gone)
        if asked == title or stripped.count(asked) > 1:
            continue
        root = tmp_path / str(i)
        files = _stage(root, album['artist'], album['tracks'], numbered=numbered)
        got = _claim(root, files, _Track(asked, [album['artist']], album['album'], number, disc),
                     private=private)
        if got != title.replace('/', '_'):
            wrong.append((asked, got))
    assert wrong == []


@pytest.mark.parametrize('title, without', [
    ('Bad Girl (Remastered 2008)', 'Bad Girl'),
    ('Wilderness (2019 Digital Master)', 'Wilderness'),
    ('La lettre (Remasterisé en 2002)', 'La lettre'),
    ('If Not For You - 2014 Remaster', 'If Not For You'),
    ("I'm in Trouble (Live at Cubby Bear, Chicago, IL, 8/17/84)", "I'm in Trouble (Live)"),
    # only what names the edition goes
    ('Wicked Men (Dub / Bonus Track)', 'Wicked Men (Dub)'),
    ("Ain't That Nothin' (Single Version; 2003 Remaster)", "Ain't That Nothin' (Single Version)"),
    ('Laissez passer les rêves (Version 1996; Remasterisé en 2004)', 'Laissez passer les rêves (Version 1996)'),
    ('Song (Instrumental)', 'Song (Instrumental)'),
])
def test_edition_notes_are_set_aside(title, without):
    assert ds._strip_edition_annotations(title) == without


@pytest.mark.parametrize('expected, candidate, at_least', [
    ('wilderness', 'wilderness', 1.0),
    ('wilderness 2019 remaster', 'wilderness 2019 digital master', 0.8),
    ('song 2011 remaster', 'song 2019 remaster', 0.8),      # a year is not a track number
    ('i want you', 'i want you', 1.0),
    ('what i got', 'what i get', 0.8),                       # the pronoun is not a numeral
    ('v for vendetta', 'v for vendetta', 1.0),
    ('track 01', 'track 1', 0.8),
])
def test_similarity_keeps_what_was_already_a_match(expected, candidate, at_least):
    assert ds._title_similarity(expected, candidate) >= at_least


@pytest.mark.parametrize('expected, candidate', [
    ('wilderness 2019 digital master', 'interzone 2019 digital master'),
    ('billy 1', 'billy 4'),
    ('quelque part i live', 'quelque part iii live'),
    ('quelque part iv live', 'quelque part v live'),
    ('mellow mood part i', 'mellow mood part ii'),
    ('comptine diti n01', 'comptine diti n03'),
])
def test_similarity_refuses_another_song(expected, candidate):
    assert ds._title_similarity(expected, candidate) < 0.8
