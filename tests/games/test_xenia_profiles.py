import hmac
import tomllib
from types import SimpleNamespace

import pytest
from cryptography.hazmat.decrepit.ciphers.algorithms import ARC4
from cryptography.hazmat.primitives.ciphers import Cipher

from core.games import xenia_profiles as xp

TITLE = "4D530A81"
CONFIG = f"config/{TITLE}.config.toml"


def accounts(system, roster):
    with (roster.directory / CONFIG).open("rb") as f:
        slots = tomllib.load(f)["Profiles"]
    return [xp._file(system / "Xenia-Edge", slots[f"logged_profile_slot_{i}_xuid"])
            for i in range(len(roster.owners) + 1)]


def name(path, expected_tail=bytes(340)):
    # Decode only the synthetic offline files written in this temporary system.
    blob = path.read_bytes()
    assert len(blob) == 404
    key = bytes.fromhex("e1bc159c73b1eae9ab3170f3ad47ebf3")
    digest = lambda data: hmac.digest(key, data, "sha1")[:16]
    plain = Cipher(ARC4(digest(blob[:16])), None).decryptor().update(blob[16:])
    assert digest(plain) == blob[:16]
    assert plain[48:] == expected_tail
    return plain[16:48].decode("utf-16-be").rstrip("\0")


def test_named_seats_out_of_order_and_rejoin(tmp_path):
    roster = xp.prepare(tmp_path, TITLE, "Dad", {9: "Kids", 11: "Tiny", 15: "Max"}, 4)
    assert list(map(name, accounts(tmp_path, roster))) == ["Dad", "Kids", "Tiny", "Max"]
    assert roster.choose(15, {}, None, 4) == 4
    assert roster.choose(9, {"4": {}}, None, 4) == 2
    assert roster.choose(15, {"2": {}}, None, 4) == 4
    for pid, slot in [(11, 2), (0, None), (18, None)]:
        with pytest.raises(ValueError):
            roster.choose(pid, {}, slot, 4)


def test_guest_fallback_and_next_boot(tmp_path):
    names = {i: f"Kid {i}" for i in range(2, 7)}
    r = xp.prepare(tmp_path, TITLE, "Host", names, 4)
    assert r.choose(6, {}, None, 4) == 2
    assert r.choose(0, {}, None, 4) == 2
    r.remember(6)
    again = xp.prepare(tmp_path, TITLE, "Host", names, 4)
    assert again.choose(6, {}, None, 4) == 2
    assert name(accounts(tmp_path, again)[1]) == "Kid 6"
    two = xp.prepare(tmp_path, TITLE, "Host", names, 2)
    assert two.owners == {2: 6}
    with pytest.raises(ValueError, match="priority"):
        two.choose(5, {}, None, 2)
    assert xp.prepare(tmp_path, TITLE, "Host", names, 2).owners == {2: 5}


def test_overlay_keeps_host_saves_and_original_settings(tmp_path):
    root = tmp_path / "Xenia-Edge"
    main = xp._file(root, "E0300000171B40DA")
    main.parent.mkdir(parents=True)
    main.write_bytes(b"existing host")
    src = root / CONFIG
    src.parent.mkdir()
    original = ('[Profiles]\nlogged_profile_slot_0_xuid = "E0300000171B40DA"\n'
                'logged_profile_slot_1_xuid = "E03000007D75BF7F"\n[GPU]\nvsync = true\n')
    src.write_text(original)
    first = xp.prepare(tmp_path, TITLE, "Dad", {8: "Kids"}, 4)
    host, kid, *guests = accounts(tmp_path, first)
    assert host == main and host.read_bytes() == b"existing host"
    assert name(kid) == "Kids"
    assert [name(p) for p in guests] == ["Guest 3", "Guest 4"]
    before = kid.read_bytes()
    save = kid.with_name("584111F7.gpd")
    save.write_bytes(b"game settings")
    again = xp.prepare(tmp_path, TITLE, "Dad", {7: "Mom", 8: "Kids"}, 4)
    assert accounts(tmp_path, again)[2] == kid
    assert kid.read_bytes() == before and save.read_bytes() == b"game settings"
    assert src.read_text() == original
    assert tomllib.loads((again.directory / CONFIG).read_text())["GPU"]["vsync"]


def test_names_are_safe_and_unique(tmp_path):
    players = {2: "123_Kíd!", 3: "123Kid!", 4: "🐱"}
    r = xp.prepare(tmp_path, TITLE, "ThisIsAVeryLongHostName", players, 4)
    assert list(map(name, accounts(tmp_path, r))) == ["ThisIsAVeryLong", "P123Kid", "P123Kid2", "Player 4"]


