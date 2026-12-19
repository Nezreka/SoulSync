"""a spaced title's album and the legacy fallbacks are collapsed too (#2758;
#2352 covered the engine's title queries only)."""

from types import SimpleNamespace

from core.downloads.search_queries import automatic_search_queries
from core.matching_engine import MusicMatchingEngine

SPACED = "モ　ミ　ア　ゲ　ヲ　シ　ャ　カ　ア　ゲ　ヲ"


def _track(name, album, artist="nunu"):
    return SimpleNamespace(id="t1", name=name, artists=[artist], album=album, duration_ms=180_000,
                           track_number=1, disc_number=1, popularity=0, isrc=None)


def test_no_query_keeps_the_spaced_title_or_album():
    queries = automatic_search_queries(MusicMatchingEngine(), _track(SPACED + " feat. ずんだもん", SPACED))
    assert any("モミアゲヲシャカアゲヲ" in q for q in queries)
    assert not any("モ　ミ" in q or "モ ミ" in q for q in queries)


def test_an_ordinary_title_keeps_its_queries():
    assert automatic_search_queries(MusicMatchingEngine(), _track("Telepathic", "Vessels", artist="STARSET")) == [
        "starset vessels telepathic", "starset telepathic", "Telepathic STARSET"]
    assert automatic_search_queries(MusicMatchingEngine(), _track("Gurenge (TV Size)", "Gurenge", artist="LiSA")) == [
        "lisa gurenge gurenge tv size", "lisa gurenge tv size", "gurenge tv size", "lisa gurenge",
        "Gurenge (TV Size) LiSA", "Gurenge (TV Size)"]
