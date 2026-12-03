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
import json
import os
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional

from utils.logging_config import get_logger

logger = get_logger("i18n")

SOURCE_LANGUAGE = "en"

# web_server installs its own resolver (profile language, then the cookie)
_REQUEST_RESOLVER: Optional[Callable[[], str]] = None

_REPO_ROOT = Path(__file__).resolve().parents[1]
BUILTIN_ROOT = _REPO_ROOT / "webui" / "src" / "i18n" / "locales"

# (path, mtime, parsed) — catalogs are read on demand and re-read when the file
# changes on disk, so an admin editing a pack does not need a restart.
_cache: Dict[str, Any] = {}
_cache_lock = threading.Lock()


def _config_root(config_dir: Optional[Path]) -> Path:
    return Path(config_dir) if config_dir else _REPO_ROOT / "config"


def instance_root(config_dir: Optional[Path] = None) -> Path:
    return _config_root(config_dir) / "i18n"


def personal_root(profile_id: int, config_dir: Optional[Path] = None) -> Path:
    return instance_root(config_dir) / "profiles" / str(int(profile_id))


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        logger.warning("i18n: cannot stat %s: %s", path, exc)
        return {}

    key = str(path)
    with _cache_lock:
        cached = _cache.get(key)
        if cached and cached[0] == stat.st_mtime:
            return cached[1]

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("i18n: cannot read %s: %s", path, exc)
        return {}

    data = raw if isinstance(raw, dict) else {}
    with _cache_lock:
        _cache[key] = (stat.st_mtime, data)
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


def pack_languages(config_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Every language on disk, with where it came from and how complete it is.

    The browser shows this list, so a pack someone dropped into
    ``config/i18n/`` appears without a restart and without a code change.
    """
    builtin = {p.name for p in BUILTIN_ROOT.iterdir() if p.is_dir()} if BUILTIN_ROOT.is_dir() else set()
    instance = instance_root(config_dir)
    packs = {p.name for p in instance.iterdir() if p.is_dir() and not p.name.startswith(".")} if instance.is_dir() else set()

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

    def flatten(node: Dict[str, Any], prefix: str = "") -> Dict[str, Any]:
        flat: Dict[str, Any] = {}
        for key, value in node.items():
            if isinstance(value, dict):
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
    root = BUILTIN_ROOT / SOURCE_LANGUAGE
    if not root.is_dir():
        return []
    return sorted(p.stem for p in root.glob("*.json"))


def available_languages(config_dir: Optional[Path] = None) -> list[str]:
    langs = {SOURCE_LANGUAGE}
    for root in (BUILTIN_ROOT, instance_root(config_dir)):
        if not root.is_dir():
            continue
        for child in root.iterdir():
            if child.is_dir() and not child.name.startswith("."):
                langs.add(child.name)
    return sorted(langs)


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
    """Identity of every layer file, one scandir per layer.

    The merged tree is cached against this, so dropping a pack in or editing one
    invalidates the cache without a restart — three syscalls per page, not one
    stat per namespace per translate() call.
    """
    roots = [BUILTIN_ROOT / lang, instance_root(config_dir) / lang]
    if profile_id:
        roots.append(personal_root(profile_id, config_dir) / lang)
    stamp = []
    for root in roots:
        entries: list = []
        try:
            with os.scandir(root) as walk:
                for entry in walk:
                    if not entry.name.endswith(".json"):
                        continue
                    stat = entry.stat()
                    entries.append((entry.name, stat.st_mtime_ns, stat.st_size))
        except OSError:
            entries = []
        stamp.append((str(root), tuple(sorted(entries))))
    return tuple(stamp)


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
            config_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Merged tree for one language: ``{namespace: {nested keys}}``.

    Cached per language and profile, keyed by the layer stamp. The returned tree
    is shared and must be read, not written — `_deep_merge` copies what it
    inserts, so the cache itself cannot be reached through it.
    """
    stamp = _layer_stamp(lang, profile_id, config_dir)
    return _catalog_cached(lang, profile_id, str(config_dir) if config_dir else "", stamp)


def merged(lang: str, profile_id: Optional[int] = None,
           config_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Every domain file as one tree.

    The files are split by domain for review (docs/adr/0004), but the runtime has a
    single key space: a key is its whole dotted path, `settings.page.title`, with the
    first segment naming the domain file it lives in.

    Each file carries its own root (`{"settings": {...}}`), so two people migrating
    two features can both add to `settings(...)` in separate files without touching
    the same JSON — the merge is a plain deep merge, no re-prefixing.
    """
    tree: Dict[str, Any] = {}
    for ns_tree in catalog(lang, profile_id, config_dir).values():
        _deep_merge(tree, ns_tree)
    return tree


def _walk(tree: Dict[str, Any], dotted: str) -> Any:
    node: Any = tree
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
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


def translate(lang: str, key: str, profile_id: Optional[int] = None,
              config_dir: Optional[Path] = None, **params: Any) -> str:
    """``t()`` for the server side. Missing keys return the key path, so a gap is visible."""
    value = lookup(lang, key, profile_id, config_dir)
    if value is None:
        logger.debug("i18n: missing key %r for %s", key, lang)
        return key
    if params:
        try:
            return value.format(**params)
        except (KeyError, IndexError, ValueError):
            return value
    return value


def set_request_language_resolver(resolver: Callable[[], str]) -> None:
    """Hand the app's own "which language is this request" to the catalog layer.

    web_server knows the profile and the cookie; core/i18n only needs the answer.
    Lazy, so an API request that never reads a catalog pays nothing.
    """
    global _REQUEST_RESOLVER
    _REQUEST_RESOLVER = resolver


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
    """Normalise a requested language tag; anything unknown falls back to English."""
    if not requested:
        return SOURCE_LANGUAGE
    tag = str(requested).strip().replace("_", "-").lower()
    base = tag.split("-")[0]
    known = available_languages(config_dir)
    for candidate in (tag, base):
        if candidate in known:
            return candidate
    return SOURCE_LANGUAGE


def for_client(lang: str, profile_id: Optional[int] = None,
               config_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Payload the browser needs: one merged tree plus the resolved language."""
    resolved = resolve_language(lang, config_dir)
    return {
        "language": resolved,
        "languages": available_languages(config_dir),
        "packs": list(pack_languages(config_dir).values()),
        "namespaces": namespaces(),
        "resources": merged(resolved, profile_id, config_dir),
    }


def write_namespace(lang: str, ns: str, tree: Dict[str, Any], *,
                    profile_id: Optional[int] = None,
                    config_dir: Optional[Path] = None) -> Path:
    """Persist a user-supplied namespace (admin → instance, profile → personal)."""
    base = personal_root(profile_id, config_dir) if profile_id else instance_root(config_dir)
    target = base / lang / f"{ns}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(tree, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with _cache_lock:
        _cache.pop(str(target), None)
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
    with _cache_lock:
        _cache.clear()
    return gone


def invalidate() -> None:
    with _cache_lock:
        _cache.clear()


def merged_for_export(lang: str, profile_id: Optional[int] = None,
                      config_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Full catalog as one downloadable file (what the settings card hands out)."""
    return {
        "language": lang,
        "namespaces": copy.deepcopy(catalog(lang, profile_id, config_dir)),
    }
