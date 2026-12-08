"""use a file I already have: fill a wanted or missing track from a file you
have, from the library or from a configured folder, instead of downloading it.
"""

from __future__ import annotations

import functools
import os
import shutil
import sqlite3
from types import SimpleNamespace

import pytest
from tests.lib2_seed import row_conn

from core.acoustid_verification import VerificationResult
from core.library import read_only
from core.library2 import use_my_file as umf
from core.library2.track_slot_move import apply_slot_move


class _DB:
    def __init__(self, path: str):
        self.path = self.database_path = path
        self.removed = []

    def _get_connection(self) -> sqlite3.Connection:
        return row_conn(self.path)

    def remove_release_from_wishlist(self, track_id, album_id, profile_id, **_k):
        self.removed.append((str(track_id), profile_id))
        return True

    def remove_from_wishlist(self, track_id, profile_id, **_k):
        self.removed.append((str(track_id), profile_id))
        return True

    def add_to_wishlist(self, *_a, **_k):
        return False


def _mp3(path, title="Punkrocker") -> str:
    from mutagen.id3 import ID3, TIT2, TPE1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((b"\xff\xfb\x90\x00" + bytes(413)) * 40)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TPE1(encoding=3, text="Teddybears"))
    tags.save(str(path))
    return str(path)


class _Config:
    def __init__(self, tmp, organize=True, extra_music=()):
        self.values = {
            "soulseek.transfer_path": str(tmp / "Library"),
            "soulseek.download_path": str(tmp / "downloads"),
            "import.staging_path": str(tmp / "Import"),
            "library.music_paths": [str(p) for p in extra_music],
            "file_organization.enabled": organize,
        }

    def get(self, key, default=None):
        return self.values.get(key, default)


class _Verifier:
    """the AcoustID check, told what to hear"""

    def __init__(self, result=VerificationResult.PASS, heard=("Punkrocker", "Teddybears"),
                 available=True):
        self.result, self.heard, self.available = result, heard, available
        self.calls = 0
        self.acoustid_client = SimpleNamespace(
            can_fingerprint=lambda: (self.available, "" if self.available else "no key"))

    def verify_audio_file(self, path, title, artist, context, **_k):
        self.calls += 1
        context["_acoustid_decision"] = SimpleNamespace(matched_title=self.heard[0],
                                                        matched_artist=self.heard[1])
        context["_acoustid_best_score"] = 0.97
        return self.result, "checked"


@pytest.fixture(autouse=True)
def _clean():
    from core.library2 import locks
    locks.reset_for_tests()
    umf.reset_for_tests()
    saved = read_only.roots()
    yield
    read_only.set_roots(saved)
    locks.reset_for_tests()
    umf.reset_for_tests()


@pytest.fixture
def lib(tmp_path):
    """a soundtrack with its one missing track (wanted), a stray single that
    has the song, and the four configured folders"""
    for name in ("db", "Library", "downloads", "Import", "outside"):
        (tmp_path / name).mkdir()
    path = str(tmp_path / "db" / "lib2.db")
    conn = row_conn(path)
    from core.library2.schema import ensure_library_v2_schema
    ensure_library_v2_schema(conn)
    cur = conn.cursor()
    teddy = cur.execute("INSERT INTO lib2_artists(name) VALUES('Teddybears')").lastrowid
    single = cur.execute("INSERT INTO lib2_albums(primary_artist_id,title,album_type,origin)"
                         " VALUES(?,'Punkrocker (radio edit)','single','library')",
                         (teddy,)).lastrowid
    ost = cur.execute("INSERT INTO lib2_albums(primary_artist_id,title,album_type,year,origin,"
                      "spotify_id) VALUES(?,'The Crabjoys','album',2006,'library','sp-ost')",
                      (teddy,)).lastrowid
    source = cur.execute("INSERT INTO lib2_tracks(album_id,title,track_number,disc_number,monitored)"
                         " VALUES(?,'Punkrocker (radio edit)',1,1,1)", (single,)).lastrowid
    audio = _mp3(tmp_path / "Library" / "Teddybears" / "01 Punkrocker (radio edit).mp3")
    cur.execute("INSERT INTO lib2_track_files(track_id,path,format,is_primary,file_state)"
                " VALUES(?,?,'mp3',1,'active')", (source, audio))
    target = cur.execute("INSERT INTO lib2_tracks(album_id,title,track_number,disc_number,"
                         "duration,spotify_id,monitored) VALUES(?,'Punkrocker',32,1,2000,"
                         "'sp-punk',1)", (ost,)).lastrowid
    for track in (source, target):
        cur.execute("INSERT INTO lib2_track_artists(track_id,artist_id) VALUES(?,?)",
                    (track, teddy))
    from core.library2.monitor_rules import PROVENANCE_USER, record_rule
    from core.library2.wanted import recompute_wanted
    for track_id in (source, target):
        record_rule(conn, "track", track_id, True, PROVENANCE_USER)
    recompute_wanted(conn, track_ids=[source, target])
    conn.commit()
    conn.close()
    return {"db": _DB(path), "path": path, "tmp": tmp_path, "source": source,
            "target": target, "ost": ost, "single": single, "audio": audio}


