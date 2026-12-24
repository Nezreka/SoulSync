"""A Jellyfin playlist holds what was asked for, whichever version it is on.

No two versions take a change the same way (tests/support/jellyfin_server.py
has the table, tried on real servers). Since 3.6.6 a replace added the whole
list and took the old entries off after: on 10.8 that lost every song that was
on the playlist already, on 10.9 old songs never left, and on 10.10 a playlist
was never changed at all. Only 10.11 and 12 did what was asked.

#2400 is one of them: from 10.10 on an entry goes by the track's own id, so
taking the old entries off took the new ones along, and playlists ended at 0.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.support.jellyfin_server import HOME, KIM, LEE, ME, SERVERS, JellyfinServer

PNG = b"\x89PNG\r\n\x1a\n cover"


class Setup:
    def __init__(self, version, monkeypatch, songs=8, on_it=4, **playlist):
        self.server = JellyfinServer(version)
        self.client = self.server.client(monkeypatch)
        self.songs = self.server.add_songs(songs)
        self.mix = self.server.add_playlist("Mix", self.songs[:on_it], **playlist)

    @property
    def tracks(self):
        return self.server.tracks("Mix")

    def pick(self, *numbers):
        return [self.songs[n] for n in numbers]

    def wrote(self, what):
        return [ids for kind, _pid, ids in self.server.writes if kind == what]


def _tracks(ids):
    """what a sync hands over: library rows that hold a server id"""
    return [SimpleNamespace(ratingKey=i, id=i, title="") for i in ids]


@pytest.fixture(params=SERVERS)
def setup(request, monkeypatch):
    return Setup(request.param, monkeypatch)


def _once(ids):
    return list(dict.fromkeys(ids))


# ── a replace ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("wanted", [
    (0, 1, 2, 3, 4),            # one more
    (0, 2, 3),                  # one less
    (0, 2, 3, 5, 6),            # both
    (3, 2, 1, 0),               # another order
    (5, 0, 1, 2, 3),            # a new one first
    (0, 5, 1, 6, 3),            # in between
    (6, 7),                     # nothing of it stays
    (2,),
])
def test_a_replace_ends_with_exactly_the_wanted_songs_in_their_order(setup, wanted):
    before = setup.mix.id, setup.mix.looks()
    want = setup.pick(*wanted)
    assert setup.client.update_playlist("Mix", _tracks(want)) is True
    assert setup.tracks == want
    after = setup.server.playlist("Mix")
    assert (after.id, after.looks()) == before          # the same playlist, its mirror still finds it
    assert setup.client.last_playlist_write_refusal is None


def test_nothing_is_written_when_it_holds_them_already(setup):
    assert setup.client.update_playlist("Mix", _tracks(setup.songs[:4])) is True
    assert setup.server.writes == []


def test_only_what_changed_is_touched(setup):
    assert setup.client.update_playlist("Mix", _tracks(setup.pick(0, 2, 3, 5))) is True
    if setup.server.takes_off:
        assert setup.wrote("add") == [setup.pick(5)] and [len(ids) for ids in setup.wrote("remove")] == [1]
        assert not setup.wrote("delete") and not setup.wrote("make")


@pytest.mark.parametrize("version", ["10.8", "10.11", "12"])
def test_another_order_leaves_the_start_that_is_right_alone(version, monkeypatch):
    it = Setup(version, monkeypatch)
    start = {eid for _tid, eid in it.mix.entries[:2]}
    assert it.client.update_playlist("Mix", _tracks(it.pick(0, 1, 3, 2))) is True
    assert it.tracks == it.pick(0, 1, 3, 2)
    assert not start & {eid for ids in it.wrote("remove") for eid in ids}


def test_the_second_copy_of_a_song_does_not_take_the_first_one_along(monkeypatch):
    """12 holds a song twice and calls both by the song's id: taking the one
    at the end off takes the one at the start off too"""
    it = Setup("12", monkeypatch)
    a, b, c = it.pick(0, 1, 2)
    it.mix.entries.clear()
    it.server._put_on(it.mix, [a, b, a, c])
    assert it.client.update_playlist("Mix", _tracks([a, b, c, a])) is True
    assert it.tracks == [a, b, c, a] and len(it.wrote("remove")) == 1


def test_on_emby_the_whole_list_goes_in_before_the_old_one_comes_out(monkeypatch):
    it = Setup("emby", monkeypatch)
    old, wanted = [eid for _tid, eid in it.mix.entries], it.pick(3, 5, 0)
    assert it.client.update_playlist("Mix", _tracks(wanted)) is True
    assert [what for what, _pid, _ids in it.server.writes] == ["add", "remove"]
    assert it.wrote("add") == [wanted] and it.wrote("remove") == [old]
    # that its songs are on it already says nothing about the new entries
    now = list(it.mix.entries)
    monkeypatch.setattr(it.server, "_put_on", lambda playlist, items: None)
    assert it.client.update_playlist("Mix", _tracks(it.pick(0, 3))) is False
    assert it.mix.entries == now


def test_a_song_that_is_wanted_twice(setup):
    want = setup.pick(0, 1, 0, 5)
    assert setup.client.update_playlist("Mix", _tracks(want)) is True
    # up to 10.11 a playlist can't hold a song twice, and it isn't written again and again for that
    assert setup.tracks == (want if setup.server.takes_twice else _once(want))
    if setup.server.takes_off:
        assert len(setup.wrote("add")) == 1


def test_more_songs_than_go_into_one_request(request, setup, monkeypatch):
    big = Setup(setup.server.version, monkeypatch, songs=260, on_it=130)
    for want in (big.songs[:130][::-1], big.songs[100:], big.songs[:30] + big.songs[200:]):
        assert big.client.update_playlist("Mix", _tracks(want)) is True
        assert big.tracks == want
    assert max(len(ids) for ids in big.wrote("add") + big.wrote("remove")) <= 100


def test_a_new_playlist_is_private(setup):
    assert setup.client.update_playlist("New", _tracks(setup.songs[:3])) is True
    made = setup.server.playlist("New")
    assert made.tracks == setup.songs[:3]
    assert made.public is not setup.server.private_playlists and made.shared == []


# ── reconcile, append, align ────────────────────────────────────────────────

def test_a_reconcile_keeps_the_order_and_puts_new_songs_at_the_end(setup):
    pid = setup.mix.id
    assert setup.client.reconcile_playlist("Mix", _tracks(setup.pick(6, 3, 0, 5))) is True
    assert setup.tracks == setup.pick(0, 3, 6, 5) and setup.server.playlist("Mix").id == pid


def test_an_append_adds_only_what_is_missing(setup):
    assert setup.client.append_to_playlist("Mix", _tracks(setup.pick(3, 5, 0, 6, 5))) is True
    assert setup.tracks == setup.pick(0, 1, 2, 3, 5, 6)
    assert setup.wrote("add") == [setup.pick(5, 6)] and not setup.wrote("remove")


def test_align_puts_it_in_order_without_the_move_jellyfin_refuses(setup):
    """Ashh (docker): "Failed to reorder playlist" on every playlist. a move
    wants a user behind the request, an api key has none"""
    assert setup.client.reorder_playlist(setup.mix.id, "Mix", setup.pick(2, 0, 3)) is True
    assert setup.tracks == setup.pick(2, 0, 3)
    assert not setup.wrote("move")
    empty = setup.server.add_playlist("Empty")
    assert setup.client.reorder_playlist(empty.id, "Empty", setup.pick(1)) is False
    assert setup.client.reorder_playlist(setup.mix.id, "Mix", ["nonsense"]) is False
    assert empty.tracks == [] and setup.tracks == setup.pick(2, 0, 3)


# ── the ones that are made again (10.9, 10.10) ──────────────────────────────

@pytest.fixture(params=["10.9", "10.10"])
def again(request, monkeypatch):
    """a jellyfin that takes nothing off a playlist for an api key"""
    def build(**playlist):
        made = Setup(request.param, monkeypatch, **playlist)
        assert not made.server.takes_off
        return made
    return build


@pytest.mark.parametrize("who, public, shared", [
    ("nobody else", False, []), ("kim", False, [KIM]), ("everybody", True, [])])
def test_the_same_people_see_it_after(again, who, public, shared):
    it = again(public=public, shared=shared)
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5))) is True
    after = it.server.playlist("Mix")
    assert it.wrote("make") and after.tracks == it.pick(1, 5)
    assert (after.owner, after.public, after.shared) == (ME, public, shared)


def test_a_public_one_among_two_users_is_shared_with_the_other(again):
    """jellyfin doesn't tell an api key whether it is public or shared: nobody
    new may see it without being asked for"""
    it = again(public=True)
    it.server.users = [ME, KIM]
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5))) is True
    assert (it.server.playlist("Mix").public, it.server.playlist("Mix").shared) == (False, [KIM])


def test_cover_words_and_heart_are_carried_over(again):
    it = again()
    it.mix.cover, it.mix.overview, it.mix.tags = (f"{HOME}/Mix/folder.png", PNG), "for the car", ["loud"]
    it.mix.hearts = {ME}
    before = it.mix.looks()
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5))) is True
    assert it.server.playlist("Mix") is not it.mix and it.server.playlist("Mix").looks() == before


def test_jellyfins_own_collage_is_left_to_jellyfin(again):
    """it draws a new one from the new songs' covers, unless it is given one"""
    it = again()
    it.mix.cover = (f"/config/metadata/library/{it.mix.id[:2]}/{it.mix.id}/poster.png", PNG)
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5))) is True
    assert it.server.playlist("Mix").cover is None


