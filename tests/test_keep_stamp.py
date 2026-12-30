"""whose the answers are that a browser keeps for its next visit
(webui/src/app/kept-answers.ts). the browser compares this stamp and nothing
else, so everything that changes what somebody may see has to change it."""

from pathlib import Path

from core.security.session_profile import keep_stamp

PERMS = {"music.access": True, "movies.max_rating": "PG", "requests.movies.limit": {"count": 3, "days": 7}}
ROOT = Path(__file__).resolve().parents[1]


def _stamp(pid=3, perms=PERMS, **kw):
    return keep_stamp(pid, perms, **{"guest": False, "secret": "s1", **kw})


def test_the_same_visit_again_is_the_same_stamp():
    assert _stamp() == _stamp(perms=dict(reversed(list(PERMS.items()))))
    assert len(_stamp()) == 24


def test_everything_that_changes_what_you_see_changes_it():
    others = [
        _stamp(4),
        _stamp(perms={**PERMS, "movies.max_rating": "G"}),
        _stamp(perms={**PERMS, "music.hide_explicit": True}),
        _stamp(sides_off=["video"]),
        _stamp(secret="s2"),
        _stamp(build="c0ffee"),
    ]
    assert len({_stamp(), *others}) == len(others) + 1


def test_the_order_of_the_sides_is_nothing():
    assert _stamp(sides_off=["games", "video"]) == _stamp(sides_off=["video", "games"])


def test_nobody_a_guest_or_unknown_rights_keep_nothing():
    assert _stamp(None) is None
    assert _stamp(0) is None
    assert _stamp(guest=True) is None
    assert _stamp(perms=None) is None


def test_sets_and_bytes_are_fine():
    assert _stamp(perms={"library.scopes": {2, 1}}) == _stamp(perms={"library.scopes": {1, 2}})
    assert _stamp(secret=b"s1") == _stamp(secret="s1")


def test_it_says_nothing_about_the_rights():
    assert "PG" not in _stamp() and "music" not in _stamp()


def test_signing_out_throws_them_away():
    """both ways out: the manager's and the player's"""
    manager = (ROOT / "webui/static/init.js").read_text(encoding="utf-8")
    out = manager.split("async function soulsyncLogout()")[1].split("\n}")[0]
    assert out.index("deleteDatabase('soulsync-kept')") < out.index("/api/auth/logout")
    player = (ROOT / "webui/src/routes/player/-ui/profiles.tsx").read_text(encoding="utf-8")
    out = player.split("const signOut = async")[1].split("\n  };")[0]
    assert out.index("await forgetKept()") < out.index("/api/auth/logout")
