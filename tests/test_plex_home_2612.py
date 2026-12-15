"""#2612: a plex home holds several people. after plex approves the sign-in
the login screen offers them, and the one picked signs in as themselves,
with their own pin, never with the home admin's rights."""

from __future__ import annotations

from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from core.security import plex_home


@pytest.fixture(autouse=True)
def _fresh():
    plex_home._reset_for_tests()
    yield
    plex_home._reset_for_tests()


class _Account:
    HOMEUSERS = "https://plex.tv/api/home/users"

    def __init__(self, xml=None, switch=None):
        self.xml, self.switch, self.calls = xml, switch, []
        self._session = SimpleNamespace(post="POST")

    def query(self, url, method=None, params=None):
        self.calls.append((url, method, params))
        if url.endswith("/switch"):
            return self.switch(params or {})
        return ElementTree.fromstring(self.xml)


HOME = """<MediaContainer>
  <User id="1" title="Dad" admin="1" protected="1" thumb="https://plex.tv/users/a/avatar"/>
  <User id="22" title="Kid" admin="0" protected="0" thumb="http://insecure/x"/>
</MediaContainer>"""


def test_home_users_are_read_and_cleaned():
    users = plex_home.home_users("tok", account=_Account(HOME))
    assert users == [
        {"id": "1", "title": "Dad", "thumb": "https://plex.tv/users/a/avatar", "protected": True, "admin": True},
        {"id": "22", "title": "Kid", "thumb": "", "protected": False, "admin": False},
    ]
    assert plex_home.public_users(users)[0] == {
        "id": "1", "title": "Dad", "thumb": "https://plex.tv/users/a/avatar", "protected": True}


def test_no_home_answer_is_no_picker():
    class Broken(_Account):
        def query(self, *a, **k):
            raise RuntimeError("plex.tv down")
    assert plex_home.home_users("tok", account=Broken()) == []


def test_switch_returns_the_home_users_own_token():
    acc = _Account(switch=lambda params: ElementTree.fromstring(
        '<user authenticationToken="kid-token"/>'))
    assert plex_home.switch_home_user("tok", "22", account=acc) == "kid-token"
    assert acc.calls[-1] == ("https://plex.tv/api/home/users/22/switch", "POST", {})


def test_a_refused_pin_is_a_wrong_pin():
    from plexapi.exceptions import Unauthorized

    def refuse(params):
        raise Unauthorized("401")
    acc = _Account(switch=refuse)
    with pytest.raises(plex_home.WrongPin):
        plex_home.switch_home_user("tok", "1", pin="0000", account=acc)
    assert acc.calls[-1][2] == {"pin": "0000"}


def test_the_held_account_expires_and_wrong_pins_use_it_up():
    key = plex_home.hold("tok", [{"id": "1"}], now=1000.0)
    assert plex_home.held(key, now=1000.0 + plex_home.TTL_SECONDS - 1) is not None
    assert plex_home.held(key, now=1000.0 + plex_home.TTL_SECONDS + 1) is None

    key = plex_home.hold("tok", [{"id": "1"}])
    for _ in range(plex_home.MAX_PIN_TRIES - 1):
        assert plex_home.wrong_pin(key) is False
    assert plex_home.wrong_pin(key) is True
    assert plex_home.held(key) is None
    assert plex_home.held(None) is None
