"""Server-side translation catalogs.

The catalogs are plain JSON under ``webui/src/i18n/locales/<lang>/<namespace>.json``
so the Vite bundle and this module read the *same* files — one source of truth for
both the React app and the server-rendered shell (see docs/adr/0002, docs/adr/0008).

Resolution order for a language (later wins, deep-merged per namespace):

1. built-in   ``webui/src/i18n/locales/<lang>/``
2. instance   ``<config>/i18n/<lang>/``            — admin-supplied, ships with the install
3. personal   ``<config>/i18n/profiles/<id>/<lang>/`` — one profile's own pack

English is the source locale and the fallback: a missing key returns the English
string, never the key itself.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import threading
import time
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, Mapping, Optional

from core.http_compression import compress_bytes
from utils.logging_config import get_logger

logger = get_logger("i18n")

SOURCE_LANGUAGE = "en"

# web_server installs its own resolver (profile language, then the cookie)
_REQUEST_RESOLVER: Optional[Callable[[], str]] = None
# and where this request's instance packs live — its config dir
_REQUEST_CONFIG_RESOLVER: Optional[Callable[[], Optional[Path]]] = None

_REPO_ROOT = Path(__file__).resolve().parents[1]
BUILTIN_ROOT = _REPO_ROOT / "webui" / "src" / "i18n" / "locales"

# (path, mtime_ns, size) -> parsed — catalogs are read on demand and re-read
# when the file changes on disk, so an admin editing a pack needs no restart.
# The size is part of the key: a rewrite inside the same nanosecond is impossible,
# but a same-size write with a coarse mtime is not, and that would serve stale text.
_cache: Dict[tuple, Any] = {}
_cache_lock = threading.Lock()

# a page load trusts the last look at the pack folders for this long. inside the
# window it touches no file at all; past it one walk of the two roots notices a
# pack someone dropped in or edited by hand. uploads, removals and resets call
# invalidate(), so those show on the next load either way.
RESCAN_SECONDS = 5.0
_clock = time.monotonic
_disk: Dict[str, tuple] = {}            # config dir -> (checked_at, snapshot)


def _config_root(config_dir: Optional[Path]) -> Path:
    return Path(config_dir) if config_dir else _REPO_ROOT / "config"


def instance_root(config_dir: Optional[Path] = None) -> Path:
    return _config_root(config_dir) / "i18n"


def personal_root(profile_id: int, config_dir: Optional[Path] = None) -> Path:
    return instance_root(config_dir) / "profiles" / str(int(profile_id))


def _rooted(ns: str, tree: Dict[str, Any]) -> Dict[str, Any]:
    """A section under its namespace's whole path, which is how every file
    carries it: `settings.page` is `{"settings": {"page": {...}}}`. Left alone
    when it is that already. The first segment alone doesn't say so:
    `settings.server` has a key of its own called `settings`."""
    parts = ns.split(".")
    if len(parts) > 1 and list(tree) == [ns] and isinstance(tree[ns], dict):
        tree = tree[ns]     # how 3.8.0 stored an uploaded pack
    node: Any = tree
    for part in parts:
        node = node.get(part) if isinstance(node, dict) else None
    if node is not None:
        return tree
    for part in reversed(parts):
        tree = {part: tree}
    return tree


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        logger.warning("i18n: cannot stat %s: %s", path, exc)
        return {}

    key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _cache_lock:
        cached = _cache.get(key)
        if cached is not None:
            return cached

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("i18n: cannot read %s: %s", path, exc)
        return {}

    data = raw if isinstance(raw, dict) else {}
    if list(data) == [path.stem] and "." in path.stem:
        data = _rooted(path.stem, data)     # a pack uploaded to 3.8.0
    with _cache_lock:
        _cache[key] = data
    return data


def normalise_tag(requested: Optional[str]) -> Optional[str]:
    """A language tag as it is written: `pt_BR` becomes `pt-BR`, case fixed.

    Unlike resolve_language this never substitutes English — a pack for a
    language the app has not seen before has to keep its own name.
    """
    if not requested:
        return None
    tag = str(requested).strip().replace("_", "-")
    if not tag or len(tag) > 35:
        return None
    parts = tag.split("-")
    if not parts[0].isalpha() or len(parts[0]) not in (2, 3):
        return None
    out = [parts[0].lower()]
    for part in parts[1:]:
        if not part.isalnum() or len(part) > 8:
            return None
        out.append(part.title() if len(part) == 4 else part.upper() if len(part) <= 3 else part)
    return "-".join(out)


def _scan_root(root: Path) -> tuple:
    """Every catalog file under one root: (relative parts, mtime_ns, size).

    Languages sit one level down (`ru/nav.json`), personal packs three
    (`profiles/<id>/ru/nav.json`); nothing deeper is a catalog."""
    found: list = []
    try:
        for top, dirs, files in os.walk(root):
            rel = Path(top).relative_to(root).parts
            if len(rel) >= 3:
                dirs[:] = []
            for name in files:
                if not name.endswith(".json"):
                    continue
                try:
                    stat = os.stat(os.path.join(top, name))
                except OSError:
                    continue
                found.append((rel + (name,), stat.st_mtime_ns, stat.st_size))
    except OSError:
        return ()
    return tuple(sorted(found))


def _disk_snapshot(config_dir: Optional[Path]) -> tuple:
    """What the pack folders hold, rescanned at most every RESCAN_SECONDS.

    Every cache below is keyed on this, so a page load inside the window costs
    no syscalls, and a file whose mtime or size changed is a new key after it."""
    key = str(config_dir) if config_dir else ""
    now = _clock()
    with _cache_lock:
        hit = _disk.get(key)
    if hit is not None and now - hit[0] < RESCAN_SECONDS:
        return hit[1]
    snapshot = (_scan_root(BUILTIN_ROOT), _scan_root(instance_root(config_dir)))
    with _cache_lock:
        _disk[key] = (now, snapshot)
    return snapshot


def _languages_in(files: tuple) -> set:
    return {parts[0] for parts, _m, _s in files
            if len(parts) == 2 and not parts[0].startswith(".") and parts[0] != "profiles"}


def pack_languages(config_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Every language on disk, with where it came from and how complete it is.

    The browser shows this list, so a pack someone dropped into
    ``config/i18n/`` appears without a restart and without a code change.
    """
    snapshot = _disk_snapshot(config_dir)
    return copy.deepcopy(_pack_languages_cached(str(config_dir) if config_dir else "", snapshot))


