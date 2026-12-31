"""listening together: one queue and one clock for the room, the host's rules
about who adds, and never a song's name to a profile that may not hear it."""

from __future__ import annotations

import pytest
from flask import Flask

from core.player import listening as L
from core.player import parties
from core.player.parties import PartyError

HOST, MEMBER, STRANGER = 1, 2, 3
T0 = 1_700_000_000.0


@pytest.fixture
def db(tmp_path):
    from database.player_database import PlayerDatabase
    return PlayerDatabase(str(tmp_path / "player.db"))


def song(n, seconds=100):
    return {"track_id": n, "title": f"Song {n}", "artist": "Someone", "duration_ms": seconds * 1000}


def room(db, songs=3, *, join=True, seconds=100, **body):
    p = L.start(db, HOST, body, [song(n, seconds) for n in range(1, songs + 1)], now=T0)
    if join:
        parties.join_party(db, p["id"], MEMBER, now=T0)
    return p


def at(db, pid, now, viewer=MEMBER, **kw):
    """the room as someone's player asks for it"""
    p = parties.get_party(db, pid, viewer, now=now, **kw)
    return (p["item_id"], p["live_position"], p["status"])


def ids(party):
    return [s["track_id"] for s in party["music"]["songs"]]


def test_it_plays_at_once_from_where_the_host_was(db):
    p = room(db, index=1, position=30.5, title="Friday")
    assert (p["item_type"], p["item_id"], p["status"], p["title"]) == ("track", "2", "playing", "Friday")
    assert p["meta"] == {"title": "Song 2", "subtitle": "Someone"}
    assert at(db, p["id"], T0 + 10) == ("2", 40.5, "playing")


def test_songs_follow_each_other_by_the_clock_whoever_asks(db):
    p = room(db)
    assert at(db, p["id"], T0 + 99) == ("1", 99.0, "playing")
    assert at(db, p["id"], T0 + 101.5) == ("2", 1.5, "playing")
    # nobody asked while the second one ended: the third is where it would have been
    assert at(db, p["id"], T0 + 230, viewer=HOST) == ("3", 30.0, "playing")
    # the last one is over: quiet, until there's more
    ended = parties.get_party(db, p["id"], MEMBER, now=T0 + 400)
    assert (ended["status"], ended["music"]["finished"], ended["item_id"]) == ("paused", True, "3")
    more = L.add(db, p["id"], HOST, [song(9)], now=T0 + 420)
    assert (more["item_id"], more["status"], more["live_position"]) == ("9", "playing", 0.0)
    assert not more["music"]["finished"]


def test_two_players_asking_at_the_turn_agree(db):
    p = room(db)
    with db._get_connection() as conn:
        before = L._row(conn, p["id"])
        assert L.catch_up(conn, before, T0 + 120)[4] == "2"
        # the other one read the row before the first moved it on
        assert L.catch_up(conn, before, T0 + 120)[4] == "2"
    assert at(db, p["id"], T0 + 121) == ("2", 21.0, "playing")
    # and one that skipped meanwhile isn't undone by one that was late to ask
    L.steer(db, p["id"], HOST, {"action": "next"}, now=T0 + 122)
    with db._get_connection() as conn:
        assert L.catch_up(conn, before, T0 + 122)[4] == "3"


def test_a_song_of_unknown_length_waits_for_a_skip(db):
    p = L.start(db, HOST, {}, [song(1, 0), song(2)], now=T0)
    assert at(db, p["id"], T0 + 400, viewer=HOST)[0] == "1"
    assert L.steer(db, p["id"], HOST, {"action": "next"}, now=T0 + 401)["item_id"] == "2"


def test_pause_holds_and_play_starts_everyone_at_the_same_moment(db):
    p = room(db)
    L.steer(db, p["id"], HOST, {"action": "pause", "position": 20}, now=T0 + 20)
    assert at(db, p["id"], T0 + 300) == ("1", 20.0, "paused")
    again = L.steer(db, p["id"], HOST, {"action": "resume"}, now=T0 + 300)
    assert again["resume_at"] == T0 + 302 and again["position_at"] == T0 + 302
    assert at(db, p["id"], T0 + 301) == ("1", 20.0, "playing")
    assert at(db, p["id"], T0 + 305) == ("1", 23.0, "playing")


