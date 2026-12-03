"""Inline episode/season grabs carry the show's poster (Boulder, Issue/1.png).

The detail page's auto-grab buttons (single episode + Grab Season) posted
grab payloads with NO poster — every row a season grab queued rendered the
placeholder TV orb on the Downloads page, and the season group header (which
borrows its first row's art) was art-less too. The get-modal and pack paths
always passed poster; the inline paths now use the same `_showPoster()`
resolver the wishlist writes use (library shows → /api/video/poster/show/<id>,
TMDB previews → poster_url).

Source-contract pins: the payload is assembled client-side across two files,
so the contract is pinned where it lives.
"""

from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_DETAIL = (_ROOT / "webui" / "static" / "video" / "video-detail.js").read_text(encoding="utf-8")
_GRAB = (_ROOT / "webui" / "static" / "video" / "video-grab.js").read_text(encoding="utf-8")


def _fn(src, name):
    """The body of exactly this function.

    Name-exact on purpose: a plain ``index("function season")`` also matches
    ``function seasonPack``, which is a real function in the same file and reads
    close enough to pass the wrong assertion."""
    match = re.search(r"function\s+" + re.escape(name) + r"\s*\(", src)
    assert match, name
    # the whole function, by its braces: a fixed window cut off a function
    # that grew (grab season's wishlisting, #2369)
    open_at = src.index("{", match.end())
    depth = 0
    for i in range(open_at, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[match.start():i + 1]
    return src[match.start():]


def test_single_episode_grab_params_carry_the_poster():
    body = _fn(_DETAIL, "_grabParams")
    assert "poster: _showPoster()" in body


def test_season_grab_carries_the_poster():
    body = _fn(_DETAIL, "grabSeasonInline")
    assert "poster: _showPoster()" in body


def test_grab_module_forwards_poster_to_the_backend():
    # the grab payload (grabBest, which episode() and the season pack fallback
    # both use) must send poster_url from opts.poster …
    assert re.search(r"poster_url:\s*opts\.poster", _fn(_GRAB, "grabBest"))
    # … and the per-episode fan-out (where season() lands when no pack exists)
    # must forward opts.poster into each episode() call.
    assert "poster: opts.poster" in _fn(_GRAB, "perEpisode")


def test_show_poster_resolver_exists_and_prefers_library_art():
    body = _fn(_DETAIL, "_showPoster")
    assert "/api/video/poster/show/" in body
    assert "poster_url" in body