def test_one_renamed_on_the_server_keeps_its_id_and_its_new_name(again):
    it = again()
    it.mix.name = "Mix for the car"                 # its folder keeps the old name
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5)), playlist_id=it.mix.id) is True
    after = it.server.playlist("Mix for the car")
    assert after.id == it.mix.id and after.tracks == it.pick(1, 5)
    assert len(it.server.playlists) == 1


@pytest.mark.parametrize("trouble", [
    {"make": [500, None]}, {"make": [0, None]}, {"add": [None, 500, None]}, {"add": [None, 0, None]}])
def test_a_server_that_stumbles_in_between_is_asked_again(again, trouble):
    it = again()
    it.server.refuse = trouble
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5))) is True
    assert it.tracks == it.pick(1, 5) and len(it.server.playlists) == 1


def test_a_server_that_goes_on_refusing_is_told_and_the_next_sync_makes_it(again):
    it = again()
    it.server.refuse = {"make": 500}
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5))) is False
    assert "the next sync makes it" in it.client.last_playlist_write_refusal
    it.server.refuse = {}
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5)), playlist_id=it.mix.id) is True
    assert it.tracks == it.pick(1, 5) and it.server.playlist("Mix").id == it.mix.id


def test_one_that_was_made_and_takes_no_songs_is_no_success(again):
    it = again()
    it.server.refuse = {"add": 500}
    assert it.client.update_playlist("Mix", _tracks(it.pick(0, 2))) is False      # songs only come off, no add before
    assert "the next sync makes it" in it.client.last_playlist_write_refusal
    it.server.refuse = {}
    assert it.client.update_playlist("Mix", _tracks(it.pick(0, 2)), playlist_id=it.mix.id) is True
    assert it.tracks == it.pick(0, 2) and it.server.playlist("Mix").id == it.mix.id


