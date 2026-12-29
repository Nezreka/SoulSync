"""a token is checked once in a while, and one lost answer signs nobody out."""

import pytest
import requests

from core import listenbrainz_client as LB


class Answer:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body

    def __bool__(self):
        return self.status_code < 400

    def json(self):
        if self._body is None:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return self._body


GOOD = Answer(body={"valid": True, "user_name": "me"})
PAGE = Answer()  # 200, but listenbrainz's web page


@pytest.fixture
def ask(monkeypatch):
    """ask(answer, token) makes a client while listenbrainz answers that"""
    asked = []

    def make(answer, token="t"):
        def reply(self, method, url, **kwargs):
            asked.append(url)
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(LB.ListenBrainzClient, "_make_request_with_retry", reply)
        return LB.ListenBrainzClient(token=token, base_url="").is_authenticated()
    make.asked = asked
    return make


def later(monkeypatch):
    now = LB.time.monotonic()
    monkeypatch.setattr(LB.time, "monotonic", lambda: now + LB.TOKEN_CHECK_SECONDS + 1)


def test_the_next_client_does_not_ask_again(ask, monkeypatch):
    assert ask(GOOD) and ask(PAGE)
    assert len(ask.asked) == 1
    later(monkeypatch)
    assert ask(GOOD)
    assert len(ask.asked) == 2


@pytest.mark.parametrize("answer", [PAGE, Answer(502), Answer(429), requests.exceptions.ConnectionError("gone")])
def test_no_answer_is_not_signed_out(ask, monkeypatch, answer):
    assert ask(GOOD)
    later(monkeypatch)
    assert ask(answer)


@pytest.mark.parametrize("answer", [Answer(body={"valid": False}), Answer(401)])
def test_a_refused_token_is_forgotten(ask, monkeypatch, answer):
    assert ask(GOOD)
    later(monkeypatch)
    assert not ask(answer)
    assert not ask(PAGE)


def test_another_token_is_asked_for_itself(ask):
    assert ask(GOOD)
    assert not ask(PAGE, token="other")
