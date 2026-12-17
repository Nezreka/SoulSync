"""Album Tag Consistency: an album whose tracks agree on a MusicBrainz release
id that some of them lack (jojo5568). Libraries already split by the import
bug (tests/metadata/test_album_release_id_split_jojo.py) are put right here.

The job compares files with the library's value; when the library holds no
release id for the album there was nothing to write from, and the finding was
dropped silently. The album's own files hold the answer.

Temp DB + real FLAC files under tmp_path. No network.
"""

from __future__ import annotations

from types import SimpleNamespace

from mutagen.flac import FLAC

from core.repair_jobs.album_tag_consistency import release_id_gap
from database.music_database import MusicDatabase
from tests.repair_jobs.test_album_tag_consistency_reporting import _add_album, _make_flac, _run_scan

REL = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-2222-3333-4444-555555555555"
RG = "66666666-7777-8888-9999-000000000000"


def _files(tmp_path, ids, name="AL"):
    folder = tmp_path / name
    folder.mkdir()
    paths = []
    for n, rel in enumerate(ids, start=1):
        tags = {"album": "Night Album", "title": f"Song {n}", "tracknumber": str(n)}
        if rel:
            tags.update({"musicbrainz_albumid": rel, "musicbrainz_releasegroupid": RG})
        path = folder / f"{n:02d}.flac"
        _make_flac(path, tags)
        paths.append(path)
    return paths


def _scan(tmp_path, ids, name="AL"):
    db = MusicDatabase(str(tmp_path / "m.db"))
    paths = _files(tmp_path, ids, name)
    _add_album(db, f"{name}_ALB", f"{name}_AR", [(f"{name}_T{n}", str(p)) for n, p in enumerate(paths, 1)])
    result, _progress, findings = _run_scan(db, tmp_path)
    return db, paths, findings


def test_a_track_without_the_albums_release_id_is_reported(tmp_path):
    _db, paths, findings = _scan(tmp_path, [None, REL, REL])
    gap = [f for f in findings if f["details"].get("sibling_fill")]
    assert len(gap) == 1, findings
    details = gap[0]["details"]
    assert details["release_mbid"] == REL
    assert [t["file_path"] for t in details["tracks"]] == [str(paths[0])]
    assert sorted(t["file_path"] for t in details["donor_tracks"]) == [str(paths[1]), str(paths[2])]
    assert gap[0]["finding_type"] == "album_tag_inconsistency"


def test_two_release_ids_are_not_a_gap(tmp_path):
    _db, _paths, findings = _scan(tmp_path, [None, REL, OTHER])
    assert not [f for f in findings if f["details"].get("sibling_fill")]


def test_an_album_with_no_release_id_anywhere_is_not_a_gap(tmp_path):
    _db, _paths, findings = _scan(tmp_path, [None, None])
    assert not findings


def test_release_id_gap_rules():
    def t(mbid, album="Night Album"):
        return {"mbid_tag": mbid, "album_tag": album}
    assert release_id_gap([t(None), t(REL), t(REL)])[0] == REL
    assert release_id_gap([t(REL), t(REL)]) is None
    assert release_id_gap([t(None), t(REL), t(OTHER)]) is None
    # a file of another title in the album is not filled
    assert release_id_gap([t(None, "Other"), t(REL)]) is None


def test_applying_the_finding_fills_the_track(tmp_path):
    from core.repair_worker import RepairWorker
    db, paths, findings = _scan(tmp_path, [None, REL, REL])
    details = next(f for f in findings if f["details"].get("sibling_fill"))["details"]
    worker = SimpleNamespace(db=db, _config_manager=None,
                             _fix_release_id_gap=lambda d: RepairWorker._fix_release_id_gap(worker, d))
    out = RepairWorker._fix_album_tag_inconsistency(worker, "album", details["album_id"], None, details)
    assert out["success"] and out["action"] == "normalized_tags", out
    one = FLAC(str(paths[0]))
    assert one["musicbrainz_albumid"] == [REL] and one["musicbrainz_releasegroupid"] == [RG]
    # applied twice: nothing left to do
    again = RepairWorker._fix_album_tag_inconsistency(worker, "album", details["album_id"], None, details)
    assert again["success"] and again["action"] == "already_consistent"


def test_apply_rechecks_the_files(tmp_path):
    """a second edition tagged into the album since the scan: nothing is decided"""
    from core.repair_worker import RepairWorker
    db, paths, findings = _scan(tmp_path, [None, REL, REL])
    details = next(f for f in findings if f["details"].get("sibling_fill"))["details"]
    audio = FLAC(str(paths[2]))
    audio["musicbrainz_albumid"] = [OTHER]
    audio.save()
    worker = SimpleNamespace(db=db, _config_manager=None)
    out = RepairWorker._fix_release_id_gap(worker, details)
    assert not out["success"]
    assert "musicbrainz_albumid" not in FLAC(str(paths[0]))