@pytest.mark.parametrize("delete", [403, 500, 0])
def test_one_that_cannot_be_deleted_is_never_made_a_second_time(again, delete, monkeypatch):
    """#2098: a delete the server refused left the old one beside a new one"""
    it = again()
    it.server.refuse = {"delete": delete}
    monkeypatch.setattr(it.server, "_delete", lambda playlist: None)
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5))) is False
    assert not it.wrote("make") and set(it.pick(0, 1, 2, 3)) <= set(it.tracks)
    assert "nor make it again" in it.client.last_playlist_write_refusal


def test_a_delete_without_an_answer_that_was_done_goes_on(again):
    it = again()
    it.server.refuse = {"delete": 0}
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5))) is True
    assert it.tracks == it.pick(1, 5) and it.server.playlist("Mix").id == it.mix.id


def test_a_delete_nobody_can_say_anything_about_is_not_followed_by_a_new_one(again, monkeypatch):
    it = again()
    it.server.refuse = {"delete": 0}
    monkeypatch.setattr(it.server, "_delete", lambda playlist: setattr(it.server, "silent", True))
    assert it.client.update_playlist("Mix", _tracks(it.pick(1, 5))) is False
    assert not it.wrote("make")


@pytest.mark.parametrize("version", ["10.8", "10.11", "12"])
def test_one_that_cannot_be_read_is_made_again_whole(version, monkeypatch):
    """and a request that failed in the middle puts no song on it twice"""
    it = Setup(version, monkeypatch, songs=160)
    it.server.refuse = {"read": [500, 500], "add": [None, 500]}
    assert it.client.update_playlist("Mix", _tracks(it.songs)) is True
    assert it.wrote("make") and it.tracks == it.songs


