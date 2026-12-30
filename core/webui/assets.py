"""WebUI Vite asset helpers."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable

from markupsafe import Markup

from utils.logging_config import get_logger as _create_logger

logger = _create_logger("webui.assets")

DEFAULT_WEBUI_VITE_ENTRY = "src/app/main.tsx"
DEFAULT_WEBUI_VITE_BASE = "/static/dist/"
DEFAULT_WEBUI_VITE_DEV_URL = "http://127.0.0.1:5173"
DEFAULT_WEBUI_VITE_DEV_ENV = "SOULSYNC_WEBUI_VITE_DEV"
DEFAULT_WEBUI_VITE_URL_ENV = "SOULSYNC_WEBUI_VITE_URL"

_MANIFEST_CACHE: dict[str, tuple[float | None, dict[str, Any]]] = {}


def get_webui_vite_manifest_path() -> Path:
    """Return the generated Vite manifest path inside the repo."""
    return Path(__file__).resolve().parents[2] / "webui" / "static" / "dist" / ".vite" / "manifest.json"


def clear_webui_vite_manifest_cache() -> None:
    """Clear the in-process manifest cache. Primarily useful for tests."""
    _MANIFEST_CACHE.clear()


def default_static_url_builder(filename: str) -> str:
    """Build a Flask-style static URL without requiring Flask imports."""
    return f"/static/{filename.lstrip('/')}"


def _env_truthy(value: str | None) -> bool:
    return (value or "").lower() in {"1", "true", "yes", "on"}


def _resolve_dev_mode(dev: bool | None) -> bool:
    if dev is not None:
        return bool(dev)
    return _env_truthy(os.environ.get(DEFAULT_WEBUI_VITE_DEV_ENV))


def _resolve_dev_url(dev_url: str | None) -> str:
    if dev_url:
        return dev_url.rstrip("/")
    return os.environ.get(DEFAULT_WEBUI_VITE_URL_ENV, DEFAULT_WEBUI_VITE_DEV_URL).rstrip("/")


#: what react files import that isn't code
_IMPORTED_FILES = frozenset({".avif", ".gif", ".jpg", ".jpeg", ".mp3", ".png", ".svg", ".webp", ".woff2"})


def serve_dev_files(app: Any, *, dev: bool | None = None) -> bool:
    """dev.py: a picture a react file imports has an address of vite's
    (/static/dist/src/...), but the page is ours and the browser asks us for it.
    nothing is there until a build, so every one of them was broken. a build
    puts them under /static/dist/assets, and this isn't there"""
    if not _resolve_dev_mode(dev):
        return False
    from flask import abort, send_from_directory

    from core.permissions import public
    source = Path(__file__).resolve().parents[2] / "webui" / "src"

    @public
    def webui_dev_file(rel: str) -> Any:
        if Path(rel).suffix.lower() not in _IMPORTED_FILES:
            abort(404)
        return send_from_directory(source, rel, max_age=0)
    app.add_url_rule(f"{DEFAULT_WEBUI_VITE_BASE}src/<path:rel>", "webui_dev_file", webui_dev_file)
    return True


def load_webui_vite_manifest(manifest_path: str | Path | None = None) -> dict[str, Any]:
    """Load and cache the generated Vite manifest."""
    path = Path(manifest_path) if manifest_path else get_webui_vite_manifest_path()
    cache_key = str(path)
    manifest_mtime = None
    if path.exists():
        try:
            manifest_mtime = path.stat().st_mtime
        except OSError:
            manifest_mtime = None

    cached = _MANIFEST_CACHE.get(cache_key)
    if cached and cached[0] == manifest_mtime:
        return cached[1]

    if path.exists():
        try:
            with path.open("r", encoding="utf-8") as handle:
                manifest = json.load(handle)
        except Exception as exc:
            logger.warning("Failed to load webui manifest: %s", exc)
            manifest = {}
    else:
        # Not a warning per call site -- build_webui_vite_assets reports it
        # once, with the actionable message. Silence here would be the bug.
        manifest = {}

    _MANIFEST_CACHE[cache_key] = (manifest_mtime, manifest)
    return manifest


_warned_manifest_keys: set = set()


