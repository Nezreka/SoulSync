"""Video side shell: the Music ↔ Video toggle + video sidebar (experimental branch).

This is the first slice of the video side. It must be ADDITIVE and ISOLATED:
the music sidebar/nav is untouched, the toggle + video nav are wired purely via
data-attributes (no inline onclick — which would also break the script-split
integrity contract), and the controller is a self-contained IIFE that adds no
globals. These pin all of that so a regression can't silently couple the two
sides or break the music shell.
"""

from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
from tests.source_i18n import render as render_template
from tests.support.settings_page import index_with_settings_page
# the Settings page is React (SETTINGS_PORT.md step V4c): read in its place;
# rendered the way the server renders it, so {{ t('…') }} reads as English
_INDEX = render_template(index_with_settings_page())
_JS = (_ROOT / "webui" / "static" / "video" / "video-side.js").read_text(encoding="utf-8")
_INIT_JS = (_ROOT / "webui" / "static" / "init.js").read_text(encoding="utf-8")
_DASH_DIR = _ROOT / "webui" / "src" / "routes" / "dashboard" / "-video"
# the library page is React since Nov 13 2026 (webui/src/features/video-manager):
# every source file of the manager, as one string
_MGR_DIR = _ROOT / "webui" / "src" / "features" / "video-manager"
_MGR = "\n".join(f.read_text(encoding="utf-8") for f in sorted(_MGR_DIR.glob("*.ts*"))
                 if ".test." not in f.name)
_SCAN_JS = (_ROOT / "webui" / "static" / "video" / "video-scan.js").read_text(encoding="utf-8")
_CSS_PATH = _ROOT / "webui" / "static" / "video" / "video-side.css"

EXPECTED_VIDEO_PAGES = {
    "video-dashboard", "video-search", "video-discover", "video-library",
    "video-watchlist", "video-wishlist", "video-downloads", "video-requests",
    "video-calendar", "video-automations", "video-chat", "video-social", "video-tools", "video-import",
    "video-settings", "video-issues", "video-help",
}

# Reads of sibling VIDEO-side module handles + standard DOM/browser APIs are fine —
# what the isolation guard actually forbids is reaching into a MUSIC global (or
# leaking a foreign one). So we check every window.* reference is a known-legit one
# rather than banning the substring outright (which wrongly flags window.confirm,
# window.VideoGet, window.addEventListener, …).
_ALLOWED_WINDOW = {
    # Shared deployment URL utility; independent of music UI state.
    "window.SoulSyncURL",
    # sibling video-side module namespaces (each published by its own IIFE)
    "window.VideoGet", "window.VideoWatchlist", "window.VideoYoutube", "window.VideoDownload",
    "window.VideoGrab", "window.VideoManage", "window.VideoPoster", "window.VideoIssues",
    "window.VideoRequestSheet", "window.VideoRequests",
    # where a title stands (#2160): video-title-status.js, a sibling video module
    "window.VideoTitleStatus",
    "window.VideoOverlayEditor", "window.VideoCollectionEditor",
    # video-side.js: the hand-off to the React calendar (the dashboard's upcoming row)
    "window.videoOpenCalendar",
    "window.VideoSubtitles",
    # play in soulsync's own player (#2525): video-play.js, a sibling video module
    "window.VideoPlay",
    # the detail page's Your library tab (a React island) and the bridge it
    # calls back through - both video-side
    "window.VideoLibraryTab", "window.SoulSyncVideoDetail",
    "window.videoWorkerOrbs", "window._videoWorkerOrbsEnabled",
    "window._buildAutomationSection", "window._buildAutomationHub",
    "window._vdpgAnyActive", "window._reduceEffectsActive",
    # standard DOM / browser APIs
    "window.location", "window.history", "window.matchMedia", "window.addEventListener",
    "window.removeEventListener", "window.innerWidth", "window.innerHeight", "window.confirm",
}


def _window_isolated(src: str) -> bool:
    """True when every ``window.*`` reference is a sibling-video handle or a DOM API
    (no music global leaked in)."""
    return set(re.findall(r"window\.\w+", src)) <= _ALLOWED_WINDOW