@pytest.mark.parametrize("version", ["10.8", "10.11", "12", "emby"])
def test_a_removal_that_is_never_allowed(version, monkeypatch):
    it = Setup(version, monkeypatch)
    it.server.takes_off = False
    before, wanted = it.tracks, it.pick(0, 5)
    done = it.client.update_playlist("Mix", _tracks(wanted))
    if it.server.emby:                      # its ids are counted, a new one would be a new playlist
        assert not done and not it.wrote("make") and set(before) <= set(it.tracks)
        assert "refused removing tracks (HTTP 400)" in it.client.last_playlist_write_refusal
    else:
        assert done and it.tracks == wanted and it.server.playlist("Mix").id == it.mix.id


# ── a write that doesn't take ───────────────────────────────────────────────

@pytest.fixture(params=["10.8", "10.11", "12", "emby"])
def taking(request, monkeypatch):
    return Setup(request.param, monkeypatch)


@pytest.mark.parametrize("wanted", [(0, 2, 5), (5, 3, 0)])
@pytest.mark.parametrize("trouble, said", [
    ({"add": [500]}, "refused adding tracks (HTTP 500)"),
    ({"add": [0]}, "refused adding tracks (no answer)"),
    ({"remove": [500]}, "refused removing tracks (HTTP 500)"),
    ({"remove": [0, 500]}, "refused removing tracks (no answer)"),
])
def test_a_refused_write_leaves_it_as_it_was_and_says_why(taking, wanted, trouble, said):
    before = taking.tracks
    taking.server.refuse = {what: list(answers) for what, answers in trouble.items()}
    assert taking.client.update_playlist("Mix", _tracks(taking.pick(*wanted))) is False
    assert taking.tracks == before
    assert said in taking.client.last_playlist_write_refusal


@pytest.mark.parametrize("version", ["10.8", "10.11", "12"])
def test_a_write_cut_off_in_the_middle_is_put_back(version, monkeypatch):
    """everything from the first difference is off already when the server
    stops taking songs"""
    it = Setup(version, monkeypatch)
    before = it.tracks
    it.server.refuse = {"add": [None, 500]}
    assert it.client.update_playlist("Mix", _tracks(it.pick(5, 3, 0))) is False
    assert it.tracks == before and it.wrote("remove")


def test_a_removal_a_refresh_wrote_over_is_done_again(taking):
    taking.server.forgets_a_removal = True
    want = taking.pick(0, 2, 5)
    assert taking.client.update_playlist("Mix", _tracks(want)) is True
    assert taking.tracks == want


def test_a_playlist_the_server_goes_on_giving_the_old_songs_is_not_a_success(taking, monkeypatch):
    monkeypatch.setattr(taking.server, "http_delete", lambda *a, **k: SimpleNamespace(status_code=204))
    import requests
    monkeypatch.setattr(requests, "delete", taking.server.http_delete)
    assert taking.client.update_playlist("Mix", _tracks(taking.pick(0, 2, 5))) is False
    assert "2 of its tracks were taken off and jellyfin still has them on it" \
        in taking.client.last_playlist_write_refusal