def test_steering_the_queue(db):
    p = room(db)
    on = [s["id"] for s in p["music"]["songs"]]
    skipped = L.steer(db, p["id"], HOST, {"action": "next", "song_id": on[0]}, now=T0 + 10)
    assert skipped["item_id"] == "2"
    # someone else pressed skip on the same song: it's one skip
    assert L.steer(db, p["id"], HOST, {"action": "next", "song_id": on[0]}, now=T0 + 10.4)["item_id"] == "2"
    # previous starts a song over, and at its start goes back
    assert L.steer(db, p["id"], HOST, {"action": "previous"}, now=T0 + 20)["item_id"] == "2"
    assert L.steer(db, p["id"], HOST, {"action": "previous"}, now=T0 + 21)["item_id"] == "1"
    assert L.steer(db, p["id"], HOST, {"action": "song", "song_id": on[2]}, now=T0 + 30)["item_id"] == "3"
    with pytest.raises(PartyError, match="last song"):
        L.steer(db, p["id"], HOST, {"action": "next"}, now=T0 + 31)
    # a seek past the end stays inside the song
    assert L.steer(db, p["id"], HOST, {"action": "seek", "position": 900}, now=T0 + 32)["position"] == 99.0


@pytest.mark.parametrize("action", ["pause", "play", "seek", "next", "previous", "song", "end"])
def test_only_who_steers_steers(db, action):
    body = {"action": action, "position": 5, "song_id": 2}
    p = room(db)
    with pytest.raises(PartyError, match="Only the host"):
        parties.update_state(db, p["id"], MEMBER, body, now=T0 + 5)
    with pytest.raises(PartyError, match="Join"):
        parties.update_state(db, p["id"], STRANGER, body, now=T0 + 5)
    parties.update_state(db, p["id"], STRANGER, body, is_admin=True, now=T0 + 5)


def test_everyone_may_steer_when_the_host_says_so_but_not_end_it(db):
    p = room(db)
    with pytest.raises(PartyError, match="Only the host"):
        parties.update_state(db, p["id"], MEMBER, {"action": "next"}, now=T0 + 5)
    # a member's own settings change nothing
    parties.update_state(db, p["id"], MEMBER, {"control_mode": "everyone", "adds": "everyone"}, now=T0 + 5)
    assert parties.get_party(db, p["id"], MEMBER, now=T0 + 5)["control_mode"] == "host"
    out = parties.update_state(db, p["id"], HOST, {"control_mode": "everyone", "adds": "host"}, now=T0 + 6)
    assert (out["control_mode"], out["music"]["adds"]) == ("everyone", "host")
    assert parties.update_state(db, p["id"], MEMBER, {"action": "next"}, now=T0 + 7)["item_id"] == "2"
    with pytest.raises(PartyError, match="Only the host can end"):
        parties.update_state(db, p["id"], MEMBER, {"action": "end"}, now=T0 + 8)


def test_a_films_ways_are_not_musics(db):
    p = room(db)
    for action in ("pee_break", "lobby", "anything"):
        with pytest.raises(PartyError, match="can't do that"):
            parties.update_state(db, p["id"], HOST, {"action": action}, now=T0 + 5)
    # nor does a room turn from music into a film, or a film's into music
    parties.update_state(db, p["id"], HOST, {"item_type": "movie", "item_id": "5"}, now=T0 + 5)
    assert parties.get_party(db, p["id"], HOST, now=T0 + 5)["item_type"] == "track"
    film = parties.create_party(db, HOST, {"item_type": "movie", "item_id": "5"}, now=T0)
    with pytest.raises(PartyError):
        parties.update_state(db, film["id"], HOST, {"item_type": "track", "item_id": "5"}, now=T0 + 5)
    with pytest.raises(PartyError):
        L.add(db, film["id"], HOST, [song(1)], now=T0 + 5)


# ── the queue ─────────────────────────────────────────────────────────────