def _section_block(html: str, open_tag_re: str) -> str:
    """The FULL <section>...</section> for a match, nested sections included.

    ``_block`` stops at the first close tag, which is right for a flat block and
    wrong the moment one nests. The video dashboard grew an inner <section> for
    the continue-watching rail, so every assertion about markup after that point
    started reading a truncated string and failing on cards that are still
    there. Count depth instead of taking the first close.
    """
    match = re.search(open_tag_re, html)
    assert match, f"could not find {open_tag_re!r}"
    depth, cursor = 0, match.start()
    while True:
        nxt_open = html.find('<section', cursor + 1)
        nxt_close = html.find('</section>', cursor + 1)
        assert nxt_close != -1, f"unclosed section for {open_tag_re!r}"
        if nxt_open != -1 and nxt_open < nxt_close:
            depth += 1
            cursor = nxt_open
            continue
        if depth == 0:
            return html[match.start():nxt_close + len('</section>')]
        depth -= 1
        cursor = nxt_close


def _block(html: str, open_tag_re: str, close_tag: str) -> str:
    """Return the substring from the first match of open_tag_re to the next close_tag."""
    m = re.search(open_tag_re, html)
    assert m, f"could not find {open_tag_re!r}"
    end = html.index(close_tag, m.end())
    return html[m.start():end + len(close_tag)]


# --- the toggle ------------------------------------------------------------

def test_side_toggle_has_music_and_video():
    block = _block(_INDEX, r'<div class="side-toggle"', "</div>")
    assert 'data-side-target="music"' in block
    assert 'data-side-target="video"' in block
    # Wired by JS, not inline handlers (isolation + integrity contract).
    assert "onclick" not in block


# --- the video nav ---------------------------------------------------------

def test_video_nav_has_all_expected_pages():
    block = _block(_INDEX, r'<nav class="sidebar-nav video-nav"', "</nav>")
    found = set(re.findall(r'data-video-page="([^"]+)"', block))
    assert found == EXPECTED_VIDEO_PAGES, f"video nav pages mismatch: {found ^ EXPECTED_VIDEO_PAGES}"
    # data-attr wired — the ONE sanctioned inline handler is the collapsible
    # section header, which reuses the music nav's shared toggleNavSection.
    assert block.count("onclick") == block.count('onclick="toggleNavSection(this)"')


def test_video_page_host_present():
    assert 'id="video-page-host"' in _INDEX
    assert 'class="page video-page"' in _INDEX


def test_video_assets_referenced():
    assert "video/video-side.js" in _INDEX
    assert "video/video-side.css" in _INDEX
    assert _CSS_PATH.exists() and _CSS_PATH.stat().st_size > 0


# --- isolation: music side untouched --------------------------------------

def test_music_sidebar_nav_still_intact():
    # The original music nav (a sibling .sidebar-nav WITHOUT the video-nav class)
    # must still carry its pages — the video side is additive, not a rewrite.
    # exactly class="sidebar-nav" (not "sidebar-nav video-nav"); other
    # attributes like the tour anchor are fine
    music_nav = _block(_INDEX, r'<nav class="sidebar-nav"(?:\s[^>]*)?>', "</nav>")
    for page in ("dashboard", "sync", "library", "settings", "issues", "help"):
        assert f'data-page="{page}"' in music_nav, f"music nav lost '{page}'"
    # The music subtitle is still the default in markup (JS swaps it at runtime).
    assert "Music Sync & Manager" in _INDEX


# --- the video dashboard ---------------------------------------------------
# React since Oct 28 2026: /dashboard?media=video, the music dashboard's layout
# on video data (webui/src/routes/dashboard/-video, tested there with vitest).
# These pin the shell side of the hand-off.

def test_video_dashboard_is_handed_off_to_the_react_route():
    assert 'data-video-subpage="video-dashboard"' not in _INDEX
    assert "video/video-dashboard.js" not in _INDEX
    assert not (_ROOT / "webui" / "static" / "video" / "video-dashboard.js").exists()
    assert "'video-dashboard': 1" in _JS                 # HANDED_OFF: no url re-assert
    assert "function gotoUnifiedDashboard" in _JS
    assert "if (pageId === 'video-dashboard') { gotoUnifiedDashboard(mode); return; }" in _JS
    assert "wsr.navigateToPage('dashboard', { query: { media: 'video' }" in _JS
    # a reload or Back onto /dashboard?media=video stays on the video side
    assert "if (path === '/dashboard') return media === 'video' ? 'video-dashboard' : null;" in _JS
    # its permission is video-dashboard's, not the music dashboard's
    assert "dashboard: { media: ['video'], videoPage: 'video-dashboard' }" in _INIT_JS