def test_nothing_comes_off_before_new_songs_are_seen_on_it(taking, monkeypatch):
    """the server knows them, says yes, and has none of them on it after"""
    before, old = taking.tracks, list(taking.mix.entries)
    put_on = taking.server._put_on
    monkeypatch.setattr(taking.server, "_put_on",
                        lambda playlist, items: put_on(playlist, [i for i in items if i in before]))
    for wanted in ((5, 6), (5, 6, 3)):
        assert taking.client.update_playlist("Mix", _tracks(taking.pick(*wanted))) is False
        assert taking.mix.entries == old                    # not taken off and put back
        assert not {eid for ids in taking.wrote("remove") for eid in ids} & {eid for _tid, eid in old}
        assert "it said yes and took none" in taking.client.last_playlist_write_refusal
    # and one that stops answering in between is as it was too
    monkeypatch.setattr(taking.server, "_put_on", put_on)
    for wanted in ((5, 6), (5, 6, 3)):
        taking.server.refuse = {"read": [None, 500]}
        assert taking.client.update_playlist("Mix", _tracks(taking.pick(*wanted))) is False
        assert taking.tracks == before and "(no answer)" in taking.client.last_playlist_write_refusal


@pytest.mark.parametrize("version", ["10.8", "10.11", "12"])
def test_an_order_that_does_not_go_in_again_is_put_back(version, monkeypatch):
    it = Setup(version, monkeypatch)
    before, put_on, adds = it.tracks, it.server._put_on, []

    def only_the_second_takes_none(playlist, items):
        adds.append(items)
        put_on(playlist, [] if len(adds) == 2 else items)
    monkeypatch.setattr(it.server, "_put_on", only_the_second_takes_none)
    # the first go loses them, the second one puts them there
    assert it.client.update_playlist("Mix", _tracks(it.pick(5, 3, 0))) is True
    assert it.tracks == it.pick(5, 3, 0)
    # and when it never takes more than one, it is as it was
    it.server.playlist("Mix").entries.clear()
    put_on(it.mix, before)
    monkeypatch.setattr(it.server, "_put_on", lambda playlist, items: put_on(
        playlist, items if len(items) == 1 or items == before else []))
    assert it.client.update_playlist("Mix", _tracks(it.pick(5, 3, 0))) is False
    assert it.tracks == before and "didn't land" in it.client.last_playlist_write_refusal


def test_the_backups_trouble_is_not_this_ones(setup, monkeypatch):
    monkeypatch.setattr("core.sync.playlist_edit.playlist_backup_enabled", lambda _c: True)
    real = setup.client.copy_playlist

    def copy(*names):
        setup.client._refuse_write(names[1], "the backup's trouble")
        return False
    setup.client.copy_playlist = copy
    assert setup.client.update_playlist("Mix", _tracks(setup.pick(0, 5))) is True
    assert setup.client.last_playlist_write_refusal is None
    setup.client.copy_playlist = real


def test_an_old_reason_is_not_shown_for_a_new_failure(setup):
    setup.server.refuse = {"add": 500}
    assert setup.client.append_to_playlist("Mix", _tracks(setup.pick(5))) is False
    assert setup.client.last_playlist_write_refusal
    setup.client.ensure_connection = lambda: False
    for write in (lambda: setup.client.update_playlist("Mix", []), lambda: setup.client.reconcile_playlist("Mix", []),
                  lambda: setup.client.append_to_playlist("Mix", []),
                  lambda: setup.client.reorder_playlist(setup.mix.id, "Mix", []),
                  lambda: setup.client.write_playlist("Mix", [], playlist_id=setup.mix.id)):
        setup.client.last_playlist_write_refusal = "an old reason"
        assert not write()
        assert setup.client.last_playlist_write_refusal is None