def test_the_host_adds_at_the_end_or_next(db):
    p = room(db)
    assert ids(L.add(db, p["id"], HOST, [song(8), song(9)], now=T0 + 1)) == [1, 2, 3, 8, 9]
    out = L.add(db, p["id"], HOST, [song(5), song(6)], where="next", now=T0 + 2)
    assert ids(out) == [1, 5, 6, 2, 3, 8, 9] and out["added"] == "queue"


def test_playing_something_plays_it_for_everyone_if_you_steer(db):
    p = room(db, adds="everyone")
    out = L.add(db, p["id"], MEMBER, [song(7)], where="now", now=T0 + 5)
    assert ids(out) == [1, 7, 2, 3] and out["item_id"] == "1"
    out = L.add(db, p["id"], HOST, [song(8), song(9)], where="now", now=T0 + 6)
    assert ids(out) == [1, 8, 9, 7, 2, 3]
    assert (out["item_id"], out["live_position"], out["status"]) == ("8", 0.0, "playing")


def test_a_member_suggests_and_the_host_decides(db):
    p = room(db)
    assert parties.get_party(db, p["id"], MEMBER, now=T0)["music"]["can_add"] == "suggest"
    out = L.add(db, p["id"], MEMBER, [song(7), song(8)], where="next", now=T0 + 1)
    assert out["added"] == "suggested" and ids(out) == [1, 2, 3]
    first, second = [s["id"] for s in out["music"]["suggestions"]]
    with pytest.raises(PartyError, match="Only the host"):
        L.change_song(db, p["id"], MEMBER, first, "accept", now=T0 + 2)
    took = L.change_song(db, p["id"], HOST, first, "accept", now=T0 + 3)
    assert ids(took) == [1, 2, 3, 7]
    assert took["music"]["songs"][-1]["added_by"] == MEMBER
    assert L.change_song(db, p["id"], HOST, second, "dismiss", now=T0 + 4)["music"]["suggestions"] == []


def test_a_member_takes_back_only_their_own(db):
    p = room(db, adds="everyone")
    out = L.add(db, p["id"], MEMBER, [song(7)], now=T0 + 1)
    mine, theirs = out["music"]["songs"][-1]["id"], out["music"]["songs"][1]["id"]
    with pytest.raises(PartyError, match="Only the host"):
        L.change_song(db, p["id"], MEMBER, theirs, "remove", now=T0 + 2)
    with pytest.raises(PartyError, match="Only the host"):
        L.change_song(db, p["id"], MEMBER, mine, "move", now=T0 + 2)
    assert ids(L.change_song(db, p["id"], MEMBER, mine, "remove", now=T0 + 2)) == [1, 2, 3]


def test_a_host_who_keeps_the_queue_keeps_it(db):
    p = room(db, adds="host")
    with pytest.raises(PartyError, match="Only the host adds"):
        L.add(db, p["id"], MEMBER, [song(7)], now=T0 + 1)
    with pytest.raises(PartyError, match="Join"):
        L.add(db, p["id"], STRANGER, [song(7)], now=T0 + 1)


def test_moving_and_removing(db):
    p = room(db, songs=4)
    one, two, three, four = (s["id"] for s in p["music"]["songs"])
    assert ids(L.change_song(db, p["id"], HOST, four, "move", before=two, now=T0 + 1)) == [1, 4, 2, 3]
    # never before the song that's on
    assert ids(L.change_song(db, p["id"], HOST, three, "move", before=one, now=T0 + 2)) == [1, 3, 4, 2]
    assert ids(L.change_song(db, p["id"], HOST, three, "move", now=T0 + 3)) == [1, 4, 2, 3]
    assert ids(L.change_song(db, p["id"], HOST, two, "remove", now=T0 + 4)) == [1, 4, 3]
    with pytest.raises(PartyError, match="Skip it"):
        L.change_song(db, p["id"], HOST, one, "remove", now=T0 + 5)
    # with songs gone from the middle, a new one still lands at the end
    L.change_song(db, p["id"], HOST, four, "remove", now=T0 + 6)
    assert ids(L.add(db, p["id"], HOST, [song(9)], now=T0 + 7)) == [1, 3, 9]


