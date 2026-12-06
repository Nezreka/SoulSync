"""Phase 9 tests: classical work/movement + composer-first sort + guard rails."""

from __future__ import annotations

import unicodedata

import pytest

from core import tag_writer as TW
from core.metadata import classical as CL
from core.metadata import tag_guards as TG
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import CONTAINERS, check_golden, dump_tags, make_audio


# ---------------------------------------------------------------------------
# Classical: MusicBrainz work/movement extraction + composer-first sort
# ---------------------------------------------------------------------------


def test_extract_classical_from_mb_recording_parent_work_and_credits():
    parent_work = {
        "id": "aaaaaaaa-1111-2222-3333-444444444444",
        "title": "Symphony No. 5 in C minor, Op. 67",
        "relations": [
            {
                "type": "composer",
                "artist": {
                    "name": "Ludwig van Beethoven",
                    "sort-name": "Beethoven, Ludwig van",
                },
            }
        ],
    }
    movement_work = {
        "id": "bbbbbbbb-1111-2222-3333-444444444444",
        "title": "Symphony No. 5 in C minor, Op. 67: I. Allegro con brio",
        "relations": [
            {
                "type": "parts",
                "direction": "backward",
                "ordering-key": 1,
                "work": {
                    "id": parent_work["id"],
                    "title": parent_work["title"],
                },
            }
        ],
    }
    recording = {
        "id": "cccccccc-1111-2222-3333-444444444444",
        "title": "Symphony No. 5 in C minor, Op. 67: I. Allegro con brio",
        "relations": [
            {"type": "performance", "work": {"id": movement_work["id"], "title": movement_work["title"]}},
            {"type": "conductor", "artist": {"name": "Carlos Kleiber"}},
            {"type": "orchestra", "artist": {"name": "Wiener Philharmoniker"}},
        ],
    }

    works_db = {
        movement_work["id"]: movement_work,
        parent_work["id"]: parent_work,
    }
    meta = CL.extract_classical_from_recording(recording, work_lookup=works_db.get)
    assert meta["work"] == "Symphony No. 5 in C minor, Op. 67"
    assert meta["musicbrainz_workid"] == parent_work["id"]
    assert meta["movement"] == "I. Allegro con brio"
    assert meta["movementnumber"] == "1"
    assert meta["composer"] == ["Ludwig van Beethoven"]
    assert meta["conductor"] == ["Carlos Kleiber"]
    assert "Wiener Philharmoniker (orchestra)" in meta["performer"]

    # Grouping is always set; composer-first albumartistsort is only applied when
    # composer_as_album_artist=True (never overwrites artistsort of an orchestra).
    enriched = CL.apply_classical_tags(
        {**meta, "genre": "Classical", "artist": "Wiener Philharmoniker"},
        composer_first_sort=True,
        composer_as_album_artist=True,
    )
    assert enriched["album_artist"] == "Ludwig van Beethoven"
    assert enriched["albumartistsort"] == "Beethoven, Ludwig van"
    assert "artistsort" not in enriched
    assert enriched["grouping"] == "Symphony No. 5 in C minor, Op. 67"

    # Non-classical tracks are untouched.
    pop = CL.apply_classical_tags({"genre": "Synthpop", "artist": "Depeche Mode"})
    assert "albumartistsort" not in pop


def test_split_work_and_movement_title_fallback():
    meta = CL.extract_classical_from_recording(
        {"title": "Brandenburg Concerto No. 3 in G major, BWV 1048: II. Adagio"}
    )
    assert meta["work"] == "Brandenburg Concerto No. 3 in G major, BWV 1048"
    assert meta["movement"] == "II. Adagio"
    assert meta["movementnumber"] == "2"


# ---------------------------------------------------------------------------
# Guard rails: #2420 placeholders, #2426 invented dates, NFC, duration
# ---------------------------------------------------------------------------


def test_placeholder_guard_rejects_junk_allows_real_and_various():
    for bad in ("Unknown Artist", "[Unknown]", "unknown", "Unknown Album", "No Artist", ""):
        assert TG.is_placeholder_value("artist", bad) is True
    # Real album/artist/track names must NEVER be dropped:
    # "-" (Ed Sheeran), "?" (XXXTentacion), "Album" (PiL), "Untitled" (Korn),
    # artist "NA" / "?", title "None", compilation "Various Artists".
    for field, real in (
        ("album", "-"),
        ("album", "?"),
        ("album", "Album"),
        ("album", "Untitled"),
        ("artist", "NA"),
        ("artist", "?"),
        ("title", "None"),
        ("title", "Untitled"),
        ("album_artist", "Various Artists"),
        ("artist", "Aphex Twin"),
    ):
        assert TG.is_placeholder_value(field, real) is False, f"Dropped real {field}={real!r}"