def test_what_the_server_cannot_say_is_not_guessed(setup):
    before = setup.tracks
    setup.server.refuse = {"read": 500}
    for write in (setup.client.reconcile_playlist, setup.client.append_to_playlist):
        assert write("Mix", _tracks(setup.pick(0, 5))) is False
        assert "can't be read" in setup.client.last_playlist_write_refusal
    # "no answer" was read as "no such playlist", and a second one was made
    setup.server.refuse, setup.server.silent = {}, True
    for write in (setup.client.update_playlist, setup.client.reconcile_playlist, setup.client.append_to_playlist):
        for linked in ({}, {"playlist_id": setup.mix.id}):
            assert write("Mix", _tracks(setup.pick(0, 5)), **linked) is False
            assert "doesn't say which playlists it has" in setup.client.last_playlist_write_refusal
    assert setup.client.read_playlist_track_ids("Mix") is None
    setup.server.silent = False
    assert setup.tracks == before and len(setup.server.playlists) == 1


# ── a playlist that isn't soulsync's to write ───────────────────────────────

def test_a_playlist_made_from_a_file_is_never_written(setup):
    """soulsync's own .m3u export lies in the music folder with the name of
    the playlist, and jellyfin shows it as one. deleting it, which is how 10.9
    and 10.10 are written, deletes the file"""
    path = "/media/Car.m3u8"
    song, other, new = setup.pick(0, 1, 2)
    made = setup.server.add_playlist("Car", [song, other], owner=None, path=path)
    # found by its name it is passed over, and the mirror gets one of its own
    assert setup.client.update_playlist("Car", _tracks([new])) is True
    assert made.tracks == [song, other] and setup.server.files_deleted == []
    own, = [p for p in setup.server.playlists.values() if p.name == "Car" and p is not made]
    assert own.tracks == [new]
    # what a mirror's link looks through (#2098)
    assert [p.id for p in setup.client.get_playlists_by_name("car")] == [own.id]
    # a mirror that was linked to it by name follows its own one from now on
    assert setup.client.get_playlist_by_id(made.id) is None
    assert setup.client.update_playlist("Car", _tracks([song]), playlist_id=made.id) is True
    assert setup.server.playlists[own.id].tracks == [song] and made.tracks == [song, other]
    # the page shows it as read only, and a click in the editor says why
    listed = {p.id: p.readonly for p in setup.client.get_all_playlists()}
    assert listed == {made.id: True, own.id: False, setup.mix.id: False}
    assert setup.client.write_playlist("Car", [new], playlist_id=made.id) is None
    assert "from a file (Car.m3u8)" in setup.client.last_playlist_write_refusal
    assert made.tracks == [song, other] and setup.server.files_deleted == []


def test_not_even_an_id_gets_the_file_deleted(again):
    """the aligner has only the id the page gave it"""
    it = again()
    made = it.server.add_playlist("Car", it.pick(0, 1, 2), owner=None, path="/media/Car.m3u")
    assert it.client.reorder_playlist(made.id, "Car", it.pick(0, 2)) is False
    assert "from a file (Car.m3u)" in it.client.last_playlist_write_refusal
    assert it.server.files_deleted == [] and made.tracks == it.pick(0, 1, 2)


@pytest.mark.parametrize("version", ["10.9", "10.10", "10.11", "12"])
def test_somebody_elses_playlist_says_so(version, monkeypatch):
    it = Setup(version, monkeypatch, owner=KIM, public=True)
    for write in (it.client.update_playlist, it.client.append_to_playlist, it.client.reconcile_playlist):
        assert write("Mix", _tracks(it.pick(0, 1, 2, 3, 5))) is False
        assert "HTTP 403, it belongs to another user" in it.client.last_playlist_write_refusal
    assert it.tracks == it.pick(0, 1, 2, 3) and not it.wrote("delete")


# ── the editor ──────────────────────────────────────────────────────────────

@pytest.fixture()
def click(setup, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, "_server_playlist_guard",
                        lambda server, pid, name: (setup.client, pid, name, None))
    monkeypatch.setattr(web_server.config_manager, "get_active_media_server", lambda: "jellyfin")
    monkeypatch.setattr("core.library.live_ids.live_id", lambda client, server, tid, **_k: str(tid))
    setup.saved = []
    monkeypatch.setattr(web_server, "_persist_find_and_add_match", lambda *a, **k: setup.saved.append(a))

    def call(what, playlist_id=None, **body):
        view = getattr(web_server, {"align": "server_playlist_align"}.get(what, f"server_playlist_{what}_track"))
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        with web_server.app.test_request_context(json={"playlist_name": "Mix", **body}):
            answer = view(playlist_id or setup.mix.id)
        body, status = answer if isinstance(answer, tuple) else (answer, 200)
        return status, body.get_json()
    return call


