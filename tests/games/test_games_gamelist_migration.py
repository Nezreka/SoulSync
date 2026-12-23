"""#2776 #2779 #2781: an existing Batocera / ES-DE collection's metadata and
media brought in: previewed, reconciled against owned files first, media
used in place on a read-only folder, the source never written, reruns
without duplicates, and a metadata match never makes a game owned."""

from __future__ import annotations

import hashlib
import os
import stat
import zipfile
from pathlib import Path

import pytest
from flask import Flask

import api.games as gamesapi
from core.games import field_state, media_refs, migration, reconcile
from core.games.gamelist import (
    LAYOUT_ESDE,
    GamelistError,
    SystemSource,
    discover,
    parse_date,
    parse_file,
    parse_players,
    parse_rating,
)
from core.games.index_in_place import index_collection
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for
from tests.games.fake_http import PNG_BYTES

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16
PDF = b"%PDF-1.4\n%fake\n"

BATOCERA_XML = """<?xml version="1.0"?>
<gameList>
  <game id="3" source="ScreenScraper.fr">
    <path>./Alpha Quest (USA).sfc</path>
    <name>Alpha Quest</name>
    <desc>The first quest.</desc>
    <image>./images/Alpha Quest (USA)-image.png</image>
    <thumbnail>./images/Alpha Quest (USA)-thumb.png</thumbnail>
    <marquee>./images/Alpha Quest (USA)-marquee.png</marquee>
    <video>./videos/Alpha Quest (USA)-video.mp4</video>
    <manual>./manuals/Alpha Quest (USA)-manual.pdf</manual>
    <rating>0.85</rating>
    <releasedate>19950321T000000</releasedate>
    <developer>Dev House</developer>
    <publisher>Pub House</publisher>
    <genre>Action, Platform</genre>
    <players>1-2</players>
    <md5>00000000000000000000000000000000</md5>
  </game>
  <game>
    <path>./Alpha Quest (USA).sfc</path>
    <name>Alpha Quest (dupe)</name>
    <hidden>true</hidden>
  </game>
  <game>
    <path>./Gamma.zip</path>
    <name>Gamma Kart</name>
    <desc>Karts.</desc>
    <image>./images/Gamma-missing.png</image>
    <fanart>../../../../etc/passwd.png</fanart>
  </game>
  <game>
    <path>./Beta Saga.sfc</path>
    <name>Beta Saga</name>
    <md5>{beta_md5}</md5>
  </game>
  <game>
    <path>./Stray.sfc</path>
    <name>Stray</name>
  </game>
  <game>
    <path>/userdata/roms/snes/Offline.sfc</path>
    <name>Offline</name>
  </game>
</gameList>
"""


def _beta_md5() -> str:
    return hashlib.md5(rom_bytes_for("Beta Saga (Europe) (Rev 1)")).hexdigest()