def _wanted(lib, track_id):
    conn = row_conn(lib["path"])
    row = conn.execute("SELECT wanted FROM lib2_wanted_tracks WHERE track_id=? AND profile_id=1",
                       (track_id,)).fetchone()
    conn.close()
    return bool(row and row[0])


def _withdrawn(lib):
    """the slot's wishlist entry was taken off, for the admin's wishlist"""
    return any(profile == 1 for _id, profile in lib["db"].removed)


def _files_of(lib, track_id):
    conn = row_conn(lib["path"])
    rows = [dict(r) for r in conn.execute(
        "SELECT path, acoustid_status, verification_status, source FROM lib2_track_files"
        " WHERE track_id=? AND file_state='active'", (track_id,))]
    conn.close()
    return rows


def _apply(seen):
    def write_tags(database, ids):
        seen["tags"].append(list(ids))
        return {"written": 1, "skipped": 0, "failed": 0, "errors": []}

    def enqueue(database, album_id, ids):
        seen["organize"].append(list(ids))
        return {"queued": True}

    return functools.partial(apply_slot_move, write_tags_fn=write_tags, enqueue_fn=enqueue)


def _importer(lib, seen):
    """the import pipeline, standing in: files a copy into the library and
    registers it on the track it was told to fill"""
    def run(album_id, source_path, expected, *, target_track_id=None, context_extra=None):
        seen.append({"album_id": album_id, "source": source_path, "expected": expected,
                     "target": target_track_id, "context": context_extra})
        final = lib["tmp"] / "Library" / "Teddybears" / "The Crabjoys" / "32 Punkrocker.mp3"
        final.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, final)
        conn = row_conn(lib["path"])
        conn.execute("INSERT INTO lib2_track_files(track_id,path,format,is_primary,file_state)"
                     " VALUES(?,?,'mp3',1,'active')", (target_track_id, str(final)))
        conn.commit()
        conn.close()
        return {"track_id": target_track_id, "final_path": str(final)}
    return run


# -- from the library ----------------------------------------------------------------

def test_a_library_file_is_relinked_not_duplicated(lib):
    seen = {"tags": [], "organize": []}
    config = _Config(lib["tmp"])
    found = umf.check(lib["db"], lib["target"], source_track_id=lib["source"],
                      config_manager=config, verifier=_Verifier(),
                      preview_fn=lambda *a, **k: {"success": True})
    assert found["plan"] == "relink" and found["verdict"] == "match"
    assert found["needs_override"] is False
    result = umf.link(lib["db"], lib["target"], source_track_id=lib["source"],
                      config_manager=config, apply_fn=_apply(seen), verifier=_Verifier())
    assert result["plan"] == "relink"
    # one file row, now the slot's; the stray single's row is gone
    assert [f["path"] for f in _files_of(lib, lib["target"])] == [lib["audio"]]
    conn = row_conn(lib["path"])
    assert conn.execute("SELECT 1 FROM lib2_tracks WHERE id=?", (lib["source"],)).fetchone() is None
    assert conn.execute("SELECT COUNT(*) FROM lib2_track_files WHERE path=?",
                        (lib["audio"],)).fetchone()[0] == 1
    conn.close()
    # retagged and filed by the template, like a move
    assert seen == {"tags": [[lib["target"]]], "organize": [[lib["target"]]]}
    assert _withdrawn(lib)


def test_a_folder_file_the_library_knows_is_relinked_too(lib):
    seen = {"tags": [], "organize": []}
    config = _Config(lib["tmp"])
    result = umf.link(lib["db"], lib["target"], path=lib["audio"], config_manager=config,
                      apply_fn=_apply(seen), verifier=_Verifier(),
                      import_fn=lambda *a, **k: pytest.fail("a known file is never imported"))
    assert result["plan"] == "relink"
    assert result["removed_track_id"] == lib["source"]


