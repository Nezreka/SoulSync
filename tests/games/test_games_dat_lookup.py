"""a console's local catalog file is found by its own name only (gb took gba.dat)"""

from core.games.service import _dat_stem_matches


def test_exact_names_match():
    assert _dat_stem_matches("gb", {"gb", "nintendo - game boy"})
    assert _dat_stem_matches("Nintendo - Game Boy", {"gb", "nintendo - game boy"})


def test_a_dated_no_intro_name_matches():
    assert _dat_stem_matches("Nintendo - Game Boy (20240101-000000)", {"nintendo - game boy"})
    assert _dat_stem_matches("Nintendo - Game Boy_2024", {"nintendo - game boy"})


def test_a_longer_console_name_never_matches():
    wanted = {"gb", "nintendo - game boy"}
    assert not _dat_stem_matches("gba", wanted)
    assert not _dat_stem_matches("gbc", wanted)
    assert not _dat_stem_matches("Nintendo - Game Boy Advance", wanted)
    assert not _dat_stem_matches("Nintendo - Game Boy Color (20240101)", wanted)
    assert not _dat_stem_matches("Nintendo - Game Boy Advance (20240101-000000)", wanted)


def test_find_local_dat_picks_game_boy_not_gba(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from core.games.service import GamesLibrary
    from core.games.systems import get_system_spec

    (tmp_path / "gba.dat").write_text("x")
    (tmp_path / "gbc.dat").write_text("x")
    (tmp_path / "Nintendo - Game Boy Advance.dat").write_text("x")
    monkeypatch.setattr(GamesLibrary, "settings", SimpleNamespace(dat_folder=str(tmp_path)))
    lib = GamesLibrary.__new__(GamesLibrary)
    monkeypatch.chdir(tmp_path)
    assert lib._find_local_dat(get_system_spec("gb")) is None
    (tmp_path / "Nintendo - Game Boy (20240101-000000).dat").write_text("x")
    assert lib._find_local_dat(get_system_spec("gb")).name.startswith("Nintendo - Game Boy (")
    assert lib._find_local_dat(get_system_spec("gba")).name == "gba.dat"