@lru_cache(maxsize=8)
def _pack_languages_cached(config_dir_key: str, snapshot: tuple) -> Dict[str, Dict[str, Any]]:
    config_dir = Path(config_dir_key) if config_dir_key else None
    builtin = _languages_in(snapshot[0])
    packs = _languages_in(snapshot[1])

    out: Dict[str, Dict[str, Any]] = {}
    for lang in available_languages(config_dir):
        out[lang] = {
            "code": lang,
            "builtin": lang in builtin,
            "instance": lang in packs,
            # removing an instance pack is always safe: the built-in files, when
            # there are any, are untouched underneath it
            "removable": lang in packs,
            "shadowing": lang in packs and lang in builtin,
            "coverage": coverage(lang, config_dir),
        }
    return out


def coverage(lang: str, config_dir: Optional[Path] = None) -> float:
    """How much of the source locale this one covers, 0..1 (English is 1)."""
    if lang == SOURCE_LANGUAGE:
        return 1.0
    source = merged(SOURCE_LANGUAGE, config_dir=config_dir)
    target = merged(lang, config_dir=config_dir)

    def flatten(node: Any, prefix: str = "") -> Dict[str, Any]:
        flat: Dict[str, Any] = {}
        for key, value in node.items():
            if isinstance(value, (dict, MappingProxyType)):
                flat.update(flatten(value, f"{prefix}{key}."))
            else:
                flat[f"{prefix}{key}"] = value
        return flat

    src = flatten(source)
    if not src:
        return 0.0
    got = flatten(target)
    return round(sum(1 for key in src if key in got) / len(src), 3)