def _collection(root: Path) -> Path:
    snes = root / "roms" / "snes"
    (snes / "images").mkdir(parents=True)
    (snes / "videos").mkdir()
    (snes / "manuals").mkdir()
    (snes / "Alpha Quest (USA).sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    with zipfile.ZipFile(snes / "Gamma.zip", "w") as z:
        z.writestr("Gamma Kart (Japan).sfc", rom_bytes_for("Gamma Kart (Japan)"))
    (snes / "Stray.sfc").write_bytes(b"not in any dat")
    for name in ("Alpha Quest (USA)-image.png", "Alpha Quest (USA)-thumb.png", "Alpha Quest (USA)-marquee.png"):
        (snes / "images" / name).write_bytes(PNG_BYTES + name.encode())
    (snes / "videos" / "Alpha Quest (USA)-video.mp4").write_bytes(MP4)
    (snes / "manuals" / "Alpha Quest (USA)-manual.pdf").write_bytes(PDF)
    (snes / "gamelist.xml").write_text(BATOCERA_XML.replace("{beta_md5}", _beta_md5()), encoding="utf-8")
    return root


def _snapshot(root: Path) -> dict:
    return {str(p): hashlib.sha1(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def _games(library):
    return {g["name"]: g["id"] for g in library.db.list_games()}


def _counts(library):
    with library.db.connect() as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("games", "game_roms", "game_owned_files", "game_import_links", "game_media_refs")}


@pytest.fixture()
def env(tmp_path: Path, library: GamesLibrary, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GAMES_MEDIA_DIR", str(tmp_path / "managed"))
    library._art_cache_dir = tmp_path / "art"
    root = _collection(tmp_path / "share")
    index_collection(library, root)
    return library, root


def _preview(library, root, **extra):
    cfg = {"source": "gamelist", "layout": "batocera", "root": str(root),
           "remaps": [{"from": "/userdata/roms", "to": str(root / "offline-mount" / "roms")}], **extra}
    job = migration.start_preview(library, cfg, sync=True)
    assert job.status == "done", job.error
    return job


# ── parsing ──────────────────────────────────────────────────────────────
def test_batocera_gamelist_fields_and_media(env) -> None:
    library, root = env
    [src] = discover("batocera", str(root))
    assert src.system == "snes" and src.gamelist.endswith("gamelist.xml")
    entries = parse_file(src, [])
    alpha = entries[0]
    assert alpha.fields == {
        "name": "Alpha Quest", "summary": "The first quest.", "release_date": "1995-03-21",
        "developer": "Dev House", "publisher": "Pub House", "genres": '["Action", "Platform"]',
        "max_players_offline": 2, "rating": 85.0,
    }
    snes = root / "roms" / "snes"
    assert alpha.rom_path == str(snes / "Alpha Quest (USA).sfc")
    # thumbnail is the box; <image> beside it is the screenshot
    assert alpha.media["boxart"].endswith("Alpha Quest (USA)-thumb.png")
    assert alpha.media["screenshot"].endswith("Alpha Quest (USA)-image.png")
    assert set(alpha.media) == {"boxart", "screenshot", "marquee", "video", "manual"}
    assert alpha.ids["screenscraper"] == "3"
    assert entries[1].hidden is True
    assert len(entries) == 6


@pytest.mark.parametrize("raw,date", [("19950321T000000", "1995-03-21"), ("1995", "1995"),
                                      ("19700101T000000", None), ("0000", None), ("", None)])
def test_dates(raw, date) -> None:
    assert parse_date(raw) == date


def test_players_and_rating() -> None:
    assert (parse_players("1-4"), parse_players("2"), parse_players("")) == (4, 2, None)
    assert (parse_rating("0.9"), parse_rating("0"), parse_rating("x")) == (90.0, None, None)


def test_a_gamelist_declaring_entities_is_refused(tmp_path: Path) -> None:
    xml = tmp_path / "snes" / "gamelist.xml"
    xml.parent.mkdir()
    xml.write_text('<?xml version="1.0"?><!DOCTYPE g [<!ENTITY x "y">]><gameList/>', encoding="utf-8")
    src = SystemSource(folder="snes", system="snes", gamelist=str(xml), rom_dir=str(xml.parent))
    with pytest.raises(GamelistError):
        parse_file(src, [])


def test_esde_separate_roots_and_media_by_file_name(tmp_path: Path) -> None:
    roms = tmp_path / "ROMs" / "snes"
    (roms / "sub").mkdir(parents=True)
    gl = tmp_path / "ES-DE" / "gamelists" / "snes"
    gl.mkdir(parents=True)
    (gl / "gamelist.xml").write_text(
        "<gameList><game><path>./sub/Alpha Quest (USA).zip</path><name>Alpha</name>"
        "<desc>d</desc></game></gameList>", encoding="utf-8")
    media = tmp_path / "ES-DE" / "downloaded_media" / "snes"
    for d, name in (("covers", "Alpha Quest (USA).png"), ("videos", "Alpha Quest (USA).mp4"),
                    ("manuals", "Alpha Quest (USA).pdf"), ("screenshots", "Other.png")):
        (media / d / "sub").mkdir(parents=True)
        (media / d / "sub" / name).write_bytes(b"x")
    [src] = discover(LAYOUT_ESDE, str(tmp_path / "ROMs"), gamelist_root=str(tmp_path / "ES-DE" / "gamelists"),
                     media_root=str(tmp_path / "ES-DE" / "downloaded_media"))
    [entry] = parse_file(src, [])
    assert entry.rom_path == str(roms / "sub" / "Alpha Quest (USA).zip")
    assert entry.media == {
        "boxart": str(media / "covers" / "sub" / "Alpha Quest (USA).png"),
        "video": str(media / "videos" / "sub" / "Alpha Quest (USA).mp4"),
        "manual": str(media / "manuals" / "sub" / "Alpha Quest (USA).pdf"),
    }


# ── reconcile + preview ──────────────────────────────────────────────────
def test_preview_reconciles_against_owned_files_only(env) -> None:
    library, root = env
    games = _games(library)
    job = _preview(library, root)
    s = job.result
    assert s["counts"][reconcile.MATCHED] == 2
    assert s["counts"][reconcile.DUPLICATE] == 1
    # Beta's file is gone; its checksum names a DAT game, which isn't owned:
    # a metadata match is never ownership
    assert s["counts"][reconcile.MISSING] == 1
    assert s["counts"][reconcile.NOT_IN_LIBRARY] == 1  # Stray.sfc: on disk, not verified
    assert s["counts"][reconcile.INACCESSIBLE] == 1  # the remapped mount isn't there
    listed = migration.preview_rows(job, offset=0, limit=50)["rows"]
    rows = {r["path"]: r for r in listed if r["status"] != "duplicate"}
    [dupe] = migration.preview_rows(job, "duplicate")["rows"]
    assert dupe["title"] == "Alpha Quest (dupe)"
    alpha = rows["Alpha Quest (USA).sfc"]
    assert alpha["status"] == "matched" and alpha["game_id"] == games["Alpha Quest (USA)"]
    assert rows["Gamma.zip"]["game_id"] == games["Gamma Kart (Japan)"]
    assert alpha["fields"]["summary"]["action"] == "fill"
    assert {k: v["action"] for k, v in alpha["media"].items()} == {
        "boxart": "add", "screenshot": "add", "marquee": "add", "video": "add", "manual": "add"}
    gamma_media = rows["Gamma.zip"]["media"]
    assert gamma_media["boxart"]["status"] == "missing"
    assert gamma_media["fanart"]["status"] == reconcile.OUTSIDE_ROOTS
    assert s["unresolved_media"] == 2
    # Gamma has no screenshot / title / genre etc. even after import
    assert s["needs_online"] == 2
    assert "genres" in rows["Gamma.zip"]["needs_online"]


def test_the_import_writes_metadata_and_media_never_games_or_files(env) -> None:
    library, root = env
    games = _games(library)
    before_files = _snapshot(root)
    before = _counts(library)
    job = _preview(library, root)
    res = migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True).result
    assert res["games"] == 2 and res["media_added"] == 5
    alpha = games["Alpha Quest (USA)"]
    meta = library.db.get_metadata(alpha)
    assert (meta["name"], meta["summary"], meta["max_players_offline"]) == ("Alpha Quest", "The first quest.", 2)
    with library.db.connect() as conn:
        assert field_state.states_for(conn, alpha)["summary"]["source"] == "gamelist"
    art = {a["kind"]: a for a in library.db.list_art(alpha)}
    assert art["video"]["local_path"].startswith("ref:")
    assert not library.db.game_is_owned(games["Beta Saga (Europe) (Rev 1)"])
    after = _counts(library)
    assert {k: after[k] for k in ("games", "game_roms", "game_owned_files")} == {
        k: before[k] for k in ("games", "game_roms", "game_owned_files")}
    assert _snapshot(root) == before_files

    # rerun: the same rows, no duplicates
    job2 = _preview(library, root)
    migration.start_apply(library, job2.id, {"mode": "import_only"}, sync=True)
    assert _counts(library) == after
    assert after["game_import_links"] == 2 and after["game_media_refs"] == 5


def test_media_in_place_is_served_from_its_root_and_survives_removal(env, tmp_path: Path) -> None:
    library, root = env
    alpha = _games(library)["Alpha Quest (USA)"]
    job = _preview(library, root)
    migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True)
    gamesapi._games_library = library
    try:
        app = Flask(__name__)
        app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
        c = app.test_client()
        fields = c.get(f"/api/games/metadata/{alpha}/fields").get_json()["fields"]
        video = next(f for f in fields if f["field"] == "art:video")
        assert video["value"].startswith("/api/games/media/") and video["source"] == "gamelist"
        assert video["in_place"] is True and video["status"] == "ok"
        # Release the streamed file before simulating an unmounted share on Windows.
        with c.get(video["value"]) as got:
            assert got.status_code == 200 and got.data == MP4
            assert got.headers["X-Content-Type-Options"] == "nosniff"
        assert c.get("/api/games/media/../../etc/passwd").status_code == 404
        assert c.get("/api/games/media/" + "0" * 64).status_code == 404

        # removing the game leaves the external file and its reference
        library.remove_from_library(alpha, delete_files=True)
        assert (root / "roms" / "snes" / "videos" / "Alpha Quest (USA)-video.mp4").exists()

        # the mount goes away: the reference is kept, reported offline
        moved = tmp_path / "share-away"
        root.rename(moved)
        assert c.get(video["value"]).status_code == 503
        verdict = media_refs.verify_refs(library.db)
        assert verdict["counts"]["offline"] == 5
        assert media_refs.summary(library.db)["total"] == 5
        moved.rename(root)
        assert media_refs.verify_refs(library.db)["counts"]["ok"] == 5
        with c.get(video["value"]) as restored:
            assert restored.status_code == 200
    finally:
        gamesapi._games_library = None


def test_a_reference_never_resolves_outside_its_root(env, tmp_path: Path) -> None:
    library, root = env
    outside = tmp_path / "secret.png"
    outside.write_bytes(PNG_BYTES)
    snes = root / "roms" / "snes"
    (snes / "images" / "link.png").symlink_to(outside)
    roms_root = str(root / "roms")
    assert media_refs.resolve(roms_root, "snes/images/link.png") is None
    assert media_refs.resolve(roms_root, "../secret.png") is None
    assert media_refs.resolve(roms_root, "/etc/passwd") is None
    # the path check itself, before the real-path check
    assert media_refs._clean_rel("snes/../../secret.png") is None
    assert media_refs._clean_rel("C:/x.png") is None
    assert media_refs._clean_rel("./snes/a.png") == "snes/a.png"
    assert media_refs.resolve(roms_root, "snes/images/Alpha Quest (USA)-thumb.png") is not None
    assert media_refs.locate(str(tmp_path / "secret.png"), {"r": roms_root}) is None
    # a stored reference with a hostile path serves nothing
    rid = media_refs.register_root(library.db, roms_root)
    with library.db.connect() as conn:
        local = media_refs.record_ref(conn, rid, "../secret.png", "boxart", "ok")
        conn.commit()
    assert media_refs.file_for_key(library.db, media_refs.ref_key_of(local))[0] is None


def test_copy_mode_stores_its_own_copies(env, tmp_path: Path) -> None:
    library, root = env
    alpha = _games(library)["Alpha Quest (USA)"]
    before = _snapshot(root)
    job = _preview(library, root)
    migration.start_apply(library, job.id, {"mode": "import_only", "media_mode": "copy"}, sync=True)
    art = {a["kind"]: a for a in library.db.list_art(alpha)}
    for kind in ("boxart", "manual"):
        key = media_refs.ref_key_of(art[kind]["local_path"])
        path, status = media_refs.file_for_key(library.db, key)
        assert status == "ok" and tmp_path / "managed" in path.parents
    assert media_refs.file_for_key(library.db, media_refs.ref_key_of(art["manual"]["local_path"]))[0].read_bytes() == PDF
    assert gamesapi.art_url(art["boxart"]["local_path"]).startswith("/api/games/media/")
    with library.db.connect() as conn:
        roots = {r[0] for r in conn.execute("SELECT DISTINCT root FROM game_media_refs")}
    assert roots == {media_refs.MANAGED}
    assert _snapshot(root) == before


def test_copies_default_to_the_folder_beside_the_games_db(library: GamesLibrary, monkeypatch) -> None:
    monkeypatch.delenv("GAMES_MEDIA_DIR", raising=False)
    assert media_refs.default_managed_dir(library.db) == Path(library.db.database_path).resolve().parent / "games_media"


def test_locked_values_are_conflicts_and_only_an_explicit_override_replaces(env) -> None:
    library, root = env
    alpha = _games(library)["Alpha Quest (USA)"]
    library.db.upsert_metadata(alpha, {"name": "My Alpha", "summary": "my words"}, source="igdb")
    with library.db.connect() as conn:
        field_state.set_locks(conn, [alpha], ["name", "summary"], True)
        conn.commit()
    job = _preview(library, root)
    assert job.result["conflicts"] == 2
    [row] = migration.preview_rows(job, conflicts_only=True)["rows"]
    assert row["fields"]["name"]["action"] == "keep_locked"
    migration.start_apply(library, job.id, {"mode": "import_only", "overrides": [f"{alpha}:summary"]}, sync=True)
    meta = library.db.get_metadata(alpha)
    assert meta["name"] == "My Alpha" and meta["summary"] == "The first quest."
    with library.db.connect() as conn:
        assert field_state.states_for(conn, alpha)["summary"]["locked"] is True


def test_ambiguous_and_playlist_matches(tmp_path: Path, library: GamesLibrary) -> None:
    games = _games(library)
    snes = tmp_path / "c" / "roms" / "snes"
    snes.mkdir(parents=True)
    (snes / "pack.zip").write_bytes(b"zip")
    (snes / "Alpha.cue").write_bytes(b"c")
    (snes / "multi.m3u").write_text("Alpha.cue\n", encoding="utf-8")
    with library.db.connect() as conn:
        roms = {r[1]: r[0] for r in conn.execute("SELECT id, game_id FROM game_roms")}
    rom_of = {gid: rid for rid, gid in roms.items()}
    for name in ("Beta Saga (Europe) (Rev 1)", "Gamma Kart (Japan)"):
        library.db.record_external_file(rom_of[games[name]], str(snes / "pack.zip"),
                                        archive_member="x", size=1, sha1="x")
    library.db.record_external_file(rom_of[games["Alpha Quest (USA)"]], str(snes / "Alpha.cue"),
                                    archive_member=None, size=1, sha1="x")
    (snes / "gamelist.xml").write_text(
        "<gameList><game><path>./pack.zip</path><name>Pack</name></game>"
        "<game><path>./multi.m3u</path><name>Alpha</name></game>"
        "<game><path>./Alpha.cue</path><name>Alpha disc</name><hidden>true</hidden></game></gameList>",
        encoding="utf-8")
    job = migration.start_preview(library, {"source": "gamelist", "root": str(tmp_path / "c")}, sync=True)
    rows = {r["path"]: r for r in migration.preview_rows(job)["rows"]}
    assert rows["pack.zip"]["status"] == "ambiguous" and len(rows["pack.zip"]["candidates"]) == 2
    assert rows["multi.m3u"]["status"] == "matched" and rows["multi.m3u"]["how"] == "playlist"
    assert rows["Alpha.cue"]["status"] == "duplicate" and rows["Alpha.cue"]["duplicate_of"] == "multi.m3u"
    migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True)
    # an ambiguous entry writes nothing
    assert (library.db.get_metadata(games["Gamma Kart (Japan)"]) or {}).get("name") is None


