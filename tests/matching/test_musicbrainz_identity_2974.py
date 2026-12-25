"""#2974: a MusicBrainz search always answers, and its best hit is called 100
whoever it is. "Lucky White" became Barry White, "Dazmiere Jones" George Jones:
one library of 65,000 artists held 2,500 ids of somebody else, and their other
names with them."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.library2 import musicbrainz_identity as I
from core.library2.artist_id_names import names_agree
from core.musicbrainz_service import MusicBrainzService

WHITE = {"id": "mb-white", "name": "Barry White", "sort-name": "White, Barry", "score": 100,
         "aliases": [{"name": "Barrence Carter", "type": "Legal name"}, {"name": "White", "type": "Search hint"}]}
DAVIS = {"id": "mb-davis", "name": "Miles Davis", "score": 100,
         "aliases": [{"name": "Davis", "locale": "en"}, {"name": "Miles Dewey Davis III", "type": "Legal name"}]}
TEKASHI = {"id": "mb-69", "name": "Tekashi 6ix9ine", "score": 100,
           "aliases": [{"name": "6ix9ine", "type": "Artist name"}, {"name": "Daniel Hernandez", "type": "Legal name"}]}
GIZZARD = {"id": "mb-gizz", "name": "King Gizzard & the Lizard Wizard", "score": 100,
           "aliases": [{"name": "King Gizzard", "type": "Search hint"}]}


# --- whose record it is ------------------------------------------------------

@pytest.mark.parametrize("ours, record, answer", [
    ("Barry White", WHITE, I.NAME),
    ("Lucky White", WHITE, I.STRANGER),
    ("Dazmiere Jones", {"name": "George Jones"}, I.STRANGER),
    ("Kanye West", {"name": "Kanye West Tribute Band"}, I.STRANGER),
    # spelling aside
    ("Booker T. & the M.G.'s", {"name": "Booker T. & the MG’s"}, I.NAME),
    ("Equinox", {"name": "Equinøx"}, I.NAME),
    ("Alan Menken", {"name": "Алан Менкен"}, I.NAME),
    # another name of theirs, sorted or not
    ("Kandi Burruss", {"name": "Kandi", "aliases": [{"name": "Kandi Burruss"}]}, I.LISTED),
    ("Sawano Hiroyuki", {"name": "澤野弘之", "aliases": [{"name": "Hiroyuki Sawano", "sort-name": "Sawano, Hiroyuki"}]}, I.LISTED),
    ("Dmitri Shostakovich", {"name": "Schostakowitsch", "sort-name": "Shostakovich, Dmitri"}, I.LISTED),
    # one word of the name is a search help, unless they perform under it
    ("Davis", DAVIS, I.CLOSE),
    ("White", WHITE, I.CLOSE),
    ("6ix9ine", TEKASHI, I.LISTED),
    ("King Gizzard", GIZZARD, I.LISTED),
    # one of each is right in a real library, so the names can't tell
    ("Infraction Music", {"name": "Infraction"}, I.CLOSE),
    ("Brenda Mayer", {"name": "Brendan Mayer"}, I.CLOSE),
    ("El", {"name": "El-P"}, I.CLOSE),
    ("", WHITE, I.STRANGER),
    ("Lucky White", None, I.STRANGER),
])
def test_whose_record_it_is(ours, record, answer):
    assert I.record_answers(ours, record) == answer


def test_an_article_is_a_word_of_its_own():
    assert not names_agree("G", "A.G.") and not names_agree("Ha", "A-ha")
    assert names_agree("Perfect Circle", "A Perfect Circle") and names_agree("Beatles", "The Beatles")
    assert names_agree("ADA", "A D A")


def test_a_record_in_another_script_says_neither_yes_nor_no():
    assert I.nothing_to_read("Sawano Hiroyuki", "澤野弘之", ["サワノヒロユキ"])
    assert not I.nothing_to_read("Sawano Hiroyuki", "澤野弘之", ["Hikaru Utada"])
    assert I.nothing_to_read("Dmitry Yablonsky", "Дмитрий Яблонский")
    assert not I.nothing_to_read("Lucky White", "Barry White")
    assert I.may_be("Sawano Hiroyuki", "澤野弘之") and not I.may_be("Lucky White", "Barry White")


def test_every_second_artist_has_a_greatest_hits():
    assert I.proving_titles(["Greatest Hits", "The Best Of", "", None, "Rapture"]) == ["Rapture"]


# --- the search --------------------------------------------------------------

@pytest.fixture
def mb():
    """the real service, MusicBrainz and its cache standing in.
    ``answers``: {strict: hits}, ``catalogue``: {id: titles or None (no answer)}"""
    service = MusicBrainzService.__new__(MusicBrainzService)
    service.mb_client = MagicMock()
    stub = SimpleNamespace(service=service, answers={True: [], False: []}, catalogue={}, cache={}, asked=[])

    def search(name, limit=5, strict=True, **_kw):
        stub.asked.append(strict)
        return list(stub.answers[strict])

    def save(kind, name, artist, mbid, metadata, confidence):
        stub.cache[kind, name] = {"musicbrainz_id": mbid, "metadata": metadata, "confidence": confidence}
    service.mb_client.search_artist.side_effect = search
    service._check_cache = lambda kind, name, artist=None: stub.cache.get((kind, name))
    service._save_to_cache = save
    service._candidate_release_titles = lambda mbid: stub.catalogue.get(mbid) or []
    service.get_artist_aliases = MagicMock(return_value=[])
    service.db = MagicMock()
    return stub


def _match(mb, name, titles=()):
    return (mb.service.match_artist(name, owned_titles=list(titles)) or {}).get("mbid")


def test_the_best_hit_is_not_the_artist_unless_it_answers_to_the_name(mb):
    mb.answers = {True: [], False: [WHITE]}
    mb.catalogue = {"mb-white": ["Can't Get Enough"]}
    assert _match(mb, "Lucky White", ["Can't Get Enough"]) is None
    assert mb.cache["artist", "Lucky White"]["musicbrainz_id"] is None


def test_a_name_the_record_lists_is_enough(mb):
    mb.answers[True] = [TEKASHI]
    assert _match(mb, "6ix9ine") == "mb-69"


def test_a_near_miss_needs_one_of_his_albums(mb):
    mb.answers[True] = [{"id": "mb-inf", "name": "Infraction", "score": 100}]
    mb.catalogue = {"mb-inf": ["Vlog Music", "Greatest Hits"]}
    assert _match(mb, "Infraction Music") is None
    # refused for want of an album: the first one he gets asks again
    assert _match(mb, "Infraction Music", ["Greatest Hits"]) is None
    assert _match(mb, "Infraction Music", ["Vlog Music"]) == "mb-inf"
    # and the match stands without the name to back it
    asked = len(mb.asked)
    assert _match(mb, "Infraction Music", ["Vlog Music"]) == "mb-inf"
    assert len(mb.asked) == asked


def test_a_refusal_with_albums_to_go_by_stands(mb):
    mb.answers[True] = [{"id": "mb-brendan", "name": "Brendan Mayer", "score": 100}]
    mb.catalogue = {"mb-brendan": ["Something Else"]}
    assert _match(mb, "Brenda Mayer", ["Her Album"]) is None
    asked = len(mb.asked)
    assert _match(mb, "Brenda Mayer", ["Her Album"]) is None
    assert len(mb.asked) == asked


def test_a_catalogue_that_did_not_come_is_no_refusal(mb):
    mb.answers[True] = [{"id": "mb-inf", "name": "Infraction", "score": 100}]
    assert _match(mb, "Infraction Music", ["Vlog Music"]) is None
    assert ("artist", "Infraction Music") not in mb.cache


def test_the_loose_search_is_asked_when_the_strict_one_brings_somebody_else(mb):
    mb.answers = {True: [{"id": "mb-singer", "name": "忌野清志郎 With Booker T. & the MG’s", "score": 100}],
                  False: [{"id": "mb-mgs", "name": "Booker T. & the MG’s", "score": 98}]}
    assert _match(mb, "Booker T. & the M.G.'s") == "mb-mgs"
    assert mb.asked == [True, False]


def test_somebody_of_that_name_ends_the_search(mb):
    mb.answers = {True: [WHITE], False: [DAVIS]}
    assert _match(mb, "Barry White") == "mb-white"
    assert mb.asked == [True]


def test_two_who_list_the_name_are_told_apart_by_an_album_or_not_at_all(mb):
    listing = [{"id": "mb-one", "name": "One", "score": 100, "aliases": [{"name": "The Alias"}]},
               {"id": "mb-two", "name": "Two", "score": 98, "aliases": [{"name": "The Alias"}]}]
    mb.answers[True] = listing
    mb.catalogue = {"mb-one": ["First"], "mb-two": ["Second"]}
    assert _match(mb, "The Alias") is None
    mb.cache.clear()
    assert _match(mb, "The Alias", ["Second"]) == "mb-two"


def test_a_stranger_kept_from_before_is_looked_up_again(mb):
    mb.cache["artist", "Lucky White"] = {"musicbrainz_id": "mb-white", "metadata": WHITE, "confidence": 72}
    mb.answers[True] = [{"id": "mb-lucky", "name": "Lucky White", "score": 100}]
    assert _match(mb, "Lucky White") == "mb-lucky"


def test_a_right_one_kept_from_before_is_not(mb):
    mb.cache["artist", "6ix9ine"] = {"musicbrainz_id": "mb-69", "metadata": TEKASHI, "confidence": 100}
    assert _match(mb, "6ix9ine") == "mb-69"
    assert mb.asked == []


# --- the other names ---------------------------------------------------------

def _record(service, hit):
    service.mb_client.get_artist.return_value = {"name": hit["name"], "aliases": hit.get("aliases")}


def test_other_names_are_never_a_strangers(mb):
    mb.answers = {True: [], False: [WHITE]}
    _record(mb.service, WHITE)
    assert mb.service.lookup_artist_aliases("Lucky White") == []
    assert mb.service.lookup_artist_aliases("Barry White")[0] == "Barry White"


def test_a_list_kept_from_before_is_held_to_the_name(mb):
    mb.cache["artist_aliases", "Lucky White"] = {
        "musicbrainz_id": "mb-white", "confidence": 90,
        "metadata": {"aliases": ["Barry White", "White, Barry"], "resolved": True}}
    assert mb.service.lookup_artist_aliases("Lucky White") == []


def test_a_name_in_another_script_still_brings_its_list(mb):
    # the hit lists nothing we could read. the whole record does, a project's name
    mb.answers = {True: [], False: [{"id": "mb-sawano", "name": "澤野弘之", "score": 100}]}
    _record(mb.service, {"name": "澤野弘之", "aliases": [{"name": "nZk"}]})
    assert mb.service.lookup_artist_aliases("Sawano Hiroyuki") == ["澤野弘之", "nZk"]
    mb.asked.clear()
    assert mb.service.lookup_artist_aliases("Sawano Hiroyuki") == ["澤野弘之", "nZk"]
    assert mb.asked == []       # looked at once