@pytest.mark.parametrize("container", CONTAINERS)
def test_real_symbolic_and_short_names_write_golden(tmp_path, container):
    """Real titles like '-', '?', 'Album', 'Untitled', artist 'NA', title 'None'
    must survive write_tags_to_file untouched across all 6 containers."""
    cases = [
        ("Ed Sheeran", "-", "Boat"),
        ("XXXTentacion", "?", "Moonlight"),
        ("Public Image Ltd", "Album", "Rise"),
        ("Korn", "Untitled", "Starting Over"),
        ("NA", "Album", "None"),
    ]
    snapshots = {}
    for idx, (artist, album, title) in enumerate(cases):
        sub = tmp_path / f"case_{idx}"
        sub.mkdir()
        f = make_audio(sub, container)
        res = TW.write_tags_to_file(
            str(f),
            {"artist_name": artist, "album_title": album, "title": title},
            embed_cover=False,
        )
        assert res["success"] is True
        snapshots[f"{artist} / {album} / {title}"] = dump_tags(f)
    check_golden(f"real_symbolic_names__{container}", snapshots)


def test_invented_date_guard_and_precision_preservation():
    for bad in ("0000", "0001-01-01", "1800", "2099", "9999", "2020-00-00", "2020-13-01", "2020-02-30", "unknown", ""):
        assert TG.is_valid_release_date(bad) is False, f"Should reject {bad!r}"
    for good in ("1969", "2014-09", "2014-09-19", "2024-02-29"):
        assert TG.is_valid_release_date(good) is True, f"Should accept {good!r}"

    # Keep more precise existing date over year-only same year.
    assert TG.should_keep_existing_date("2014-09-19", "2014") is True
    assert TG.should_keep_existing_date("2014", "2014-09-19") is False
    assert TG.should_keep_existing_date("2014-09-19", "2015") is False


def test_duration_mismatch_guard():
    ok = TG.check_duration_match(212.0, 215.0)
    assert ok["ok"] is True
    # 30s preview vs 3:30 studio track must be flagged.
    bad = TG.check_duration_match(30.0, 210.0)
    assert bad["ok"] is False
    assert "Duration mismatch" in bad["reason"]


def test_sanitize_tag_fields_combines_all_guards():
    nfd_title = unicodedata.normalize("NFD", "Cafe\u0301 Del Mar")
    clean, warnings = TG.sanitize_tag_fields(
        {
            "title": nfd_title,
            "artist": "Unknown Artist",
            "date": "0000-00-00",
            "originaldate": "2014",
        },
        existing_tags={"originaldate": "2014-09-19"},
        file_duration_sec=30.0,
        expected_duration_sec=240.0,
    )
    assert clean["title"] == unicodedata.normalize("NFC", nfd_title)
    assert unicodedata.is_normalized("NFC", clean["title"])
    assert "artist" not in clean
    assert "date" not in clean
    assert "originaldate" not in clean
    assert len(warnings) == 4


@pytest.mark.parametrize("container", CONTAINERS)
def test_nfc_normalization_on_write_across_all_containers(tmp_path, container):
    f = make_audio(tmp_path, container)
    nfd_artist = unicodedata.normalize("NFD", "Bjo\u0308rk")
    nfd_title = unicodedata.normalize("NFD", "Jo\u0301ga")
    assert not unicodedata.is_normalized("NFC", nfd_artist)

    res = TW.write_tag_fields(str(f), {"artist": nfd_artist, "title": nfd_title})
    assert res["success"] is True

    sym = get_mutagen_symbols()
    audio = sym.File(str(f))
    artist_out = TF.read(audio, sym, "artist")[0]
    title_out = TF.read(audio, sym, "title")[0]
    assert unicodedata.is_normalized("NFC", artist_out)
    assert unicodedata.is_normalized("NFC", title_out)
    assert artist_out == "Bj\u00f6rk"
    assert title_out == "J\u00f3ga"


def test_write_tags_to_file_blocks_placeholder_and_invented_date(tmp_path):
    f = make_audio(tmp_path, "flac")
    res = TW.write_tags_to_file(
        str(f),
        {
            "title": "Real Song",
            "artist_name": "Unknown Artist",
            "album_title": "[Unknown Album]",
            "release_date": "0000-00-00",
        },
        embed_cover=False,
    )
    assert res["success"] is True
    sym = get_mutagen_symbols()
    audio = sym.File(str(f))
    assert TF.read(audio, sym, "title") == ["Real Song"]
    assert TF.read(audio, sym, "artist") == []
    assert TF.read(audio, sym, "album") == []
    assert TF.read(audio, sym, "date") == []