def test_an_unreadable_folder_is_inaccessible_not_missing(env, tmp_path: Path) -> None:
    library, root = env
    cache = media_refs.DirCache()
    locked = tmp_path / "mnt" / "nas"
    locked.mkdir(parents=True)
    os.chmod(locked, 0)
    try:
        if os.access(locked, os.R_OK):
            pytest.skip("running as root: permissions don't apply")
        assert reconcile._file_state(str(locked / "snes" / "x.sfc"), cache) == "offline"
        assert reconcile._file_state(str(root / "roms" / "snes" / "gone.sfc"), cache) == "missing"
    finally:
        os.chmod(locked, stat.S_IRWXU)


def test_new_collection_without_gamelists_is_told_to_skip(tmp_path: Path, library: GamesLibrary) -> None:
    (tmp_path / "new" / "roms" / "snes").mkdir(parents=True)
    job = migration.start_preview(library, {"source": "gamelist", "root": str(tmp_path / "new")})
    for _ in range(200):
        if job.status != "running":
            break
        import time

        time.sleep(0.02)
    assert job.status == "failed" and "no gamelist.xml" in job.error


def test_defer_saves_the_setup_and_writes_nothing(env) -> None:
    library, root = env
    before = _counts(library)
    job = _preview(library, root)
    out = migration.start_apply(library, job.id, {"mode": "defer"})
    assert out.result == {"mode": "defer", "deferred": True}
    saved = migration.deferred(library.db)
    assert saved["config"]["root"] == str(root) and saved["options"]["mode"] == "defer"
    assert _counts(library) == before