def test_a_click_changes_one_song_and_leaves_the_order_alone(setup, click):
    """the editor read the playlist sorted by name and wrote that order back"""
    status, said = click("remove", track_id=setup.songs[1])
    assert (status, said["success"], said["new_playlist_id"]) == (200, True, setup.mix.id)
    assert setup.tracks == setup.pick(0, 2, 3)
    status, said = click("replace", old_track_id=setup.songs[2], new_track_id=setup.songs[6])
    assert (status, said["new_playlist_id"]) == (200, setup.mix.id)
    assert setup.tracks == setup.pick(0, 6, 3)
    status, _said = click("add", track_id=setup.songs[7])
    assert status == 200 and setup.tracks == setup.pick(0, 6, 3, 7)
    status, _said = click("align", matched_ids=setup.pick(7, 0, 3, 6))
    assert status == 200 and setup.tracks == setup.pick(7, 0, 3, 6)


def test_the_last_song_can_be_taken_out(setup, click):
    for number in range(4):
        assert click("remove", track_id=setup.songs[number])[0] == 200
    assert setup.tracks == []


def test_a_click_the_server_refused_is_not_called_done(setup, click):
    """it said "Track removed" whatever the server had answered"""
    before = setup.tracks
    setup.server.refuse = {"add": 500, "remove": 500, "delete": 500}
    for what, body in (("remove", {"track_id": setup.songs[1]}),
                       ("replace", {"old_track_id": setup.songs[2], "new_track_id": setup.songs[6],
                                    "source_track_id": "sp1"}),
                       ("add", {"track_id": setup.songs[7], "source_track_id": "sp1"})):
        status, said = click(what, **body)
        assert status == 502 and said["error"].startswith("The playlist was not changed: jellyfin")
    status, said = click("align", matched_ids=setup.pick(3, 0, 1, 2))
    assert status == 500 and "HTTP 500" in said["error"]
    assert setup.tracks == before and setup.saved == []


def test_a_click_goes_to_the_playlist_on_the_page_not_to_its_namesake(setup, click):
    twin = setup.server.add_playlist("Mix", setup.pick(0, 1))
    for what, body in (("remove", {"track_id": setup.songs[1]}),
                       ("replace", {"old_track_id": setup.songs[0], "new_track_id": setup.songs[6]}),
                       ("add", {"track_id": setup.songs[7]})):
        assert click(what, twin.id, **body)[0] == 200
    assert setup.server.playlists[twin.id].tracks == setup.pick(6, 7)
    assert setup.server.playlists[setup.mix.id].tracks == setup.pick(0, 1, 2, 3)


def test_a_video_on_the_playlist_survives_a_click(setup, click):
    """the page lists songs only, but the playlist is written whole"""
    video, = setup.server.add_songs(1, kind="MusicVideo")
    setup.server._put_on(setup.mix, [video])
    assert video not in [t.ratingKey for t in setup.client.get_playlist_tracks(setup.mix.id)]
    assert click("remove", track_id=setup.songs[1])[0] == 200
    assert setup.tracks == [*setup.pick(0, 2, 3), video]


def test_a_playlist_made_from_a_file_refuses_a_click(setup, click):
    made = setup.server.add_playlist("Car", setup.pick(0, 1), owner=None, path="/media/Car.m3u")
    status, said = click("remove", made.id, track_id=setup.songs[0])
    assert status == 502 and "from a file (Car.m3u)" in said["error"]
    assert made.tracks == setup.pick(0, 1)


# ── reading, copying ────────────────────────────────────────────────────────

def test_the_tracks_come_in_the_order_they_are_played(setup, monkeypatch):
    assert [t.ratingKey for t in setup.client.get_playlist_tracks(setup.mix.id)] == setup.pick(0, 1, 2, 3)
    long = Setup(setup.server.version, monkeypatch, songs=1200, on_it=1200)
    assert [t.ratingKey for t in long.client.get_playlist_tracks(long.mix.id)] == long.songs