def test_another_rooms_song_is_not_this_ones(db):
    a, b = room(db), room(db)
    with pytest.raises(PartyError, match="isn't in the queue"):
        L.change_song(db, a["id"], HOST, b["music"]["songs"][1]["id"], "remove", now=T0 + 1)
    with pytest.raises(PartyError, match="isn't in the queue"):
        L.steer(db, a["id"], HOST, {"action": "song", "song_id": b["music"]["songs"][1]["id"]}, now=T0 + 1)


def test_a_full_queue_lets_go_of_what_played(db, monkeypatch):
    monkeypatch.setattr(L, "MAX_SONGS", 6)
    monkeypatch.setattr(L, "KEEP_PLAYED", 1)
    p = room(db, songs=6, index=4)
    out = L.add(db, p["id"], HOST, [song(7), song(8)], now=T0 + 1)
    assert ids(out) == [3, 4, 5, 6, 7, 8] and out["item_id"] == "5"
    assert L.steer(db, p["id"], HOST, {"action": "next"}, now=T0 + 2)["item_id"] == "6"
    with pytest.raises(PartyError, match="full"):
        L.add(db, p["id"], HOST, [song(9)] * 4, now=T0 + 3)


def test_the_queue_is_only_sent_when_it_changed(db):
    p = room(db)
    rev = p["music"]["rev"]
    same = parties.get_party(db, p["id"], MEMBER, now=T0 + 1, music_rev=rev)["music"]
    assert "songs" not in same and same["rev"] == rev
    # the next song coming on isn't a change to the queue
    assert "songs" not in parties.get_party(db, p["id"], MEMBER, now=T0 + 150, music_rev=rev)["music"]
    L.add(db, p["id"], HOST, [song(9)], now=T0 + 151)
    assert len(parties.get_party(db, p["id"], MEMBER, now=T0 + 152, music_rev=rev)["music"]["songs"]) == 4


# ── who is there ──────────────────────────────────────────────────────────

def test_an_app_that_does_not_know_music_does_not_get_it(db):
    p = room(db)
    film = parties.create_party(db, HOST, {"item_type": "movie", "item_id": "5"}, now=T0)
    assert [x["id"] for x in parties.list_parties(db, MEMBER, now=T0 + 1)] == [film["id"]]
    both = {x["id"]: x for x in parties.list_parties(db, MEMBER, music=True, now=T0 + 1)}
    assert set(both) == {p["id"], film["id"]}
    # the list says what's on, not the whole queue
    assert both[p["id"]]["music"]["song"]["track_id"] == 1 and "songs" not in both[p["id"]]["music"]
    assert "music" not in both[film["id"]]


def test_a_host_whose_player_went_quiet_is_replaced(db):
    p = room(db, seconds=1000)
    for t in range(0, 290, 10):
        assert parties.get_party(db, p["id"], MEMBER, now=T0 + t)["host_profile_id"] == HOST
    later = parties.get_party(db, p["id"], MEMBER, now=T0 + 320)
    assert later["host_profile_id"] == MEMBER and later["is_host"]


def test_a_room_nobody_is_in_is_over(db):
    p = room(db, seconds=5000)
    assert parties.list_parties(db, STRANGER, music=True, now=T0 + 590)
    assert parties.list_parties(db, STRANGER, music=True, now=T0 + 610) == []
    with pytest.raises(PartyError, match="ended"):
        L.steer(db, p["id"], HOST, {"action": "play"}, now=T0 + 611)


def test_the_host_leaving_hands_the_room_on(db):
    p = room(db)
    parties.leave_party(db, p["id"], HOST, now=T0 + 5)
    assert parties.get_party(db, p["id"], MEMBER, now=T0 + 6)["is_host"]


# ── a jukebox: one player, everybody picks ──────────────────────────────

A, B = 2, 3


def jukebox(db, songs=4, **body):
    p = room(db, songs, join=False, sound="host", **body)
    for who in (A, B):
        parties.join_party(db, p["id"], who, now=T0)
    return p


