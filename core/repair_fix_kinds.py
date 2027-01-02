"""what approving a finding does, per type, and which types fix themselves (#2789).

one table, read by everything that has to know: the finding-type catalog the
Tools page shows, "Fix all safe", and the maintenance automation's "apply
fixes when the scan ends". the page used to promise "nothing on disk moves and
nothing is downloaded" while the server only kept destructive types out, so
36 music types counted as safe, downloads, file moves and merges included.

each fixable music type has one nature:

  data         writes SoulSync's own data only
  tags         writes tags, art or lyrics into the files; nothing moves
  files        moves, renames, remuxes or writes new files
  acquires     starts downloads (the Wishlist, an upgrade search, a release)
  decision     made for a person to decide; a bulk run must not guess
  destructive  moves to the deleted-files folder or deletes

safe is data or tags: what the page promises. a person picks per type what
fixes itself: data and tags are on unless switched off, files and downloads
are off unless switched on, decisions and destructive types are never on.
the switches live in ``repair.auto_fix_types`` ({type: bool}, only what the
user changed), so a type added later gets its default and an install that
never touched them lands on the safe ones.

video's catalog (core/video/repair/catalog.py) carries the same flags and asks
:func:`is_safe_flags` too, so both sides mean the same thing by safe. no
imports from the rest of SoulSync: the catalog, the worker and the tests all
read it.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

DATA = 'data'
TAGS = 'tags'
FILES = 'files'
ACQUIRES = 'acquires'
DECISION = 'decision'
DESTRUCTIVE = 'destructive'

NATURES = (DATA, TAGS, FILES, ACQUIRES, DECISION, DESTRUCTIVE)

# what a person may switch on, and what is on until they switch it off
SWITCHABLE = frozenset({DATA, TAGS, FILES, ACQUIRES})
ON_BY_DEFAULT = frozenset({DATA, TAGS})

AUTO_FIX_CONFIG_KEY = 'repair.auto_fix_types'

# open findings of a type that fixes itself which a run still leaves for a
# person, as sql over repair_findings. the run, the count on its button and the
# index behind that count all read these: the button said 356 and the run took
# 48 (#3085). json_valid first and instr instead of LIKE, so an index can hold it
#
# a tag scan's re-tag where no tag is blank, only different: a run fills and
# doesn't replace. one a job made has a reviewed diff or its options
RETAG_ONLY_DIFFERS_SQL = (
    "(finding_type = 'library_retag' AND json_valid(COALESCE(details_json, ''))"
    " AND json_extract(details_json, '$.retag_options') IS NULL"
    " AND json_extract(details_json, '$.diff') IS NULL"
    " AND json_extract(details_json, '$.validation.checks') IS NOT NULL"
    " AND instr(json_extract(details_json, '$.validation.checks'), '\"missing\"') = 0)")
# a guess is never applied by a run nobody looks at: a photo found by name
# alone can be a namesake's (#2888), and a split release whose artist only the
# files' majority names is filed under them as a whole (#2072; a finding from
# before that was marked counts as one)
IS_A_GUESS_SQL = (
    "(finding_type IN ('missing_artist_art', 'album_tag_inconsistency')"
    " AND json_valid(COALESCE(details_json, ''))"
    " AND CASE finding_type WHEN 'missing_artist_art'"
    " THEN COALESCE(json_extract(details_json, '$.by_name_only'), 0)"
    " ELSE COALESCE(json_extract(details_json, '$.guessed_owner'),"
    " json_extract(details_json, '$.folder_split'), 0) END = 1)")
LEFT_FOR_YOU_SQL = f"({RETAG_ONLY_DIFFERS_SQL} OR {IS_A_GUESS_SQL})"

# two types that fix the same thing in opposite directions. Library Re-tag
# writes SoulSync's info into the files; File Tags Differ takes the files'
# tags into SoulSync. both fixing themselves would undo each other on every
# run, so only one direction may: switching one on switches the other off.
OPPOSITE_DIRECTIONS: Dict[str, str] = {
    'library_retag': 'file_tags_differ',
    'file_tags_differ': 'library_retag',
}

# which way each of them goes, in words the Tools page shows on its card
DIRECTION_WORDS: Dict[str, str] = {
    'library_retag': "Writes SoulSync's info into your files.",
    'file_tags_differ': "Takes your files' tags into SoulSync.",
}

# a decision a person may still hand to automation, off until they do. "the
# library follows my files" is a choice about whose tags are right, never a
# default (a library with bad tags would be made worse), but someone who
# fixes tags outside SoulSync can make it the direction that runs by itself.
OPT_IN_DECISIONS = frozenset({'file_tags_differ'})

MUSIC_FIX_NATURE: Dict[str, str] = {
    # data: SoulSync's own rows only
    'missing_artist_art': DATA,           # the artist row's photo
    'genre_cleanup': DATA,                # a stored genre list
    'genre_enrichment': DATA,             # adds genres, deletes none
    'stale_index_path': DATA,             # repoints an index row at a file already there
    'wrong_recording': DATA,              # takes another recording's match, title and length off the row
    'changed_release_facts': DATA,        # an album's title or date back from the history
    'comma_artist_split': DATA,           # confirmed splits only; Re-tag and Reorganize act by their own settings
    # tags: written into the files, nothing moves
    'missing_cover_art': TAGS,            # embeds + cover.jpg
    'missing_lyrics': TAGS,               # .lrc beside the file + embedded
    'missing_replaygain': TAGS,
    'replaygain_retag': TAGS,
    'mbid_mismatch': TAGS,
    'album_mbid_mismatch': TAGS,
    'untagged_download': TAGS,
    'metadata_gap': TAGS,
    'bpm_backfill': TAGS,
    'album_tag_inconsistency': TAGS,
    'album_release_year_mismatch': TAGS,
    'library_retag': TAGS,                # a tag-scan finding only fills blanks in bulk; a Re-tag job's stored diff overwrites what differs
    # files: something on disk moves or is rewritten
    'path_mismatch': FILES,               # moves the file to the template path
    'misfiled_song_repair': FILES,        # moves the song file into its own album's folder
    'track_number_mismatch': FILES,       # renames through Reorganize when "Reorganize files" is on (default)
    'unknown_artist': FILES,              # re-files the track; Reorganize moves it (default)
    'zero_length_mp4': FILES,             # remuxes the file in place
    'missing_lossy_copy': FILES,          # writes a new file; may delete the original by profile
    # acquires: starts downloads
    'incomplete_album': ACQUIRES,         # monitors the missing tracks
    'missing_discography_release': ACQUIRES,  # requests the release
    'missing_discography_track': ACQUIRES,    # retired: adds to the Wishlist
    'quality_below_cutoff': ACQUIRES,     # queues the upgrade search
    'quality_upgrade_review': ACQUIRES,   # opts the track in and queues the upgrade
    # decision: for a person, never a bulk guess
    'artist_merge_doubt': DECISION,       # merges into whichever has more albums
    'artist_merge_made': DECISION,        # undoes a merge
    'artist_merged_by_mistake': DECISION,
    'provider_id_mismatch': DECISION,     # moves or drops an artist's provider id (#2786)
    'mass_metadata_change': DECISION,     # takes a whole run's replaced values back
    'canonical_version': DECISION,        # pins an edition
    'file_tags_differ': DECISION,         # the library takes what the files say
    'album_genre_differs': DECISION,      # one genre for an album and its files, a person's pick (#3217)
    'compilation_track_origin': DECISION, # refiles compilation songs
    'suspect_album_tag': DECISION,        # only Re-identify can pick the release
    'quality_format_not_targeted': DECISION,  # review the profile first
    'quality_unknown': DECISION,          # inspect before replacing
    # destructive: files leave, or the library forgets them
    'orphan_file': DESTRUCTIVE,           # default 'staging' MOVES the file; 'delete' removes it
    'dead_file': DESTRUCTIVE,             # 'remove' drops the library row + file
    'library_unreachable': DESTRUCTIVE,   # marks every unreachable file missing: a person's call, never Fix All
    'corrupt_audio': DESTRUCTIVE,         # moves to the deleted-files folder, re-wishlists
    'fake_lossless': DESTRUCTIVE,         # moves the transcode to the deleted-files folder
    'unwanted_content': DESTRUCTIVE,      # deletes/quarantines live + spoken content
    'short_preview_track': DESTRUCTIVE,   # deletes the clip, re-wishlists the real track
    'expired_download': DESTRUCTIVE,      # deletes the aged download
    'empty_folder': DESTRUCTIVE,          # removes the folder
    'duplicate_tracks': DESTRUCTIVE,      # no fix any more; an old finding still reads as one
    'native_duplicate_tracks': DESTRUCTIVE,   # approved, journalled quarantine of redundant copies
    'native_duplicate_releases': DESTRUCTIVE,  # catalogue merge requires a survivor choice
    'single_album_redundant': DESTRUCTIVE,  # no fix any more; deleted the redundant single
    'quality_upgrade': DESTRUCTIVE,       # 'delete' variant removes the below-profile file
    'acoustid_mismatch': DESTRUCTIVE,     # 'delete'/'relocate' both touch files
}

# the answers a fix takes as ``fix_action``, for the types that ask something.
# a type that isn't here has one way to be fixed. <...> is filled in from the
# finding's details
FIX_CHOICES: Dict[str, Dict[str, str]] = {
    'orphan_file': {'staging': 'move the file to the import folder',
                    'index': 'add it to the library where it is, by its own tags',
                    'delete': 'delete the file'},
    'dead_file': {'redownload': 'want the song again (the default)',
                  'remove': 'forget the missing file',
                  'use_live_file': 'point the song at the copy that is on disk'},
    'acoustid_mismatch': {'retag': 'the fingerprint is right: write its title and artist',
                          'retag:<n>': 'the same with candidate n of an ambiguous fingerprint, from 0',
                          'relocate': 'the same, and send the file through the import again',
                          'redownload': 'remove the file and want the song again',
                          'delete': 'remove the file'},
    'fake_lossless': {'redownload': 'set the file aside and want a real one (the default)',
                      'delete': 'set the file aside and want nothing'},
    'quality_upgrade': {'delete': 'remove the file instead of looking for a better one'},
    'native_duplicate_tracks': {'keep_best': 'keep the best copy, set the others aside',
                                'keep_best:confirmed': 'the same, once a person said they are one recording',
                                'file-<file id>': 'keep this copy'},
    'native_duplicate_releases': {'merge-<album id>': 'keep this album and merge the others into it'},
    'artist_merge_doubt': {'keep:<artist id>': 'merge into this artist'},
    'genre_enrichment': {'genre:<name>': 'add this one of the genres it could mean', 'keep': 'change nothing'},
    'comma_artist_split': {'keep_whole': 'the whole name is one artist',
                           'split:<name>; <name>': 'split it like this'},
    'missing_cover_art': {'album': "the album's cover (the default)", 'artist': "the artist's picture",
                          'both': 'both'},
    'library_retag': {'use_file_tags': 'the file is right: take its tags into SoulSync'},
    'path_mismatch': {'cross_library': 'move it although it goes to another library folder'},
}


# the destructive types that can be fixed with every music file left on disk:
# by which answers, or by all of them (None)
KEEPS_THE_FILE: Dict[str, Optional[frozenset]] = {
    'dead_file': None,                    # there is none any more
    'library_unreachable': None,
    'empty_folder': None,
    'native_duplicate_releases': None,    # albums merge in the library, the files stay
    'orphan_file': frozenset({'staging', 'index'}),
    'acoustid_mismatch': frozenset({'retag', 'relocate'}),
    'quality_upgrade': frozenset({''}),
}


def takes_a_file(finding_type: str, answer: Optional[str] = None) -> bool:
    """whether this fix can remove a music file, answered like this. a
    destructive type nobody listed does"""
    if finding_type == 'missing_lossy_copy':
        return True    # when the quality profile says to delete the original
    if music_nature(finding_type) != DESTRUCTIVE:
        return False
    if finding_type not in KEEPS_THE_FILE:
        return True
    answers = KEEPS_THE_FILE[finding_type]
    return answers is not None and str(answer or '').partition(':')[0] not in answers


def music_nature(finding_type: str) -> str:
    """the nature of a music type. one nobody classified is a decision: a new
    handler fixes nothing by itself until someone says what it does"""
    return MUSIC_FIX_NATURE.get(finding_type, DECISION)


def nature_flags(nature: Optional[str]) -> Dict[str, bool]:
    """the flags the catalog sends, the same names video sends"""
    return {
        'destructive': nature == DESTRUCTIVE,
        'acquires': nature == ACQUIRES,
        'moves_files': nature == FILES,
        'writes_tags': nature == TAGS,
        'needs_decision': nature == DECISION,
    }


def is_safe_flags(fixable: bool, flags: Mapping[str, Any]) -> bool:
    """safe = approving only writes data or tags: nothing on disk moves,
    nothing is deleted, nothing is downloaded and nobody's decision is
    guessed. the Tools page's isSafeType is this same rule over the same
    flags (webui/src/routes/tools/fix-kinds-parity.json holds both to it)."""
    return bool(fixable) and not any(
        flags.get(key) for key in ('destructive', 'acquires', 'moves_files', 'needs_decision'))


def can_switch(finding_type: str) -> bool:
    """whether a person may switch this type's "Fix automatically" """
    return music_nature(finding_type) in SWITCHABLE or finding_type in OPT_IN_DECISIONS