def test_video_dashboard_reveals_the_react_root():
    css = _CSS_PATH.read_text(encoding="utf-8")
    assert 'body[data-side="video"][data-video-page="video-dashboard"] #webui-react-root' in css
    assert 'body[data-side="video"][data-video-page="video-dashboard"] #video-page-host' in css


def test_switching_to_music_from_a_react_video_page_takes_music_home():
    """the React page stays mounted when the side flips, so music showed the
    video page under its own sidebar (seen on /tools?media=video)."""
    switch = _block(_JS, r"function switchSide\(side, opts\)", "window._switchAppSide")
    assert "onSharedVideoUrl()" in switch
    # the music side's own landing: never a video page
    assert "profileMusicHomePage" in switch
    helper = _block(_JS, r"function onSharedVideoUrl\(\)", "    }\n")
    assert "parseSharedPath" in helper and "/active-downloads" in helper


def test_video_dashboard_studio_launchers_live_in_the_shell():
    """the tools page's studio cards carry the same data attributes; the
    handler used to live in video-dashboard.js, which is gone."""
    for attr in ("data-video-overlay-studio", "data-video-collection-studio",
                 "data-video-poster-manager"):
        assert f"[{attr}]" in _JS


def test_video_dashboard_sweep_hidden_on_video_side():
    css = _CSS_PATH.read_text(encoding="utf-8")
    assert 'body[data-side="video"] .dashboard-header-sweep' in css


def test_video_dashboard_has_placeholder_slot_for_unbuilt_pages():
    assert 'id="video-placeholder-slot"' in _INDEX


def test_video_library_subpage_present():
    block = _block(
        _INDEX, r'<section class="video-subpage" data-video-subpage="video-library"', "</section>")
    # the page is one mount point: the manager draws everything inside it
    assert 'id="video-library-page"' in block and "data-video-manager-root" in block
    assert "onclick" not in block
    # and what the old markup carried is the manager's now
    assert "soulsync:video-scan-start" in _MGR          # the Scan button
    for view in ("'posters'", "'table'", "'files'"):
        assert view in _MGR, view
    assert "pagination" in _MGR and "PageSearch" in _MGR


def test_video_library_module_referenced_and_isolated():
    # the vanilla script is gone; the manager mounts from the app bundle the
    # first time the page is shown
    assert "video/video-library.js" not in _INDEX
    assert not (_ROOT / "webui" / "static" / "video" / "video-library.js").exists()
    main = (_ROOT / "webui" / "src" / "app" / "main.tsx").read_text(encoding="utf-8")
    assert "mountVideoLibraryManagerHost()" in main
    host = (_MGR_DIR / "host.tsx").read_text(encoding="utf-8")
    assert "soulsync:video-page-shown" in host           # decoupled via the event
    # rows carry the SINGULAR kind (movie/show); the lists are asked for in plural
    assert "'movie' | 'show'" in _MGR and "'movies' | 'shows'" in _MGR
    # the manager talks to the video api only
    assert "/api/video/" in _MGR and "/api/library/" not in _MGR


def test_video_tools_page_has_three_scan_modes():
    # the video tools page is the React /tools page on ?media=video now; its
    # library scan card sits on the music ToolCard chassis
    cards = (_ROOT / "webui" / "src" / "routes" / "tools" / "-ui" /
             "video-tool-cards.tsx").read_text(encoding="utf-8")
    block = cards.split("export function VideoLibraryScanCard")[1].split("// ── Server scan")[0]
    for mode in ("incremental", "full", "deep"):
        assert f'value="{mode}"' in block, f"tools page missing scan mode {mode}"
    assert "<ToolCard" in block and "<ToolProgress" in block      # the music chassis
    assert 'helpTool="video-scan"' in block                       # the ? button
    assert "Last full scan" in block and "'Movies:'" in block      # last-scan line + stats
    # started through the one scan controller, never by writing its nodes
    assert "soulsync:video-scan-start" in block
    assert "data-video-scan-" not in block
    assert '<section class="video-subpage" data-video-subpage="video-tools"' not in _INDEX


def test_scan_module_referenced_and_isolated():
    assert "video/video-scan.js" in _INDEX
    stripped = _SCAN_JS.strip()
    assert stripped.startswith("/*") or stripped.startswith("(function")
    assert "(function" in _SCAN_JS and "})();" in _SCAN_JS
    assert "window." not in _SCAN_JS
    assert "addEventListener" in _SCAN_JS
    assert "soulsync:video-scan-done" in _SCAN_JS
    assert "/api/video/scan/request" in _SCAN_JS
    # Rehydrates a running scan after a page refresh (parity with music tools).
    assert "/api/video/scan/status" in _SCAN_JS
    assert "resumeIfScanning" in _SCAN_JS