def test_only_the_hosts_player_makes_a_sound(db):
    p = jukebox(db)
    assert (p["music"]["sound"], p["music"]["plays"], p["music"]["adds"]) == ("host", True, "everyone")
    theirs = parties.get_party(db, p["id"], A, now=T0 + 1)["music"]
    assert (theirs["plays"], theirs["can_add"]) == (False, "yes")
    # any other room plays for all of them
    other = room(db)
    assert parties.get_party(db, other["id"], MEMBER, now=T0 + 1)["music"]["plays"]
    # and the host can still change their mind
    L.steer(db, p["id"], HOST, {"sound": "all"}, now=T0 + 2)
    assert parties.get_party(db, p["id"], A, now=T0 + 3)["music"]["plays"]
    L.steer(db, p["id"], A, {"sound": "host"}, now=T0 + 4)
    assert parties.get_party(db, p["id"], A, now=T0 + 5)["music"]["sound"] == "all"


def test_people_take_turns_and_come_before_the_playlist(db):
    p = jukebox(db)
    L.add(db, p["id"], A, [song(21), song(22), song(23)], now=T0 + 1)
    assert ids(L.add(db, p["id"], B, [song(31)], now=T0 + 2)) == [1, 21, 31, 22, 23, 2, 3, 4]
    assert ids(L.add(db, p["id"], B, [song(32), song(33), song(34)], now=T0 + 3)) == [
        1, 21, 31, 22, 32, 23, 33, 34, 2, 3, 4]
    # what the host adds later takes its turn too, unless it's to be next
    assert ids(L.add(db, p["id"], HOST, [song(11)], now=T0 + 4)) == [1, 21, 31, 11, 22, 32, 23, 33, 34, 2, 3, 4]
    assert ids(L.add(db, p["id"], HOST, [song(12)], where="next", now=T0 + 5))[:3] == [1, 12, 21]


def test_turns_go_by_what_is_still_to_come(db):
    p = jukebox(db)
    L.add(db, p["id"], A, [song(21), song(22)], now=T0 + 1)
    # their first is on: the second is their next, and nobody waits behind both
    L.steer(db, p["id"], HOST, {"action": "next"}, now=T0 + 2)
    assert ids(L.add(db, p["id"], B, [song(31)], now=T0 + 3)) == [1, 21, 22, 31, 2, 3, 4]


def test_a_taken_suggestion_waits_its_turn_too(db):
    p = jukebox(db, adds="suggest")
    L.add(db, p["id"], A, [song(21)], now=T0 + 1)
    waiting = L.add(db, p["id"], B, [song(31)], now=T0 + 2)["music"]["suggestions"]
    L.change_song(db, p["id"], HOST, waiting[1]["id"], "accept", now=T0 + 3)
    assert ids(L.change_song(db, p["id"], HOST, waiting[0]["id"], "accept", now=T0 + 4)) == [1, 31, 21, 2, 3, 4]


def test_a_jukebox_that_ran_out_goes_on_with_the_next_wish(db):
    p = jukebox(db, songs=1)
    parties.get_party(db, p["id"], HOST, now=T0 + 101)
    more = L.add(db, p["id"], A, [song(21), song(22)], now=T0 + 110)
    assert (more["item_id"], more["status"], ids(more)) == ("21", "playing", [1, 21, 22])


def test_nobody_takes_a_jukebox_over(db):
    p = jukebox(db, seconds=2000)
    # the host's player is quiet, the others still look: it waits for it
    for minute in range(1, 9):
        still = parties.get_party(db, p["id"], A, now=T0 + 60 * minute)
    assert (still["host_profile_id"], still["status"]) == (HOST, "playing")
    assert parties.get_party(db, p["id"], A, now=T0 + L.EMPTY_AFTER_SEC + 1)["status"] == "ended"
    # and it's over when the host goes
    q = jukebox(db)
    parties.leave_party(db, q["id"], HOST, now=T0 + 5)
    assert parties.get_party(db, q["id"], A, now=T0 + 6)["status"] == "ended"