def test_fill_gaps_asks_online_only_for_the_gaps(env, tmp_path: Path) -> None:
    """the real enricher (stub clients): Alpha came in complete but for its
    title screen, Gamma came in bare. only their gaps are asked for"""
    from core.games.artcache import GamesArtCache
    from core.games.enrichment import GamesEnrichment
    from tests.games.fake_http import FakeHTTP, FakeResponse

    library, root = env
    games = _games(library)
    asked = []

    class IGDB:
        enabled = True

        def match_game(self, title, system=None):
            asked.append(("igdb", title))
            return None

    class SS:
        enabled = True

        @staticmethod
        def supports_system(system):
            return True

        def lookup_by_hash(self, system, **kw):
            asked.append(("ss", kw.get("rom_name")))
            return None

        def lookup_by_name(self, system, rom_name, region=None):
            return None

    http = FakeHTTP()
    http.add("GET", "thumbnails.libretro.com", FakeResponse(404))
    library._enrichment = GamesEnrichment(library.db, igdb=IGDB(), screenscraper=SS(),
                                          art_cache=GamesArtCache(tmp_path / "art", http=http))
    job = _preview(library, root)
    res = migration.start_apply(library, job.id, {"mode": "fill_gaps"}, sync=True).result
    assert res["online"]["attempted"] == 2
    # Alpha came with every field, so IGDB is asked only about Gamma; both
    # lack a title screen, so ScreenScraper is asked about both
    assert [a for a in asked if a[0] == "igdb"] == [("igdb", "Gamma Kart")]
    assert len([a for a in asked if a[0] == "ss"]) == 2
    # nothing found is remembered: a second fill asks nobody
    asked.clear()
    job2 = migration.start_fill_gaps(library, sync=True)
    assert job2.result["attempted"] == 0 and asked == []
    assert games["Gamma Kart (Japan)"] in {r[0] for r in library.db.connect().execute(
        "SELECT game_id FROM game_field_state WHERE tried_at IS NOT NULL")}


