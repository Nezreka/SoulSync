"""the apps' screensaver web view sends its device token with every request,
and a token request was refused (403 device_not_allowed) on the page and on
the static files it loads, so the screensaver never showed in the app, at
home or away. both are open to a paired device now; other routes aren't."""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

from core.connect import device_tokens as T  # noqa: E402
from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402

REMOTE = {CONNECT_ENVIRON_KEY: True}


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: False)
    T._reset_for_tests()
    db = web_server.get_database()
    raw, device_id = T.create(db, name="Shield", kind=T.KIND_MUSIC)
    assert T.pick_profile(db, device_id, 1)
    return raw


def _get(path, token, remote=False):
    c = web_server.app.test_client()
    return c.get(path, headers={"X-Device-Token": token}, environ_overrides=REMOTE if remote else None)


@pytest.mark.parametrize("remote", [False, True])
def test_the_screensaver_page_loads_whole(token, remote):
    import re
    page = _get("/player/screensaver-embed", token, remote)
    assert page.status_code == 200
    # every static file the page itself loads, and the scenes it fetches
    wanted = set(re.findall(r'(/static/[^"\'\s>]+)', page.get_data(as_text=True)))
    wanted.add("/static/screensaver/manifest.json")
    for path in wanted:
        assert _get(path, token, remote).status_code != 403, path


def test_other_routes_and_files_stay_closed_to_a_device(token):
    assert _get("/api/profiles", token, remote=True).status_code == 403
    assert _get("/static/style.css", token).status_code == 403


def test_the_page_uses_the_built_bundle_on_a_dev_server(monkeypatch):
    """a server running the web ui from the vite dev server sent the page's
    script from the dev server's address; an app's web view loads through its
    own connection and never ran it, so the saver was black"""
    import core.webui.assets as A
    entry = "src/screensaver-embed/main.tsx"
    monkeypatch.setattr(A, "_resolve_dev_mode", lambda dev=None: True if dev is None else dev)
    monkeypatch.setattr(A, "load_webui_vite_manifest",
                        lambda path=None: {entry: {"file": "assets/saver-abc.js", "css": ["assets/saver.css"]}})
    html = web_server.app.test_client().get("/player/screensaver-embed").get_data(as_text=True)
    assert "/static/dist/assets/saver-abc.js" in html and ":5173" not in html and "@vite/client" not in html
    # no built bundle: the server's own mode, as before
    monkeypatch.setattr(A, "load_webui_vite_manifest", lambda path=None: {})
    html = web_server.app.test_client().get("/player/screensaver-embed").get_data(as_text=True)
    assert "@vite/client" in html