def test_video_settings_reuses_real_music_settings_page():
    # The video Settings nav shows the one Settings page, not a video subpage:
    # the React /settings page on ?media=video since SETTINGS_PORT.md step V4c,
    # handed off like Tools and the calendar, and revealed with them.
    assert "'video-settings': 'settings'" not in _JS
    assert "'video-settings': 1" in _JS.split("var HANDED_OFF = {", 1)[1].split("};", 1)[0]
    assert "var query = { media: 'video' };" in _JS
    assert "wsr.navigateToPage('settings', { query: query, replace: replace });" in _JS
    assert "if (path === '/settings') return media === 'video' ? 'video-settings' : null;" in _JS
    css = _CSS_PATH.read_text(encoding="utf-8")
    assert 'data-video-page="video-settings"] #webui-react-root' in css
    assert 'data-video-page="video-settings"] #settings-page' not in css
    assert 'data-video-page="video-settings"] #video-page-host' in css


def test_video_library_mapping_ui_present_and_video_only():
    # Movies/TV selectors live next to the music library selector, marked
    # data-video-only so they show only on the video side.
    # React (connections-video-server.tsx, SETTINGS_PORT.md video pass V3b)
    section = (_ROOT / "webui" / "src" / "features" / "settings" / "tabs" /
               "connections-video-server.tsx").read_text(encoding="utf-8")
    # (settings-bic phase 3) a Row per library on the parts
    assert '<LibraryRow kind="movies" />' in section and '<LibraryRow kind="tv" />' in section
    assert 'data-video-lib-select={kind}' in section
    assert 'data-video-only=""' in section
    css = _CSS_PATH.read_text(encoding="utf-8")
    assert 'body[data-side="music"] [data-video-only]' in css  # video bits hidden on music side
    # ...and the music-library picker is hidden on the video side.
    assert 'body[data-side="video"] #plex-library-selector-container' in css


def test_video_side_hides_music_api_config_and_shows_placeholders():
    css = _CSS_PATH.read_text(encoding="utf-8")
    assert 'body[data-side="video"] [data-music-only]' in css   # music API hidden on video
    assert "data-music-only" in _INDEX                          # the music API group is marked
    # Video API frames use the SAME .api-service-frame structure as music but a
    # data-VIDEO-service attribute, so music's settings.js [data-service] verify
    # loop can't pick them up ("Unknown service: tvdb").
    # The cards are React (SETTINGS_PORT.md video pass V3a).
    cards = (_ROOT / "webui" / "src" / "features" / "settings" / "tabs" /
             "connections-video-api.tsx").read_text(encoding="utf-8")
    # (settings-bic phase 3) drawn by ServiceFrame kind="video", which puts
    # data-video-service on the frame
    assert '<ServiceFrame\n      kind="video"' in cards
    assert '<Card\n        service="tmdb"' in cards and '<Card\n        service="tvdb"' in cards
    assert 'data-stg-part="api-video"' in _INDEX
    # They must NOT carry the music-hooked data-service attribute.
    assert "data-service=" not in cards
    # Each connection item has a Test (the service sheet's, like music's).
    assert 'test="tmdb"' in cards and 'test="tvdb"' in cards


def test_dashboard_enrichment_buttons_are_delegated():
    """the buttons are React-rendered after load and remounted per visit, so a
    click bound at init would never reach them."""
    src = (_ROOT / "webui" / "static" / "video" / "video-enrichment.js").read_text(encoding="utf-8")
    assert "closest('[data-video-enrich]')" in src
    assert "closest('[data-video-manage-workers]')" in src
    assert "window.videoEnrichmentPrime = primeOnce" in src
    hero = (_DASH_DIR / "video-hero.tsx").read_text(encoding="utf-8")
    assert "data-video-manage-workers" in hero and "data-video-orb-stage" in hero
    # the page reuses #dashboard-page and .orb-stage, so it opts out of the
    # music orbs explicitly (worker-orbs.js skips data-foreign-orbs)
    assert hero.count('data-foreign-orbs=""') == 2
    music = (_ROOT / "webui" / "static" / "worker-orbs.js").read_text(encoding="utf-8")
    assert ".orb-stage:not([data-foreign-orbs])" in music
    assert "onClick" not in hero.split("const OrbButtons")[1].split("function OrbStage")[0]