def test_a_name_only_import_stays_pending_for_normal_scraping(tmp_path: Path, library: GamesLibrary,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GAMES_MEDIA_DIR", str(tmp_path / "managed"))
    snes = tmp_path / "c" / "roms" / "snes"
    (snes / "images").mkdir(parents=True)
    (snes / "Alpha Quest (USA).sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    for name in ("a.png", "b.png", "c.png"):
        (snes / "images" / name).write_bytes(PNG_BYTES + name.encode())
    # every picture, but no description, genre, date or company
    (snes / "gamelist.xml").write_text(
        "<gameList><game><path>./Alpha Quest (USA).sfc</path><name>Alpha</name>"
        "<thumbnail>./images/a.png</thumbnail><image>./images/b.png</image>"
        "<titleshot>./images/c.png</titleshot></game></gameList>", encoding="utf-8")
    index_collection(library, tmp_path / "c")
    alpha = _games(library)["Alpha Quest (USA)"]
    job = migration.start_preview(library, {"source": "gamelist", "root": str(tmp_path / "c")}, sync=True)
    migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True)
    meta = library.db.get_metadata(alpha)
    assert meta["name"] == "Alpha" and meta["enrichment_state"] == "pending"
    assert {a["kind"] for a in library.db.list_art(alpha)} == {"boxart", "screenshot", "title_screen"}
    # what a normal scrape run picks up: everything not yet enriched
    pending = {g["id"] for g in library.db.list_games() if g["enrichment_state"] != "enriched"}
    assert alpha in pending


def test_a_complete_import_counts_as_enriched(env) -> None:
    library, root = env
    alpha = _games(library)["Alpha Quest (USA)"]
    xml = root / "roms" / "snes" / "gamelist.xml"
    text = xml.read_text(encoding="utf-8").replace(
        "<manual>", "<titleshot>./images/Alpha Quest (USA)-marquee.png</titleshot><manual>", 1)
    xml.write_text(text, encoding="utf-8")
    job = _preview(library, root)
    migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True)
    assert library.db.get_metadata(alpha)["enrichment_state"] == "enriched"
    assert (library.db.get_metadata(_games(library)["Gamma Kart (Japan)"]) or {}).get("enrichment_state") != "enriched"