# -- from a folder -------------------------------------------------------------------

def test_a_folder_file_goes_through_the_import(lib):
    calls = []
    config = _Config(lib["tmp"])
    loose = _mp3(lib["tmp"] / "downloads" / "some folder" / "punkrocker.mp3")
    found = umf.check(lib["db"], lib["target"], path=loose, config_manager=config,
                      verifier=_Verifier())
    assert found["plan"] == "import" and found["folder"] == "Downloads"
    assert found["file"]["format"] == "MP3" and found["target"]["title"] == "Punkrocker"
    scans = []
    result = umf.link(lib["db"], lib["target"], path=loose, config_manager=config,
                      import_fn=_importer(lib, calls), verifier=_Verifier(),
                      scan_fn=scans.append)
    assert result["plan"] == "import"
    (call,) = calls
    # the import fills exactly this track, with this track's own details
    assert call["target"] == lib["target"] and call["album_id"] == lib["ost"]
    assert call["context"]["lib2_entity"] == {"track_id": lib["target"], "album_id": lib["ost"]}
    assert call["expected"]["title"] == "Punkrocker"
    assert call["expected"]["track_number"] == 32
    assert call["expected"]["spotify_track_id"] == "sp-punk"
    # checked by the person just now: the pipeline doesn't quarantine it again
    assert "acoustid" in call["context"]["_skip_quarantine_check"]
    # moved: the original is gone once the import landed
    assert not os.path.exists(loose)
    assert scans, "the media server is told"
    files = _files_of(lib, lib["target"])
    assert len(files) == 1 and files[0]["acoustid_status"] == "pass"


def test_keep_original_leaves_the_folder_file(lib):
    config = _Config(lib["tmp"])
    loose = _mp3(lib["tmp"] / "Import" / "punkrocker.mp3")
    umf.link(lib["db"], lib["target"], path=loose, keep_original=True, config_manager=config,
             import_fn=_importer(lib, []), verifier=_Verifier())
    assert os.path.exists(loose)


def test_the_wishlist_entry_is_resolved(lib):
    config = _Config(lib["tmp"])
    assert _wanted(lib, lib["target"]) and not _withdrawn(lib)
    loose = _mp3(lib["tmp"] / "Import" / "punkrocker.mp3")
    umf.link(lib["db"], lib["target"], path=loose, config_manager=config,
             import_fn=_importer(lib, []), verifier=_Verifier())
    assert _withdrawn(lib)


# -- the folder guard ------------------------------------------------------------------

@pytest.mark.parametrize("make", [
    lambda tmp: str(tmp / "Library" / ".." / "outside" / "x.mp3"),
    lambda tmp: str(tmp / "outside" / "x.mp3"),
])
def test_a_path_outside_the_folders_is_refused(lib, make):
    _mp3(lib["tmp"] / "outside" / "x.mp3")
    config = _Config(lib["tmp"])
    with pytest.raises(umf.UseFileError) as err:
        umf.check(lib["db"], lib["target"], path=make(lib["tmp"]), config_manager=config,
                  verifier=_Verifier())
    assert err.value.status == 403
    with pytest.raises(umf.UseFileError) as err:
        umf.link(lib["db"], lib["target"], path=make(lib["tmp"]), config_manager=config,
                 import_fn=_importer(lib, []), verifier=_Verifier())
    assert err.value.status == 403
    assert _files_of(lib, lib["target"]) == []
    with pytest.raises(umf.UseFileError) as err:
        umf.browse(config, str(lib["tmp"] / "outside"))
    assert err.value.status == 403


def test_a_symlink_out_of_the_folders_is_refused(lib):
    outside = _mp3(lib["tmp"] / "outside" / "x.mp3")
    link_path = lib["tmp"] / "Import" / "x.mp3"
    try:
        os.symlink(outside, link_path)
    except (OSError, NotImplementedError):
        pytest.skip("this system can't make symlinks")
    with pytest.raises(umf.UseFileError) as err:
        umf.check(lib["db"], lib["target"], path=str(link_path),
                  config_manager=_Config(lib["tmp"]), verifier=_Verifier())
    assert err.value.status == 403