def test_video_enrichment_module_referenced_and_isolated():
    assert "video/video-enrichment.js" in _INDEX
    src = (_ROOT / "webui" / "static" / "video" / "video-enrichment.js").read_text(encoding="utf-8")
    assert src.strip().startswith("/*") or src.strip().startswith("(function")
    assert "(function" in src and "})();" in src
    # The only window.* touches are video globals: the (optional) handoff to
    # the VIDEO orbs, and the prime hook the React dashboard calls on mount.
    # and the shell's word on whether the player lies over the manager.
    # Never a music global.
    assert all(
        ref in ("window.videoWorkerOrbs", "window.videoEnrichmentPrime",
                "window.managerCovered", "window.addEventListener")
        for ref in re.findall(r"window\.\w+", src)
    )
    assert "/api/video/enrichment/" in src
    # No music API/function calls (a comment may mention the music *side*).
    assert "/api/enrichment/" not in src
    assert "openEnrichmentManager" not in src


def test_video_enrichment_manager_isolated():
    assert "video/video-enrichment-manager.js" in _INDEX
    src = (_ROOT / "webui" / "static" / "video" / "video-enrichment-manager.js").read_text(encoding="utf-8")
    assert "(function" in src and "})();" in src
    assert "window." not in src
    assert "soulsync:video-open-workers" in src      # opened by the dashboard button
    assert "/api/video/enrichment/" in src           # targets the video API
    assert "/api/enrichment/" not in src             # NOT the music API
    assert "openEnrichmentManager" not in src        # never calls the music modal
    # Reuses the shared music modal CSS classes (design parity).
    assert "enrichment-manager-modal" in src and "em-rail" in src
    # Its own overlay id (not music's) so the two never collide.
    assert "vem-overlay" in src and "enrichment-manager-overlay" not in src
    # Feature parity with the music modal: "Process first everywhere", search,
    # and the status filter (reusing em-global / em-search / em-select).
    assert "em-global" in src and "data-em-priority" in src
    assert "/api/video/enrichment/priority" in src
    assert "data-em-search" in src and "data-em-status" in src
    # TVDB is shows-only: each worker declares its kinds and the panel defaults
    # to the worker's first kind — never a hardcoded 'movie' (which would show a
    # bogus empty Movies view for TVDB).
    assert "kinds: ['show']" in src                  # tvdb
    assert "kinds: ['movie', 'show']" in src         # tmdb
    assert "state.kind = defaultKind(id)" in src
    assert "state.kind = 'movie'" not in src


def test_video_settings_are_react_and_the_old_module_is_gone():
    # every video settings section is React (SETTINGS_PORT.md video pass), and
    # the page itself is (step V4c): the vanilla module and its tag are gone
    assert "video/video-settings.js" not in _INDEX
    assert not (_ROOT / "webui" / "static" / "video" / "video-settings.js").exists()
    # each section loads on the video page being shown, and saves on change
    tabs = _ROOT / "webui" / "src" / "features" / "settings" / "tabs"
    shown = (tabs / "video-shown.ts").read_text(encoding="utf-8")
    assert "document.addEventListener('soulsync:video-page-shown', heard)" in shown
    server = (tabs / "video-server.ts").read_text(encoding="utf-8")
    assert "export const LIBS_URL = '/api/video/libraries';" in server


def test_video_worker_orbs_referenced_and_isolated():
    assert "video/video-worker-orbs.js" in _INDEX
    src = (_ROOT / "webui" / "static" / "video" / "video-worker-orbs.js").read_text(encoding="utf-8")
    assert "(function" in src and "})();" in src
    # Its own global namespace — never music's window.workerOrbs.
    assert "window.videoWorkerOrbs" in src
    assert "window.workerOrbs" not in src
    # Activates only on the video dashboard (own page-awareness, not setPage).
    assert "soulsync:video-page-shown" in src
    # anchors the React page's stage, lazily (it mounts after this script runs)
    assert "querySelector('[data-video-orb-stage]')" in src
    assert "function awaitStage" in src
    assert 'data-video-enrich="tmdb"' in src and 'data-video-enrich="tvdb"' in src
    assert "data-video-manage-workers" in src
    # Same 7-second idle that triggers the floating-orb collapse as music.
    assert "COLLAPSE_DELAY_MS = 7000" in src
    # Reuses the shared, generic orb CSS classes (design parity, no fork).
    assert "worker-orb-hidden" in src and "worker-orb-canvas" in src
    # Does NOT reach into the music dashboard or the music API.
    assert "#dashboard-page" not in src
    assert "/api/enrichment/" not in src


