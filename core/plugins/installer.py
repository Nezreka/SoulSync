"""getting a plugin in, in two steps: look at it, then say yes.

``look`` downloads it once and keeps what it saw for a quarter of an hour.
``install`` takes exactly those bytes, so nobody says yes to one thing and gets
another. from github it's a release, or the newest commit of a repo that has
none, and that is what stays installed until somebody presses update.

some come with SoulSync itself (core/plugins/ready): one click, nothing to
download, and they are as new as the server is.
"""

from __future__ import annotations

import ast
import io
import os
import re
import shutil
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import quote

import requests

from core.plugins import host, store
from core.plugins import manifest as M
from core.plugins_i18n import _t
from utils.logging_config import get_logger

logger = get_logger("plugins.installer")

MOST_FILES = 2000
MOST_BYTES = 40 * 1024 * 1024       # unpacked
MOST_ZIP = 20 * 1024 * 1024
KEPT_S = 15 * 60
DAY_S = 24 * 3600

_REPO = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?")
_SHORT = re.compile(r"([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})")
_FILE = re.compile(r"[A-Za-z0-9_+@()\[\]=,~ .-]{1,120}")
READY = Path(__file__).with_name("ready")
FROM_US = "soulsync:"               # the source of one that comes with SoulSync. github has no : in a name
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{n}" for n in range(1, 10)), *(f"lpt{n}" for n in range(1, 10))}


class InstallError(ValueError):
    """it can't be installed. the text says why"""


# ── reading a zip nobody here made ───────────────────────────────────────

def _path(name: str) -> Tuple[str, ...]:
    parts = tuple(p for p in name.replace("\\", "/").split("/") if p)
    fine = parts and not name.startswith(("/", "\\")) and all(
        _FILE.fullmatch(p) and not p.endswith((".", " ")) and p.split(".")[0].lower() not in _RESERVED for p in parts)
    if not fine:
        raise InstallError(_t("errors.install.badFileName",
                              f"The file has a name in it that can't be used here: {name[:80]!r}",
                              name=repr(name[:80])))
    return parts


