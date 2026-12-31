"""Who may replace what a song or release IS.

Anybody may fill an empty title, length or date. Replacing one is a decision,
and the modules that take it are listed here with the reason. A new one belongs
in the refresh (``native_enrich._apply_descriptive_metadata``), which asks the
rules: is it the recording on disk, whose field is it, was it taken back?

The history (``field_history``) is written by triggers in the database, so it
has every change whatever this list says.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FACTS = ("title", "name", "duration", "year", "release_date", "album_type")

MAY_REPLACE = {
    "core/library2/native_enrich.py": "the refresh and its rules",
    "core/library2/field_history.py": "the rollback",
    "core/library2/integrity.py": "the heal of what another recording left",
    "core/library2/title_heals.py": "a version the file names, on record and undoable (#2549)",
    "core/library2/media_server_sync.py": "an import's spelling, never another version",
    "core/library2/importer.py": "the one-time move of the 3.6 library",
    "core/library2/release_split.py": "two releases taken apart by their files' tags",
    "core/library2/release_kind.py": "the kind a source confirms (#2170)",
    "core/library2/legacy_columns.py": "a column's old spelling",
    "core/library2/schema.py": "a migration",
    "core/library/missing_track_import.py": "the row of a file it has just moved in",
    "core/library2/announced.py": "a release that isn't out yet was put off to a later day (#3114)",
    "core/library2/download_catalogue.py": "the day of a date whose year it has",
    "core/library_reorganize.py": "the kind the approved plan filed the album under",
    "core/repair_worker.py": "the kind an approved finding is about",
    "database/music_database.py": "a wrong song's length is forgotten (#2865)",
}


def _statements(source: str):
    """(table, SET part, WHERE part) of every UPDATE of a catalogue row"""
    source = re.sub(r'"\s*\n\s*f?"', "", source)   # "..." "..." is one string
    for match in re.finditer(r"UPDATE\s+(lib2_(?:tracks|albums|artists)|\{table\})\s+SET\s", source):
        rest = re.split(r'"""|"[,)]|"\s*\n', source[match.end():match.end() + 3000], maxsplit=1)[0]
        assigned, _, where = rest.partition("WHERE")
        yield match.group(1), assigned, where


def _replaces(assigned: str, where: str, fact: str) -> bool:
    found = re.search(rf"(?<![\w.]){fact}\s*=\s*(.*)", assigned, re.S)
    if not found:
        return False
    value = found.group(1)
    fills = re.match(rf"(COALESCE|CASE WHEN COALESCE)\(\s*(NULLIF\()?\s*{fact}\b", value)
    only_empty = re.search(rf"\b{fact}\s+IS\s+NULL|COALESCE\({fact},\s*('')?0?\)\s*=", where)
    return not fills and not only_empty


def _who_replaces() -> dict:
    found: dict = {}
    for folder in ("core", "api", "database", "services"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if "lib2_" not in source:
                continue
            facts = {fact for _table, assigned, where in _statements(source) for fact in FACTS
                     if _replaces(assigned, where, fact)}
            if facts:
                found[path.relative_to(ROOT).as_posix()] = sorted(facts)
    return found


def test_nobody_new_replaces_what_a_song_is():
    new = {module: facts for module, facts in _who_replaces().items() if module not in MAY_REPLACE}
    assert not new, (f"{new}: fill the empty value only, or hand it to the refresh. If this module really has to "
                     "decide, say why in MAY_REPLACE")


def test_the_list_is_kept_short():
    """a module that stopped replacing leaves the list"""
    # their statements name the column in a variable
    unseen = {"core/library2/native_enrich.py", "core/library2/field_history.py", "core/library2/integrity.py"}
    assert set(MAY_REPLACE) - unseen - set(_who_replaces()) == set()


def test_the_reading_tells_a_fill_from_a_replacement():
    source = '''
        c.execute("UPDATE lib2_tracks SET title=?, duration=COALESCE(duration, ?) WHERE id=?", x)
        c.execute("UPDATE lib2_albums SET year=COALESCE(?, year),"
                  " release_date=COALESCE(NULLIF(release_date, ''), ?) WHERE id=?", x)
        c.execute("UPDATE lib2_tracks SET duration=? WHERE id=? AND (duration IS NULL OR duration <= 0)", x)
    '''
    said = [sorted(f for f in FACTS if _replaces(assigned, where, f)) for _t, assigned, where in _statements(source)]
    assert said == [["title"], ["year"], []]
