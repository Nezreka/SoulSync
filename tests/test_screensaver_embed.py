"""the screensaver alone, for the apps' web view: a public page that loads
the screensaver entry (its scenes and art are public static files)."""

from core.webui.assets import build_webui_vite_assets

ENTRY = "src/screensaver-embed/main.tsx"


def test_the_embed_page_loads_its_own_entry_and_styles():
    manifest = {
        ENTRY: {"file": "assets/main-abc.js", "isEntry": True, "imports": ["_overlay.js"]},
        "_overlay.js": {"file": "assets/overlay-x.js", "css": ["assets/overlay-x.css"]},
        "src/app/main.tsx": {"file": "assets/main-other.js", "isEntry": True},
    }
    head = build_webui_vite_assets("head", dev=False, entry=ENTRY, manifest_loader=lambda: manifest,
                                   static_url_builder=lambda p: "/static/" + p)
    body = build_webui_vite_assets("body", dev=False, entry=ENTRY, manifest_loader=lambda: manifest,
                                   static_url_builder=lambda p: "/static/" + p)
    html = head + body
    assert "main-abc.js" in html and "main-other.js" not in html
    assert "overlay-x.css" in html


def test_the_route_is_public():
    import web_server
    from core.permissions import declared_access

    view = web_server.app.view_functions["screensaver_embed"]
    assert declared_access(view)[0] == "public"


def test_the_main_app_links_the_css_of_the_chunks_it_imports():
    # #2817: a second entry split the player's styles into a shared chunk
    # (store-*.css); the main page linked only main-*.css and /player opened unstyled
    manifest = {
        "src/app/main.tsx": {"file": "assets/main.js", "isEntry": True, "css": ["assets/main.css"], "imports": ["_c.js"]},
        "_c.js": {"file": "assets/c.js", "css": ["assets/c.css"]},
    }
    head = build_webui_vite_assets("head", dev=False, manifest_loader=lambda: manifest,
                                   static_url_builder=lambda p: "/static/" + p)
    assert "main.css" in head and "c.css" in head


def test_the_mini_player_is_a_page_of_its_own():
    """the desktop app opens it beside the clock, also when nobody is signed in
    yet: it says so itself"""
    import web_server
    from core.permissions import declared_access

    assert declared_access(web_server.app.view_functions["mini_player"])[0] == "public"
    with web_server.app.test_client() as client:
        said = client.get("/player/mini", environ_overrides={"SCRIPT_NAME": "/soulsync"})
    page = said.get_data(as_text=True)
    assert said.status_code == 200 and 'id="mini-root"' in page
    assert '<meta name="soulsync-url-base" content="/soulsync">' in page
    assert "/soulsync/static/tokens.css" in page
    # not the whole app behind it
    assert "webui-react-root" not in page and "media-player.js" not in page
