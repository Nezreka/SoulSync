"""the beatport scraper's cloudflare escape hatch.

beatport 403s plain requests sessions. with flaresolverr configured the
scraper solves once, serves the rendered page, and rides the clearance
cookies on later requests. without flaresolverr it must behave exactly
as it always has - blocked response returned untouched, solver never
consulted.
"""

import pytest

import beatport_unified_scraper as bus


class _FakeResponse:
    def __init__(self, status_code=200, content=b"<html>direct</html>"):
        self.status_code = status_code
        self.content = content
        self.text = content.decode()

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code} for url")


class _FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.cookies = _FakeCookies()
        self.headers = {}

    def get(self, url, timeout=None):
        self.calls.append(url)
        return self.responses.pop(0) if self.responses else _FakeResponse(403)


class _FakeCookies:
    def __init__(self):
        self.jar = {}

    def set(self, name, value):
        self.jar[name] = value


class _NeverClient:
    def __init__(self, *a, **k):
        raise AssertionError("flaresolverr must not be consulted")


class _SolvingClient:
    instances = 0

    last_session_id = None

    def __init__(self, base_url, timeout=30, session_id=""):
        type(self).instances += 1
        type(self).last_session_id = session_id
        self.session_id = session_id
        self.last_cookies = {"cf_clearance": "tok"}
        self.last_user_agent = "solved-ua"

    def request(self, method, url, data=None):
        return 200, "<html><div class='partial-artwork'>solved</div></html>", url


@pytest.fixture(autouse=True)
def _fresh_clearance(monkeypatch):
    monkeypatch.setattr(bus, "_cf_clearance", {"at": 0.0, "cookies": {}, "ua": ""})
    monkeypatch.setattr(bus, "last_block", {})
    _SolvingClient.instances = 0


def _scraper(monkeypatch, responses, solver="http://flare:8191", client=_SolvingClient):
    s = bus.BeatportUnifiedScraper()
    monkeypatch.setattr(s, "session", _FakeSession(responses))
    monkeypatch.setattr(bus, "flaresolverr_url", lambda: solver)
    monkeypatch.setattr(bus, "FlareSolverrClient", client)
    return s


def test_a_direct_200_never_touches_the_solver(monkeypatch):
    s = _scraper(monkeypatch, [_FakeResponse(200)], client=_NeverClient)
    r = s._get("https://beatport.com/x")
    assert r.status_code == 200 and r.content == b"<html>direct</html>"


def test_without_flaresolverr_the_403_surfaces_exactly_as_before(monkeypatch):
    s = _scraper(monkeypatch, [_FakeResponse(403)], solver="", client=_NeverClient)
    r = s._get("https://beatport.com/x")
    assert r.status_code == 403
    assert s.session.calls == ["https://beatport.com/x"]
    # and get_page turns that into None, the shape every caller handles
    assert s.get_page("https://beatport.com/x") is None


def test_a_403_with_flaresolverr_serves_the_rendered_page(monkeypatch):
    s = _scraper(monkeypatch, [_FakeResponse(403)])
    soup = s.get_page("https://beatport.com/genre/x/1")
    assert soup is not None
    assert soup.find(class_="partial-artwork").get_text() == "solved"
    # the clearance rides the session for later direct requests
    assert s.session.cookies.jar == {"cf_clearance": "tok"}
    assert s.session.headers["User-Agent"] == "solved-ua"
    assert _SolvingClient.instances == 1


def test_a_cached_clearance_is_tried_before_paying_for_a_new_solve(monkeypatch):
    first = _scraper(monkeypatch, [_FakeResponse(403)])
    first._get("https://beatport.com/a")
    assert _SolvingClient.instances == 1
    # a second scraper hits a 403, applies the cached clearance, and its
    # direct retry succeeds - no second browser solve
    second = _scraper(monkeypatch, [_FakeResponse(403), _FakeResponse(200)])
    r = second._get("https://beatport.com/b")
    assert r.status_code == 200
    assert _SolvingClient.instances == 1
    assert second.session.cookies.jar == {"cf_clearance": "tok"}


def test_a_failed_solve_returns_the_original_block(monkeypatch):
    class _Exploding:
        def __init__(self, *a, **k):
            pass

        def request(self, *a, **k):
            raise RuntimeError("challenge timeout")

    s = _scraper(monkeypatch, [_FakeResponse(403)], client=_Exploding)
    r = s._get("https://beatport.com/x")
    assert r.status_code == 403


def test_a_solve_that_still_blocks_returns_the_original_block(monkeypatch):
    class _StillBlocked(_SolvingClient):
        def request(self, method, url, data=None):
            return 403, "<html>denied</html>", url

    s = _scraper(monkeypatch, [_FakeResponse(403)], client=_StillBlocked)
    r = s._get("https://beatport.com/x")
    assert r.status_code == 403
    assert not isinstance(r, bus._SolvedResponse)


def test_the_solver_session_is_beatports_own(monkeypatch):
    # its own browser session id, so a poisoned ext.to session never costs
    # beatport a re-solve (and vice versa)
    s = _scraper(monkeypatch, [_FakeResponse(403)])
    s._get("https://beatport.com/x")
    assert _SolvingClient.last_session_id == "soulsync-beatport"


# #2608: a 403 used to reach the page as "section not found". the scraper now
# remembers the block so the page can name it and point at flaresolverr.