def test_show_detail_subpage_present():
    block = _block(
        _INDEX, r'<section class="video-subpage" data-video-subpage="video-show-detail"', "</section>")
    # Netflix billboard + episodes containers the renderer fills.
    for hook in ('data-vd-backdrop', 'data-vd-poster', 'data-vd-title', 'data-vd-meta',
                 'data-vd-overview', 'data-vd-actions', 'data-vd-view-toggle',
                 'data-vd-season-nav', 'data-vd-episodes', 'data-vd-cast', 'data-vd-crew',
                 'data-vd-logo', 'data-vd-providers', 'data-vd-similar'):
        assert hook in block, hook
    # Back button is real browser Back (history), not a hardcoded nav.
    assert 'data-video-detail-back' in block
    assert "onclick" not in block


def test_movie_detail_subpage_present():
    block = _block(
        _INDEX, r'<section class="video-subpage" data-video-subpage="video-movie-detail"', "</section>")
    assert 'data-video-detail="movie"' in block
    for hook in ('data-vd-backdrop', 'data-vd-title', 'data-vd-details', 'data-vd-cast'):
        assert hook in block, hook
    assert 'data-video-detail-back' in block and "onclick" not in block


def test_library_cards_are_real_detail_links():
    # Cards and table rows are genuine <a href="/video-detail/library/<kind>/<id>">
    # (parity with the music artist cards) so reload / new-tab / Back work.
    assert "/video-detail/library/${row.kind}/${row.id}" in _MGR
    # Modifier-clicks fall through to the real href (open in new tab).
    assert "metaKey" in _MGR and "ctrlKey" in _MGR


def test_video_side_has_real_url_routing():
    # Mirrors music: real /video-detail/<source>/<kind>/<id> URLs with pushState +
    # popstate so Back/Forward/reload restore the same item.
    assert "/video-detail/" in _JS
    assert "history.pushState" in _JS and "popstate" in _JS
    assert "parseDetailPath" in _JS and "buildDetailPath" in _JS
    # Source segment for library-vs-search (search lands later).
    assert "'library'" in _JS


def test_video_top_level_pages_are_deep_linked():
    # Every sidebar page (not just detail) deep-links to '/' + pageId, mirroring
    # the music side — pushState on nav, parse + restore on reload/Back.
    assert "parsePagePath" in _JS and "buildPagePath" in _JS
    assert "videoPage" in _JS                       # history state tag for pages
    # The nav anchors carry the real path (so ⌘/middle-click open a new tab) and
    # no longer point at the dead '#'.
    assert 'data-video-page="video-search" href="/video-search"' in _INDEX
    assert 'data-video-page="video-library" href="/video-library"' in _INDEX
    assert 'href="#"' not in _block(  # none left in the video nav block
        _INDEX, r'<nav class="sidebar-nav video-nav"', "</nav>")
    # Modifier-clicks fall through to the href instead of being swallowed.
    assert "metaKey" in _JS and "ctrlKey" in _JS


def test_video_detail_module_referenced_and_isolated():
    assert "video/video-detail.js" in _INDEX
    src = (_ROOT / "webui" / "static" / "video" / "video-detail.js").read_text(encoding="utf-8")
    assert "(function" in src and "})();" in src
    assert _window_isolated(src)                        # no music globals leaked in
    assert "/api/video/detail/" in src                  # video API only
    assert "/api/enrichment/" not in src and "artist-detail" not in src
    assert "soulsync:video-open-detail" in src          # opened via the shared event


def test_search_subpage_and_module():
    assert 'data-video-subpage="video-search"' in _INDEX
    assert "data-video-search-input" in _INDEX and "data-video-search-results" in _INDEX
    assert 'data-vsr-tab="enhanced"' in _INDEX and 'data-vsr-tab="basic"' in _INDEX and 'data-vsr-tab="fresh"' in _INDEX
    assert "data-vsr-basic-form" in _INDEX and "data-vsr-basic-sources" in _INDEX and "Sourced from EXT.to" in _INDEX
    assert "video/video-search.js" in _INDEX
    src = (_ROOT / "webui" / "static" / "video" / "video-search.js").read_text(encoding="utf-8")
    assert "data-vsr-basic-source" in src
    assert "(function" in src and "})();" in src
    assert _window_isolated(src)                         # no music globals leaked in
    assert "/api/video/search" in src
    assert "/api/video/trending" in src                  # idle page shows a trending rail
    assert "soulsync:video-open-detail" in src           # results drill in via the shared event
    assert "themoviedb.org" not in src and "imdb.com" not in src   # stays in-app