def test_only_one_of_the_hosts_devices_plays(web):
    ask, t, _who = web
    tv, phone = "the-tv-0001", "the-phone-1"
    status, made = ask(HOST, "POST", "", {
        "item_type": "track", "tracks": [t["Geyser"], t["Nobody"]], "sound": "host", "player": tv}, player=tv)
    assert status == 201 and made["party"]["music"]["plays"] and "player" not in made["party"]["music"]
    room = f"/{made['party']['id']}"

    def plays(player, who=HOST):
        return ask(who, "GET", room, player=player)[1]["party"]["music"]["plays"]

    assert (plays(tv), plays(phone), plays(None)) == (True, False, False)
    # their phone goes: the tv plays on. it can also be moved there
    ask(HOST, "POST", room + "/leave", player=phone)
    assert plays(tv)
    ask(MEMBER, "POST", room + "/join", {})
    ask(MEMBER, "POST", room + "/state", {"player": "somebody-else"}, player="somebody-else")
    assert plays(tv) and not plays("somebody-else", MEMBER)
    ask(HOST, "POST", room + "/state", {"player": phone}, player=phone)
    assert (plays(tv), plays(phone)) == (False, True)
    # the one that plays goes, and the jukebox with it
    ask(HOST, "POST", room + "/leave", player=phone)
    assert ask(HOST, "GET", room, player=phone)[1]["party"]["status"] == "ended"


def test_a_film_party_is_still_handed_on(tmp_path):
    # nobody listened together on this one yet: the music's tables aren't there
    from database.player_database import PlayerDatabase
    fresh = PlayerDatabase(str(tmp_path / "fresh.db"))
    p = parties.create_party(fresh, HOST, {"item_type": "movie", "item_id": "5"}, now=T0)
    parties.join_party(fresh, p["id"], MEMBER, now=T0)
    parties.leave_party(fresh, p["id"], HOST, now=T0 + 1)
    assert parties.get_party(fresh, p["id"], MEMBER, now=T0 + 2)["host_profile_id"] == MEMBER


def test_a_room_from_before_the_jukebox_goes_on(db):
    p = room(db)
    with db._get_connection() as conn:
        conn.execute(f"ALTER TABLE {L.MUSIC_TABLE} DROP COLUMN sound")
        conn.execute(f"ALTER TABLE {L.MUSIC_TABLE} DROP COLUMN player")
        conn.execute(f"ALTER TABLE {L.SONGS_TABLE} DROP COLUMN asked")
        conn.commit()
    L._ready.clear()
    more = L.add(db, p["id"], HOST, [song(9)], now=T0 + 1)
    assert (more["music"]["sound"], ids(more)) == ("all", [1, 2, 3, 9])


def test_an_old_rooms_songs_are_cleared_away(db):
    p = room(db)
    parties.delete_party(db, p["id"], HOST)
    room(db, songs=2, join=False)
    with db._get_connection() as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {L.SONGS_TABLE}").fetchone()[0] == 2
        assert conn.execute(f"SELECT COUNT(*) FROM {L.MUSIC_TABLE}").fetchone()[0] == 1


def test_system_notes_never_name_a_song(db):
    p = room(db)
    L.add(db, p["id"], MEMBER, [song(7)], now=T0 + 1)
    out = L.add(db, p["id"], HOST, [song(8), song(9)], now=T0 + 2)
    said = [m["body"] for m in out["messages"]]
    assert said == ["Started listening together", "Joined the room", "Suggested a song", "Added 2 songs"]


# ── the routes, for a profile that may not hear everything ─────────────────

