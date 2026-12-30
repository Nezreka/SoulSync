"""LiveLeak failing-hub follow-up: every video wishlist item gets BOTH search
actions, Sonarr-style — auto ("Search now", the system picks) AND manual (opens
the shared release-picker modal so the USER picks). The wishlist is React now
(webui/src/routes/wishlist); its behaviour is run in -video.route.test.tsx.
These are the source guards that were here, pointed at the new files.
"""

from __future__ import annotations

import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
_WLD = _ROOT / "webui" / "src" / "routes" / "wishlist"
_SHEETS = (_WLD / "-ui" / "video-sheets.tsx").read_text(encoding="utf-8")
_ACTIONS = (_WLD / "-video.use-actions.ts").read_text(encoding="utf-8")
_PAGE = (_WLD / "-ui" / "video-wishlist.tsx").read_text(encoding="utf-8")
# the words themselves live in the language files
_EN = json.loads((_ROOT / "webui" / "src" / "i18n" / "locales" / "en" / "wishlist.json").read_text(encoding="utf-8"))["wishlist"]
_DOWNLOAD_JS = (_ROOT / "webui" / "static" / "video" / "video-download-view.js").read_text(encoding="utf-8")


def test_manual_pick_rendered_on_all_three_surfaces():
    # the movie panel, a season's menu and an episode's menu each offer the pick
    assert "actions.pickMovie(movie)" in _SHEETS
    assert "actions.pickEpisodes(show, season.season_number, null)" in _SHEETS
    assert "actions.pickEpisodes(show, season.season_number, ep.episode_number)" in _SHEETS
    pick = "t('wishlist.videoSheets.shared.pickRelease'"
    assert _SHEETS.count("label: " + pick) == 2   # season + episode menus
    assert _EN["videoSheets"]["shared"]["pickRelease"] == "Pick a release"


def test_manual_pick_opens_the_shared_release_picker():
    assert "window.VideoDownload?.manualSearch" in _ACTIONS
    # and says so when the modal isn't loaded instead of doing nothing
    assert _ACTIONS.count("t('wishlist.videoActions.manualSearchUnavailable'") == 1
    assert _ACTIONS.count("    manualSearch({") == 2   # movie + episodes go through it
    # the movies & tv side's scripts may not be here yet on this page
    assert "withVideoScripts(() => {\n      const ms = window.VideoDownload?.manualSearch;" in _ACTIONS
    assert _EN["videoActions"]["manualSearchUnavailable"] == "Manual search unavailable"


def test_modal_supports_movie_scope():
    # header label handles movies (was "Season undefined") and the search carries the year
    assert "scope === 'movie'" in _DOWNLOAD_JS
    assert "year: opts.year || null" in _DOWNLOAD_JS


def test_pick_and_auto_are_separate_controls():
    # the auto Search is a button on the row; the manual pick sits in the row's
    # menu, so the two can never overlap the way the old absolutely-placed icons could.
    assert "aria-label={t('wishlist.videoSheets.shared.searchNowAria'" in _SHEETS
    assert _EN["videoSheets"]["shared"]["searchNowAria"] == "Search {{name}} now"
    menu = _SHEETS[_SHEETS.index("items={more}") - 260:_SHEETS.index("items={more}")]
    assert "<MoreMenu" in menu and "t('wishlist.videoSheets.shared.moreFor'" in menu


def test_failing_filter_chip_wired():
    # the fix-it hub: a "⚠ Failing" chip filters the wishlist to stuck items,
    # each carrying auto + manual + remove — the same chip as the music side.
    assert "wlp-chip wlp-chip--warn" in _PAGE
    assert "failingOnlyMovies(movies)" in _PAGE and "failingOnlyShows(shows)" in _PAGE
    assert "onClick={() => onFailing(!failing)}" in _PAGE
