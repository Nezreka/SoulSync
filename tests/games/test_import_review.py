"""Mixed-system previews, explicitly approved copies, and inbox cleanup."""
import hashlib
import zipfile

import pytest

from core.games.import_review import accept
from tests.games.conftest import rom_bytes_for


@pytest.fixture
def inbox(library, tmp_path):
    source = tmp_path / "inbox"
    source.mkdir()
    library.settings.update({"library_folder": str(tmp_path / "library"), "import_folder": str(source)})
    return source


def _game(lib, code, name, data):
    sid = lib.db.upsert_system(code, code)
    with lib.db.connect() as conn:
        gid = conn.execute("INSERT INTO games(system_id,name) VALUES (?,?)", (sid, name)).lastrowid
        conn.execute("INSERT INTO game_roms(game_id,name,size,sha1) VALUES (?,?,?,?)",
                     (gid, name + ".iso", len(data), hashlib.sha1(data).hexdigest()))
    return gid


def test_mixed_folder_moves_only_new_verified_files(library, inbox, tmp_path):
    _game(library, "ps2", "Wizard", b"ps2 bytes")
    (inbox / "untitled.iso").write_bytes(b"ps2 bytes")
    (inbox / "other.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    (inbox / "unknown.iso").write_bytes(b"mystery")
    preview = library.preview_import(inbox, "auto")
    assert {i["system"] for i in preview["items"] if i["status"] == "verified"} == {"ps2", "snes"}
    assert len(list(inbox.iterdir())) == 3
    report = library.run_import(inbox, "auto")
    assert report["moved"] == 2
    assert (tmp_path / "library/ps2/Wizard.iso").read_bytes() == b"ps2 bytes"
    assert list(inbox.iterdir()) == [inbox / "unknown.iso"]
    (inbox / "again.iso").write_bytes(b"ps2 bytes")
    assert library.run_import(inbox, "auto")["moved"] == 0
    assert (inbox / "again.iso").exists()


def test_disc_evidence_and_explicit_import(library, inbox, monkeypatch):
    gid = _game(library, "xbox", "Fable (USA, Europe)", b"complete disc")
    _game(library, "ps2", "Fable (USA, Europe)", b"other disc")
    path = inbox / "Fable (USA, Europe).iso"
    path.write_bytes(b"trimmed")
    monkeypatch.setattr("core.games.import_review.base_title_id",
                        lambda p, code: "4D53000D" if code == "xbox" else None)
    row, = library.preview_import(inbox, "auto")["items"]
    assert row["game_id"] == gid and row["system"] == "xbox" and "4D53000D" in row["reason"]
    assert library.run_import(inbox, "auto")["counts"]["imported"] == 0
    result = accept(library, inbox, "auto", row)
    assert result["unchecked"] and result["moved"] and not path.exists()
    owned, = library.db.owned_files_for_game(gid)
    assert owned["unchecked"] and "Unverified" in owned["path"]
    assert owned["sha1"] == hashlib.sha1(b"trimmed").hexdigest()


def test_manual_safety_and_custom_folder(library, inbox, tmp_path):
    root = tmp_path / "custom"
    root.mkdir()
    path = root / "mystery.iso"
    path.write_bytes(b"disc data")
    gid = _game(library, "ps2", "Wizard", b"original")
    row, = library.preview_import(root, "auto")["items"]
    assert row["game_id"] is None
    row["game_id"] = gid
    for edit in [{"relative_path": "../mystery.iso"}, {"sha1": "0"*40},
                 {"game_id": library.search_catalog("Alpha")[0]["id"]}]:
        with pytest.raises(ValueError):
            accept(library, root, "auto", {**row, **edit})
    assert not accept(library, root, "auto", row)["moved"]
    with pytest.raises(ValueError, match="already owned"):
        accept(library, root, "auto", row)
    assert path.read_bytes() == b"disc data"
    path.write_bytes(b"changed bytes")
    with pytest.raises(ValueError, match="stale"):
        accept(library, root, "auto", row)


def test_partial_archive_and_failed_copy_survive(library, inbox, tmp_path):
    archive = inbox / "games.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("good.sfc", rom_bytes_for("Alpha Quest (USA)"))
        z.writestr("unknown.sfc", b"not in dat")
    target = tmp_path / "library/snes"
    target.mkdir(parents=True)
    (target / "Gamma Kart (Japan).sfc").write_bytes(b"unrelated file")
    other = inbox / "kart.sfc"
    other.write_bytes(rom_bytes_for("Gamma Kart (Japan)"))
    report = library.run_import(inbox, "auto")
    assert report["counts"]["failed"] == 1 and report["moved"] == 0
    assert archive.exists() and other.exists()
    assert (target / "Gamma Kart (Japan).sfc").read_bytes() == b"unrelated file"


def test_ambiguous_hash_is_not_automatically_assigned(library, inbox):
    _game(library, "ps2", "Title", b"same")
    _game(library, "xbox", "Title", b"same")
    (inbox / "disc.iso").write_bytes(b"same")
    assert library.preview_import(inbox, "auto")["counts"]["verified"] == 0
    assert library.preview_import(inbox, "xbox")["counts"]["verified"] == 1
