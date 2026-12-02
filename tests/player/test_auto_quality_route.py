"""the playable route's auto quality: the 4k question, the admin's rule and
the person's answer."""

from __future__ import annotations

import pytest

pytest.importorskip("flask")

from flask import Flask  # noqa: E402

import api.player_stream as PS  # noqa: E402
from core.player import auto_quality as AQ  # noqa: E402

FOURK = {"file_id": 11, "item_id": 5, "height": 2160, "video_codec": "hevc", "dynamic_range": None,
         "size_bytes": 60 * 1024 ** 3, "runtime_seconds": 7200}
HD = {"file_id": 12, "item_id": 6, "height": 1080, "video_codec": "h264", "dynamic_range": None,
      "size_bytes": 8 * 1024 ** 3, "runtime_seconds": 7200}


@pytest.fixture()
def ctx(monkeypatch):
    app = Flask(__name__)
    state = {"versions": [FOURK], "rule": "ask", "copy": {"library_id": 2, "library": "Movies"}}
    import api.player_info as PI
    monkeypatch.setattr(PI, "visible_versions", lambda kind, item_id: list(state["versions"]))
    monkeypatch.setattr(AQ, "policy", lambda: state["rule"])
    monkeypatch.setattr(PS, "_copy_offer", lambda item_type, version: state["copy"])

    def call(query):
        with app.test_request_context(f"/x?{query}"):
            return PS._auto_choice("movie", "5", None)
    return call, state


def test_a_copy_that_plays_as_it_is_needs_no_question(ctx):
    call, state = ctx
    state["versions"] = [FOURK, HD]
    choice, asked = call("q=auto&max_h=1080")
    assert asked is None and choice.version["file_id"] == 12 and not choice.converts


def test_converting_4k_asks_first_with_what_can_be_done(ctx):
    call, _ = ctx
    choice, asked = call("q=auto&max_h=1080")
    assert choice is None
    assert asked["options"] == ["convert", "get_copy"], "an hevc file this browser can't decode can't be tried"
    assert asked["copy"]["library"] == "Movies" and "works the server hard" in asked["message"]


def test_a_device_that_might_decode_it_can_try_the_original(ctx):
    call, _ = ctx
    _, asked = call("q=auto&max_h=1080&codecs=hevc&dec_h=1080")
    assert "original" in asked["options"]
    choice, asked = call("q=auto&max_h=1080&codecs=hevc&dec_h=1080&confirm4k=original")
    assert asked is None and (choice.quality, choice.converts) == ("original", False)


def test_the_persons_yes_and_the_admins_allow_convert_without_asking(ctx):
    call, state = ctx
    choice, asked = call("q=auto&max_h=1080&confirm4k=convert")
    assert asked is None and choice.converts and choice.quality == "1080p"
    state["rule"] = "allow"
    choice, asked = call("q=auto&max_h=1080")
    assert asked is None and choice.converts


def test_never_offers_no_conversion_even_when_asked(ctx):
    call, state = ctx
    state["rule"] = "never"
    _, asked = call("q=auto&max_h=1080")
    assert asked["never"] and "convert" not in asked["options"]
    state["copy"] = None
    _, asked = call("q=auto&max_h=1080")
    assert asked["options"] == []
