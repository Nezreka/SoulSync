"""Tests for #2352: spaced Japanese titles, fullwidth Latin NFKC folding, and dropping spaced query variants."""

from types import SimpleNamespace

from core.matching_engine import MusicMatchingEngine


def _track(name: str, artist: str, duration_ms: int = 180_000):
    return SimpleNamespace(
        id="t1",
        name=name,
        artists=[artist],
        album="",
        duration_ms=duration_ms,
        track_number=1,
        disc_number=1,
        popularity=0,
        isrc=None,
    )


def _slskd(filename: str, duration: int = 180_000):
    return SimpleNamespace(
        filename=filename,
        size=30_000_000,
        bitrate=900,
        duration=duration,
        username="peer1",
        quality="flac",
        title_score=0.0,
    )


def test_normalize_folds_fullwidth_latin_to_ascii():
    engine = MusicMatchingEngine()
    assert engine.normalize_string("ｎｕｎｕ") == "nunu"
    assert engine.normalize_string("Ｎｕｎｕ モミアゲ") == "nunu モミアゲ"


def test_spaced_japanese_title_passes_title_and_artist_gates():
    engine = MusicMatchingEngine()
    sp = _track("モ　ミ　ア　ゲ　ヲ　シ　ャ　カ　ア　ゲ　ヲ feat. ずんだもん", "nunu")
    cand = _slskd(r"Music\ｎｕｎｕ\モミアゲヲシャカアゲヲ\01 モミアゲヲシャカアゲヲ.flac")
    conf = engine.calculate_slskd_match_confidence(sp, cand)
    assert conf >= 0.75, f"expected strong match, got {conf}"
    assert cand.title_score >= 0.50


def test_generate_download_queries_drops_spaced_variant_when_collapsed():
    engine = MusicMatchingEngine()
    sp = _track("モ　ミ　ア　ゲ　ヲ　シ　ャ　カ　ア　ゲ　ヲ feat. ずんだもん", "nunu")
    queries = engine.generate_download_queries(sp)
    assert any("モミアゲヲシャカアゲヲ" in q for q in queries)
    assert not any("モ　ミ　ア　ゲ" in q for q in queries)
    assert not any("モ ミ ア ゲ" in q for q in queries)
