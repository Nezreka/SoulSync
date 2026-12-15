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
                                   static_url_builder=lambda p: "/static/" + p, import_css=True)
    body = build_webui_vite_assets("body", dev=False, entry=ENTRY, manifest_loader=lambda: manifest,
                                   static_url_builder=lambda p: "/static/" + p, import_css=True)
    html = head + body
    assert "main-abc.js" in html and "main-other.js" not in html
    assert "overlay-x.css" in html


def test_the_route_is_public():
    import web_server
    from core.permissions import declared_access

    view = web_server.app.view_functions["screensaver_embed"]
    assert declared_access(view)[0] == "public"


def test_the_main_app_keeps_linking_only_its_entrys_own_css():
    manifest = {
        "src/app/main.tsx": {"file": "assets/main.js", "isEntry": True, "css": ["assets/main.css"], "imports": ["_c.js"]},
        "_c.js": {"file": "assets/c.js", "css": ["assets/c.css"]},
    }
    head = build_webui_vite_assets("head", dev=False, manifest_loader=lambda: manifest,
                                   static_url_builder=lambda p: "/static/" + p)
    assert "main.css" in head and "c.css" not in head
