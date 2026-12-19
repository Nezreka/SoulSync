"""#2678: a playlist row without a provider id carries a ``file:`` id, a hash
of artist|title|album. a manual match saved from a row with another album
(or none) had another hash, so it never applied: the playlist kept the cover
version however often the user corrected it. the same artist and title apply
it, when that's unambiguous."""

from __future__ import annotations

from core.playlists.source_refs import stable_source_track_id
from core.sync.match_overrides import build_bulk_override_lookup


class _Db:
    def __init__(self, matches):
        self.matches = matches

    def read_sync_match_cache_bulk(self, ids, server_source):
        return {}

    def find_manual_library_matches_bulk(self, profile_id, ids, server_source):
        return {}

    def find_manual_library_matches_by_names(self, profile_id, artist, title, server_source=""):
        return [m for m in self.matches
                if m["source_title"].lower() == title.lower() and m["source_artist"].lower() == artist.lower()]

    def server_track_id(self, track_id, *a):
        return {"44632": "18260", "41244": "17199"}.get(str(track_id))


ROW = {"track_name": "December Will Be Magic Again", "artist_name": "Kate Bush", "album_name": "The Other Sides"}


def _lookup(matches):
    row = dict(ROW)
    row["source_track_id"] = stable_source_track_id(row)
    assert row["source_track_id"].startswith("file:")
    look = build_bulk_override_lookup(_Db(matches), 1, "plex", {"18260", "17199"}, [row])
    return look(row["source_track_id"])


def _match(lib_id, album=""):
    return {"source_title": "December Will Be Magic Again", "source_artist": "Kate Bush",
            "source_album": album, "library_track_id": lib_id, "library_track_id_kind": "lib2",
            "source_track_id": "file:other"}


def test_a_match_saved_under_another_album_applies():
    assert _lookup([_match(44632, album="")]) == "18260"


def test_two_matches_for_one_track_still_apply():
    assert _lookup([_match(44632, album=""), _match(44632, album="Greatest Hits")]) == "18260"


def test_different_tracks_are_ambiguous_unless_the_album_decides():
    assert _lookup([_match(44632, album="Live"), _match(41244, album="Greatest Hits")]) is None
    assert _lookup([_match(44632, album="The Other Sides"), _match(41244, album="Greatest Hits")]) == "18260"


def test_nothing_saved_is_nothing():
    assert _lookup([]) is None
