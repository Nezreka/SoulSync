"""several versions of one core: a new build never replaces the one before, a
game can be held to either, and an admin's own settings reach the game."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from core.games import core_options as O
from core.games import core_versions as V
from core.games.cores import GamesCoreManager, get_core_spec, host_platform_key
from core.games.settings import GamesSettings
from database.games_database import GamesDatabase

PS2 = get_core_spec("lrps2")
EXT = host_platform_key()[2]
MAGIC = {".dll": b"MZ", ".so": b"\x7fELF"}.get(EXT, b"\xcf\xfa\xed\xfe")


class Http:
    def __init__(self, body=b"", text="", headers=None):
        self.content, self.text, self.headers, self.status_code = body, text, headers or {}, 200

    def get(self, *a, **k):
        return self

    def raise_for_status(self):
        pass


@pytest.fixture
def cores(tmp_path):
    db = GamesDatabase(str(tmp_path / "games.db"))
    return GamesCoreManager(db, GamesSettings(db), cores_dir=tmp_path / "cores")


def _daily(cores, body, day="Mon, 21 Dec 2026 07:26:16 GMT"):
    cores._http = Http(MAGIC + body, headers={"Last-Modified": day})
    return cores.install_core("lrps2", machine="x86_64")


def _game(cores, name="Freekstyle"):
    system = cores.db.upsert_system("ps2", "PlayStation 2")
    with cores.db.connect() as conn:
        gid = conn.execute("INSERT INTO games (system_id, name) VALUES (?, ?)", (system, name)).lastrowid
        conn.commit()
    return gid


def test_an_update_keeps_the_version_before_it(cores):
    first = _daily(cores, b"one", "Fri, 19 Dec 2026 07:00:00 GMT")
    second = _daily(cores, b"two")
    versions = V.view(cores, "lrps2")
    assert [v["label"] for v in versions if v["is_default"]] == ["Daily build, 2026-12-21"]
    assert {v["hash"] for v in versions} == {first["version_hash"], second["version_hash"]}
    assert Path(V.one(cores, first["version_hash"])["installed_path"]).read_bytes() == MAGIC + b"one"
    assert len(V.view(cores, "lrps2")) == 2 and _daily(cores, b"two") and len(V.view(cores, "lrps2")) == 2


def test_the_core_from_before_versions_is_one_of_them(cores, tmp_path):
    old = tmp_path / f"pcsx2_libretro{EXT}"
    old.write_bytes(b"old")
    with cores.db.connect() as conn:
        conn.execute("INSERT INTO game_cores (core_id, system_code, installed_path, version_hash, installed_at) "
                     "VALUES ('lrps2', 'ps2', ?, 'abc', '2026-12-19T00:00:00Z')", (str(old),))
        conn.commit()
    _daily(cores, b"new")
    assert old.read_bytes() == b"old" and V.one(cores, "abc")["installed_path"] == str(old)


def test_a_game_is_held_to_a_version_and_the_rest_are_not(cores):
    old = _daily(cores, b"works")["version_hash"]
    new = _daily(cores, b"broken")["version_hash"]
    game, other = _game(cores), _game(cores, "Burnout")
    cores.set_game_override(game, {"core_version_hash": old})
    assert cores.resolve_core_for_game(game, "ps2")["version_hash"] == old
    assert Path(cores.resolve_core_for_game(game, "ps2")["installed_path"]).read_bytes() == MAGIC + b"works"
    assert cores.resolve_core_for_game(other, "ps2")["version_hash"] == new
    assert [v["games"] for v in V.view(cores, "lrps2") if v["hash"] == old] == [[{"id": game, "name": "Freekstyle"}]]
    # held: it can't be removed from under the game, and saving something else keeps it
    with pytest.raises(V.CoreInUse, match="Freekstyle"):
        V.remove(cores, PS2, old)
    assert cores.set_game_override(game, {"crt_shader": "none"})["core_version_hash"] == old
    cores.set_game_override(game, {"core_version_hash": None})
    V.remove(cores, PS2, old)
    assert cores.resolve_core_for_game(game, "ps2")["version_hash"] == new


def test_picking_another_emulator_lets_go_of_the_version_and_settings(cores):
    old = _daily(cores, b"works")["version_hash"]
    game = _game(cores)
    cores.set_game_override(game, {"core_version_hash": old, "core_settings": {"speed": "50%"}, "crt_shader": "none"})
    now = cores.set_game_override(game, {"core_id": "swanstation"})
    assert (now["core_version_hash"], now["core_settings"], now["crt_shader"]) == (None, {}, "none")


def test_a_held_version_that_vanished_falls_back_to_the_default(cores):
    old = _daily(cores, b"works")["version_hash"]
    new = _daily(cores, b"newer")["version_hash"]
    game = _game(cores)
    cores.set_game_override(game, {"core_version_hash": old})
    Path(V.one(cores, old)["installed_path"]).unlink()
    assert cores.resolve_core_for_game(game, "ps2")["version_hash"] == new


def test_removing_the_default_hands_it_to_the_newest_left(cores):
    old, new = _daily(cores, b"a")["version_hash"], _daily(cores, b"b")["version_hash"]
    V.remove(cores, PS2, new)
    assert cores.get_installed_core("lrps2")["version_hash"] == old
    cores.remove_core("lrps2")
    assert V.view(cores, "lrps2") == [] and cores.get_installed_core("lrps2") is None


def test_a_version_being_played_stays(cores):
    v = _daily(cores, b"a")["version_hash"]
    game = _game(cores)
    with cores.db.connect() as conn:
        conn.execute("INSERT INTO game_sessions (id, game_id, system_code, core_id, core_version_hash, host_profile_id, "
                     "state) VALUES ('s', ?, 'ps2', 'lrps2', ?, 1, 'playing')", (game, v))
        conn.commit()
    with pytest.raises(V.CoreInUse):
        V.remove(cores, PS2, v)


def test_only_a_core_for_this_server_is_taken(cores):
    wrong = b"\x7fELF" if MAGIC == b"MZ" else b"MZ"
    for bad in (b"", b"<html>not found</html>", wrong + b"xx"):
        with pytest.raises(ValueError):
            V.checked_library(bad)
    assert V.checked_library(MAGIC + b"core") == MAGIC + b"core"
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as z:
        z.writestr(f"other_libretro{EXT}", b"no")
        z.writestr(f"cores/pcsx2_libretro{EXT}", b"yes")
    assert V.library_in(packed.getvalue(), PS2) == b"yes"


def test_the_releases_newest_first():
    page = "".join(f'<a href="/stable/{v}/">{v}</a>' for v in ("1.9.0", "1.22.2", "1.10.0", "1.22.0"))
    assert V.releases(Http(text=page)) == ["1.22.2", "1.22.0", "1.10.0", "1.9.0"]


def test_a_release_is_added_beside_the_default(cores, monkeypatch):
    now = _daily(cores, b"daily")["version_hash"]
    monkeypatch.setattr(V, "from_release", lambda m, s, r, p=None: MAGIC + b"stable")
    monkeypatch.setattr(V.threading.Thread, "start", lambda self: self.run())
    V.start_release(cores, PS2, "1.22.2")
    assert V.job("lrps2")["state"] == "done"
    assert {(v["label"], v["is_default"]) for v in V.view(cores, "lrps2")} >= {("RetroArch 1.22.2", False)}
    assert cores.get_installed_core("lrps2")["version_hash"] == now
    monkeypatch.setattr(V, "from_release", lambda *a: b"<html>")
    assert V.start_release(cores, PS2, "1.22.2") and V.job("lrps2")["state"] == "failed"


# ── settings ─────────────────────────────────────────────────────────────

LISTED = [{"key": "speed", "label": "EE speed", "default": "100%", "values": ["50%", "100%", "180%"]},
          {"key": "fix", "label": "", "default": "disabled", "values": ["disabled", "enabled"]}]


def test_settings_are_ones_the_core_has():
    assert O.checked(LISTED, {"speed": "180%", "fix": ""}) == {"speed": "180%"}
    for bad in ({"nope": "1"}, {"speed": "9000%"}, ["speed"]):
        with pytest.raises(ValueError):
            O.checked(LISTED, bad)
    # another version may have dropped one, or renamed its values
    assert O.still_offered({"speed": ["100%"]}, {"speed": "180%", "fix": "enabled"}) == {}


def test_a_games_settings_win_over_the_emulators(cores):
    _daily(cores, b"core")
    game, other = _game(cores), _game(cores, "Burnout")
    cores.save_core_settings("lrps2", {"speed": "180%", "fix": "enabled"})
    cores.set_game_override(game, {"core_settings": {"speed": "50%"}})
    assert cores.resolve_core_for_game(game, "ps2")["settings"] == {"speed": "50%", "fix": "enabled"}
    assert cores.resolve_core_for_game(other, "ps2")["settings"] == {"speed": "180%", "fix": "enabled"}
    cores.set_game_override(game, {"crt_shader": "none"})
    assert cores.get_game_override(game)["core_settings"] == {"speed": "50%"}
    assert json.loads(json.dumps(cores.get_game_override(game)))["core_settings"]


def test_the_games_page_is_told_what_was_picked(tmp_path):
    """the save worked and the page still said Default: it wasn't told"""
    from core.games.service import GamesLibrary
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    lib.cores._cores_dir = tmp_path / "cores"
    held = _daily(lib.cores, b"works")["version_hash"]
    game = _game(lib.cores)
    lib.cores.set_game_override(game, {"core_version_hash": held, "core_settings": {"speed": "50%"}})
    told = lib.title_detail("ps2", str(game))["play_override"]
    assert (told["core_version_hash"], told["core_settings"]) == (held, {"speed": "50%"})
