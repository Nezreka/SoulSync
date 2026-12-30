"""Tests for the WebUI asset helpers."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time

import pytest

from core.webui import (
    build_webui_vite_assets,
    clear_webui_vite_manifest_cache,
    load_webui_vite_manifest,
    should_serve_webui_spa,
)


def test_build_webui_vite_assets_renders_dev_scripts():
    html = build_webui_vite_assets("body", dev=True, dev_url="http://127.0.0.1:5173")
    assert html == (
        '<script type="module" src="http://127.0.0.1:5173/static/dist/@vite/client"></script>\n'
        '<script type="module" src="http://127.0.0.1:5173/static/dist/src/app/main.tsx"></script>'
    )


def test_build_webui_vite_assets_renders_manifest_assets():
    manifest = {
        "src/app/main.tsx": {
            "css": ["assets/main.css"],
            "file": "assets/main.js",
        }
    }

    html_head = build_webui_vite_assets(
        "head",
        manifest_loader=lambda: manifest,
        static_url_builder=lambda filename: f"/assets/{filename}",
    )
    html_body = build_webui_vite_assets(
        "body",
        manifest_loader=lambda: manifest,
        static_url_builder=lambda filename: f"/assets/{filename}",
    )

    assert html_head == (
        '<link rel="modulepreload" href="/assets/dist/assets/main.js">\n'
        '<link rel="stylesheet" href="/assets/dist/assets/main.css">'
    )
    assert html_body == '<script type="module" src="/assets/dist/assets/main.js"></script>'


def test_the_head_preloads_the_bundle_and_its_static_chunks_only():
    # the module script is the last thing in <body>; the head asks for it
    # (and what it imports) at once. lazy chunks stay lazy
    manifest = {
        "_runtime.js": {"file": "assets/runtime.js"},
        "_shared.js": {"file": "assets/shared.js", "imports": ["_runtime.js"]},
        "lazy.js": {"file": "assets/lazy.js", "isDynamicEntry": True, "imports": ["_runtime.js"]},
        "src/app/main.tsx": {
            "file": "assets/main.js",
            "css": ["assets/main.css"],
            "imports": ["_shared.js", "_runtime.js"],
            "dynamicImports": ["lazy.js"],
        },
    }
    html_head = build_webui_vite_assets(
        "head",
        manifest_loader=lambda: manifest,
        static_url_builder=lambda filename: f"/static/{filename}",
    )
    assert html_head.splitlines() == [
        '<link rel="modulepreload" href="/static/dist/assets/main.js">',
        '<link rel="modulepreload" href="/static/dist/assets/shared.js">',
        '<link rel="modulepreload" href="/static/dist/assets/runtime.js">',
        '<link rel="stylesheet" href="/static/dist/assets/main.css">',
    ]


def test_the_head_links_css_of_every_static_chunk_recursively_never_lazy():
    # #2817: vite hangs a shared chunk's css on that chunk, not the entry.
    # every statically imported chunk's css, however deep, imported chunks
    # first; a lazy chunk's css loads with it
    manifest = {
        "_deep.js": {"file": "assets/deep.js", "css": ["assets/deep.css"]},
        "_store.js": {"file": "assets/store.js", "css": ["assets/store.css"], "imports": ["_deep.js"]},
        "lazy.js": {"file": "assets/lazy.js", "isDynamicEntry": True, "css": ["assets/lazy.css"]},
        "src/app/main.tsx": {
            "file": "assets/main.js",
            "isEntry": True,
            "css": ["assets/main.css"],
            "imports": ["_store.js", "_deep.js"],
            "dynamicImports": ["lazy.js"],
        },
    }
    head = build_webui_vite_assets(
        "head", dev=False, manifest_loader=lambda: manifest, static_url_builder=lambda f: f"/static/{f}"
    )
    css = [line for line in head.splitlines() if 'rel="stylesheet"' in line]
    assert css == [
        '<link rel="stylesheet" href="/static/dist/assets/deep.css">',
        '<link rel="stylesheet" href="/static/dist/assets/store.css">',
        '<link rel="stylesheet" href="/static/dist/assets/main.css">',
    ]


def test_the_built_bundle_links_every_static_chunk_stylesheet():
    # the real build, when there is one: a future chunk split can't strand css
    manifest = load_webui_vite_manifest()
    if not manifest.get("src/app/main.tsx"):
        pytest.skip("webui not built")
    head = build_webui_vite_assets("head", dev=False, manifest_loader=lambda: manifest)
    todo, reached = ["src/app/main.tsx"], set()
    while todo:
        key = todo.pop()
        if key not in reached:
            reached.add(key)
            todo.extend(manifest[key].get("imports", []))
    for key in reached:
        for css_file in manifest[key].get("css", []):
            assert css_file in head, f"{key} css {css_file} not linked by the main page"


@pytest.mark.parametrize(
    "pathname",
    [
        "/api/issues",
        "/auth/spotify",
        "/callback",
        "/callback/extra",
        "/deezer/callback",
        "/socket.io",
        "/static/app.js",
        "/stream/file",
        "/tidal/callback",
        "/status",
    ],
)
def test_should_serve_webui_spa_blocks_reserved_paths(pathname):
    assert should_serve_webui_spa(pathname) is False


@pytest.mark.parametrize(
    "pathname",
    [
        "/",
        "/issues",
        "/issues?issueId=7",
        "/artists/Opeth",
        "/discover",
    ],
)
def test_should_serve_webui_spa_allows_client_routes(pathname):
    assert should_serve_webui_spa(pathname) is True


def test_load_webui_vite_manifest_reloads_when_file_changes(tmp_path):
    clear_webui_vite_manifest_cache()
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({"src/app/main.tsx": {"file": "assets/one.js"}}))

    first = load_webui_vite_manifest(manifest_path)
    assert first["src/app/main.tsx"]["file"] == "assets/one.js"

    manifest_path.write_text(json.dumps({"src/app/main.tsx": {"file": "assets/two.js"}}))
    future = time.time() + 10
    os.utime(manifest_path, (future, future))

    second = load_webui_vite_manifest(manifest_path)
    assert second["src/app/main.tsx"]["file"] == "assets/two.js"


def test_static_ui_uses_existing_album_placeholder_asset():
    repo_root = Path(__file__).resolve().parents[2]
    static_dir = repo_root / "webui" / "static"

    assert (static_dir / "placeholder-album.png").exists()
    assert not (static_dir / "placeholder.png").exists()

    stale_refs = []
    for path in static_dir.glob("*.js"):
        if "/static/placeholder.png" in path.read_text(encoding="utf-8"):
            stale_refs.append(path.name)

    assert stale_refs == []


def _pages(*names):
    split = "?tsr-split=component"
    manifest = {"src/app/main.tsx": {"file": "assets/main.js", "isEntry": True, "imports": ["_kit.js"]},
                "_kit.js": {"file": "assets/kit.js", "css": ["assets/kit.css"]}}
    for name in names:
        plain = name.replace("/", "-")
        manifest[f"src/routes/{name}.tsx{split}"] = {
            "file": f"assets/{plain}.js", "css": [f"assets/{plain}.css"], "imports": ["_kit.js"]}
    return manifest


def test_the_opened_pages_files_are_asked_for_with_the_entry():
    manifest = _pages("player/route", "player/index", "player/tv/index", "player/tv/$showId",
                      "player/tv/$showId_.episode.$episodeId", "player/tv/network.$name", "library/route", "$")

    def files(path):
        head = build_webui_vite_assets("head", dev=False, path=path, manifest_loader=lambda: manifest)
        links = [line.split('href="/static/dist/assets/')[1].split('"')[0] for line in head.splitlines()]
        # once each, the page's own after what every page has
        assert len(links) == len(set(links)) and links[:3] == ["main.js", "kit.js", "kit.css"]
        return [link for link in links[3:] if link.endswith(".js")]

    assert files(None) == []
    assert files("/player") == ["player-route.js", "player-index.js"]
    assert files("/player/tv/") == ["player-route.js", "player-tv-index.js"]
    assert files("/player/tv/42") == ["player-route.js", "player-tv-$showId.js"]
    assert files("/player/tv/42/episode/7") == ["player-route.js", "player-tv-$showId_.episode.$episodeId.js"]
    # the word wins over the $name in its place
    assert files("/player/tv/network/hbo") == ["player-route.js", "player-tv-network.$name.js"]
    assert files("/library/anything/below") == ["library-route.js"]
    assert files("/not/a/page") == []


def test_the_player_starts_ahead_of_the_pages_own_scripts():
    manifest = _pages("player/route", "player/index")
    head = build_webui_vite_assets("head", dev=False, path="/player", first=True, manifest_loader=lambda: manifest)
    assert head.splitlines()[-1] == '<script type="module" async src="/static/dist/assets/main.js"></script>'
    assert build_webui_vite_assets("body", dev=False, first=True, manifest_loader=lambda: manifest) == ""
    # everywhere else it waits for them, at the end of the page
    assert "async" not in build_webui_vite_assets("head", dev=False, path="/library", manifest_loader=lambda: manifest)
    assert build_webui_vite_assets("body", dev=False, manifest_loader=lambda: manifest).startswith('<script type="module" src=')
    # the vite dev server's client can only sit in the body
    assert build_webui_vite_assets("head", dev=True, first=True) == ""
    assert "@vite/client" in build_webui_vite_assets("body", dev=True, first=True)


def _app(**dev):
    from flask import Flask

    from core.webui.assets import serve_dev_files
    from core.webui.mimetypes_fix import ensure_web_mimetypes
    ensure_web_mimetypes()          # as web_server.py does
    app = Flask(__name__, static_folder=str(Path(__file__).resolve().parents[2] / "webui" / "static"))
    return app.test_client(), serve_dev_files(app, **dev)


def test_dev_py_serves_the_pictures_react_files_import():
    """the page asks us for them, not vite: every header of a profile template was broken"""
    client, added = _app(dev=True)
    where = "/static/dist/src/routes/player/social/banners/"
    got = client.get(where + "midnight-small.webp")
    assert added and (got.status_code, got.mimetype) == (200, "image/webp")
    assert got.data[:4] == b"RIFF"
    # pictures and sounds. the code comes from vite
    assert client.get("/static/dist/src/app/main.tsx").status_code == 404
    assert client.get(where + "../../../../../static/tokens.css").status_code == 404
    assert client.get(where + "%2e%2e/%2e%2e/%2e%2e/%2e%2e/%2e%2e/static/pwa-icon-192.png").status_code == 404


def test_a_built_webui_has_no_such_address(monkeypatch):
    monkeypatch.delenv("SOULSYNC_WEBUI_VITE_DEV", raising=False)
    client, added = _app()
    assert not added
    assert client.get("/static/dist/src/routes/player/social/banners/midnight-small.webp").status_code == 404
