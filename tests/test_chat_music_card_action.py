"""The music cards' buttons (now playing + wanted) live in one function,
_musicCardAction, that chat.js's own click handler and the React chat page
both call. Pins the wiring so the two pages can't drift apart."""

from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CHAT_JS = (_ROOT / "webui" / "static" / "chat.js").read_text(encoding="utf-8", errors="replace")


def _fn_body(name: str) -> str:
    return _CHAT_JS.split(f"function {name}(", 1)[1].split("\n    }\n", 1)[0]


def test_every_music_card_button_is_in_the_shared_action():
    body = _fn_body("_musicCardAction")
    for attr in ("data-chat-card-stream", "data-chat-card-dl", "data-chat-card-artist",
                 "data-chat-card-search", "data-chat-card-wishlist", "data-chat-wanted-wishlist"):
        assert attr in body, attr
    # each branch says it took the click
    assert body.count("return true;") == 5


def test_chat_js_click_handler_goes_through_it():
    assert "if (_musicCardAction(e.target)) return;" in _CHAT_JS
    # and the buttons aren't handled twice
    assert _CHAT_JS.count("closest('[data-chat-card-stream]')") == 1


def test_exported_for_the_react_page():
    assert "musicCardAction: _musicCardAction," in _CHAT_JS
    for name in ("npCardHtml", "wantCardHtml", "overlayCardHtml", "fileCardHtml"):
        assert f"{name}: function (m)" in _CHAT_JS, name