def test_browse_and_search_stay_inside_the_folders(lib):
    config = _Config(lib["tmp"])
    _mp3(lib["tmp"] / "outside" / "punkrocker.mp3")
    _mp3(lib["tmp"] / "Import" / "a" / "punkrocker live.mp3")
    (lib["tmp"] / "Import" / "a" / "cover.jpg").write_bytes(b"x")
    roots = umf.browse(config)["roots"]
    assert [r["label"] for r in roots] == ["Library", "Import", "Downloads"]
    listing = umf.browse(config, str(lib["tmp"] / "Import" / "a"))
    assert [f["name"] for f in listing["files"]] == ["punkrocker live.mp3"]
    assert listing["parent"] == os.path.abspath(str(lib["tmp"] / "Import"))
    hits = umf.search_files(config, "punkrocker")["files"]
    assert sorted(h["name"] for h in hits) == ["01 Punkrocker (radio edit).mp3",
                                               "punkrocker live.mp3"]
    assert all("outside" not in h["path"] for h in hits)


# -- read-only folders -----------------------------------------------------------------

def test_a_read_only_folder_file_is_linked_in_place(lib):
    shelf = lib["tmp"] / "shelf"
    loose = _mp3(shelf / "punkrocker.mp3")
    before = os.stat(loose)
    read_only.set_roots([str(shelf)])
    config = _Config(lib["tmp"], extra_music=[shelf])
    found = umf.check(lib["db"], lib["target"], path=loose, config_manager=config,
                      verifier=_Verifier())
    assert found["plan"] == "link_in_place" and found["read_only"] is True
    result = umf.link(lib["db"], lib["target"], path=loose, config_manager=config,
                      import_fn=lambda *a, **k: pytest.fail("a read-only file is never imported"),
                      verifier=_Verifier())
    assert result["plan"] == "link_in_place"
    # the catalogue points at it where it is; the file is untouched
    assert [f["path"] for f in _files_of(lib, lib["target"])] == [os.path.abspath(loose)]
    after = os.stat(loose)
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    assert _withdrawn(lib)


def test_a_read_only_library_track_is_relinked_without_tags_or_a_move(lib):
    read_only.set_roots([str(lib["tmp"] / "Library")])
    seen = {"tags": [], "organize": []}
    config = _Config(lib["tmp"])
    preview = umf.check(lib["db"], lib["target"], source_track_id=lib["source"],
                        config_manager=config, verifier=_Verifier())
    assert preview["read_only"] is True
    assert preview["move"]["read_only"] is True and preview["move"]["path"]["new"] is None
    result = umf.link(lib["db"], lib["target"], source_track_id=lib["source"],
                      config_manager=config, apply_fn=_apply(seen), verifier=_Verifier())
    assert seen == {"tags": [], "organize": []}
    assert result["organize"] == {"queued": False, "reason": "read_only"}
    assert [f["path"] for f in _files_of(lib, lib["target"])] == [lib["audio"]]


# -- is it really that song ----------------------------------------------------------------

def test_a_mismatch_needs_use_it_anyway(lib):
    config = _Config(lib["tmp"])
    loose = _mp3(lib["tmp"] / "Import" / "wrong.mp3")
    heard_other = _Verifier(VerificationResult.FAIL, heard=("Cobrastyle", "Teddybears"))
    found = umf.check(lib["db"], lib["target"], path=loose, config_manager=config,
                      verifier=heard_other)
    assert found["verdict"] == "mismatch" and found["needs_override"] is True
    assert found["heard"]["title"] == "Cobrastyle"
    with pytest.raises(umf.UseFileError) as err:
        umf.link(lib["db"], lib["target"], path=loose, config_manager=config,
                 import_fn=_importer(lib, []), verifier=heard_other)
    assert err.value.status == 409 and err.value.code == "needs_override"
    assert "Cobrastyle" in str(err.value)
    assert _files_of(lib, lib["target"]) == [] and os.path.exists(loose)
    # the check was remembered: linking doesn't fingerprint again
    assert heard_other.calls == 1
    result = umf.link(lib["db"], lib["target"], path=loose, use_anyway=True,
                      config_manager=config, import_fn=_importer(lib, []), verifier=heard_other)
    assert result["overridden"] is True
    (row,) = _files_of(lib, lib["target"])
    assert row["acoustid_status"] == "fail" and row["verification_status"] == "force_imported"


