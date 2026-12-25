"""#2982: a file musicbrainz has no type for got none at all, though its source
said "Single" and the library shows that. and an "album" alone isn't the source's
word: that's what a song's answer calls every release."""

from __future__ import annotations

from types import SimpleNamespace

import mutagen
import pytest

from core.metadata import source as S
from core.metadata import tagfields
from core.metadata.common import get_mutagen_symbols
from core.metadata.musicbrainz_tags import tag_field
from tests.tagging._harness import CONTAINERS, make_audio

RELEASE = "477615525"       # 5УТРА, Прыгнула в Бумер: a single, one song


class _Client:
    """deezer or itunes, asked about the release itself"""

    def __init__(self, word, raw=True):
        self.word, self.raw, self.asked = word, raw, 0

    def get_album(self, album_id, include_tracks=True):
        assert album_id == RELEASE and include_tracks is False, "its type needs no list of songs"
        self.asked += 1
        if isinstance(self.word, Exception):
            raise self.word
        return self.word and {"album_type": self.word, "total_tracks": 1,
                              "_raw_data": {"record_type": self.word} if self.raw else {"title": "x"}}


@pytest.fixture
def ask(monkeypatch):
    def run(said, count, source="deezer", own=None, raw=True, release=RELEASE, locked=False, **context):
        client = _Client(own, raw)
        monkeypatch.setattr("core.metadata.registry.get_client_for_source", lambda name: client if name == source else None)
        album = {"album_type": said, "total_tracks": count, "album_type_locked": locked}
        kind = S.source_release_type({"album": album, **context}, {"source": source, "source_album_id": release})
        return kind, client.asked
    return run


@pytest.mark.parametrize("said,count,source,own,kind,asked", [
    ("album", 1, "deezer", "single", "single", 1),
    ("album", 4, "deezer", "ep", "ep", 1),
    ("album", 1, "deezer", "album", "album", 1),        # the title song of an album, asked for alone
    ("", 0, "itunes", "single", "single", 1),
    ("album", 1, "deezer", None, "", 1),                # it doesn't answer: one track is no word on it
    ("album", 7, "deezer", None, "album", 1),           # that many are an album on every service
    ("single", 1, "deezer", "album", "single", 0),      # the download asked already
    ("EP", 9, "deezer", None, "ep", 0),
    ("compilation", 40, "deezer", None, "compilation", 0),
    ("single", 5, "qobuz", None, "single", 0),
    ("single", 5, "spotify", None, "ep", 0),            # it has no ep
    ("single", 2, "spotify", None, "single", 0),
    ("album", 6, "spotify", "single", "", 0),
    ("album", 7, "spotify", None, "album", 0),
    ("live", 12, "qobuz", None, "", 0),
])
def test_what_the_source_says(ask, said, count, source, own, kind, asked):
    assert ask(said, count, source, own) == (kind, asked)


def test_a_guess_is_never_written(ask):
    for placeholder in ("", None, "explicit_album", "wishlist_album"):
        assert ask("single", 1, own="single", release=placeholder) == ("", 0), "whose release?"
    # another song's album is in the context (#1567)
    assert ask("single", 1, own="single", _batch_album_distrusted=True) == ("", 0)
    # deezer is down and only a search result of the album is kept: that has no type
    assert ask("album", 1, own="album", raw=False) == ("", 1)


def test_the_section_it_was_picked_from_is_its_type(ask):
    assert ask("ep", 1, "spotify", locked=True, release="") == ("ep", 0)
    assert ask("album", 1, own="single", locked=True) == ("album", 0)


@pytest.fixture
def tag(tmp_path, monkeypatch):
    """a deezer song tagged for real, musicbrainz answering ``found``"""
    def run(container="flac", found=None, own="single", **settings):
        path = make_audio(tmp_path, container)
        monkeypatch.setattr(S, "get_config_manager", lambda: SimpleNamespace(
            get=lambda key, default=None: settings.get(key.replace(".", "_"), default)))
        monkeypatch.setattr(S, "get_database", lambda: None)
        monkeypatch.setattr(S, "_process_metasync_depot_source", lambda *a, **k: None)
        run.client = _Client(own)
        monkeypatch.setattr("core.metadata.registry.get_client_for_source", lambda name: run.client)

        def enrich(name, pp, *a, **k):
            if name == "musicbrainz" and found:
                pp["id_tags"]["RELEASETYPE"] = found
        monkeypatch.setattr(S, "_process_source_enrichment", enrich)
        audio = mutagen.File(str(path))
        if audio.tags is None:
            audio.add_tags()
        S.embed_source_ids(audio, {"title": "Прыгнула в Бумер", "artist": "5УТРА", "source": "deezer",
                                   "source_track_id": "2419103785", "source_album_id": RELEASE},
                           {"album": {"id": RELEASE, "album_type": "album", "total_tracks": 1}})
        audio.save()
        again = mutagen.File(str(path))
        return [tagfields.read_at(again, get_mutagen_symbols(), tag_field(name)) for name in ("RELEASETYPE", "DEEZER_TRACK_ID")]
    return run


@pytest.mark.parametrize("container", sorted(CONTAINERS))
def test_the_file_has_its_type(tag, container):
    assert tag(container) == [["single"], ["2419103785"]]


def test_musicbrainz_knows_better(tag):
    assert tag(found=["album", "live"])[0] == ["album", "live"] and not tag.client.asked


@pytest.mark.parametrize("switch", ["musicbrainz_embed_tags", "musicbrainz_tags_release_type"])
def test_a_tag_that_is_switched_off_stays_off(tag, switch):
    kind, track = tag(**{switch: False})
    assert not kind and track and not tag.client.asked


def test_a_source_that_fails_costs_no_other_tag(tag):
    kind, track = tag(own=RuntimeError("down"))
    assert not kind and track