def test_a_folder_entry_never_lands_on_a_game_inside_it(tmp_path: Path, library: GamesLibrary) -> None:
    """batocera writes <folder> entries for directories ("Hacks"): with one
    owned game inside, it must not rename that game. a game kept as a folder
    matches only when everything owned under it is one game"""
    games = _games(library)
    snes = tmp_path / "c" / "roms" / "snes"
    (snes / "Hacks").mkdir(parents=True)
    (snes / "Alpha (USA)").mkdir()
    with library.db.connect() as conn:
        rom_of = {r[1]: r[0] for r in conn.execute("SELECT id, game_id FROM game_roms")}
    (snes / "Hacks" / "hack.sfc").write_bytes(b"h")
    library.db.record_external_file(rom_of[games["Gamma Kart (Japan)"]], str(snes / "Hacks" / "hack.sfc"),
                                    archive_member=None, size=1, sha1="x")
    (snes / "Alpha (USA)" / "a.sfc").write_bytes(b"a")
    library.db.record_external_file(rom_of[games["Alpha Quest (USA)"]], str(snes / "Alpha (USA)" / "a.sfc"),
                                    archive_member=None, size=1, sha1="x")
    (snes / "gamelist.xml").write_text(
        "<gameList><folder><path>./Hacks</path><name>Hacks</name><image>./x.png</image></folder>"
        "<game><path>./Alpha (USA)</path><name>Alpha from folder</name></game></gameList>", encoding="utf-8")
    job = migration.start_preview(library, {"source": "gamelist", "root": str(tmp_path / "c")}, sync=True)
    rows = {r["path"]: r for r in migration.preview_rows(job)["rows"]}
    assert rows["Hacks"]["status"] == "folder_entry" and rows["Hacks"]["game_id"] is None
    assert rows["Alpha (USA)"]["status"] == "matched" and rows["Alpha (USA)"]["how"] == "folder"
    migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True)
    assert (library.db.get_metadata(games["Gamma Kart (Japan)"]) or {}).get("name") is None


def test_a_mixed_folder_game_is_ambiguous(tmp_path: Path, library: GamesLibrary) -> None:
    games = _games(library)
    snes = tmp_path / "c" / "roms" / "snes"
    (snes / "Mixed").mkdir(parents=True)
    with library.db.connect() as conn:
        rom_of = {r[1]: r[0] for r in conn.execute("SELECT id, game_id FROM game_roms")}
    for name, game in (("b.sfc", "Beta Saga (Europe) (Rev 1)"), ("c.sfc", "Gamma Kart (Japan)")):
        (snes / "Mixed" / name).write_bytes(b"m")
        library.db.record_external_file(rom_of[games[game]], str(snes / "Mixed" / name),
                                        archive_member=None, size=1, sha1="x")
    (snes / "gamelist.xml").write_text(
        "<gameList><game><path>./Mixed</path><name>Mixed</name></game></gameList>", encoding="utf-8")
    job = migration.start_preview(library, {"source": "gamelist", "root": str(tmp_path / "c")}, sync=True)
    [row] = migration.preview_rows(job)["rows"]
    assert row["status"] == "ambiguous" and len(row["candidates"]) == 2