def test_a_mismatch_is_refused_without_a_prior_check(lib):
    """the server enforces it, not the page: a link that skipped the check
    is fingerprinted and refused the same way"""
    config = _Config(lib["tmp"])
    loose = _mp3(lib["tmp"] / "Import" / "wrong.mp3")
    with pytest.raises(umf.UseFileError) as err:
        umf.link(lib["db"], lib["target"], path=loose, config_manager=config,
                 import_fn=_importer(lib, []),
                 verifier=_Verifier(VerificationResult.FAIL, heard=("Cobrastyle", "x")))
    assert err.value.code == "needs_override"


@pytest.mark.parametrize("result,verdict", [(VerificationResult.SKIP, "unsure"),
                                            (VerificationResult.ERROR, "unsure")])
def test_unsure_links_without_an_override(lib, result, verdict):
    config = _Config(lib["tmp"])
    loose = _mp3(lib["tmp"] / "Import" / "maybe.mp3")
    found = umf.check(lib["db"], lib["target"], path=loose, config_manager=config,
                      verifier=_Verifier(result))
    assert found["verdict"] == verdict and found["needs_override"] is False
    umf.link(lib["db"], lib["target"], path=loose, config_manager=config,
             import_fn=_importer(lib, []), verifier=_Verifier(result))
    assert len(_files_of(lib, lib["target"])) == 1


def test_acoustid_not_set_up_says_unchecked(lib):
    loose = _mp3(lib["tmp"] / "Import" / "maybe.mp3")
    found = umf.check(lib["db"], lib["target"], path=loose, config_manager=_Config(lib["tmp"]),
                      verifier=_Verifier(available=False))
    assert found["verdict"] == "unchecked" and found["needs_override"] is False


def test_a_track_that_has_a_file_is_refused(lib):
    seen = {"tags": [], "organize": []}
    config = _Config(lib["tmp"])
    with pytest.raises(umf.UseFileError) as err:
        umf.check(lib["db"], lib["source"], path=lib["audio"], config_manager=config,
                  verifier=_Verifier())
    assert err.value.status == 409
    assert seen == {"tags": [], "organize": []}


# -- the routes ----------------------------------------------------------------------------

def _app(lib, profile, monkeypatch, config):
    flask = pytest.importorskip("flask")
    app = flask.Flask(__name__)
    from api.library_v2 import register_library_v2_routes
    monkeypatch.setattr("core.acoustid_verification.AcoustIDVerification",
                        lambda: _Verifier(VerificationResult.FAIL, heard=("Cobrastyle", "x")))
    register_library_v2_routes(
        app, get_database=lambda: lib["db"],
        config_get=lambda key, default=None: {"features.library_v2": True}.get(key, default),
        config_manager=config, profile_id_getter=lambda: profile,
        use_file_import_fn=_importer(lib, []))
    return app.test_client()


def test_routes_check_then_link_with_the_override(lib, monkeypatch):
    client = _app(lib, 1, monkeypatch, _Config(lib["tmp"]))
    loose = _mp3(lib["tmp"] / "Import" / "wrong.mp3")
    url = f"/api/library/v2/tracks/{lib['target']}/use-file"
    resp = client.post(url + "/check", json={"path": loose})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["verdict"] == "mismatch"
    resp = client.post(url, json={"path": loose})
    assert resp.status_code == 409 and resp.get_json()["code"] == "needs_override"
    resp = client.post(url, json={"path": loose, "use_anyway": True})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["overridden"] is True


def test_routes_refuse_traversal(lib, monkeypatch):
    client = _app(lib, 1, monkeypatch, _Config(lib["tmp"]))
    _mp3(lib["tmp"] / "outside" / "x.mp3")
    sneaky = str(lib["tmp"] / "Import" / ".." / "outside" / "x.mp3")
    resp = client.post(f"/api/library/v2/tracks/{lib['target']}/use-file/check",
                       json={"path": sneaky})
    assert resp.status_code == 403
    resp = client.get("/api/library/v2/use-file/browse",
                      query_string={"path": str(lib["tmp"] / "outside")})
    assert resp.status_code == 403


def test_routes_are_admin_only(lib, monkeypatch):
    client = _app(lib, 2, monkeypatch, _Config(lib["tmp"]))
    loose = _mp3(lib["tmp"] / "Import" / "punkrocker.mp3")
    assert client.get("/api/library/v2/use-file/browse").status_code == 403
    assert client.get("/api/library/v2/use-file/search?q=punk").status_code == 403
    resp = client.post(f"/api/library/v2/tracks/{lib['target']}/use-file",
                       json={"path": loose, "use_anyway": True})
    assert resp.status_code == 403
    assert _files_of(lib, lib["target"]) == [] and os.path.exists(loose)
