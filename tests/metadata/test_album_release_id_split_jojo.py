"""jojo5568 (discord, 3.7.2 + 3.7.3): an imported album now and then has every
track tagged with the MusicBrainz release id but one or a few, most often 01.
those only got the basic tags, and navidrome (it groups by MusicBrainz Album
Id) showed the album twice. soulseek downloads and auto-import both.

root cause, proven here on real files through the real tagger:
each track looks its release up on its own while it is tagged
(core/metadata/source.py, _process_musicbrainz_source). the first track of an
album is the one that asks musicbrainz; the others read the answer it cached.
musicbrainz answers 503 all the time (match_release then returns None), and a
failed lookup is not cached, so the first track (or the first few, while the
503s last) is written with no release id and the next track's retry finds it.
nothing went back to the tracks before it: auto-import and the manual import
had no album pass at all, and a download batch's album pass asks musicbrainz
again, so it fails in exactly the conditions that made the gap.

the fix needs no network: the album's own files hold the answer
(core.album_consistency.fill_missing_album_ids), run after every album
import (download batch, auto-import, manual import) and as an Album Tag
Consistency finding for libraries that are split already.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mutagen.flac import FLAC

import core.metadata.enrichment as EN
from core.metadata import source as ms
from tests.test_album_consistency_adopt import _make_flac

REL = "11111111-2222-3333-4444-555555555555"
RG = "66666666-7777-8888-9999-000000000000"
ART = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class _Cfg:
    def get(self, key, default=None):
        if key == "metadata_enhancement.post_process_order":
            return ["musicbrainz"]
        if key == "metadata_enhancement.embed_album_art":
            return False
        return default


def _release():
    return {
        "id": REL, "title": "Night Album", "status": "Official", "country": "XW",
        "artist-credit": [{"name": "Jojo Band", "artist": {"id": ART, "name": "Jojo Band"}}],
        "release-group": {"id": RG, "first-release-date": "2020-05-01", "primary-type": "Album"},
        "media": [{"position": 1, "format": "Digital Media", "tracks": [
            {"id": f"rt-{n}", "position": n, "title": f"Song {n}",
             "recording": {"id": f"rec-{n}", "title": f"Song {n}"}} for n in (1, 2, 3)]}],
    }


def _runtime(release_answers):
    """a musicbrainz that answers the release search from ``release_answers``
    in order: None is what match_release returns after a 503"""
    answers = list(release_answers)
    calls = []

    def match_release(album, artist, **kw):
        calls.append(album)
        answer = answers.pop(0) if answers else {"mbid": REL}
        return answer

    client = SimpleNamespace(
        get_release=lambda mbid, includes=None: _release() if mbid == REL else None,
        get_recording=lambda mbid, includes=None: {"isrcs": [], "artist-credit": _release()["artist-credit"]},
        get_artist=lambda mbid, includes=None: {"genres": []},
    )
    service = SimpleNamespace(
        mb_client=client, match_release=match_release,
        match_recording=lambda *a, **k: None,
        match_artist=lambda name, owned_titles=None: {"mbid": ART},
    )
    return SimpleNamespace(mb_worker=SimpleNamespace(mb_service=service)), calls


def _meta(n):
    return {"title": f"Song {n}", "artist": "Jojo Band", "album_artist": "Jojo Band",
            "album": "Night Album", "date": "2020", "track_number": n, "total_tracks": 3,
            "disc_number": 1, "total_discs": 1,
            "_artists_list": ["Jojo Band"], "_album_artists_list": ["Jojo Band"]}


@pytest.fixture
def fresh_caches(monkeypatch):
    from collections import OrderedDict
    monkeypatch.setattr(ms, "mb_release_cache", OrderedDict())
    monkeypatch.setattr(ms, "mb_release_detail_cache", OrderedDict())
    monkeypatch.setattr(ms, "mb_artist_cache", OrderedDict())
    # the persistent cache is the live db's in production; a miss here
    monkeypatch.setattr("core.metadata.album_mbid_cache.lookup", lambda a, b: None)
    monkeypatch.setattr("core.metadata.album_mbid_cache.record", lambda a, b, c: True)


def _tag_album(tmp_path, runtime):
    """three real flac files of one album, tagged one after another by the
    real download tagger (enhance_file_metadata -> embed_source_ids)"""
    folder = tmp_path / "Jojo Band" / "Night Album"
    folder.mkdir(parents=True)
    paths = []
    for n in (1, 2, 3):
        path = folder / f"{n:02d} - Song {n}.flac"
        _make_flac(path, {"title": f"song {n}"})
        with patch.object(EN, "get_config_manager", return_value=_Cfg()), \
             patch.object(ms, "get_config_manager", return_value=_Cfg()), \
             patch.object(EN, "extract_source_metadata", return_value=_meta(n)), \
             patch.object(EN, "verify_metadata_written", return_value=True), \
             patch.object(EN, "embed_album_art_metadata", return_value=True):
            EN.enhance_file_metadata(str(path), context={}, artist={"name": "Jojo Band"},
                                     album_info={}, runtime=runtime)
        paths.append(path)
    return paths


def _release_ids(paths):
    return [(FLAC(str(p)).get("musicbrainz_albumid") or [None])[0] for p in paths]


def test_a_503_on_the_first_tracks_lookup_splits_the_album(tmp_path, fresh_caches):
    """the reproduction: musicbrainz fails the first track's release search
    once (a 503) and answers the second's. track 01 is written with no release
    id, 02 and 03 with it: the split jojo sees in navidrome."""
    runtime, calls = _runtime([None, {"mbid": REL}])
    paths = _tag_album(tmp_path, runtime)

    assert _release_ids(paths) == [None, REL, REL]
    # the failure was not remembered: track 02 asked again, 03 read the cache
    assert len(calls) == 2
    # 01 got the basics only, the others the album-level musicbrainz tags too
    one, two = FLAC(str(paths[0])), FLAC(str(paths[1]))
    assert one["album"] == ["Night Album"] and "musicbrainz_releasegroupid" not in one
    assert two["musicbrainz_releasegroupid"] == [RG]


def test_two_failures_leave_the_first_two_tracks_without_it(tmp_path, fresh_caches):
    """"one or a few": every track asks until one gets an answer"""
    runtime, calls = _runtime([None, None, {"mbid": REL}])
    paths = _tag_album(tmp_path, runtime)
    assert _release_ids(paths) == [None, None, REL]
    assert len(calls) == 3


def test_the_fill_heals_the_split_album_without_musicbrainz(tmp_path, fresh_caches):
    from core.album_consistency import fill_missing_album_ids
    runtime, _ = _runtime([None, {"mbid": REL}])
    paths = _tag_album(tmp_path, runtime)
    before = {p.name: dict(FLAC(str(p)).tags) for p in paths[1:]}

    out = fill_missing_album_ids([str(p) for p in paths])

    assert out["written"] == 1 and out["ambiguous"] == 0
    assert _release_ids(paths) == [REL, REL, REL]
    one = FLAC(str(paths[0]))
    assert one["musicbrainz_releasegroupid"] == [RG]
    assert one["musicbrainz_albumartistid"] == [ART]
    # track-level fields stay the track's own; the donors are not written
    assert one["title"] == ["Song 1"] and one["tracknumber"][0].startswith("1")
    assert "musicbrainz_releasetrackid" not in one
    assert {p.name: dict(FLAC(str(p)).tags) for p in paths[1:]} == before


def test_control_no_503_no_split(tmp_path, fresh_caches):
    """without a failed lookup every track gets the id: the split is the 503"""
    runtime, calls = _runtime([{"mbid": REL}])
    paths = _tag_album(tmp_path, runtime)
    assert _release_ids(paths) == [REL, REL, REL]
    assert len(calls) == 1


# ── the fill's own gates (real files, no network) ─────────────────────────

def _album(tmp_path, ids, album="Night Album", extra=None):
    folder = tmp_path / "Jojo Band" / album
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for n, rel in enumerate(ids, start=1):
        tags = {"title": f"Song {n}", "album": album, "tracknumber": str(n)}
        if rel:
            tags.update({"musicbrainz_albumid": rel, "musicbrainz_releasegroupid": RG,
                         "musicbrainz_albumartistid": ART, "releasetype": "album"})
        tags.update((extra or {}).get(n, {}))
        path = folder / f"{n:02d} - Song {n}.flac"
        _make_flac(path, tags)
        paths.append(path)
    return paths


def test_two_editions_in_the_folder_are_never_decided(tmp_path):
    from core.album_consistency import fill_missing_album_ids
    other = "99999999-2222-3333-4444-555555555555"
    paths = _album(tmp_path, [None, REL, other])
    out = fill_missing_album_ids([str(paths[0])])
    assert out["ambiguous"] == 1 and out["written"] == 0
    assert "musicbrainz_albumid" not in FLAC(str(paths[0]))


def test_a_track_of_another_album_in_the_folder_is_left_alone(tmp_path):
    from core.album_consistency import fill_missing_album_ids
    paths = _album(tmp_path, [None, REL], extra={1: {"album": "Some Single"}})
    out = fill_missing_album_ids([str(paths[0])])
    assert out["written"] == 0 and out["no_donor"] == 1
    assert "musicbrainz_albumid" not in FLAC(str(paths[0]))


def test_a_track_with_its_own_release_id_is_never_rewritten(tmp_path):
    from core.album_consistency import fill_missing_album_ids
    other = "99999999-2222-3333-4444-555555555555"
    paths = _album(tmp_path, [other, REL, REL])
    out = fill_missing_album_ids([str(p) for p in paths])
    assert out["written"] == 0
    assert _release_ids(paths) == [other, REL, REL]


def test_only_targets_are_written(tmp_path):
    """an import fills the files it wrote, never a library file it did not"""
    from core.album_consistency import fill_missing_album_ids
    paths = _album(tmp_path, [None, None, REL])
    out = fill_missing_album_ids([str(paths[1])])
    assert out["written"] == 1
    assert _release_ids(paths) == [None, REL, REL]


# ── wiring: every album import path runs the fill ──────────────────────────

def test_download_batch_completion_fills_when_the_album_pass_fails(tmp_path, monkeypatch):
    """the soulseek album batch: run_album_consistency asks musicbrainz again
    and, with musicbrainz down, skips. the fill still evens the album."""
    from core.downloads import lifecycle as lc
    import core.album_consistency as ac
    from tests.downloads.test_downloads_lifecycle import _build_deps, _completion_recorder, _FakeConfig
    paths = _album(tmp_path, [None, REL, REL])
    _completion_recorder(monkeypatch, [])
    monkeypatch.setattr(ac, "run_album_consistency",
                        lambda **kw: {"success": False, "error": "No MusicBrainz release found"})
    deps, _ = _build_deps(config=_FakeConfig({"musicbrainz.embed_tags": True}))
    deps.mb_worker = SimpleNamespace(mb_service=object())
    batch = {"is_album_download": True,
             "album_context": {"name": "Night Album", "total_discs": 1},
             "artist_context": {"name": "Jojo Band"},
             "_consistency_files": [{"path": str(p)} for p in paths]}
    lc._run_batch_completion_side_effects("bjojo", batch, deps, {}, tag="[Batch]")
    assert _release_ids(paths) == [REL, REL, REL]


def test_a_non_album_batch_of_one_album_is_filled_too(tmp_path, monkeypatch):
    """a wishlist batch that brought a whole album: every file is new, so the
    loose-track adoption has no older sibling to copy from"""
    from core.downloads import lifecycle as lc
    from tests.downloads.test_downloads_lifecycle import _build_deps, _completion_recorder
    paths = _album(tmp_path, [None, REL, REL])
    _completion_recorder(monkeypatch, [])
    deps, _ = _build_deps()
    batch = {"is_album_download": False,
             "_consistency_files": [{"path": str(p)} for p in paths]}
    lc._run_batch_completion_side_effects("bwish", batch, deps, {}, tag="[Batch]")
    assert _release_ids(paths) == [REL, REL, REL]


def test_auto_import_fills_the_album_it_imported(tmp_path):
    """auto-import from staging: no batch, no album pass. the files it wrote
    are evened out once the folder is done."""
    from unittest.mock import MagicMock
    from core.auto_import_worker import AutoImportWorker

    library = tmp_path / "lib" / "Jojo Band" / "Night Album"
    library.mkdir(parents=True)
    staged = tmp_path / "staging" / "Night Album"
    staged.mkdir(parents=True)

    def _import(_key, ctx, path):
        n = ctx["track_info"]["track_number"]
        final = library / f"{n:02d}.flac"
        tags = {"title": f"Song {n}", "album": "Night Album"}
        if n != 1:  # track 01's lookup hit a 503
            tags.update({"musicbrainz_albumid": REL, "musicbrainz_releasegroupid": RG})
        _make_flac(final, tags)
        ctx["_final_processed_path"] = str(final)
        ctx["_pipeline_import_succeeded"] = True

    cfg = MagicMock()
    cfg.get.side_effect = lambda key, default=None: default
    worker = AutoImportWorker(database=MagicMock(), staging_path=str(tmp_path / "staging"),
                              transfer_path=str(tmp_path / "transfer"), process_callback=_import,
                              config_manager=cfg, automation_engine=None)
    matches = []
    for n in (1, 2, 3):
        f = staged / f"{n:02d}.flac"
        _make_flac(f, {"title": f"Song {n}"})
        matches.append({"track": {"id": f"t{n}", "name": f"Song {n}", "track_number": n, "disc_number": 1,
                                  "duration_ms": 1000, "artists": [{"name": "Jojo Band"}]},
                        "file": str(f), "confidence": 0.95})
    cand = SimpleNamespace(path=str(staged), name="Night Album", audio_files=[], disc_structure={},
                           folder_hash="h", is_single=False)
    ident = {"source": "deezer", "artist_name": "Jojo Band", "album_name": "Night Album",
             "album_id": "1", "method": "tags"}
    with patch("core.imports.library_check.check_track_library_status",
               return_value={"decision": "uncertain", "reason": "test"}):
        status, errors = worker._process_matches(cand, ident, {"matches": matches, "album_data": {}})
    assert status == "completed", errors
    assert _release_ids(sorted(library.glob("*.flac"))) == [REL, REL, REL]


def test_manual_album_import_calls_the_fill():
    """the import page's album import: the call site is guarded, the
    behaviour is the fill tested above"""
    from core.imports import routes
    src = inspect.getsource(routes)
    assert "fill_album_release_ids(landed, '[Import]')" in src
    body = src[src.index("fill_album_release_ids(landed"):]
    # it runs after the per-track loop, before the activity item
    assert body.index("fill_album_release_ids") < body.index('"Album Imported"')