@pytest.mark.parametrize("make", ["long_comment", "utf16", "billion_laughs", "external"])
def test_entity_declarations_are_refused_wherever_they_hide(tmp_path: Path, make: str) -> None:
    folder = tmp_path / "snes"
    folder.mkdir()
    xml = folder / "gamelist.xml"
    body = '<gameList><game><path>./a.sfc</path><name>&x;</name></game></gameList>'
    if make == "long_comment":
        xml.write_text('<?xml version="1.0"?><!--' + " " * 20000 + '--><!DOCTYPE g [<!ENTITY x "boom">]>'
                       + body, encoding="utf-8")
    elif make == "utf16":
        xml.write_bytes(('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE g [<!ENTITY x "boom">]>'
                         + body).encode("utf-16"))
    elif make == "billion_laughs":
        ents = '<!ENTITY a "lol">' + "".join(
            f'<!ENTITY {chr(98 + i)} "{("&" + chr(97 + i) + ";") * 10}">' for i in range(8))
        xml.write_text(f'<?xml version="1.0"?><!DOCTYPE g [{ents}<!ENTITY x "&i;">]>' + body, encoding="utf-8")
    else:
        secret = tmp_path / "secret.txt"
        secret.write_text("s3cret", encoding="utf-8")
        xml.write_text(f'<?xml version="1.0"?><!DOCTYPE g [<!ENTITY x SYSTEM "file://{secret}">]>' + body,
                       encoding="utf-8")
    src = SystemSource(folder="snes", system="snes", gamelist=str(xml), rom_dir=str(folder))
    with pytest.raises(GamelistError, match="entities"):
        parse_file(src, [])


def test_a_utf16_gamelist_without_entities_reads(tmp_path: Path) -> None:
    folder = tmp_path / "snes"
    folder.mkdir()
    xml = folder / "gamelist.xml"
    xml.write_bytes('<?xml version="1.0" encoding="UTF-16"?><gameList><game><path>./a.sfc</path>'
                    '<name>Ünïcode</name></game></gameList>'.encode("utf-16"))
    [entry] = parse_file(SystemSource(folder="snes", system="snes", gamelist=str(xml), rom_dir=str(folder)), [])
    assert entry.fields["name"] == "Ünïcode"


def test_watch_only_profiles_see_pictures_in_place_not_videos(env) -> None:
    from flask import g

    library, root = env
    alpha = _games(library)["Alpha Quest (USA)"]
    job = _preview(library, root)
    migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True)
    art = {a["kind"]: gamesapi.art_url(a["local_path"]) for a in library.db.list_art(alpha)}
    gamesapi._games_library = library
    try:
        app = Flask(__name__)

        @app.before_request
        def _watch_only():
            g.perms = {"games.access": False}

        app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
        c = app.test_client()
        assert c.get(art["boxart"]).status_code == 200
        assert c.get(art["video"]).status_code == 403
        assert c.get(art["manual"]).status_code == 403
    finally:
        gamesapi._games_library = None


def test_a_reference_no_game_uses_is_not_served_and_is_pruned(env) -> None:
    library, root = env
    alpha = _games(library)["Alpha Quest (USA)"]
    job = _preview(library, root)
    migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True)
    key = media_refs.ref_key_of(library.db.art_for(alpha, "video")["local_path"])
    assert media_refs.file_for_key(library.db, key)[1] == "ok"
    with library.db.connect() as conn:
        conn.execute("DELETE FROM game_art WHERE game_id = ? AND kind = 'video'", (alpha,))
        conn.commit()
    assert media_refs.file_for_key(library.db, key) == (None, "missing")
    media_refs.verify_refs(library.db)
    assert media_refs.lookup(library.db, key) is None
    assert (root / "roms" / "snes" / "videos" / "Alpha Quest (USA)-video.mp4").exists()


def test_containment_is_case_insensitive_on_windows(monkeypatch) -> None:
    import ntpath

    monkeypatch.setattr(media_refs, "_path", ntpath)
    assert media_refs._within("C:\\Roms\\snes\\a.png", "c:\\roms")
    assert not media_refs._within("C:\\Other\\a.png", "c:\\roms")


