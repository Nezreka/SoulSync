"""Every game's save is the player's own, wherever its core keeps it.

The PS2 core kept one memory card for every game and every profile, in a
folder no backup covers: anybody could write over anybody's save, 8 MB fill up
after a few games, and then nobody saves. bsnes writes a file named after the
game's and tells nobody: no backup had it, and on the other Super Nintendo
core (or once the game was renamed) the game started without its save.
"""

from __future__ import annotations

import gzip
import os
import struct
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.games import saves as saves_mod
from core.games.core_options import overrides_for
from core.games.cores import CORE_CATALOG
from core.games.ps2_card import MAGIC, blank_card, has_saves
from core.games.sessions import ConcurrencyLimitError
from tests.games.test_games_session_control import _app
from tests.games.test_games_session_liveness import two_games  # noqa: F401

SHARED = Path("pcsx2", "memcards", "Mcd001.ps2")
RAW_PAGE = 528
ROOT_FOLDER = 82 * RAW_PAGE


def _card(note: bytes = b"") -> bytes:
    """a card a game has saved on: a third entry in its root folder"""
    card = bytearray(blank_card(0))
    struct.pack_into("<I", card, ROOT_FOLDER + 4, 3)
    card[600 * RAW_PAGE:600 * RAW_PAGE + len(note)] = note
    return bytes(card)


def _put(path: Path, data: bytes, age: float = 0.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (time.time() - age, time.time() - age))
    return path


def _ps2(saves, game: int, *, pid: int = 1, rom: str = "Alpha Quest (USA).iso", shared: Path | None = None) -> Path:
    console = shared.parents[2] if shared else None  # its folder, with the card all games shared
    return saves.ready_save(pid, game, system="ps2", core_id="lrps2", launch_path=rom, system_dir=console)


def _snes(saves, game: int, core: str, rom: str = "alpha.sfc") -> Path:
    return saves.ready_save(1, game, system="snes", core_id=core, launch_path=rom)


# ── the card itself ───────────────────────────────────────────────────────

def test_a_new_card_is_what_a_console_formats():
    card = blank_card(0)
    assert len(card) == 16384 * RAW_PAGE and card.startswith(MAGIC + b"1.2.0.0")
    # page size, pages in a cluster and a block, clusters, where files start and end
    assert struct.unpack_from("<HHHHIII", card, 40) == (512, 2, 16, 0xFF00, 8192, 41, 8135)
    # the check bytes a real console wrote behind the same first page
    assert card[512:528].hex() == "07344b777f7f25710e777f7f00000000"
    page = lambda n: card[n * RAW_PAGE:n * RAW_PAGE + 512]  # noqa: E731
    assert struct.unpack("<33I", page(16)[:132]) == (*range(9, 41), 0xFFFFFFFF)
    fat = struct.unpack("<8192I", b"".join(page(n) for n in range(18, 82)))
    assert fat[0] == 0xFFFFFFFF and set(fat[1:8135]) == {0x7FFFFFFF} and set(fat[8135:]) == {0xFFFFFFFF}
    assert page(82)[64:66] == b".\0" and page(83)[64:67] == b"..\0"
    # what isn't in use is erased, check bytes and all
    assert set(card[84 * RAW_PAGE:]) == {0xFF}


def test_a_card_says_whether_anything_was_saved_on_it():
    assert not has_saves(blank_card()) and has_saves(_card())
    for junk in (b"", MAGIC, b"\xff" * 9000, blank_card()[:40_000]):
        assert not has_saves(junk)


# ── a card per game and profile ───────────────────────────────────────────

def test_the_core_is_told_to_keep_a_card_per_game():
    offered = {"pcsx2_shared_memory_cards": ["disabled", "enabled"]}
    assert overrides_for("lrps2", offered, stream_height=1080, enhanced=False, intro=False) == {
        "pcsx2_shared_memory_cards": "disabled"}