def test_the_backup_is_the_playlist_as_it_was_every_time(setup, monkeypatch):
    monkeypatch.setattr("core.sync.playlist_edit.playlist_backup_enabled", lambda _c: True)
    for want in (setup.pick(5, 1), setup.pick(3, 5, 0)):
        before = setup.tracks
        assert setup.client.update_playlist("Mix", _tracks(want)) is True
        assert setup.server.tracks("Mix Backup") == before and setup.tracks == want
    assert len(setup.server.playlists) == 2


# ── pictures ────────────────────────────────────────────────────────────────

def test_a_playlist_gets_its_cover(setup, tmp_path):
    """sent as it is, no server ever took one"""
    setup.server.web["http://pics/mix.webp"] = b"from the web"
    assert setup.client.set_playlist_image("Mix", "http://pics/mix.webp") is True
    assert setup.mix.cover[1] == b"from the web"
    # soulsync's own covers are read from their file: their address wants a sign in
    own = tmp_path / "7.png"
    own.write_bytes(PNG)
    assert setup.client.set_playlist_image("Mix", "http://127.0.0.1:8008/api/x", local_path=str(own)) is True
    assert setup.mix.cover[1] == PNG
    assert setup.client.set_playlist_image("Mix", "http://pics/mix.webp", local_path=str(tmp_path / "gone")) is True
    assert setup.mix.cover[1] == b"from the web"
    setup.server.refuse = {"picture": 500}
    assert setup.client.set_playlist_image("Mix", "http://pics/mix.webp") is False


def test_a_picture_goes_out_as_what_it_is(setup, monkeypatch):
    import requests
    kinds = []
    monkeypatch.setattr(requests, "post", lambda url, headers=None, **kw: kinds.append(headers["Content-Type"])
                        or SimpleNamespace(raise_for_status=lambda: None))
    for content, said in ((b"RIFF\x00\x00\x00\x00WEBPVP8 ", None), (PNG, "image/jpeg"),
                          (b"something", "image/gif; charset=x"), (b"something", "text/html")):
        setup.client._upload_image("77", content, said)
    assert kinds == ["image/webp", "image/png", "image/gif", "image/jpeg"]


def test_artists_and_albums_get_theirs(setup):
    item = SimpleNamespace(ratingKey="77", title="Them")
    assert setup.client.update_artist_poster(item, PNG) and setup.client.update_artist_background(item, b"wide")
    assert setup.client.update_album_poster(SimpleNamespace(ratingKey="78", title="It"), PNG)
    assert setup.server.pictures == {"77/Primary/0": PNG, "77/Backdrop/0": b"wide", "78/Primary/0": PNG}
    setup.server.refuse = {"picture": 500}
    assert not setup.client.update_album_poster(SimpleNamespace(ratingKey="78", title="It"), PNG)


# ── what else the versions differ in ────────────────────────────────────────

def test_the_songs_saved_since_are_found_on_every_version(setup):
    setup.server.songs[setup.songs[2]]["_saved"] = "2026-12-20T10:00:00Z"
    from datetime import datetime, timezone
    since = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert setup.client.get_track_ids_saved_since(since) == [setup.songs[2]]


def test_a_kept_copy_takes_the_place_of_the_other_one(setup):
    """#2172: before a duplicate goes, its places on playlists get the copy
    that stays"""
    from core.sync.playlist_entry_move import move_entries
    old, new = setup.pick(1, 6)
    assert move_entries("jellyfin", setup.client, ["Mix"], old, new) == {
        "moved": ["Mix"], "skipped": [], "failed": []}
    assert setup.tracks == setup.pick(0, 6, 2, 3)
    setup.server.refuse = {"add": 500, "remove": 500, "delete": 500}
    out = move_entries("jellyfin", setup.client, ["Mix"], new, old)
    assert out["moved"] == [] and out["failed"] and setup.tracks == setup.pick(0, 6, 2, 3)