def _warn_missing_entry(entry: str, manifest: dict, manifest_path: Any) -> None:
    """Say loudly, once, that the frontend bundle cannot be served."""
    path = Path(manifest_path) if manifest_path else get_webui_vite_manifest_path()
    key = f"{path}:{entry}"
    if key in _warned_manifest_keys:
        return
    _warned_manifest_keys.add(key)
    if not manifest:
        logger.error(
            "WebUI bundle manifest missing or empty at %s -- the React UI "
            "(the Library and everything on it) will NOT load. In a container "
            "this means the webui-builder stage output did not reach the image; "
            "locally, run `cd webui && npm run build`.", path)
    else:
        logger.error(
            "WebUI bundle manifest at %s has no entry %r (it has: %s) -- the "
            "React UI will NOT load. The Vite entry point and "
            "DEFAULT_WEBUI_VITE_ENTRY have diverged.",
            path, entry, ", ".join(sorted(manifest)) or "nothing")


def _static_import_css(manifest: dict[str, Any], entry: str) -> list[str]:
    """the stylesheets of the entry and of every chunk it imports statically,
    imported chunks first (the order vite applies them in dev). vite puts a
    shared chunk's css on that chunk, not on the entry, so linking only the
    entry's own css leaves the page unstyled the day a split moves styles
    into a shared chunk (#2817: the player's classes landed in store-*.css)"""
    css: list[str] = []
    seen: set[str] = set()

    def walk(key: str) -> None:
        if key in seen:
            return
        seen.add(key)
        meta = manifest.get(key)
        if not isinstance(meta, dict):
            return
        for child in meta.get("imports", []) or []:
            walk(child)
        for file in meta.get("css", []) or []:
            if file not in css:
                css.append(file)

    walk(entry)
    return css


def _static_import_files(manifest: dict[str, Any], entry: str) -> list[str]:
    """the entry's file and every chunk it imports statically, entry first.
    dynamic imports stay lazy."""
    files: list[str] = []
    seen: set[str] = set()

    def walk(key: str) -> None:
        if key in seen:
            return
        seen.add(key)
        meta = manifest.get(key)
        if not isinstance(meta, dict):
            return
        if meta.get("file"):
            files.append(meta["file"])
        for child in meta.get("imports", []) or []:
            walk(child)

    walk(entry)
    return files


_PAGES = "src/routes/"
_PAGE_FILE = ".tsx?tsr-split=component"


def _page_keys(manifest: dict[str, Any], path: str) -> list[str]:
    """the page this address opens and the frames around it, by the names of
    their files: routes/player/route.tsx is around everything in /player,
    routes/player/tv/$showId.tsx is /player/tv/42. a word that fits wins over
    a $name in its place"""
    asked = [part for part in path.split("/") if part]
    frames: list[tuple[int, str]] = []
    best: tuple[tuple[int, ...], str] | None = None
    for key in manifest:
        if not (key.startswith(_PAGES) and key.endswith(_PAGE_FILE)):
            continue
        parts = key[len(_PAGES):-len(_PAGE_FILE)].replace(".", "/").split("/")
        kind = parts[-1] if parts[-1] in ("route", "index") else ""
        if kind:
            parts.pop()
        # "$showId_": beside the show's page, not inside it
        parts = [part.rstrip("_") for part in parts]
        if "$" in parts or len(parts) > len(asked):
            continue
        if any(not part.startswith("$") and part != word for part, word in zip(parts, asked, strict=False)):
            continue
        if kind == "route" and parts:
            frames.append((len(parts), key))
        elif len(parts) == len(asked):
            fit = tuple(0 if part.startswith("$") else 1 for part in parts)
            if best is None or fit > best[0]:
                best = (fit, key)
    return [key for _, key in sorted(frames)] + ([best[1]] if best else [])


def _page_tags(manifest: dict[str, Any], entry: str, path: str, static_url: Callable[[str], str]) -> list[str]:
    """the opened page's own files, asked for with the entry's. without this
    the browser finds out about them only when the entry has run"""
    keys = _page_keys(manifest, path)
    files, css = _static_import_files(manifest, entry), _static_import_css(manifest, entry)
    tags: list[str] = []
    for key in keys:
        for file in _static_import_files(manifest, key):
            if file not in files:
                files.append(file)
                tags.append(f'<link rel="modulepreload" href="{static_url(f"dist/{file}")}">')
        for sheet in _static_import_css(manifest, key):
            if sheet not in css:
                css.append(sheet)
                tags.append(f'<link rel="stylesheet" href="{static_url(f"dist/{sheet}")}">')
    return tags