def test_profile_permissions_and_title_detection(tmp_path, monkeypatch):
    from database import music_database

    monkeypatch.setattr(xp, "_previous", lambda *_: (2, 3, 4, 5, 6, 7))
    people = [dict(id=i, name=f"Test {i}") for i in range(1, 8)]
    people[2]["disabled"] = True
    people[3]["is_guest"] = True
    monkeypatch.setattr(music_database, "get_database", lambda: SimpleNamespace(get_all_profiles=lambda: people))
    sessions = SimpleNamespace(
        db=SimpleNamespace(get_game=lambda _: {"title_id": TITLE}, get_metadata=lambda _: {"age_rating": "R"}),
        max_coop_slots=lambda _: 4,
        get_permissions=lambda pid: {"can_join_coop": pid != 5},
        _central_permission_context=lambda pid: None if pid == 6 else
            {"perms": {"games.max_rating": "G" if pid == 7 else "any"}},
    )
    assert xp.for_launch(sessions, tmp_path, 10, 1).owners == {2: 2, 3: 0, 4: 0}
    sessions.db.get_game = lambda _: {"title_id": "../unsafe"}
    assert xp.for_launch(sessions, tmp_path, 10, 1) is None
    sessions.max_coop_slots = lambda _: 1
    assert xp.for_launch(sessions, tmp_path, 10, 1) is None


def test_seed_only_this_hosts_previous_xbox_players(tmp_path):
    import sqlite3

    from contextlib import closing

    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE TABLE game_sessions(host_profile_id,system_code,game_id,started_at,slots_json)")
        conn.executemany("INSERT INTO game_sessions VALUES (?,?,?,?,?)", [
            (1, "xbox360", 42, 1, '{"1":{"profile_id":1},"2":{"profile_id":3},"3":{"profile_id":1,"local":true}}'),
            (1, "xbox360", 43, 2, '{"2":{"profile_id":9}}'),
            (2, "xbox360", 42, 3, '{"2":{"profile_id":10}}'),
            (1, "ps3", 42, 4, '{"2":{"profile_id":11}}'),
        ])
        history = xp._previous(SimpleNamespace(connect=lambda: conn), 42, 1)
    assert history == (3, 9)
    names = {2: "Other", 3: "Kids", 7: "Parent", 9: "Sibling"}
    roster = xp.prepare(tmp_path, TITLE, "Dad", names, 4, previous=history)
    assert roster.owners == {2: 3, 3: 9, 4: 0}
    assert list(map(name, accounts(tmp_path, roster))) == ["Dad", "Kids", "Sibling", "Guest 4"]


def test_shared_server_prepares_only_returning_players(tmp_path, monkeypatch):
    from database import music_database

    profiles = [{"id": i, "name": "Kids" if i == 3 else f"User {i}"} for i in range(1, 21)]
    monkeypatch.setattr(music_database, "get_database", lambda: SimpleNamespace(get_all_profiles=lambda: profiles))
    monkeypatch.setattr(xp, "_previous", lambda *_: (3,))
    sessions = SimpleNamespace(
        db=SimpleNamespace(get_game=lambda _: {"title_id": TITLE}, get_metadata=lambda _: {}),
        max_coop_slots=lambda _: 4,
        get_permissions=lambda pid: {"can_join_coop": True},
        _central_permission_context=lambda pid: {"perms": {"games.max_rating": "any"}},
    )
    first = xp.for_launch(sessions, tmp_path, 1, 1)
    assert first.owners == {2: 3, 3: 0, 4: 0}
    assert name(accounts(tmp_path, first)[1]) == "Kids"
    first.remember(8)
    first.remember(12)
    next_game = xp.for_launch(sessions, tmp_path, 1, 1)
    assert set(next_game.owners.values()) == {3, 8, 12}
    assert next_game.choose(3, {}, None, 4) == 4


def test_existing_default_host_gets_soulsync_name_once(tmp_path):
    root = tmp_path / "Xenia-Edge"
    account = xp._file(root, "E0300000171B40DA")
    account.parent.mkdir(parents=True)
    tail = bytes([9]) + bytes(339)
    original = xp._account("Player", bytes(8) + bytes([32]) + bytes(39) + tail)
    account.write_bytes(original)
    save = account.with_name("584111F7.gpd")
    save.write_bytes(b"world progress")
    roster = xp.prepare(tmp_path, TITLE, "BoulderBadgeDad", {3: "Kids"}, 4)
    host, kid, *_ = accounts(tmp_path, roster)
    assert host == account and name(host, tail) == "BoulderBadgeDad" and name(kid) == "Kids"
    assert (roster.directory / "backups/E0300000171B40DA.Account").read_bytes() == original
    assert save.read_bytes() == b"world progress"
    updated = account.read_bytes()
    xp.prepare(tmp_path, TITLE, "Other", {}, 4)
    assert account.read_bytes() == updated


def test_protected_and_invalid_accounts_are_unchanged(tmp_path):
    account = tmp_path / "Account"
    for blob in [xp._account("Player", bytes(8) + b"\x10" + bytes(379)), xp._account("Player", bytes(387) + b"x"), bytes(404)]:
        account.write_bytes(blob)
        xp._name_default_host(account, "Dad", tmp_path / "backup")
        assert account.read_bytes() == blob
        assert not (tmp_path / "backup").exists()