@pytest.fixture
def web(tmp_path, monkeypatch, db):
    from api import player, player_listening
    from core.library_scope import invalidate_library_scope_cache
    from database.music_database import MusicDatabase
    music = MusicDatabase(str(tmp_path / "library.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: music)
    invalidate_library_scope_cache()

    def x(sql, params=()):
        with music._get_connection() as conn:
            cur = conn.execute(sql, params)
            conn.commit()
            return cur.lastrowid

    artist = x("INSERT INTO lib2_artists (name) VALUES ('Mitski')")
    album = x("INSERT INTO lib2_albums (primary_artist_id, title) VALUES (?, 'Be the Cowboy')", (artist,))
    tracks = {}
    for n, (title, explicit, has_file) in enumerate((("Geyser", 0, 1), ("Rude", 1, 1), ("Nobody", 0, 1), ("Gone", 0, 0))):
        tid = x("INSERT INTO lib2_tracks (album_id, title, track_number, duration, explicit) VALUES (?, ?, ?, 200000, ?)",
                (album, title, n, explicit))
        if has_file:
            x("INSERT INTO lib2_track_files (track_id, path, format, is_primary, file_state) VALUES (?, ?, 'flac', 1, 'active')",
              (tid, f"/m/{tid}.flac"))
        tracks[title] = tid

    who = {"id": HOST, "clean": False, "music": True}
    monkeypatch.setattr(player, "_profile", lambda: who["id"])
    monkeypatch.setattr(player, "player_db", lambda: db)
    monkeypatch.setattr(player, "_is_player_admin", lambda: False)
    monkeypatch.setattr(player, "_profiles_by_id", lambda: {HOST: {"name": "Ana"}, MEMBER: {"name": "Ben"}})
    monkeypatch.setattr(player, "_party_may_see", lambda kind, item: who["music"])
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: who["clean"])
    app = Flask(__name__)
    app.testing = True
    app.register_blueprint(player.bp)
    app.register_blueprint(player_listening.bp)
    c = app.test_client()

    def ask(profile, method, path, json=None, clean=False, player=None):
        who.update(id=profile, clean=clean)
        r = c.open("/api/player/parties" + path, method=method, json=json,
                   headers={"X-Room-Player": player} if player else {})
        return r.status_code, r.get_json()

    yield ask, tracks, who
    invalidate_library_scope_cache()


def test_a_song_not_for_this_profile_keeps_its_turn_and_loses_its_name(web):
    ask, t, _who = web
    status, made = ask(HOST, "POST", "", {"item_type": "track", "tracks": [t["Geyser"], t["Rude"], t["Nobody"]]})
    assert status == 201
    room = f"/{made['party']['id']}"
    ask(MEMBER, "POST", room + "/join", {}, clean=True)
    songs = ask(MEMBER, "GET", room, clean=True)[1]["party"]["music"]["songs"]
    assert [(s["title"], s["may_play"], s["duration_ms"]) for s in songs] == [
        ("Geyser", True, 200000), (None, False, 200000), ("Nobody", True, 200000)]
    assert songs[1]["track_id"] is None and songs[1]["artwork"] is None and songs[1]["album"] is None
    # it comes on: they're told it isn't for them, and nothing more
    ask(HOST, "POST", room + "/state", {"action": "next"})
    kid = ask(MEMBER, "GET", room, clean=True)[1]["party"]
    assert (kid["item_id"], kid["meta"], kid["status"]) == ("", {}, "playing")
    listed = ask(MEMBER, "GET", "?music=1", clean=True)[1]["parties"][0]
    assert listed["music"]["song"]["may_play"] is False and listed["music"]["song"]["title"] is None
    assert listed["meta"] == {}
    # the host still sees all of it
    assert ask(HOST, "GET", room)[1]["party"]["meta"]["title"] == "Rude"


def test_nobody_adds_a_song_they_may_not_play(web):
    ask, t, _who = web
    made = ask(HOST, "POST", "", {"item_type": "track", "tracks": [t["Geyser"]], "adds": "everyone"})[1]["party"]
    room = f"/{made['id']}"
    ask(MEMBER, "POST", room + "/join", {}, clean=True)
    status, body = ask(MEMBER, "POST", room + "/songs", {"tracks": [t["Rude"]]}, clean=True)
    assert status == 400 and "nothing here" in body["error"]
    status, body = ask(MEMBER, "POST", room + "/songs", {"tracks": [t["Rude"], t["Nobody"], t["Gone"], "x", True]},
                       clean=True)
    assert status == 200 and body["added"] == "queue"
    assert [s["title"] for s in body["party"]["music"]["songs"]] == ["Geyser", "Nobody"]
    assert body["party"]["music"]["songs"][1]["profile"] == {"name": "Ben"}


def test_it_starts_on_the_song_asked_for_with_missing_ones_before_it(web):
    ask, t, _who = web
    party = ask(HOST, "POST", "", {"item_type": "track", "tracks": [t["Gone"], t["Geyser"], t["Nobody"]],
                                   "index": 1, "position": 12})[1]["party"]
    assert party["item_id"] == str(t["Geyser"]) and party["position"] == 12.0
    assert party["meta"]["artwork"].startswith("/api/library/v2/artwork/album/")


def test_a_profile_without_music_does_not_start_or_find_one(web):
    ask, t, who = web
    made = ask(HOST, "POST", "", {"item_type": "track", "tracks": [t["Geyser"]]})[1]["party"]
    who["music"] = False
    status, body = ask(MEMBER, "POST", "", {"item_type": "track", "tracks": [t["Geyser"]]})
    assert status == 403 and body["error"] == "not_allowed"
    assert ask(MEMBER, "GET", "?music=1")[1]["parties"] == []
    assert ask(MEMBER, "GET", f"/{made['id']}")[0] == 404
    assert ask(MEMBER, "POST", f"/{made['id']}/join", {})[0] == 400


def test_moving_a_song_over_the_wire(web):
    ask, t, _who = web
    party = ask(HOST, "POST", "", {"item_type": "track", "tracks": [t["Geyser"], t["Rude"], t["Nobody"]]})[1]["party"]
    songs = [s["id"] for s in party["music"]["songs"]]
    path = f"/{party['id']}/songs/{songs[2]}"
    moved = ask(HOST, "POST", path, {"action": "move", "before": songs[1]})[1]["party"]
    assert [s["title"] for s in moved["music"]["songs"]] == ["Geyser", "Nobody", "Rude"]
    assert ask(HOST, "POST", path, {"action": "burn"})[0] == 400


def test_only_people_who_may_play_music_are_invited(db, monkeypatch):
    from api import player
    from core.player import notifications, notify_gen
    told = []
    monkeypatch.setattr(notify_gen, "_real_profiles", lambda: [{"id": n, "name": str(n)} for n in (HOST, MEMBER, STRANGER)])
    monkeypatch.setattr(notify_gen, "_perm", lambda p, perm: p["id"] != STRANGER and perm == "music.access")
    monkeypatch.setattr(notifications, "party_invites", lambda _db, party, name, ids: told.append((name, list(ids))))
    monkeypatch.setattr(player, "player_db", lambda: db)
    monkeypatch.setattr(player.threading, "Thread", lambda target, **kw: type("Now", (), {"start": staticmethod(target)}))
    party = room(db)
    player._tell_party_guests(party, HOST, [MEMBER, STRANGER], {HOST: {"name": "Ana"}})
    player._tell_party_guests(party, HOST, None, {HOST: {"name": "Ana"}})
    assert told == [("Ana", [MEMBER])]


def test_more_people_are_invited_later_by_anyone_in_the_room(web, monkeypatch):
    from api import player
    ask, t, who = web
    told = []
    monkeypatch.setattr(player, "_tell_party_guests", lambda party, by, invite, _who: told.append((by, invite)))
    made = ask(HOST, "POST", "", {"item_type": "track", "tracks": [t["Geyser"]]})[1]["party"]
    told.clear()
    room = f"/{made['id']}/invite"
    # someone outside it can't send invitations in its name
    assert ask(MEMBER, "POST", room, {"invite": [STRANGER]})[0] == 400
    ask(MEMBER, "POST", f"/{made['id']}/join", {})
    # the host is here already, and the rest isn't a profile
    status, body = ask(MEMBER, "POST", room, {"invite": [HOST, STRANGER, "x", True]})
    assert (status, body["invited"], told) == (200, [STRANGER], [(MEMBER, [STRANGER])])
    assert ask(MEMBER, "POST", room, {"invite": "3"})[1]["invited"] == []
    assert ask(MEMBER, "POST", "/nope/invite", {"invite": [STRANGER]})[0] == 404
    who["music"] = False
    assert ask(MEMBER, "POST", room, {"invite": [STRANGER]})[0] == 404
    assert len(told) == 1


def test_an_invitation_says_listen(db, monkeypatch):
    from core.player import notifications as N
    told = []
    monkeypatch.setattr(N, "deliver", lambda _db, pid, kind, title, body, **kw: told.append((pid, kind, title, body)) or True)
    N.party_invites(db, room(db, title="Friday"), "Ana", [HOST, MEMBER])
    assert told == [(MEMBER, "party_invite", "Ana invited you to listen together", "Friday. It's playing now.")]
