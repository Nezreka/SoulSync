"""The music cards' buttons (now playing + wanted) live in one function,
chat.js's _musicCardAction, that the React chat page calls (chat.js drew the
page until the handover and called it from its own click handler). Pins the
wiring so the buttons stay in one place."""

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


def test_the_react_page_clicks_go_through_it():
    cards = (_ROOT / "webui" / "src" / "routes" / "chat" / "-ui" / "chat-cards.ts").read_text(
        encoding="utf-8", errors="replace")
    assert "musicCardAction" in cards
    # and the buttons aren't handled twice in chat.js
    assert _CHAT_JS.count("closest('[data-chat-card-stream]')") == 1


def test_exported_for_the_react_page():
    assert "musicCardAction: _musicCardAction," in _CHAT_JS
    for name in ("npCardHtml", "wantCardHtml", "overlayCardHtml", "fileCardHtml"):
        assert f"{name}: function (m)" in _CHAT_JS, name