def test_the_overview_does_not_hang_on_a_dead_mount(library: GamesLibrary, monkeypatch, tmp_path: Path) -> None:
    import time

    calls = []

    def slow(path):
        calls.append(path)
        time.sleep(3)
        return True

    monkeypatch.setattr(media_refs, "root_reachable", slow)
    media_refs._reach_cache.clear()
    media_refs.save_roots(library.db, {"nfs": str(tmp_path / "nfs")})
    started = time.monotonic()
    out = media_refs.summary(library.db)
    assert time.monotonic() - started < 2.5
    assert out["roots"] == [{"id": "nfs", "path": str(tmp_path / "nfs"), "reachable": None}]
    # asking again doesn't start a second check while one is running
    media_refs.summary(library.db)
    assert calls == [str(tmp_path / "nfs")]


def test_verify_checks_each_root_once(env, monkeypatch) -> None:
    library, root = env
    job = _preview(library, root)
    migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True)
    calls = []
    real = media_refs.root_reachable

    def counted(path):
        calls.append(path)
        return real(path)

    monkeypatch.setattr(media_refs, "root_reachable", counted)
    assert media_refs.verify_refs(library.db)["counts"]["ok"] == 5
    assert len(calls) == 1


def test_one_bad_record_does_not_undo_the_batch(env, monkeypatch) -> None:
    library, root = env
    games = _games(library)
    job = _preview(library, root)
    real = migration._settle_state

    def boom(conn, gid):
        if gid == games["Gamma Kart (Japan)"]:
            raise RuntimeError("bad row")
        return real(conn, gid)

    monkeypatch.setattr(migration, "_settle_state", boom)
    res = migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True).result
    assert res["games"] == 1 and len(res["errors"]) == 1
    assert library.db.get_metadata(games["Alpha Quest (USA)"])["summary"] == "The first quest."
    # the failed record left nothing half written
    assert (library.db.get_metadata(games["Gamma Kart (Japan)"]) or {}).get("summary") is None


def _write_lock_free(db_path) -> bool:
    """can another connection take the write lock right now"""
    import sqlite3

    probe = sqlite3.connect(str(db_path), timeout=0)
    try:
        probe.execute("BEGIN IMMEDIATE")
        probe.rollback()
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        probe.close()


def test_copies_happen_outside_any_write_transaction(env, monkeypatch) -> None:
    library, root = env
    seen = []
    real = media_refs.copy_into_managed

    def probing(src, kind, db=None):
        seen.append(_write_lock_free(library.db.database_path))
        return real(src, kind, db)

    monkeypatch.setattr(media_refs, "copy_into_managed", probing)
    # Gamma's picture exists too: its copy comes after Alpha's writes
    (root / "roms" / "snes" / "images" / "Gamma-missing.png").write_bytes(PNG_BYTES)
    job = _preview(library, root)
    res = migration.start_apply(library, job.id, {"mode": "import_only", "media_mode": "copy"}, sync=True).result
    assert res["media_added"] == 6 and len(seen) == 6 and all(seen)


def test_a_transaction_sqlite_rolled_back_itself_is_survived(env, monkeypatch) -> None:
    """a full disk makes sqlite roll the whole transaction back: the record
    that hit it (and any earlier one in the batch) is reported, the rest go on"""
    import sqlite3

    library, root = env
    games = _games(library)
    job = _preview(library, root)
    real = migration._settle_state

    def disk_full(conn, gid):
        if gid == games["Alpha Quest (USA)"]:
            conn.rollback()  # what sqlite does on SQLITE_FULL
            raise sqlite3.OperationalError("database or disk is full")
        return real(conn, gid)

    monkeypatch.setattr(migration, "_settle_state", disk_full)
    out = migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True)
    assert out.status == "done"
    res = out.result
    assert any("Alpha" in e and "OperationalError" in e for e in res["errors"])
    assert res["games"] == 1
    assert library.db.get_metadata(games["Gamma Kart (Japan)"])["summary"] == "Karts."
    assert (library.db.get_metadata(games["Alpha Quest (USA)"]) or {}).get("summary") is None


def test_an_earlier_record_lost_with_the_batch_is_reported(env, monkeypatch) -> None:
    import sqlite3

    library, root = env
    games = _games(library)
    job = _preview(library, root)
    real = migration._settle_state

    def disk_full(conn, gid):
        if gid == games["Gamma Kart (Japan)"]:
            conn.rollback()
            raise sqlite3.OperationalError("database or disk is full")
        return real(conn, gid)

    monkeypatch.setattr(migration, "_settle_state", disk_full)
    res = migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True).result
    # Alpha was in the same transaction: it's gone too, and says so
    assert any("rolled back with the batch" in e for e in res["errors"])
    assert res["games"] == 0