def test_a_ps2_game_starts_with_a_formatted_card_of_its_own(two_games):  # noqa: F811
    library, alpha, beta = two_games
    mine, theirs = _ps2(library.saves, alpha), _ps2(library.saves, alpha, pid=2)
    other = _ps2(library.saves, beta, rom="Beta Saga.chd")
    # the name the core gives it, in the player's own folder (which the app's backup takes)
    assert mine == library.saves.sram_file(1, alpha).with_name("Alpha Quest (USA).ps2")
    assert len({mine, theirs, other}) == 3
    for card in (mine, theirs, other):
        assert card.read_bytes().startswith(MAGIC) and not has_saves(card.read_bytes())
    # nothing is saved on it yet, and the save manager doesn't say there is
    assert library.saves.note_sram(1, alpha, mine) is None and library.saves.backup_save(1, alpha) is None


def test_a_game_played_on_the_shared_card_brings_it_along(two_games, tmp_path):  # noqa: F811
    library, alpha, beta = two_games
    shared = _put(tmp_path / SHARED, _card(b"everybody's"), age=600)
    library.sessions.end_session(library.sessions.start_session(alpha)["session"]["id"])
    card = _ps2(library.saves, alpha, shared=shared)
    assert card.read_bytes() == shared.read_bytes() == _card(b"everybody's")
    # one this profile never played starts clean, and so does another profile
    assert not has_saves(_ps2(library.saves, beta, rom="beta.iso", shared=shared).read_bytes())
    assert not has_saves(_ps2(library.saves, alpha, pid=2, shared=shared).read_bytes())
    # played on: the shared card is never copied over it again, newer or not
    _put(card, _card(b"mine, later"), age=300)
    _put(shared, _card(b"somebody else's"))
    assert _ps2(library.saves, alpha, shared=shared).read_bytes() == _card(b"mine, later")


def test_a_shared_card_nobody_saved_on_is_not_worth_copying(two_games, tmp_path):  # noqa: F811
    library, alpha, _ = two_games
    library.sessions.end_session(library.sessions.start_session(alpha)["session"]["id"])
    shared = _put(tmp_path / SHARED, b"\xff" * len(blank_card()))
    assert _ps2(library.saves, alpha, shared=shared).read_bytes().startswith(MAGIC)


def test_a_renamed_game_keeps_its_card(two_games):  # noqa: F811
    library, alpha, _ = two_games
    old = _put(_ps2(library.saves, alpha), _card(b"40 hours"), age=60)
    library.saves.note_sram(1, alpha, old)
    new = _ps2(library.saves, alpha, rom="Alpha Quest.iso")
    assert new.name == "Alpha Quest.ps2" and new.read_bytes() == old.read_bytes()