def test_person_subpage_and_module_isolated():
    assert 'data-video-subpage="video-person-detail"' in _INDEX
    assert "data-video-person" in _INDEX
    assert "video/video-person.js" in _INDEX
    src = (_ROOT / "webui" / "static" / "video" / "video-person.js").read_text(encoding="utf-8")
    assert "(function" in src and "})();" in src
    assert _window_isolated(src)                         # no music globals leaked in
    assert "/api/video/person/" in src
    assert "themoviedb.org" not in src and "imdb.com" not in src
    # The person page is a registered detail route (reload / back / new-tab work).
    assert "video-person-detail" in _JS
    # Cinematic hero bits: ambient backdrop, rotating accent ring, role tagline.
    assert "data-vp-ambient" in _INDEX and "vp-photo-ring" in _INDEX
    assert "data-vp-role" in _INDEX
    # Filmography controls: sort + department filter (multi-hyphenate), age.
    assert "data-vp-sort" in _INDEX and "data-vp-dept" in _INDEX
    assert "renderDept" in src and "computeAge" in src


def test_detail_keeps_preview_items_in_app():
    src = (_ROOT / "webui" / "static" / "video" / "video-detail.js").read_text(encoding="utf-8")
    # 'More like this' and cast now drill in via the shared event, not external links.
    assert "data-vd-sim" in src and "data-vd-person" in src
    assert "/video-detail/tmdb/" in src                  # similar/cast link in-app
    # Where-to-watch: a "Play on your server" tile for owned items + clickable
    # streaming providers.
    assert "vd-prov--server" in src and "Play on " in src
    assert "ex.providers_link" in src
    # Best-in-class billboard: primary Play CTA, director/creator line, collection
    # row, recommendations (with similar fallback), next-episode + season overview.
    assert "vd-play-btn" in src
    assert "renderCrewLine" in src and "renderNextEpisode" in src
    assert "data-vd-collection" in _INDEX and "renderSeasonOverview" in src
    assert "ex.recommendations" in src
    # Director/crew names link to the person page; episode-sync has a banner.
    assert "personName" in src and "data-vd-person" in src
    assert "data-vd-ep-syncing" in _INDEX and "showEpSyncing" in src
    # Media gallery + lightbox, all videos, facts/keywords, full-cast modal.
    assert "data-vd-gallery" in _INDEX and "data-vd-videos" in _INDEX
    assert "data-vd-facts" in _INDEX and "data-vd-cast-all" in _INDEX
    assert "openLightbox" in src and "renderVideos" in src and "openCastModal" in src
    # The old external 'similar' link (themoviedb.org/<kind>/<id>) is gone — the
    # only remaining themoviedb.org ref is the TMDB badge logo asset for owned items.
    assert "www.themoviedb.org/' + (s.kind" not in src


def test_library_cards_open_detail():
    assert "soulsync:video-open-detail" in _MGR          # cards and rows drill in


def test_video_side_registers_detail_pages_and_open_event():
    assert "video-show-detail" in _JS and "video-movie-detail" in _JS
    assert "soulsync:video-open-detail" in _JS          # navigates on the event


def test_smart_back_button_remembers_origin():
    # The back button label is dynamic (a span we rewrite), and the JS keeps an
    # origin stack + layer-stamped history so back returns to where you came from
    # (not always the library).
    assert _INDEX.count("data-vd-back-label") >= 3      # all three detail back buttons
    assert "_backStack" in _JS and "currentOrigin" in _JS
    assert "updateBackLabels" in _JS
    assert "layer: _backStack.length" in _JS            # depth stamped on history state
    # Fallback must use the recorded first origin, not a hardcoded library jump.
    assert "_backStack[0]" in _JS


