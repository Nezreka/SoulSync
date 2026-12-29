"""the presence gate matrix: each gate off -> nothing sent; all on ->
sent; stop -> exactly one delete"""

from __future__ import annotations

from types import SimpleNamespace

from core.social import presence as P


def session(**kw):
    base = {"item_type": "track", "item_id": "55", "playing": True, "position": 12.0,
            "duration": 200.0, "context": None,
            "meta": {"title": "Song", "subtitle": "Artist", "parent_title": "Album"}}
    base.update(kw)
    return SimpleNamespace(**base)


def row(**kw):
    base = {"profile_id": 3, "enabled": True, "show_now_playing": True,
            "visibility": "public", "accepted_friend_count": 0, "profile_key": "k" * 64}
    base.update(kw)
    return base


class Rig:
    def __init__(self, profile_row, private=False):
        self.sent = []
        self.cleared = []
        self.sync = P.PresenceSync(
            get_row=lambda pid: profile_row,
            is_private=lambda pid, s: private,
            send=lambda r, payload: self.sent.append(payload),
            clear=lambda r: self.cleared.append(r["profile_id"]),
            clock=lambda: 1000.0)


def test_all_gates_on_sends():
    rig = Rig(row())
    assert rig.sync.beat(3, session()) is True
    assert rig.sent[0]["track_title"] == "Song"
    assert rig.sent[0]["artist_name"] == "Artist"
    assert rig.sent[0]["paused"] is False


def test_each_gate_off_sends_nothing():
    for bad in (row(enabled=False), row(show_now_playing=False),
                row(visibility="code_only", accepted_friend_count=0),
                row(visibility="friends_only", accepted_friend_count=0),
                None):
        rig = Rig(bad)
        assert rig.sync.beat(3, session()) is False
        assert rig.sent == []
    rig = Rig(row(), private=True)  # private session / excluded playlist
    assert rig.sync.beat(3, session()) is False
    assert rig.sent == []


def test_friends_only_with_friends_sends():
    rig = Rig(row(visibility="friends_only", accepted_friend_count=2))
    assert rig.sync.beat(3, session()) is True


def test_non_track_and_repeat_beats():
    rig = Rig(row())
    assert rig.sync.beat(3, session(item_type="movie")) is False
    assert rig.sync.beat(3, session()) is True
    assert rig.sync.beat(3, session()) is False  # same track, inside the heartbeat window
    assert rig.sync.beat(3, session(playing=False)) is True  # pause is a change
    assert rig.sent[-1]["paused"] is True


def test_stop_clears_once():
    rig = Rig(row())
    rig.sync.beat(3, session())
    assert rig.sync.stop(3) is True
    assert rig.cleared == [3]
    assert rig.sync.stop(3) is False  # already cleared: no second delete
    assert rig.cleared == [3]


def test_gate_closing_clears_once():
    profile_row = row()
    rig = Rig(profile_row)
    rig.sync.beat(3, session())
    profile_row["show_now_playing"] = False  # the toggle turns off mid-play
    assert rig.sync.beat(3, session(position=30.0)) is False
    assert rig.cleared == [3]
    assert rig.sync.beat(3, session(position=40.0)) is False
    assert rig.cleared == [3]  # still exactly one delete


def test_failed_send_leaves_no_mark_and_retries():
    # the mark is recorded only after a send that didn't raise: a
    # failed push must not suppress the next beat for a heartbeat
    # window while the node never got anything
    attempts = []

    def flaky(r, payload):
        attempts.append(payload)
        if len(attempts) == 1:
            raise RuntimeError("node down")

    rig = Rig(row())
    rig.sync._send = flaky
    assert rig.sync.beat(3, session()) is False
    assert rig.sync.beat(3, session()) is True  # retried at once, not in 30s
    assert len(attempts) == 2


def test_stop_during_send_is_not_resurrected_by_the_beat():
    # a stop that lands while a send is in flight finds no live mark;
    # the beat must notice the generation moved and clear its own
    # push instead of recording a mark nobody will clear
    rig = Rig(row())

    def send_then_stop(r, payload):
        rig.sent.append(payload)
        rig.sync.stop(3)

    rig.sync._send = send_then_stop
    assert rig.sync.beat(3, session()) is False
    assert rig.cleared == [3]  # the beat cleared the push it just made
    assert rig.sync.stop(3) is False  # and nothing remains to clear


def test_nothing_is_looked_up_for_somebody_who_never_joined():
    asked = []
    sync = P.PresenceSync(get_row=lambda pid: None, is_private=lambda pid, s: asked.append(pid),
                          send=lambda r, p: None, clear=lambda r: None)
    assert sync.beat(3, session()) is False
    assert asked == []


def test_the_last_word_is_said_last():
    # a stop right after a play: said the other way round, the song would
    # stay up on metasync
    import threading
    line, said, first, go = P._Line(), [], threading.Event(), threading.Event()

    def slow():
        first.set()
        go.wait(5)
        said.append("play one")

    line.put(3, slow)
    assert first.wait(5)
    done = threading.Event()
    line.put(3, lambda: said.append("play two"))        # overtaken by the stop: never said
    line.put(3, lambda: (said.append("stop"), done.set()))
    go.set()
    assert done.wait(5)
    assert said == ["play one", "stop"]


def test_a_call_that_fails_does_not_end_the_line():
    import threading
    line, done = P._Line(), threading.Event()
    line.put(1, lambda: 1 / 0)
    line.put(2, done.set)
    assert done.wait(5)