_SCRIPT_TAG = re.compile(r"<script src=")


def hold_manager_scripts(page: str, player_first: bool = False) -> Markup:
    """jinja filter around the manager's scripts in index.html. a page that
    opens on the player gets them as text, and static/page-ready.js makes them
    scripts again once the player has what it shows. thirty files at once took
    all six of a browser's connections, and the covers waited behind them."""
    if player_first:
        page = _SCRIPT_TAG.sub('<script type="text/manager" data-src=', page)
    return Markup(page)  # noqa: S704 - our own template


def build_webui_vite_assets(
    placement: str = "body",
    *,
    dev: bool | None = None,
    dev_url: str | None = None,
    entry: str = DEFAULT_WEBUI_VITE_ENTRY,
    path: str | None = None,
    first: bool = False,
    manifest_path: str | Path | None = None,
    manifest_loader: Callable[[], dict[str, Any]] | None = None,
    static_url_builder: Callable[[str], str] | None = None,
) -> str:
    """Return HTML tags for the WebUI bundle or dev client. the head links
    the css of the entry and of every chunk it imports statically; lazy
    chunks bring their own css when they load. `path` is the address being
    opened: its page's files are asked for right away too. `first` starts the
    entry as soon as it's here, ahead of the scripts in the page (/player)."""
    if placement not in ("head", "body"):
        return ""

    dev_mode = _resolve_dev_mode(dev)
    vite_url = _resolve_dev_url(dev_url)
    static_url = static_url_builder or default_static_url_builder

    if dev_mode:
        if placement == "head":
            return ""
        base = DEFAULT_WEBUI_VITE_BASE.rstrip("/")
        return "\n".join([
            f'<script type="module" src="{vite_url}{base}/@vite/client"></script>',
            f'<script type="module" src="{vite_url}{base}/{entry.lstrip("/")}"></script>',
        ])

    loader = manifest_loader or (lambda: load_webui_vite_manifest(manifest_path))
    manifest = loader()
    entry_meta = manifest.get(entry)
    if not entry_meta:
        # This used to `return ""`, silently. The page then rendered with NO
        # module script: every vanilla `webui/static/*.js` feature kept working,
        # so the app looked healthy while the entire React half -- the Library
        # v2 page and everything on it -- was simply absent, with nothing in the
        # log. "Works with the dev server, not in the Docker image" is the exact
        # shape that produces, because dev mode emits the Vite client tags
        # unconditionally and never consults a manifest.
        _warn_missing_entry(entry, manifest, manifest_path)
        return ""

    if placement == "head":
        # modulepreload: the module script sits at the end of <body>, behind
        # some thirty classic scripts, and a module script is fetched at low
        # priority. from <head> the browser starts the bundle (and the chunks
        # it imports) at once, at high priority, alongside the stylesheets
        preload = [
            f'<link rel="modulepreload" href="{static_url(f"dist/{file}")}">'
            for file in _static_import_files(manifest, entry)
        ]
        css_files = _static_import_css(manifest, entry)
        css = [
            f'<link rel="stylesheet" href="{static_url(f"dist/{css_file}")}">'
            for css_file in css_files
        ]
        page = _page_tags(manifest, entry, path, static_url) if path else []
        # async: it runs when it's here, not when the whole page is read
        file = entry_meta.get("file")
        start = [f'<script type="module" async src="{static_url(f"dist/{file}")}"></script>'] if first and file else []
        return "\n".join(preload + css + page + start)

    entry_file = entry_meta.get("file")
    if not entry_file:
        logger.error(
            "WebUI manifest entry %r has no 'file' -- the React bundle will not "
            "load. Rebuild the frontend (cd webui && npm run build).", entry)
        return ""
    if first:
        return ""   # it's in <head> already

    return f'<script type="module" src="{static_url(f"dist/{entry_file}")}"></script>'