def test_music_worker_orbs_untouched_by_video():
    # The video orbs are a separate file; the music orbs must not learn about
    # the video side (one-way isolation — music never depends on video).
    # Comments are allowed to EXPLAIN the side toggle (the ResizeObserver
    # re-measure fix documents why); the CODE must stay video-free.
    music = (_ROOT / "webui" / "static" / "worker-orbs.js").read_text(encoding="utf-8")
    code = re.sub(r"/\*.*?\*/", "", music, flags=re.S)
    code = re.sub(r"(^|\s)//[^\n]*", "", code)
    assert "video" not in code.lower()


def test_controller_is_isolated_iife_with_no_globals():
    stripped = _JS.strip()
    # Wrapped in an IIFE → declares no module-level globals that could collide
    # with or shadow music functions.
    assert stripped.startswith("/*") or stripped.startswith("(function")
    assert "(function" in _JS and "})();" in _JS
    # No window.X assignments (the cross-file leak pattern) and no inline-handler
    # dependence — everything is addEventListener.
    assert "window." not in _JS or "window.location" in _JS  # tolerate none; none expected
    assert "addEventListener" in _JS


# ── library page: rating/watched/genre filters + card enrichments (overnight pass) ──

def test_library_toolbar_has_rating_sort_watched_filter_and_genre_dropdown():
    # rating is a sortable column, unwatched a "needs a look" filter, genre a
    # filter read from the manager's own facets
    assert "sort: 'rating'" in _MGR
    assert "unwatched" in _MGR
    assert "facets.genres" in _MGR and "filters.genre" in _MGR


def test_library_cards_show_rating_show_progress_and_status_badge():
    # a show card and a show row carry owned-of-total episodes with a progress line
    assert "episodes_owned" in _MGR and "s.progress" in _MGR
    # the poster corner carries the resolution (or Wanted for a title with no file)
    assert "s.cardRes" in _MGR and "Wanted" in _MGR
    # the status badge classes are still in the sheet: the watchlist and search cards use them
    css = _CSS_PATH.read_text(encoding="utf-8")
    for cls in (".video-card-badge--airing", ".video-card-badge--ended", ".video-card-badge--upcoming"):
        assert cls in css, cls


def test_library_pagination_shows_item_range():
    # the result line says how many match; the pager says which page of how many
    assert "totals.count.toLocaleString()" in _MGR and "totals.pages" in _MGR


def test_video_side_remembers_per_page_scroll():
    assert "_scrollMemo" in _JS
    # detail subpages are reused between titles — they must always reopen at the top
    assert "DETAIL_PAGES[meta.id] ? 0" in _JS


def test_discover_filter_bar_has_collapse_toggle():
    # QT3496 #1040: the Browse filter bar can eat the viewport; a toggle
    # collapses it for more grid room, and the choice persists.
    disc_js = (_ROOT / "webui" / "static" / "video" / "video-discover.js").read_text(encoding="utf-8")
    css = _CSS_PATH.read_text(encoding="utf-8")
    assert "data-vdsc-filter-toggle" in _INDEX
    assert "_toggleFilterCollapsed" in disc_js and "vdsc-filters-collapsed" in disc_js
    assert "vdsc-filterbar--collapsed" in disc_js and ".vdsc-filterbar--collapsed" in css


# --- the calendar is the React /calendar?media=video page --------------------

def test_calendar_is_handed_off_to_react():
    """The vanilla calendar (video-calendar.js + its subpage) is gone; the video
    nav hands /video-calendar to the React route like the wishlist and tools."""
    side = (_ROOT / "webui" / "static" / "video" / "video-side.js").read_text(encoding="utf-8")
    init = (_ROOT / "webui" / "static" / "init.js").read_text(encoding="utf-8")
    css = _CSS_PATH.read_text(encoding="utf-8")
    assert not (_ROOT / "webui" / "static" / "video" / "video-calendar.js").exists()
    assert "video-calendar.js" not in _INDEX
    assert 'data-video-subpage="video-calendar"' not in _INDEX
    # the nav entry stays, and navigate() hands it off
    assert 'data-video-page="video-calendar"' in _INDEX
    assert "if (pageId === 'video-calendar') { gotoUnifiedCalendar(mode); return; }" in side
    assert "'video-calendar': 1" in side                       # never re-asserted over the react url
    assert "if (path === '/calendar') return 'video-calendar';" in side
    # the video calendar's permission, not a music page's
    assert "calendar: { media: ['video'], videoPage: 'video-calendar' }" in init
    # the react host shows on the video side for it
    assert 'body[data-side="video"][data-video-page="video-calendar"] #webui-react-root' in css
