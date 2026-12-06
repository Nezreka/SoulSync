"""Regression tests for unowned YouTube candidate matching and miss caching (#2458)."""
from __future__ import annotations

from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase


def test_english_version_is_skipped_unless_title_asks_for_it_2458():
    pick = OTF._best_candidate
    nox = [
        {"id": "j-59Nzsl_6Q", "title": "MYTH & ROID「NOX LUX」(English Version) MV / Ending Theme", "channel": None, "duration": 276},
        {"id": "KVyDrlC09nk", "title": "NOX LUX（English Version）", "channel": None, "duration": 273},
        {"id": "bVUEuXOjeDc", "title": "MYTH & ROID「NOX LUX」MV（TVアニメ）", "channel": None, "duration": 276},
    ]
    picked = pick(nox, "NOX LUX", "MYTH & ROID, Re:ZERO Music", 273000)
    assert picked is not None and picked["id"] == "bVUEuXOjeDc"

    asked = [{"id": "eng1", "title": "Song (English Version)", "channel": "Artist", "duration": 200}]
    assert pick(asked, "Song (English Version)", "Artist", 200000) is asked[0]

    whole_word = [{"id": "eng2", "title": "Englishman in New York", "channel": "Sting", "duration": 265}]
    assert pick(whole_word, "Englishman in New York", "Sting", 265000) is whole_word[0]


def test_cross_script_artist_falls_back_to_title_and_exact_duration_2458():
    pick = OTF._best_candidate
    tetoris = [
        {"id": "Soy4jGPHr3g", "title": "Tetoris / Kasane Teto", "channel": "Hiiragi Magnetite", "duration": 143},
        {"id": "0KKG7UtK8Q0", "title": "テトリス / 柊マグネタイト", "channel": "シアーミュージック", "duration": 147},
    ]
    picked = pick(tetoris, "Tetoris", "柊マグネタイト", 143000)
    assert picked is not None and picked["id"] == "Soy4jGPHr3g"

    # Duration outside +/-2 s is not accepted in the fallback pass
    off_duration = [{"id": "far", "title": "Tetoris / Kasane Teto", "channel": "Hiiragi Magnetite", "duration": 146}]
    assert pick(off_duration, "Tetoris", "柊マグネタイト", 143000) is None

    # Odd takes are still rejected in the fallback pass
    odd_fallback = [{"id": "cov", "title": "Tetoris (Cover)", "channel": "Other", "duration": 143}]
    assert pick(odd_fallback, "Tetoris", "柊マグネタイト", 143000) is None

    # Strict artist match still wins over a closer-duration non-artist entry
    entries = [
        {"id": "other", "title": "Real Song", "channel": "Someone Else", "duration": 200},
        {"id": "artist", "title": "Real Song", "channel": "Real Artist", "duration": 204},
    ]
    assert pick(entries, "Real Song", "Real Artist", 200000)["id"] == "artist"


def test_miss_is_cached_across_resolve_and_download_2458(tmp_path):
    OTF.clear_stream_cache()
    try:
        mdb = MusicDatabase(str(tmp_path / "m.db"))
        row = OTF.register_track(mdb, title="Tetoris", artist="柊マグネタイト", duration_ms=143000)
        searches = []

        class _MissYDL:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, target, download=False):
                searches.append((target, download))
                return {"entries": [{"id": "x", "title": "Unrelated", "channel": "Other", "duration": 50}]}

        assert OTF.resolve_stream(mdb, row, ydl_factory=_MissYDL) is None
        assert len(searches) == 1

        # Repeated fast-start and fallback download reuse the cached miss
        assert OTF.resolve_stream(mdb, row, ydl_factory=_MissYDL) is None
        assert OTF._default_downloader(row, str(tmp_path / "cache"), ydl_factory=_MissYDL) is None
        assert len(searches) == 1

        OTF.clear_stream_cache(row["id"])
        assert OTF.resolve_stream(mdb, row, ydl_factory=_MissYDL) is None
        assert len(searches) == 2
    finally:
        OTF.clear_stream_cache()
