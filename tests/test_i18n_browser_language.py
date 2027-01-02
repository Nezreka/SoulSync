"""The language the shell falls back to when nobody has picked one yet.

First run has no profile and no cookie, so the only thing saying which language
a person reads is the browser's Accept-Language. It is a hint: a language the
profile chose (or a pick saved in the cookie) is looked at first and is never
overruled by the header.
"""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

from core import i18n  # noqa: E402


@pytest.mark.parametrize(
    "header, expected",
    [
        ("ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7", "ru"),
        ("en-US,en;q=0.9", "en"),
        ("ru", "ru"),
        ("ru-KZ", "ru"),
        ("de-DE,de;q=0.9,en;q=0.8", "en"),
        ("de-DE,de;q=0.9,ru;q=0.5", "ru"),
        ("en;q=0.4,ru;q=0.9", "ru"),
        ("ru;q=0,en;q=0.5", "en"),
        ("*,en;q=0.3", "en"),
        ("*", "en"),
        ("", "en"),
        (None, "en"),
        ("not a language", "en"),
        ("ru;q=oops,en;q=0.2", "en"),
    ],
)
def test_the_browser_is_asked_which_language_it_wants(header, expected):
    assert i18n.from_accept_language(header) == expected


def _shell_in(headers: dict[str, str], profile_language):
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(web_server, "get_current_profile_id", lambda: 1 if profile_language else None)
        monkeypatch.setattr(
            web_server,
            "get_database",
            lambda: type("_Db", (), {"get_profile": lambda self, _pid: {"language": profile_language}})(),
        )
        with web_server.app.test_request_context("/", headers=headers):
            return web_server._shell_language()
    finally:
        monkeypatch.undo()


def test_first_run_takes_the_language_from_the_browser():
    assert _shell_in({"Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"}, None) == "ru"


def test_a_saved_pick_beats_the_browser():
    assert _shell_in(
        {"Accept-Language": "ru-RU,ru;q=0.9", "Cookie": "soulsync_lang=en"}, None
    ) == "en"


def test_the_profile_beats_both():
    assert _shell_in(
        {"Accept-Language": "en-US,en;q=0.9", "Cookie": "soulsync_lang=en"}, "ru"
    ) == "ru"


def test_without_a_browser_hint_it_is_english():
    assert _shell_in({}, None) == "en"
