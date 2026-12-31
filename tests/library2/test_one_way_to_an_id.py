"""Nobody decides on their own what a source's match is.

The rules are in docs/library-v2-data-flow.md, "Is this really it?". A wrong id
spreads: it brings a stranger's title, cover and discography with every
refresh. Four workers once let each matched song write its artist's id, and
five took any album or song with the right name. These tests fail when a new
place does something like that again.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOC = "docs/library-v2-data-flow.md"
KERNELS = ("core/matching/recording_length.py", "core/library2/whose.py", "core/library2/whose_artist.py",
           "core/library2/artist_page_search.py", "core/library2/ours.py", "core/library2/hand_back.py",
           "core/library2/integrity.py", "core/library2/worker_support.py")

#: worker -> why it does not ask, for artists or for albums and songs
ON_THEIR_OWN = {
    ("artist", "core/amazon_worker.py"): "Amazon has no artist pages, its id is the name",
    ("artist", "core/lastfm_worker.py"): "a Last.fm page is a name, its url is the id",
    ("artist", "core/bandcamp_worker.py"): "does albums and songs only",
    ("release", "core/lastfm_worker.py"): "a Last.fm page is a name, its url is the id",
    ("release", "core/musicbrainz_worker.py"): "core/musicbrainz_service asks, with the isrc and the length",
}

#: who writes an artist's provider id, and what tells them it is theirs
WRITES_AN_ARTISTS_ID = {
    "core/library2/worker_support.py": "the artist step of the workers, after settle",
    "core/library2/native_enrich.py": "the Enrich button, after settle",
    "core/library2/match_status.py": "a person chose it, or it is taken off",
    "core/library2/hand_back.py": "takes it off",
    "core/library2/artist_identity_repair.py": "takes it off",
    "core/library2/artist_id_names.py": "takes it off, or moves it to the artist it names",
    "core/library2/various_artists_guard.py": "takes it off",
    "core/library2/artist_merges.py": "undoes a merge",
    "core/library2/dedup_repair.py": "two rows of one artist become one",
    "core/library2/importer.py": "fills an empty one with what came with the song",
    "core/library2/autolink.py": "fills an empty one with what came with the download",
    "core/library2/schema.py": "a migration",
    "core/maintenance/dedupe_source_ids.py": "takes it off",
}
_SETS_AN_ID = re.compile(
    r"UPDATE lib2_artists SET[^;]{0,400}?\b(?:spotify_id|musicbrainz_id|external_ids)\s*=(?!=)"
    r"|set_library_v2_match\(\s*conn,\s*[\"']artist[\"']"
    r"|\.\_update_artist\(", re.S)


def _source(path: Path) -> str:
    return re.sub(r'"\s*\n\s*f?"', "", path.read_text(encoding="utf-8"))   # "..." "..." is one string


def _workers():
    for path in sorted((ROOT / "core").glob("*_worker.py")):
        source = path.read_text(encoding="utf-8")
        if "_mark_status(" in source and re.search(r"def _update_\w+\(|def _write\(", source):
            yield path.relative_to(ROOT).as_posix(), source


def test_every_worker_asks_for_its_artists_and_its_songs():
    alone = set()
    for name, source in _workers():
        if "match_artist(" not in source:
            alone.add(("artist", name))
        if not re.search(r"\bOurs\b", source):
            alone.add(("release", name))
    assert len(list(_workers())) >= 12
    assert alone == set(ON_THEIR_OWN), (
        f"{sorted(alone ^ set(ON_THEIR_OWN))}: artists through worker_support.match_artist, albums and songs "
        f"through core/library2/ours. {DOC}, \"Is this really it?\"")


def test_what_goes_into_a_file_is_asked_for_the_same_way():
    """the tags of a download: an isrc or a MusicBrainz id of another recording
    in the file is what everybody goes by afterwards"""
    source = (ROOT / "core/metadata/source.py").read_text(encoding="utf-8")
    steps = {name: body for name, body in re.findall(r"^def _process_(\w+)_source\((.*?)(?=^def |\Z)", source, re.S | re.M)}
    alone = {name for name, body in steps.items() if "_own_song(" not in body}
    asked_elsewhere = {
        "musicbrainz": "core/musicbrainz_service asks, with the isrc and the length",
        "lastfm": "a name is all Last.fm has, and only its tags are taken",
        "beatport": "looks up the file's isrc and nothing without one",
        "metasync_depot": "promotion_verdict, which wants an independent key"}
    assert len(steps) >= 12 and alone == set(asked_elsewhere), (
        f"{sorted(alone ^ set(asked_elsewhere))}: through _own_song. {DOC}, \"Is this really it?\"")
    assert source.count("_names_match(") == 2, "a name is compared inside _own_song and nowhere else"


#: who searches MusicBrainz' recordings itself, and why that gives no song its id
SEARCHES_RECORDINGS = {
    "core/musicbrainz_client.py": "sends the request",
    "core/musicbrainz_service.py": "decides (match_recording), for musicbrainz_worker.match_song",
    "core/musicbrainz_search.py": "MusicBrainz as a source: a list somebody or the source's caller picks from",
    "core/library/service_search.py": "the list a person picks a match from",
    "core/library2/original_dates.py": "reads a year out of all of them",
    "core/exports/export_sources.py": "the file's own isrc, for a playlist written to ListenBrainz",
}


def test_nobody_else_takes_a_recording_from_a_search():
    """the Metadata Gap Filler took the first hit: other artists' songs, live
    takes and the short cuts of DJ mixes"""
    searching = {path.relative_to(ROOT).as_posix() for folder in ("core", "api", "services")
                 for path in (ROOT / folder).rglob("*.py")
                 if re.search(r"\.(?:search_recording\w*|lookup_recordings_by_isrc)\(", path.read_text(encoding="utf-8"))}
    assert searching == set(SEARCHES_RECORDINGS), (
        f"{sorted(searching ^ set(SEARCHES_RECORDINGS))}: a song's recording id is musicbrainz_worker.match_song's "
        f"to say. {DOC}, \"Is this really it?\"")


def test_nobody_else_writes_an_artists_id():
    writers = {path.relative_to(ROOT).as_posix() for folder in ("core", "api", "services")
               for path in (ROOT / folder).rglob("*.py")
               if "video" not in path.parts and _SETS_AN_ID.search(_source(path))}
    named = {name for kind, name in ON_THEIR_OWN if kind == "artist"}
    assert writers <= set(WRITES_AN_ARTISTS_ID) | named, (
        f"{sorted(writers - set(WRITES_AN_ARTISTS_ID) - named)}: which page is an artist's is "
        f"artist_page_search.settle's to say. {DOC}, \"Is this really it?\"")


@pytest.mark.parametrize("path", KERNELS)
def test_a_kernel_says_where_its_rule_is_written_down(path):
    assert f'{DOC}, "Is this really it?"' in (ROOT / path).read_text(encoding="utf-8")


def test_the_code_points_to_sections_that_exist():
    headings = {re.sub(r"^#+ ", "", line) for line in (ROOT / DOC).read_text(encoding="utf-8").splitlines()
                if line.startswith("#")}
    named = {(path.relative_to(ROOT).as_posix(), section) for path in (ROOT / "core").rglob("*.py")
             for section in re.findall(r'library-v2-data-flow\.md, "([^"]+)"', path.read_text(encoding="utf-8"))}
    assert named and not {(path, section) for path, section in named
                          if not any(heading.startswith(section) for heading in headings)}