def test_a_cards_backup_is_small_and_brings_it_back(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    card = _put(_ps2(saves, alpha), _card(b"day one"), age=600)
    assert saves.note_sram(1, alpha, card)["size"] == len(blank_card())
    assert saves.backup_all_saves()["backed_up"] == 1 and saves.backup_all_saves()["backed_up"] == 0
    backup = saves.list_backups(1, alpha)[0]
    file = Path(backup["backup_path"])
    assert file.name.endswith(".ps2.gz") and file.stat().st_size < 100_000
    assert gzip.decompress(file.read_bytes()) == _card(b"day one") and backup["size"] == len(blank_card())

    _put(card, _card(b"day two"))
    saves.restore_backup(backup["id"])
    # where the core looks for it, and nowhere else
    assert card.read_bytes() == _card(b"day one") and _ps2(saves, alpha) == card
    assert sorted(p.name for p in card.parent.iterdir()) == [card.name]
    undo = next(b for b in saves.list_backups(1, alpha) if b["reason"] == "before restore")
    saves.restore_backup(undo["id"])
    assert card.read_bytes() == _card(b"day two")


def test_a_card_comes_back_even_when_its_file_is_gone(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    card = _put(_ps2(saves, alpha), _card(b"kept"))
    saves.note_sram(1, alpha, card)
    backup = saves.backup_save(1, alpha)
    card.unlink()
    saves.restore_backup(backup["id"])
    assert _ps2(saves, alpha).read_bytes() == _card(b"kept")


def test_a_backup_that_cant_be_read_changes_nothing(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    card = _put(_ps2(saves, alpha), _card(b"now"))
    saves.note_sram(1, alpha, card)
    backup = saves.backup_save(1, alpha)
    whole = Path(backup["backup_path"]).read_bytes()
    for broken in (whole[:-300], b"not a zip"):
        Path(backup["backup_path"]).write_bytes(broken)
        with pytest.raises(ValueError, match="Nothing was changed"):
            saves.restore_backup(backup["id"])
    assert card.read_bytes() == _card(b"now")


# ── one save on both Super Nintendo cores ─────────────────────────────────

def test_a_save_follows_the_game_to_the_other_snes_core(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    ours, bsnes = saves.sram_file(1, alpha), saves.sram_file(1, alpha).with_name("alpha.srm")
    assert _snes(saves, alpha, "bsnes") == bsnes and not bsnes.exists()  # nothing saved: nothing made
    _put(bsnes, b"on bsnes", age=600)
    assert _snes(saves, alpha, "snes9x") == ours and ours.read_bytes() == b"on bsnes"
    _put(ours, b"on snes9x", age=300)
    assert _snes(saves, alpha, "bsnes").read_bytes() == b"on snes9x"
    # the save it took the place of is still there to go back to
    kept = saves.list_backups(1, alpha)
    assert [b["reason"] for b in kept] == ["older save"]
    assert Path(kept[0]["backup_path"]).read_bytes() == b"on bsnes"


def test_the_newest_save_is_never_written_over(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    ours, bsnes = saves.sram_file(1, alpha), saves.sram_file(1, alpha).with_name("alpha.srm")
    _put(ours, b"old", age=600)
    _put(bsnes, b"new", age=5)
    assert _snes(saves, alpha, "bsnes").read_bytes() == b"new" and ours.read_bytes() == b"old"
    # a newer file with nothing in it isn't a save
    _put(ours, b"")
    assert _snes(saves, alpha, "bsnes").read_bytes() == b"new" and saves.list_backups(1, alpha) == []


def test_another_consoles_game_of_the_same_name_is_left_alone(two_games):  # noqa: F811
    """No-Intro has a Donkey Kong Country (USA) for the SNES and one for the GBA"""
    library, alpha, _ = two_games
    saves = library.saves
    _put(saves.sram_file(1, alpha).with_name("Donkey Kong Country (USA).srm"), b"the snes one")
    gba = saves.ready_save(1, alpha, system="gba", core_id="mgba", launch_path="Donkey Kong Country (USA).gba")
    assert gba == saves.sram_file(1, alpha) and not gba.exists()


# ── through a session ─────────────────────────────────────────────────────

def test_a_bsnes_save_is_recorded_and_backed_up(two_games):  # noqa: F811
    library, alpha, _ = two_games
    session = library.sessions.start_session(alpha)["session"]["id"]
    save = library.sessions.get_host(session).save_file
    assert save.suffix == ".srm" and save != library.saves.sram_file(1, alpha)
    _put(save, b"the core wrote this at the end")
    library.sessions.end_session(session)
    assert library.saves.read_sram(1, alpha) == b"the core wrote this at the end"
    assert library.saves.backup_all_saves()["backed_up"] == 1
    assert library.sessions.start_session(alpha, instant_resume=True)["resumed_from"] in ("sram", "instant_resume")


@pytest.fixture
def ps2_core(two_games, monkeypatch):  # noqa: F811
    """the first game on the PS2 core, whose settings are ``chosen``"""
    from core.games import core_options, sessions
    from core.games.cores import CORE_CATALOG

    library, alpha, _ = two_games
    spec = next(s for s in CORE_CATALOG if s.core_id == "lrps2")
    chosen: dict[str, str] = {}
    monkeypatch.setattr(library.cores, "resolve_core_for_game", lambda *_a, **_k: {
        "spec": spec, "version_hash": "h", "installed_path": "pcsx2_libretro.dll",
        "serialization_verified": True, "settings": chosen})
    monkeypatch.setattr(core_options, "declared_options", lambda *_a, **_k: {
        "pcsx2_shared_memory_cards": ["disabled", "enabled"]})
    seen: list[dict] = []
    real = sessions.spawn_emu_host
    monkeypatch.setattr(sessions, "spawn_emu_host", lambda **kw: seen.append(kw) or real(**{**kw, "allow_native": False}))
    library.sessions._allow_native_host = True
    return SimpleNamespace(library=library, game=alpha, chosen=chosen, seen=seen)


def test_a_ps2_session_plays_on_its_own_card(ps2_core):
    sid = ps2_core.library.sessions.start_session(ps2_core.game)["session"]["id"]
    asked = ps2_core.seen[0]
    card = ps2_core.library.sessions.get_host(sid).save_file
    assert asked["core_options"]["pcsx2_shared_memory_cards"] == "disabled"
    # the core makes the name from the game's: it has to be this one, in the folder it's given
    assert card == Path(asked["save_dir"]).resolve() / f"{Path(asked['rom_launch_path']).stem}.ps2"
    assert card.read_bytes().startswith(MAGIC)
    _put(card, _card(b"saved in the game"))
    ps2_core.library.sessions.end_session(sid)
    assert ps2_core.library.saves.read_sram(1, ps2_core.game) == _card(b"saved in the game")


def test_an_admin_who_wants_one_card_for_all_games_keeps_it(ps2_core):
    ps2_core.chosen["pcsx2_shared_memory_cards"] = "enabled"
    sid = ps2_core.library.sessions.start_session(ps2_core.game)["session"]["id"]
    assert ps2_core.seen[0]["core_options"]["pcsx2_shared_memory_cards"] == "enabled"
    assert ps2_core.library.sessions.get_host(sid).save_file is None
    assert not list(ps2_core.library.saves.saves_dir.rglob("*.ps2"))


def test_a_save_that_cant_be_made_ready_says_why_and_holds_no_slot(ps2_core, monkeypatch):
    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(saves_mod, "write_whole", full)
        with pytest.raises(ValueError, match="No space left on device.*saves folder") as why:
            ps2_core.library.sessions.start_session(ps2_core.game)
    assert not isinstance(why.value, ConcurrencyLimitError) and ps2_core.seen == []
    assert ps2_core.library.sessions.start_session(ps2_core.game)["session"]["state"] == "playing"


def test_a_resume_whose_file_is_gone_says_so(two_games):  # noqa: F811
    """the game started from the beginning and nobody said why"""
    library, alpha, _ = two_games
    session = library.sessions.start_session(alpha)["session"]
    library.sessions.end_session(session["id"])
    library.saves.save_state(
        profile_id=1, game_id=alpha, core_id=session["core_id"], core_version_hash=session["core_version_hash"],
        payload=b"where i was", kind="instant_resume")
    for state in library.saves.list_states(1, alpha):
        Path(state["state_path"]).unlink()
    again = library.sessions.start_session(alpha)
    assert again["resumed_from"] == "cold_boot" and again["toast"] == saves_mod.GONE_TOAST
    # and a game that was never left says nothing
    library.sessions.end_session(again["session"]["id"])
    assert library.sessions.start_session(two_games[2])["toast"] is None


# ── the cores that name their save after the game ─────────────────────────

def test_a_ds_save_is_found_after_a_rename_and_backed_up(two_games):  # noqa: F811
    """melonDS writes <the game's name>.sav by itself, like bsnes does"""
    library, alpha, _ = two_games
    saves = library.saves
    ready = lambda rom: saves.ready_save(1, alpha, system="nds", core_id="melonds", launch_path=rom)  # noqa: E731
    first = ready("alpha.nds")
    assert first.name == "alpha.sav" and not first.exists()  # the core makes it
    _put(first, b"party of six")
    assert saves.note_sram(1, alpha, first)["size"] == 12
    assert saves.backup_save(1, alpha)["size"] == 12
    assert ready("Alpha Quest (USA).nds").read_bytes() == b"party of six"


# ── two games whose files have the same name ──────────────────────────────

def _played(saves, game: int, ready: Path, data: bytes, age: float = 0.0) -> Path:
    """the core wrote this game's save, and the session's end recorded it"""
    _put(ready, data, age)
    saves.note_sram(1, game, ready)
    return ready


def test_two_games_with_one_file_name_keep_a_save_each(two_games):  # noqa: F811
    """a hack beside the original, or game.iso out of two zips: whichever was
    played last had written over the other's save"""
    library, alpha, beta = two_games
    saves = library.saves
    first = _played(saves, alpha, _snes(saves, alpha, "bsnes", "game.sfc"), b"alpha's", age=600)
    second = _snes(saves, beta, "bsnes", "game.sfc")
    # what the core makes the name from is the same, so it's the folder that differs
    assert second.name == first.name == "game.srm" and second.parent != first.parent
    assert second.parent.is_dir() and not second.exists()  # nothing of the first one's in it
    _played(saves, beta, second, b"beta's", age=300)

    # each goes on where it was, also renamed, on the other core and back
    for game, was, mine in ((alpha, first, b"alpha's"), (beta, second, b"beta's")):
        assert _snes(saves, game, "bsnes", "game.sfc") == was and was.read_bytes() == mine
        assert _snes(saves, game, "snes9x", "game.sfc") == saves.sram_file(1, game)
        assert saves.sram_file(1, game).read_bytes() == mine
        assert _snes(saves, game, "bsnes", "same.sfc").read_bytes() == mine
        assert saves.read_sram(1, game) == mine
    # and a backup goes back into the folder it came from
    copy = saves.backup_save(1, beta)
    _put(second, b"beta's, later")
    saves.restore_backup(copy["id"])
    assert second.read_bytes() == b"beta's" and first.read_bytes() == b"alpha's"


def test_a_save_two_games_already_share_is_parted(two_games):  # noqa: F811
    library, alpha, beta = two_games
    saves = library.saves
    shared = _put(saves.sram_file(1, alpha).with_name("game.ps2"), _card(b"one of the two"), age=600)
    for game in (alpha, beta):
        saves.note_sram(1, game, shared)
    ready = lambda game: _ps2(saves, game, rom="game.iso")  # noqa: E731
    # nobody can say whose it is: the first one played takes a copy along
    parted = _played(saves, beta, ready(beta), _card(b"beta's now"))
    assert parted != shared and shared.read_bytes() == _card(b"one of the two")
    assert ready(alpha) == shared and ready(beta) == parted and parted.read_bytes() == _card(b"beta's now")


def test_a_name_is_another_games_in_the_same_profile_only(two_games):  # noqa: F811
    library, alpha, beta = two_games
    saves = library.saves
    _played(saves, alpha, _ps2(saves, alpha, rom="game.iso"), _card(b"alpha's"))
    theirs = _ps2(saves, beta, pid=2, rom="game.iso")
    assert theirs == saves.sram_file(2, beta).with_name("game.ps2")
    # a save somebody put there by hand is the game's, as long as no other has it
    by_hand = _put(saves.sram_file(1, beta).with_name("mine.srm"), b"from another emulator")
    assert _snes(saves, beta, "bsnes", "mine.sfc") == by_hand


def test_the_core_is_given_the_folder_its_save_is_in(two_games, monkeypatch):  # noqa: F811
    from core.games import sessions

    library, alpha, beta = two_games
    seen: list[dict] = []
    real = sessions.spawn_emu_host
    monkeypatch.setattr(sessions, "spawn_emu_host", lambda **kw: seen.append(kw) or real(**kw))
    monkeypatch.setattr(library.sessions, "_resolve_launch_target", lambda *_a: ("game.sfc", 1))
    for game in (alpha, beta):
        sid = library.sessions.start_session(game)["session"]["id"]
        save = library.sessions.get_host(sid).save_file
        assert Path(seen[-1]["save_dir"]).resolve() == save.parent
        _put(save, b"%d" % game)
        library.sessions.end_session(sid)
    assert [library.saves.read_sram(1, g) for g in (alpha, beta)] == [b"%d" % alpha, b"%d" % beta]


# ── the games database on another server ──────────────────────────────────

def _state(saves, game: int, kind: str, slot: int = 0) -> dict:
    return saves.save_state(profile_id=1, game_id=game, core_id="snes9x", core_version_hash="a", payload=b"state",
                            kind=kind, slot=slot)


@pytest.mark.parametrize("root", ["/app/data/games_saves", r"E:\\Apps\\SoulSync\\database\\games_saves"])
def test_a_save_is_found_when_the_database_came_from_another_server(two_games, root):  # noqa: F811
    library, alpha, _beta = two_games
    card = _put(_ps2(library.saves, alpha), _card(b"mine"))
    library.saves.note_sram(1, alpha, card)
    there = "/".join([root, "sram", "profile_1", card.name]).replace("/", "\\" if "\\" in root else "/")
    with library.db.connect() as conn:
        conn.execute("UPDATE game_saves SET sram_path = ?", (there,))
        conn.commit()
    # the save manager, its backups and a renamed game all look for the recorded file
    assert library.saves.read_sram(1, alpha) == _card(b"mine")
    assert library.saves.backup_save(1, alpha)["size"] == len(_card())
    assert _ps2(library.saves, alpha, rom="Alpha Quest (Europe).iso").read_bytes() == _card(b"mine")


def test_states_the_new_server_does_not_have_are_not_offered(two_games):  # noqa: F811
    library, alpha, beta = two_games
    saves = library.saves
    gone, kept = _state(saves, alpha, "instant_resume"), _state(saves, alpha, "manual", 1)
    alone = _state(saves, beta, "instant_resume")
    _put(saves.sram_file(1, alpha), b"battery")
    copy = saves.backup_save(1, alpha)
    assert {c["game_id"]: c["has_instant_resume"] for c in saves.continue_playing_games(1)} == {alpha: True, beta: True}
    for path in (gone["state_path"], alone["state_path"], copy["backup_path"]):
        Path(path).unlink()
    assert [s["id"] for s in saves.list_states(1, alpha)] == [kept["id"]]
    assert saves.list_states(1, beta) == [] and saves.list_backups(1, alpha) == []
    # beta has nothing to continue from any more; alpha's own save is still there
    [item] = saves.continue_playing_games(1)
    assert (item["game_id"], item["has_instant_resume"], item["has_sram"]) == (alpha, False, True)
    # the row stays: a folder that's only away for now brings them back
    Path(gone["state_path"]).write_bytes(b"state")
    assert len(saves.list_states(1, alpha)) == 2 and saves.continue_playing_games(1)[0]["has_instant_resume"]


# ── what the pages say about a save ───────────────────────────────────────

def test_every_console_says_where_its_saves_are():
    """the page said "no battery save yet" on a GameCube, whatever was saved"""
    from core.backup_companions import _SAVE_PLACES
    from core.games.saves import save_kind

    systems = {code for spec in CORE_CATALOG for code in spec.system_codes}
    kinds = {code: save_kind(code)[0] for code in systems}
    assert {c for c, k in kinds.items() if k == "card"} == {"psx", "ps2", "dc"}
    shared = {c for c, k in kinds.items() if k == "console"}
    assert shared == {"gc", "psp", "ps3", "xbox", "xbox360"}
    # what it says about the backup is so: these keep theirs outside sram/
    for code in shared & {"ps3", "xbox360", "xbox"}:
        backed_up = any(f"/{code}/" in place for place in _SAVE_PLACES)
        assert backed_up is ("doesn't have" not in save_kind(code)[1]), code


def test_the_saves_page_gets_the_word_for_it(tmp_path, monkeypatch):
    client, _, games, _ = _app(tmp_path, monkeypatch)
    got = client.get(f"/api/games/saves/{next(iter(games.values()))}").get_json()
    assert got["kind"] == "battery" and got["sram"] is None and "SRAM" not in got["note"]