def test_a_block_without_a_solver_says_set_up_flaresolverr(monkeypatch):
    s = _scraper(monkeypatch, [_FakeResponse(403)], solver="", client=_NeverClient)
    s._get("https://beatport.com/x")
    message = bus.blocked_message()
    assert "HTTP 403" in message and "FlareSolverr URL" in message


def test_a_solver_that_fails_is_named(monkeypatch):
    class _Exploding:
        def __init__(self, *a, **k):
            pass

        def request(self, *a, **k):
            raise RuntimeError("connection refused")

    s = _scraper(monkeypatch, [_FakeResponse(403)], client=_Exploding)
    s._get("https://beatport.com/x")
    assert "http://flare:8191" in bus.blocked_message()


def test_a_page_that_loads_clears_the_block(monkeypatch):
    s = _scraper(monkeypatch, [_FakeResponse(403), _FakeResponse(200)], solver="", client=_NeverClient)
    s._get("https://beatport.com/x")
    assert bus.blocked_message()
    s._get("https://beatport.com/y")
    assert bus.blocked_message() is None


def test_a_solved_page_clears_the_block(monkeypatch):
    bus._note_block(403, "")
    s = _scraper(monkeypatch, [_FakeResponse(403)])
    s._get("https://beatport.com/x")
    assert bus.blocked_message() is None


def test_an_old_block_is_forgotten(monkeypatch):
    bus._note_block(403, "")
    bus.last_block["at"] -= bus.BLOCK_MEMORY_SECONDS + 1
    assert bus.blocked_message() is None


def test_a_failed_beatport_answer_carries_the_block_reason(monkeypatch):
    from flask import Flask, jsonify
    import api.beatport as route

    app = Flask(__name__)
    app.register_blueprint(route.bp)

    @app.route("/api/beatport/_probe_fail")
    def _fail():
        return jsonify({"success": False, "error": "Featured Charts section not found"})

    @app.route("/api/beatport/_probe_ok")
    def _ok():
        return jsonify({"success": True, "charts": []})

    app.after_request(route._say_when_blocked)
    client = app.test_client()

    body = client.get("/api/beatport/_probe_fail").get_json()
    assert body["error"] == "Featured Charts section not found"

    bus._note_block(403, "")
    body = client.get("/api/beatport/_probe_fail").get_json()
    assert body["blocked"] is True and "FlareSolverr" in body["error"]
    assert client.get("/api/beatport/_probe_ok").get_json() == {"success": True, "charts": []}


# #2629: a crashed chrome tab poisons the fixed session id for good. a failed
# solve destroys the session and tries once more on a fresh one.

class _CrashedThenFresh(_SolvingClient):
    calls = 0
    closed = 0

    def request(self, method, url, data=None):
        type(self).calls += 1
        if type(self).closed == 0:
            raise RuntimeError("Error solving the challenge. Message: tab crashed")
        return super().request(method, url, data)

    def close(self):
        type(self).closed += 1


def test_a_crashed_session_is_destroyed_and_retried(monkeypatch):
    _CrashedThenFresh.calls = 0
    _CrashedThenFresh.closed = 0
    s = _scraper(monkeypatch, [_FakeResponse(403)], client=_CrashedThenFresh)
    r = s._get("https://beatport.com/x")
    assert isinstance(r, bus._SolvedResponse) and r.status_code == 200
    assert (_CrashedThenFresh.calls, _CrashedThenFresh.closed) == (2, 1)
    assert _CrashedThenFresh.last_session_id == "soulsync-beatport"


def test_a_solved_page_that_still_blocks_gets_a_fresh_session_once(monkeypatch):
    class _Blocked(_SolvingClient):
        calls = 0
        closed = 0

        def request(self, method, url, data=None):
            type(self).calls += 1
            return 403, "<html>denied</html>", url

        def close(self):
            type(self).closed += 1

    s = _scraper(monkeypatch, [_FakeResponse(403)], client=_Blocked)
    assert s._get("https://beatport.com/x").status_code == 403
    assert (_Blocked.calls, _Blocked.closed) == (2, 1)   # one retry, never a loop


def test_a_timeout_is_not_retried(monkeypatch):
    class _Slow(_SolvingClient):
        calls = 0

        def request(self, method, url, data=None):
            type(self).calls += 1
            raise RuntimeError("Error solving the challenge. Timeout after 45.0 seconds.")

        def close(self):
            raise AssertionError("a timeout must not destroy the session")

    s = _scraper(monkeypatch, [_FakeResponse(403)], client=_Slow)
    assert s._get("https://beatport.com/x").status_code == 403
    assert _Slow.calls == 1


def test_the_fetch_warning_names_the_solver_error(monkeypatch, caplog):
    from core.beatport import fetch
    monkeypatch.setattr(bus, "last_block", {"at": 1.0, "status": 403, "solver": "http://flare:8191",
                                            "solver_error": "tab crashed"})
    seen = []
    monkeypatch.setattr(fetch.logger, "warning", lambda msg, *a: seen.append(msg % a))

    class _S:
        def _get(self, url, timeout=None):
            return _FakeResponse(403)
    assert fetch.fetch_next_data("https://beatport.com/q", scraper=_S(), use_cache=False) is None
    assert seen and "tab crashed" in seen[0] and "set up flaresolverr" not in seen[0]