def remove_language(lang: str, config_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Delete an instance pack, restoring what the app ships.

    A built-in language keeps its own files, but a pack dropped on top of one
    (``config/i18n/en/``) is what the user put there, and removing it is how
    English comes back untouched.
    """
    lang = resolve_language(lang, config_dir)
    builtin = {p.name for p in BUILTIN_ROOT.iterdir() if p.is_dir()} if BUILTIN_ROOT.is_dir() else set()
    folder = instance_root(config_dir) / lang
    if lang in builtin and not folder.is_dir():
        return {"removed": False, "reason": "builtin"}
    if not folder.is_dir():
        return {"removed": False, "reason": "missing"}
    removed = []
    for path in sorted(folder.glob("*.json")):
        path.unlink()
        removed.append(path.name)
    try:
        folder.rmdir()
    except OSError:
        pass                            # a stray file keeps the folder; say what went
    invalidate()
    return {"removed": True, "files": removed}


def namespaces() -> list[str]:
    """Namespaces are whatever the source locale ships — the source locale defines the contract."""
    builtin = _disk_snapshot(None)[0]
    return sorted(parts[1][:-len(".json")] for parts, _m, _s in builtin
                  if len(parts) == 2 and parts[0] == SOURCE_LANGUAGE)


def available_languages(config_dir: Optional[Path] = None) -> list[str]:
    """Tag directories that actually hold a catalog.

    `profiles/` lives next to the language directories and is not one; without
    the guard it shows up in the picker as a language called "profiles".
    """
    builtin, instance = _disk_snapshot(config_dir)
    return sorted({SOURCE_LANGUAGE} | _languages_in(builtin) | _languages_in(instance))


def _deep_merge(base: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    """Merge `extra` into `base`, copying what it inserts.

    The dicts handed in are the parsed files held in `_cache`, so inserting one
    by reference would let a later layer write through into the cache — the bug
    where one profile's personal pack showed up for everybody.
    """
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        elif isinstance(value, (dict, list)):
            base[key] = copy.deepcopy(value)
        else:
            base[key] = value
    return base


def _namespace_sources(lang: str, ns: str, profile_id: Optional[int], config_dir: Optional[Path]) -> Iterable[Path]:
    yield BUILTIN_ROOT / lang / f"{ns}.json"
    yield instance_root(config_dir) / lang / f"{ns}.json"
    if profile_id:
        yield personal_root(profile_id, config_dir) / lang / f"{ns}.json"


def _layer_stamp(lang: str, profile_id: Optional[int], config_dir: Optional[Path]) -> tuple:
    """Identity of every layer file for one language, from the disk snapshot.

    The merged tree is cached against this, so dropping a pack in or editing one
    invalidates the cache without a restart, and a page load inside the rescan
    window reads nothing from disk.
    """
    builtin, instance = _disk_snapshot(config_dir)
    mine = ("profiles", str(int(profile_id)), lang) if profile_id else None
    return (
        tuple(f for f in builtin if f[0][0] == lang and len(f[0]) == 2),
        tuple(f for f in instance if (f[0][0] == lang and len(f[0]) == 2)
              or (mine is not None and f[0][:3] == mine and len(f[0]) == 4)),
    )


def _frozen(tree: Mapping[str, Any]) -> Mapping[str, Any]:
    """A read-only view of a cached tree, nested dicts included.

    The caches hand the same object to every reader. Returning it bare meant one
    caller walking in and assigning changed what everybody saw next — the leak
    the copy-on-insert fix closed for `_deep_merge`, reopened one level up by
    caching `merged()`. A proxy costs nothing to build and turns that into a
    TypeError at the point of the mistake, instead of wrong text somewhere else.
    """
    return MappingProxyType({
        key: _frozen(value) if isinstance(value, dict) else value
        for key, value in tree.items()
    })


@lru_cache(maxsize=16)
def _catalog_cached(lang: str, profile_id: Optional[int], config_dir_key: str,
                    stamp: tuple) -> Dict[str, Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for ns in namespaces():
        tree: Dict[str, Any] = {}
        for source in _namespace_sources(lang, ns, profile_id,
                                        Path(config_dir_key) if config_dir_key else None):
            data = _read_json(source)
            if data:
                _deep_merge(tree, data)
        if tree:
            merged[ns] = tree
    return merged


def catalog(lang: str, profile_id: Optional[int] = None,
            config_dir: Optional[Path] = None) -> Mapping[str, Any]:
    """Merged tree for one language: ``{namespace: {nested keys}}``.

    Cached per language and profile, keyed by the layer stamp. The tree is a
    read-only view of the cache: a caller that walked into it and assigned used
    to change what every later reader saw. Use `write_namespace` to change a
    catalog, and `merged_for_export` for a tree that is safe to mutate.
    """
    stamp = _layer_stamp(lang, profile_id, config_dir)
    return _catalog_view(lang, profile_id, str(config_dir) if config_dir else "", stamp)


@lru_cache(maxsize=16)
def _merged_cached(lang: str, profile_id: Optional[int], config_dir_key: str,
                   stamp: tuple) -> Dict[str, Any]:
    tree: Dict[str, Any] = {}
    for ns_tree in _catalog_cached(lang, profile_id, config_dir_key, stamp).values():
        _deep_merge(tree, ns_tree)
    return tree


@lru_cache(maxsize=16)
def _catalog_view(lang: str, profile_id: Optional[int], config_dir_key: str,
                  stamp: tuple) -> Mapping[str, Any]:
    """The read-only view, cached beside the tree it wraps."""
    return _frozen(_catalog_cached(lang, profile_id, config_dir_key, stamp))


@lru_cache(maxsize=16)
def _merged_view(lang: str, profile_id: Optional[int], config_dir_key: str,
                 stamp: tuple) -> Mapping[str, Any]:
    return _frozen(_merged_cached(lang, profile_id, config_dir_key, stamp))


def merged(lang: str, profile_id: Optional[int] = None,
           config_dir: Optional[Path] = None) -> Mapping[str, Any]:
    """Every domain file as one tree.

    The files are split by domain for review (docs/adr/0004), but the runtime has a
    single key space: a key is its whole dotted path, `settings.page.title`, with the
    first segment naming the domain file it lives in.

    Each file carries its own root (`{"settings": {...}}`), so two people migrating
    two features can both add to `settings(...)` in separate files without touching
    the same JSON — the merge is a plain deep merge, no re-prefixing.

    Cached like `catalog()`, and read-only like it. Before the cache, a template
    asking for 52 keys paid for 52 merges — 1.3 ms became 21 ms that way.
    """
    stamp = _layer_stamp(lang, profile_id, config_dir)
    return _merged_view(lang, profile_id, str(config_dir) if config_dir else "", stamp)


def _walk(tree: Mapping[str, Any], dotted: str) -> Any:
    node: Any = tree
    for part in dotted.split("."):
        # the cached trees are MappingProxyType, which is not a dict
        if not isinstance(node, (dict, MappingProxyType)) or part not in node:
            return None
        node = node[part]
    return node


def lookup(lang: str, key: str, profile_id: Optional[int] = None,
           config_dir: Optional[Path] = None) -> Optional[str]:
    """Resolve a dotted key (``settings.page.title``) for one language.

    There is one key space: the first segment names the domain file the key lives
    in, so nothing has to be prefixed at the call site.
    """
    for candidate in (lang, SOURCE_LANGUAGE):
        tree = merged(candidate, profile_id, config_dir)
        if not tree:
            continue
        value = _walk(tree, key)
        if isinstance(value, str):
            return value
    return None


_PLACEHOLDER = re.compile(r"\{\{?\s*(\w+)\s*\}?\}")


def _fill(text: str, params: Dict[str, Any]) -> str:
    """Substitute `{{name}}` (i18next) or `{name}` (old-style) with `params`.

    ``str.format`` was wrong here: a catalog line whose text contains `{{size}}`
    is not a format string, and format() turned it into `{size}`. A translation
    is data, so it is replaced, never parsed.
    """
    if not params:
        return text
    return _PLACEHOLDER.sub(
        lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0), text
    )


def translate_in(tree: Mapping[str, Any], key: str, **params: Any) -> str:
    """`translate` against a tree that was already built — the per-request path.

    `merged()` copies the whole tree on every call since the copy-on-insert fix,
    so a page asking for 52 keys pays for 52 merges. The context processor builds
    the tree once and calls this instead: 21 ms to 0.6 ms for index.html.
    """
    value = _walk(tree, key)
    if value is None:
        logger.debug("i18n: missing key %r", key)
        return key
    return _fill(value, params)


def translate(lang: str, key: str, profile_id: Optional[int] = None,
              config_dir: Optional[Path] = None, **params: Any) -> str:
    """``t()`` for the server side. Missing keys return the key path, so a gap is visible."""
    value = lookup(lang, key, profile_id, config_dir)
    if value is None:
        logger.debug("i18n: missing key %r for %s", key, lang)
        return key
    return _fill(value, params)


def tr(key: str, **params: Any) -> str:
    """`translate` in the language of the current request.

    For server-side text that never passes through the React catalogs: mix
    names, recommendation reasons, feed group labels. Outside a request (a
    worker, a script) it resolves English, the source language. The config dir
    the web server uses backs the lookup, so an instance pack is honoured. A
    *personal* pack (per profile) is not: the request resolver carries only the
    language, exactly like the page bundle.
    """
    return translate(request_language(), key, config_dir=request_config_dir(), **params)


def set_request_language_resolver(resolver: Callable[[], str]) -> None:
    """Hand the app's own "which language is this request" to the catalog layer.

    web_server knows the profile and the cookie; core/i18n only needs the answer.
    Lazy, so an API request that never reads a catalog pays nothing.
    """
    global _REQUEST_RESOLVER
    _REQUEST_RESOLVER = resolver


def set_request_config_resolver(resolver: Callable[[], Optional[Path]]) -> None:
    """Hand the app's config dir to the catalog layer (`tr()` looks packs up there)."""
    global _REQUEST_CONFIG_RESOLVER
    _REQUEST_CONFIG_RESOLVER = resolver


def request_config_dir() -> Optional[Path]:
    """The config dir behind the current request, None when the app never set one."""
    if _REQUEST_CONFIG_RESOLVER is None:
        return None
    try:
        return _REQUEST_CONFIG_RESOLVER()
    except Exception as exc:            # a lookup never breaks a request
        logger.debug("i18n: request config dir lookup failed: %s", exc)
        return None


def request_language(default: str = SOURCE_LANGUAGE) -> str:
    """The language of the current request, cached on flask.g for its lifetime."""
    try:
        from flask import g, has_request_context
    except ImportError:                 # a script importing this outside Flask
        return default
    if not has_request_context():
        return default
    cached = getattr(g, "soulsync_lang", None)
    if cached:
        return cached
    language = default
    if _REQUEST_RESOLVER is not None:
        try:
            language = _REQUEST_RESOLVER() or default
        except Exception as exc:        # a language lookup never breaks a request
            logger.debug("i18n: request language lookup failed: %s", exc)
    g.soulsync_lang = language
    return language


def resolve_language(requested: Optional[str], config_dir: Optional[Path] = None) -> str:
    """Normalise a requested language tag; anything unknown falls back to English.

    The tag keeps its canonical casing (`pt-BR`, not `pt-br`): lowercasing it used
    to make an uploaded pt-BR pack unpickable, because the directory name is the
    tag and the comparison was exact.
    """
    tag = normalise_tag(requested)
    if not tag:
        return SOURCE_LANGUAGE
    known = available_languages(config_dir)
    by_lower = {name.lower(): name for name in known}
    if tag.lower() in by_lower:
        return by_lower[tag.lower()]
    base = tag.split("-")[0].lower()
    if base in by_lower:
        return by_lower[base]
    return SOURCE_LANGUAGE


def from_accept_language(header: Optional[str], config_dir: Optional[Path] = None) -> str:
    """The language a browser asks for, when the person has not chosen one yet.

    `Accept-Language: ru-RU,ru;q=0.9,en;q=0.8` — tags are tried in the order
    the browser ranks them (q=0 drops one), and the first one SoulSync has a
    catalog for wins. `*` and anything unknown fall through to the next tag;
    nothing matching at all is English. Only a hint: a language the profile or
    the `soulsync_lang` cookie carries is looked at before this is ever called.
    """
    if not header:
        return SOURCE_LANGUAGE
    known = available_languages(config_dir)
    by_lower = {name.lower(): name for name in known}
    candidates: list = []
    for index, part in enumerate(str(header).split(",")):
        piece = part.strip()
        if not piece:
            continue
        tag, _, params = piece.partition(";")
        weight = 1.0
        for param in params.split(";"):
            key, _, value = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    weight = float(value)
                except ValueError:
                    weight = 0.0
        if weight > 0:
            candidates.append((-weight, index, tag.strip()))
    candidates.sort()
    for _, _, tag in candidates:
        normalised = normalise_tag(tag)
        if not normalised:
            continue
        if normalised.lower() in by_lower:
            return by_lower[normalised.lower()]
        base = normalised.split("-")[0].lower()
        if base in by_lower:
            return by_lower[base]
    return SOURCE_LANGUAGE


def for_client(lang: str, profile_id: Optional[int] = None,
               config_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Payload the browser needs: one merged tree plus the resolved language."""
    return json.loads(page_bundle_json(lang, profile_id, config_dir))


def page_bundle_json(lang: str, profile_id: Optional[int] = None,
                     config_dir: Optional[Path] = None) -> str:
    """for_client as the JSON a page starts with, built once per disk snapshot.

    Every page load used to rebuild it: list the languages, work out each pack's
    coverage, copy the tree and serialise it, about a quarter second on a slow
    mount. Unescaped UTF-8 (escaped Cyrillic tripled it), with what could close
    the script tag escaped by hand, since `tojson` is not used for it."""
    snapshot = _disk_snapshot(config_dir)
    return _page_bundle_cached(lang, profile_id, str(config_dir) if config_dir else "", snapshot)


@lru_cache(maxsize=16)
def _page_bundle_cached(lang: str, profile_id: Optional[int], config_dir_key: str,
                        snapshot: tuple) -> str:
    config_dir = Path(config_dir_key) if config_dir_key else None
    text = json.dumps(_build_client(lang, profile_id, config_dir),
                      ensure_ascii=False, separators=(",", ":"))
    for raw, escaped in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"),
                         ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        text = text.replace(raw, escaped)
    return text


# a name says what's in the file, so a browser keeps it for good
_SCRIPT_NAME = re.compile(r"([A-Za-z0-9-]{2,35})-([0-9a-f]{16})\.js")


def page_script(lang: str, config_dir: Optional[Path] = None) -> "PageScript":
    """the same words as a script of its own. they are most of a page's weight
    (260 KB of it packed), and inline they came again with every page"""
    return _page_script_cached(page_bundle_json(lang, config_dir=config_dir),
                               resolve_language(lang, config_dir))


def script_language(name: str) -> Optional[str]:
    """whose words a script's name asks for, None when it isn't one"""
    match = _SCRIPT_NAME.fullmatch(name or "")
    return match.group(1) if match else None


class PageScript:
    """one language's words, packed once per encoding"""

    def __init__(self, lang: str, bundle: str) -> None:
        self.body = f"window.__I18N__ = {bundle};\n".encode("utf-8")
        self.name = f"{lang}-{hashlib.sha256(self.body).hexdigest()[:16]}.js"
        self._packed: Dict[str, bytes] = {}
        self._lock = threading.Lock()

    def packed(self, encoding: Optional[str]) -> bytes:
        if not encoding:
            return self.body
        # one at a time: ten tabs opened at once don't pack it ten times
        with self._lock:
            if encoding not in self._packed:
                self._packed[encoding] = compress_bytes(self.body, encoding, static=True)
            return self._packed[encoding]


@lru_cache(maxsize=8)
def _page_script_cached(bundle: str, lang: str) -> PageScript:
    return PageScript(lang, bundle)


def _build_client(lang: str, profile_id: Optional[int],
                  config_dir: Optional[Path]) -> Dict[str, Any]:
    resolved = resolve_language(lang, config_dir)
    return {
        "language": resolved,
        "languages": available_languages(config_dir),
        "packs": list(pack_languages(config_dir).values()),
        "namespaces": namespaces(),
        # a plain dict: this payload is serialised, and json refuses the frozen view
        "resources": _thawed(merged(resolved, profile_id, config_dir)),
    }


def write_namespace(lang: str, ns: str, tree: Dict[str, Any], *,
                    profile_id: Optional[int] = None,
                    config_dir: Optional[Path] = None) -> Path:
    """Persist a user-supplied namespace (admin → instance, profile → personal).

    Every file carries its own root (docs/adr/0004), and the reader relies on it:
    a hand-written `{"library": {...}}` used to lose a level, so `nav.library.title`
    looked missing and English showed through. The root is added when absent and
    left alone when present, which keeps a downloaded file round-tripping.

    The root is the *first* segment of the namespace, never the whole dotted name:
    `settings.appearance.json` is `{"settings": {"appearance": {...}}}`. Wrapping a
    downloaded `settings.appearance` section in that full name once more put all 13
    settings files (8 373 keys) out of reach — a pack covering every key came back
    at 71%.
    """
    tree = _rooted(ns, tree)
    base = personal_root(profile_id, config_dir) if profile_id else instance_root(config_dir)
    target = base / lang / f"{ns}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(tree, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    invalidate()
    return target


def clear_pack(lang: str, config_dir: Optional[Path] = None) -> list[str]:
    """Drop every file of an instance pack before a new upload replaces it."""
    folder = instance_root(config_dir) / lang
    if not folder.is_dir():
        return []
    gone = []
    for path in sorted(folder.glob("*.json")):
        path.unlink()
        gone.append(path.name)
    invalidate()
    return gone


def invalidate() -> None:
    """Forget every cached catalog.

    All four caches, not just the parsed-file one: `_catalog_cached` and the two
    views keyed on the layer stamp would otherwise answer from a stamp taken
    before the write. The stamp usually changes with the files and hides this,
    but a pack rewritten inside one mtime tick does not change it, and then a
    caller that asked for a reload kept getting the old text.
    """
    with _cache_lock:
        _cache.clear()
        _disk.clear()
    _catalog_cached.cache_clear()
    _pack_languages_cached.cache_clear()
    _page_bundle_cached.cache_clear()
    _merged_cached.cache_clear()
    _catalog_view.cache_clear()
    _merged_view.cache_clear()


def _thawed(tree: Any) -> Any:
    """A plain, independent copy of a frozen tree — for JSON and for mutation.

    `copy.deepcopy` cannot copy a MappingProxyType, and `json.dumps` refuses one,
    so everything that leaves this module as data goes through here.
    """
    if isinstance(tree, (dict, MappingProxyType)):
        return {key: _thawed(value) for key, value in tree.items()}
    if isinstance(tree, list):
        return [_thawed(value) for value in tree]
    return tree


def merged_for_export(lang: str, profile_id: Optional[int] = None,
                      config_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Full catalog as one downloadable file (what the settings card hands out)."""
    return {
        "language": lang,
        "namespaces": _thawed(catalog(lang, profile_id, config_dir)),
    }
