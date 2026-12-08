"""The support sheet details Boulder's other projects (the player app,
MetaSync, SoulSync Companion): what each is, how to get it, where to set it up."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _modal():
    html = (ROOT / "webui" / "index.html").read_text(encoding="utf-8")
    start = html.index('id="support-modal-overlay"')
    # up to the next overlay (the version modal that used to follow it is React now)
    nxt = re.search(r'id="[a-z-]+-overlay"', html[start + 10:])
    return html[start:start + 10 + nxt.start()] if nxt else html[start:]


def test_the_support_modal_links_the_other_projects():
    modal = _modal()
    for url in (
        "https://github.com/Nezreka/soulsync-mobile-app/releases/latest",
        "https://github.com/Nezreka/MetaSync",
        "https://github.com/Nezreka/soulsync-extension",
    ):
        link = re.search(r'<a [^>]*href="%s"[^>]*>' % re.escape(url), modal)
        assert link, url
        assert 'target="_blank"' in link.group(0) and 'rel="noopener"' in link.group(0)


def test_every_tab_has_its_pane_and_every_pane_its_steps():
    modal = _modal()
    tabs = re.findall(r'class="support-tab"[^>]*data-pane="([a-z]+)"', modal)
    assert tabs == ["support", "player", "metasync", "companion"]
    for pane in tabs:
        section = re.search(r'<section [^>]*id="support-pane-%s"[\s\S]*?</section>' % pane, modal)
        assert section, pane
        if pane != "support":
            assert 'class="support-steps"' in section.group(0), pane
    # only the support pane shows first; the rest wait for their tab
    assert len(re.findall(r'class="support-pane"[^>]*\bhidden>', modal)) == 3


def test_the_settings_buttons_go_to_real_settings_pages():
    nav = (ROOT / "webui" / "src" / "features" / "settings" / "nav.ts").read_text(encoding="utf-8")
    for href in re.findall(r"openSupportSetting\('([^']+)'\)", _modal()):
        params = dict(kv.split("=") for kv in href.split("?", 1)[1].replace("&amp;", "&").split("&"))
        tab = params["tab"]
        assert re.search(r"(key|slug): '%s'" % tab, nav), href
        if "view" in params:
            assert "{ key: '%s'" % params["view"] in nav, href


def test_every_support_class_is_styled():
    css = (ROOT / "webui" / "static" / "style.css").read_text(encoding="utf-8")
    for classes in re.findall(r'class="([^"]+)"', _modal()):
        for cls in classes.split():
            if cls.startswith("support-"):
                assert re.search(r"\.%s\s*[{:,\[]" % re.escape(cls), css), cls