def clean_auto_fix_choices(saved: Any) -> Dict[str, bool]:
    """what is kept of a saved switch map: booleans for types a person may
    switch, never a decision or destructive type whatever the map says"""
    if not isinstance(saved, Mapping):
        return {}
    return {str(t): bool(on) for t, on in saved.items()
            if isinstance(on, bool) and can_switch(str(t))}


def _own_switch(finding_type: str, choices: Mapping[str, bool]) -> bool:
    if not can_switch(finding_type):
        return False
    if finding_type in choices:
        return bool(choices[finding_type])
    return music_nature(finding_type) in ON_BY_DEFAULT


def auto_fix_on(finding_type: str, choices: Mapping[str, bool]) -> bool:
    """whether this type fixes itself: the person's switch when they set one
    and may, else its default. never both of two opposite directions: an
    opt-in direction a person switched on wins over its opposite's default"""
    if not _own_switch(finding_type, choices):
        return False
    other = OPPOSITE_DIRECTIONS.get(finding_type)
    if other and _own_switch(other, choices):
        # both on: the one a person opted into wins (switching one on turns
        # the other off, so only a map edited by hand gets here)
        return finding_type in OPT_IN_DECISIONS
    return True


def load_auto_fix_choices(config_manager: Any) -> Dict[str, bool]:
    if config_manager is None:
        return {}
    try:
        return clean_auto_fix_choices(config_manager.get(AUTO_FIX_CONFIG_KEY, {}))
    except Exception:  # noqa: BLE001 - unreadable config falls back to the defaults
        return {}