def unpack(raw: bytes) -> Dict[str, bytes]:
    """{path: content}, without the folder github puts around everything"""
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise InstallError(_t("errors.install.notZip", "That isn't a zip file")) from None
    with archive:
        infos = [i for i in archive.infolist() if not i.is_dir()]
        if len(infos) > MOST_FILES:
            raise InstallError(_t("errors.install.tooManyFiles", f"There are more than {MOST_FILES} files in it",
                                  most=MOST_FILES))
        if any((i.external_attr >> 16) & 0o170000 == 0o120000 for i in infos):
            raise InstallError(_t("errors.install.hasLink", "There is a link in it, only files are taken"))
        named = [(i, _path(i.filename)) for i in infos]
        around = {p[0] for _, p in named}
        if len(around) == 1 and all(len(p) > 1 for _, p in named):
            named = [(i, p[1:]) for i, p in named]
        out: Dict[str, bytes] = {}
        taken: set = set()
        total = 0
        for info, parts in named:
            # the size a zip states is only what it states
            try:
                with archive.open(info) as f:
                    content = f.read(MOST_BYTES - total + 1)
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError):
                raise InstallError(_t("errors.install.fileUnreadable", f"{'/'.join(parts)} in it can't be read",
                                      path="/".join(parts))) from None
            total += len(content)
            if total > MOST_BYTES:
                raise InstallError(_t("errors.install.unpackedTooBig",
                                      f"Unpacked it's more than {MOST_BYTES // (1024 * 1024)} MB",
                                      mb=MOST_BYTES // (1024 * 1024)))
            path = "/".join(parts)
            # windows and macs don't tell A.py from a.py
            if path.lower() in taken:
                raise InstallError(_t("errors.install.fileTwice", f"{path} is in it twice", path=path))
            taken.add(path.lower())
            out[path] = content
    return out


def _has_what_it_says(files: Mapping[str, bytes], manifest: Mapping[str, Any]) -> None:
    """a typo shows now, not when somebody waits for it"""
    try:
        tree = ast.parse(files["main.py"])
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise InstallError(_t("errors.install.badPython",
                              f"main.py doesn't work with the Python of this server: {exc}", error=exc)) from None
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, (ast.If, ast.Try)):
            return              # it decides while it starts: found out then
    if "*" in names:
        return
    if "suggest" not in names and any(f.get("suggest") for a in manifest.get("actions", []) for f in a["form"]):
        raise InstallError(_t("errors.install.suggestMissing",
                              "a field in plugin.json says 'suggest', but main.py has no suggest()"))
    if manifest["test"] and "test" not in names:
        raise InstallError(_t("errors.install.testMissing",
                              "plugin.json says it has a 'test', but main.py has no test()"))
    for what in manifest["can"]:
        needs = [M.CAPABILITIES[what][0], *(["download"] if what == "downloads" else [])]
        for one in needs:
            if one not in names:
                raise InstallError(_t("errors.install.missingFunction",
                                      f"plugin.json says it can do '{what}', but main.py has no {one}()",
                                      what=what, one=one))


def checked(files: Mapping[str, bytes]) -> Dict[str, Any]:
    if "plugin.json" not in files:
        raise InstallError(_t("errors.install.noPluginJson",
                              "There is no plugin.json in it, so it isn't a plugin for SoulSync"))
    if "main.py" not in files:
        raise InstallError(_t("errors.install.noMainPy", "There is no main.py in it"))
    try:
        manifest = M.read_bytes(files["plugin.json"])
    except M.ManifestError as exc:
        raise InstallError(_t("errors.install.badManifest", f"Its plugin.json isn't right: {exc}", error=exc)) from None
    _has_what_it_says(files, manifest)
    return manifest


# ── the ones that come with it ───────────────────────────────────────────

def ready() -> List[Dict[str, Any]]:
    return [M.read_folder(one.parent) for one in sorted(READY.glob("*/plugin.json"))]


def _shipped(source: Any) -> Dict[str, bytes]:
    ident = str(source or "")[len(FROM_US):]
    if ident not in {m["id"] for m in ready()}:
        raise InstallError(_t("errors.install.notShipped", "That one doesn't come with SoulSync any more"))
    here = READY / ident
    return {str(f.relative_to(here)).replace("\\", "/"): f.read_bytes()
            for f in sorted(here.rglob("*")) if f.is_file() and "__pycache__" not in f.parts}


def as_new_as_us(db: Any) -> int:
    """after an update of SoulSync: the ones that come with it follow by themselves,
    unless one wants something nobody said yes to"""
    done = 0
    shipped = {m["id"]: m for m in ready()}
    for plugin in store.every(db):
        new = shipped.get(plugin["id"]) if str(plugin["source"] or "").startswith(FROM_US) else None
        if new is None or new["version"] == plugin["manifest"]["version"]:
            continue
        if set(store.may(new)) - set(store.may(plugin["manifest"])):
            store.found(db, plugin["id"], new["version"])
            continue
        put(db, new, _shipped(plugin["source"]), source=plugin["source"], ref=new["version"],
            allow=plugin["allowed"], on=plugin["is_on"])
        done += 1
    return done


# ── github ───────────────────────────────────────────────────────────────

def repo_of(text: Any) -> str:
    raw = str(text or "").strip()
    found = _REPO.fullmatch(raw) or _SHORT.fullmatch(raw)
    if not found or found[2] in (".", ".."):
        raise InstallError(_t("errors.install.badAddress",
                              "That isn't a GitHub address like github.com/name/plugin"))
    return f"{found[1]}/{found[2]}"


def _github(path: str) -> Any:
    try:
        r = requests.get(f"https://api.github.com/repos/{path}", timeout=(5, 15),
                         headers={"Accept": "application/vnd.github+json", "User-Agent": "SoulSync"})
    except requests.RequestException:
        raise InstallError(_t("errors.install.githubUnreachable", "GitHub can't be reached right now")) from None
    if r.status_code == 404:
        return None
    if r.status_code in (403, 429):
        raise InstallError(_t("errors.install.githubRateLimited",
                              "GitHub wants a break from this address. Try again in an hour"))
    if r.status_code != 200:
        raise InstallError(_t("errors.install.githubStatus", f"GitHub answered {r.status_code}",
                              status=r.status_code))
    try:
        return r.json()
    except ValueError:
        raise InstallError(_t("errors.install.githubUnreadable",
                              "GitHub answered something that can't be read")) from None


def newest(repo: str) -> str:
    """the newest release, or the newest commit when there are no releases"""
    release = _github(f"{repo}/releases/latest")
    if isinstance(release, dict) and release.get("tag_name"):
        return str(release["tag_name"])[:200]
    commits = _github(f"{repo}/commits?per_page=1")
    if not isinstance(commits, list) or not commits or not commits[0].get("sha"):
        raise InstallError(_t("errors.install.githubNoRepo",
                              "There is no such repository on GitHub, or it's private"))
    return str(commits[0]["sha"])


def _download(repo: str, ref: str) -> bytes:
    try:
        with requests.get(f"https://codeload.github.com/{repo}/zip/{quote(ref, safe='')}",
                          timeout=(5, 30), stream=True, headers={"User-Agent": "SoulSync"}) as r:
            if r.status_code != 200:
                raise InstallError(_t("errors.install.githubStatus", f"GitHub answered {r.status_code}",
                                      status=r.status_code))
            out = bytearray()
            for piece in r.iter_content(256 * 1024):
                out += piece
                if len(out) > MOST_ZIP:
                    raise InstallError(_t("errors.install.tooBig",
                                          f"It's more than {MOST_ZIP // (1024 * 1024)} MB",
                                          mb=MOST_ZIP // (1024 * 1024)))
    except requests.RequestException:
        raise InstallError(_t("errors.install.downloadBroke", "The download from GitHub broke off")) from None
    return bytes(out)


# ── look, then yes ───────────────────────────────────────────────────────

_SEEN: Dict[str, Dict[str, Any]] = {}
_LOCK = threading.Lock()            # one install at a time


def wants(manifest: Mapping[str, Any]) -> List[Dict[str, str]]:
    out = []
    for w in store.may(manifest):
        if w.startswith("can:"):
            words = _t("wants.can." + w[4:], M.CAPABILITIES[w[4:]][1])
        else:
            words = _t("wants.ask." + w[5:], M.ASKS[w[5:]])
        out.append({"what": w, "text": words})
    return out


def look(db: Any, *, source: Any = None, raw: Optional[bytes] = None) -> Dict[str, Any]:
    """what it is and what it wants, nothing installed yet"""
    repo = ref = None
    files: Dict[str, bytes] = {}
    if raw is None and str(source or "").startswith(FROM_US):
        repo, files = str(source), _shipped(source)
        ref = checked(files)["version"]
    elif raw is None:
        repo = repo_of(source)
        ref = newest(repo)
        raw = _download(repo, ref)
    elif len(raw) > MOST_ZIP:
        raise InstallError(_t("errors.install.tooBig", f"It's more than {MOST_ZIP // (1024 * 1024)} MB",
                              mb=MOST_ZIP // (1024 * 1024)))
    if raw is not None:
        files = unpack(raw)
    manifest = checked(files)
    now = time.time()
    for old in [k for k, v in list(_SEEN.items()) if now - v["at"] > KEPT_S]:
        _SEEN.pop(old, None)
    while len(_SEEN) >= 5:
        _SEEN.pop(min(_SEEN, key=lambda k: _SEEN[k]["at"]), None)
    key = uuid.uuid4().hex
    _SEEN[key] = {"at": now, "manifest": manifest, "files": files, "source": repo, "ref": ref}
    here = store.get(db, manifest["id"])
    return {"look": key, "manifest": manifest, "source": repo, "ref": ref, "files": len(files),
            "bytes": sum(len(f) for f in files.values()), "wants": wants(manifest),
            # an update: what it has, and what it asks for since
            "installed": here["manifest"]["version"] if here else None,
            "older": bool(here) and store.is_older(manifest["version"], here["manifest"]["version"]),
            # the same id from somewhere else is somebody else's plugin
            "other_source": bool(here) and (here["source"] or None) != repo,
            "allowed": here["allowed"] if here else [],
            "had": store.may(here["manifest"]) if here else []}


def comes_with_us(look_id: Any) -> bool:
    seen = _SEEN.get(str(look_id))
    return bool(seen) and str(seen["source"] or "").startswith(FROM_US)


def _write(files: Mapping[str, bytes], where: Path) -> None:
    for path, content in files.items():
        to = where.joinpath(*path.split("/"))
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(content)


def _gone(folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)


def install(db: Any, look_id: Any, allow: Iterable[str]) -> Dict[str, Any]:
    seen = _SEEN.get(str(look_id))
    if seen is None or time.time() - seen["at"] > KEPT_S:
        raise InstallError(_t("errors.install.lookExpired", "That was a while ago. Look at it again first"))
    before = store.get(db, seen["manifest"]["id"])
    out = put(db, seen["manifest"], seen["files"], source=seen["source"], ref=seen["ref"], allow=allow,
              on=before["is_on"] if before else True)
    _SEEN.pop(str(look_id), None)
    return out


def put(db: Any, manifest: Mapping[str, Any], files: Mapping[str, bytes], *, source: Optional[str], ref: Optional[str],
        allow: Iterable[str], on: bool) -> Dict[str, Any]:
    """its files in place of the old ones, or everything as it was"""
    ident, here = manifest["id"], store.folder(manifest["id"])
    new, old = store.root() / ".new" / ident, store.root() / ".old" / ident
    with _LOCK:
        try:
            _gone(new)
            _gone(old)
            _write(files, new)
            host.stop(ident)
            if here.exists():
                old.parent.mkdir(parents=True, exist_ok=True)
                os.replace(here, old)
            try:
                os.replace(new, here)
                out = store.keep(db, manifest, source=source, ref=ref, allowed=allow, on=on)
            except Exception:
                _gone(here)
                if old.exists():
                    os.replace(old, here)
                raise
        except OSError as exc:
            raise InstallError(_t("errors.install.filesNotWritten",
                                  f"Its files couldn't be written: {exc.strerror or exc}",
                                  error=exc.strerror or exc)) from None
        finally:
            _gone(new)
        _gone(old)
        host.stop(ident)            # one that started in between has the old files
    host.note(ident, f"version {manifest['version']} installed")
    logger.info("plugin %s %s installed from %s", ident, manifest["version"], source or "a file")
    return out


def delete(db: Any, ident: str) -> None:
    """its files, its settings and what it kept"""
    where, data = store.folder(ident), store.data_folder(ident)
    with _LOCK:
        store.forget(db, ident)
        host.stop(ident)
        _gone(where)
        _gone(data)
        host.forget_log(ident)


def mend() -> None:
    """an install that was cut off (a power cut): the old files are back in place"""
    for old in (store.root() / ".old").glob("*"):
        here = store.root() / old.name
        if here.exists():
            _gone(old)
        else:
            os.replace(old, here)
    _gone(store.root() / ".new")


def find_newer(db: Any, *, force: bool = False) -> int:
    """is there a newer one of what came from github? once a day each"""
    found = 0
    for plugin in store.every(db):
        if not plugin["source"] or plugin["source"].startswith(FROM_US) or (not force and time.time() - plugin["looked_at"] < DAY_S):
            continue
        try:
            ref = newest(plugin["source"])
        except InstallError as exc:
            logger.debug("plugin %s: %s", plugin["id"], exc)
            store.found(db, plugin["id"], plugin["newer"])      # tomorrow again
            continue
        newer = ref if ref != plugin["ref"] else None
        store.found(db, plugin["id"], newer)
        found += bool(newer)
    return found
