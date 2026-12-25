"""Update yt-dlp from inside SoulSync, and be honest about what that does.

YouTube changes how it serves video faster than any release schedule, so a yt-dlp
that is a few weeks old starts answering ``HTTP Error 403: Forbidden`` on videos
that worked yesterday. The live install proved the cost: 22 videos hit that error
across many channels, and one had already burned all three retry attempts and been
skipped permanently — for a cause a package update fixes.

Three things this module refuses to paper over:

**The update does not take effect until a restart.** ``yt_dlp`` is already imported;
replacing the files on disk does not replace the loaded module, and reloading a
package that size is not reliable. A button that quietly implies otherwise is worse
than no button — the user updates, retries, gets the same 403, and stops trusting
it. :func:`interpret_result` therefore always carries ``restart_required``.

**Nightly is the default, deliberately.** Stable lags precisely on the extractor
fixes this exists to deliver. Stable remains selectable for anyone who wants it.

**Failure is reported as what it was.** A read-only site-packages, a distro-managed
Python, a container, or the wrong user all fail differently and need different
fixes; collapsing them into "update failed" sends people hunting the wrong thing.

**Keeping itself current (off by default) never touches what is running.** Once a
day :func:`stage_update` puts a newer build into a folder beside the overlay, and
the next start puts that folder in the overlay's place before anything imports
yt-dlp (:func:`swap_in_staged`). A build that doesn't import goes away again and
the one before it is used.

The core here is pure — the subprocess and the network are injected — because the
one thing worse than not updating is a settings button that hangs the server.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import sysconfig
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("ytdlp_update")

STABLE = "stable"
NIGHTLY = "nightly"
DEFAULT_CHANNEL = NIGHTLY

PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"
_TIMEOUT = 300          # pip over a slow link; still bounded
_IMPORT_TIMEOUT = 60    # one import, at a start with a new build waiting
_DAY = 24 * 3600

#: one install at a time: the button and the daily check share the folders
_installing = threading.Lock()


def overlay_dir() -> Path:
    """Dedicated writable package folder persisted beside SoulSync's data so
    in-app yt-dlp updates work in Docker even when /opt/venv is owned by root."""
    explicit = os.environ.get("SOULSYNC_PY_PACKAGES", "").strip()
    if explicit:
        return Path(explicit)
    db_path = os.environ.get("DATABASE_PATH", "").strip()
    if db_path:
        return Path(db_path).resolve().parent / "py_packages"
    return Path("data").resolve() / "py_packages"


def activate_overlay_dir(target: Optional[Path] = None) -> Optional[str]:
    """Prepend the persisted writable package folder to sys.path so updated
    yt-dlp packages win over the container image's read-only /opt/venv."""
    d = Path(target) if target is not None else overlay_dir()
    if not d.is_dir():
        return None
    s = str(d)
    # an image update can bring a newer yt-dlp than the one put here months
    # ago, which then won over it for good
    mine = _version_in(d)
    if mine and s not in sys.path and _newer(version_on_disk(), mine):
        return None
    if s not in sys.path:
        sys.path.insert(0, s)
    return s


def _version_in(folder: Path) -> Optional[str]:
    """the yt-dlp installed in one folder, by its metadata"""
    from importlib.metadata import distributions   # noqa: PLC0415
    return next((d.version for d in distributions(name="yt-dlp", path=[str(folder)])), None)


def _beside_overlay(suffix: str) -> Path:
    d = overlay_dir()
    return d.with_name(d.name + suffix)


def staging_dir() -> Path:
    """A newer build that waits for the next start. Beside the overlay, so
    taking its place is a rename."""
    return _beside_overlay(".next")


def staged_version() -> Optional[str]:
    """The build that is ready for the next start, or None."""
    d = staging_dir()
    return _version_in(d) if d.is_dir() else None


def _env_is_writable() -> bool:
    """True when the active Python's site-packages directory is writable."""
    try:
        purelib = sysconfig.get_path("purelib")
        return bool(purelib) and os.access(purelib, os.W_OK)
    except Exception:  # noqa: BLE001
        return False


def normalize_channel(channel: Any) -> str:
    """Anything unrecognised becomes the default rather than an error — a bad
    stored setting must not make the button unusable."""
    return STABLE if str(channel or "").strip().lower() == STABLE else NIGHTLY


def pip_command(channel: Any, python: str, *, target_dir: Optional[str] = None) -> List[str]:
    """The exact install command. ``[default]`` matches what yt-dlp documents, and
    ``--pre`` is the only thing that separates nightly from stable on PyPI."""
    cmd = [str(python), "-m", "pip", "install", "-U"]
    if target_dir:
        cmd.extend(["--target", str(target_dir)])
    if normalize_channel(channel) == NIGHTLY:
        cmd.append("--pre")
    cmd.append("yt-dlp[default]")
    return cmd


def uv_command(channel: Any, python: str, *, target_dir: Optional[str] = None,
               uv: Optional[str] = None) -> Optional[List[str]]:
    """the same install through uv, for an environment uv built (``uv venv``
    adds no pip: the proxmox community script, #2452). None when uv isn't on
    PATH."""
    uv = uv or shutil.which("uv")
    if not uv:
        return None
    cmd = [str(uv), "pip", "install", "-U", "--python", str(python)]
    if target_dir:
        cmd.extend(["--target", str(target_dir)])
    if normalize_channel(channel) == NIGHTLY:
        cmd.extend(["--prerelease", "allow"])
    cmd.append("yt-dlp[default]")
    return cmd


def _no_pip(out: Any, err: Any) -> bool:
    return "no module named pip" in ("%s\n%s" % (out or "", err or "")).lower()


# uv's "nothing changed" line: "Checked 3 packages" (older uv: "Audited")
_UV_NOTHING_NEW = re.compile(r"^\s*(checked|audited) \d+ packages?\b", re.M)


def _version_key(v: Any) -> tuple:
    """yt-dlp versions are date-based ('2026.06.09', nightly '2026.8.11.232712'),
    so a plain string compare gets 2026.6.9 vs 2026.06.09 wrong."""
    out = []
    for part in str(v or "").split("."):
        digits = "".join(c for c in part if c.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


def parse_pypi(payload: Any, channel: Any = DEFAULT_CHANNEL) -> Optional[str]:
    """Newest version on the chosen channel, or None.

    Stable is whatever PyPI calls the current release. Nightly is the highest
    version present at all — yt-dlp publishes nightlies as pre-releases of the same
    package, which is why ``--pre`` installs them and why they never appear as
    ``info.version``."""
    try:
        data = json.loads(payload) if isinstance(payload, (str, bytes)) else payload
        if not isinstance(data, dict):
            return None
        stable = ((data.get("info") or {}).get("version")) or None
        if normalize_channel(channel) == STABLE:
            return stable
        everything = list((data.get("releases") or {}).keys())
        if not everything:
            return stable
        newest = max(everything, key=_version_key)
        # A nightly older than stable means no nightly has been cut since; say stable.
        if stable and _version_key(stable) >= _version_key(newest):
            return stable
        return newest
    except (ValueError, TypeError, AttributeError):
        return None


def installed_version(importer: Optional[Callable] = None) -> Optional[str]:
    """The version currently LOADED in this process — which is the one actually
    doing the downloading, and the only one whose staleness matters."""
    try:
        if importer is not None:
            mod = importer()
        else:
            import yt_dlp as mod   # noqa: PLC0415
        return str(getattr(getattr(mod, "version", None), "__version__", "") or "") or None
    except Exception:   # noqa: BLE001 - not installed / broken install
        return None


def version_on_disk(reader: Optional[Callable] = None) -> Optional[str]:
    """The version pip has actually INSTALLED, read from its metadata rather
    than from the imported module.

    These two disagree for the whole window between updating and restarting,
    and that gap is where the confusion lives: the panel reads the loaded module
    and says "you are behind" while the button asks pip, gets "already
    satisfied", and says "already on the newest build". Both are telling the
    truth about different things. Reading each separately is what lets the panel
    say the useful thing instead — update done, restart pending.
    """
    try:
        if reader is not None:
            return str(reader("yt-dlp") or "") or None
        from importlib.metadata import version as _v   # noqa: PLC0415
        return str(_v("yt-dlp") or "") or None
    except Exception:   # noqa: BLE001 - not installed / no metadata
        return None


def _newer(candidate: Any, baseline: Any) -> bool:
    """Is ``candidate`` a later yt-dlp than ``baseline``?

    Padded to equal length before comparing, because the same build is spelled
    two ways: ``yt_dlp.version.__version__`` is '2026.08.30.232658' while pip's
    metadata for that identical wheel is '2026.8.30.232658.dev0'. Comparing the
    raw tuples makes the second look newer than the first forever, which would
    have parked a permanent "restart to finish" on every nightly install.
    """
    a, b = _version_key(candidate), _version_key(baseline)
    width = max(len(a), len(b))
    a += (0,) * (width - len(a))
    b += (0,) * (width - len(b))
    return a > b


def restart_pending(loaded: Any, on_disk: Any) -> bool:
    """True when a newer yt-dlp is on disk than the one this process is using."""
    if not loaded or not on_disk:
        return False
    return _newer(on_disk, loaded)


def is_behind(installed: Any, latest: Any) -> bool:
    if not installed or not latest:
        return False
    # Same padding problem: PyPI lists the nightly as '...dev0' and the loaded
    # module reports it without, so a fully up-to-date nightly read as behind.
    return _newer(latest, installed)


def interpret_result(returncode: Any, stdout: Any = "", stderr: Any = "",
                     *, installed_before: Any = None) -> Dict[str, Any]:
    """Turn pip's exit into something a person can act on.

    Every failure below has a different fix, so each is named. The success case
    always states the restart requirement — the update is on disk, but the running
    process is still using the yt-dlp it imported at startup."""
    out = "%s\n%s" % (stdout or "", stderr or "")
    low = out.lower()
    try:
        code = int(returncode)
    except (TypeError, ValueError):
        code = 1

    if code == 0:
        nothing_new = ("already satisfied" in low
                       and "installed" not in low.split("already satisfied")[-1])
        if not nothing_new and "installed" not in low:
            nothing_new = bool(_UV_NOTHING_NEW.search(low))
        if nothing_new:
            return {"ok": True, "changed": False, "restart_required": False,
                    "message": "Already on the newest build — nothing to update.",
                    "detail": out.strip()}
        return {"ok": True, "changed": True, "restart_required": True,
                "message": "yt-dlp updated. Restart SoulSync for it to take effect — "
                           "the running process is still using the version it loaded at startup.",
                "detail": out.strip()}

    if "permission denied" in low or "access is denied" in low or "errno 13" in low:
        return {"ok": False, "restart_required": False,
                "message": "No permission to write to this Python environment. SoulSync would "
                           "need to run as the user that owns it, or you can update it yourself.",
                "detail": out.strip()}
    if "externally-managed-environment" in low or "externally managed" in low:
        return {"ok": False, "restart_required": False,
                "message": "This Python is managed by the operating system, so pip won't write "
                           "to it. Update yt-dlp through your package manager, or run SoulSync "
                           "in a virtualenv.",
                "detail": out.strip()}
    if "no module named pip" in low or "no such file" in low:
        return {"ok": False, "restart_required": False,
                "message": "pip isn't available to this Python and uv isn't installed, so "
                           "SoulSync can't install anything. Install uv (or add pip to the "
                           "environment), or update yt-dlp yourself there.",
                "detail": out.strip()}
    if ("could not find a version" in low or "no matching distribution" in low
            or "temporary failure in name resolution" in low or "network is unreachable" in low
            or "connection" in low and "error" in low):
        return {"ok": False, "restart_required": False,
                "message": "Couldn't reach PyPI to fetch yt-dlp. Check this machine's network "
                           "or proxy settings.",
                "detail": out.strip()}
    if "read-only file system" in low:
        return {"ok": False, "restart_required": False,
                "message": "The Python environment is on a read-only filesystem — likely a "
                           "container. Rebuild the image with a newer yt-dlp instead.",
                "detail": out.strip()}
    return {"ok": False, "restart_required": False,
            "message": "pip couldn't install yt-dlp (exit code %d). The output below says why."
                       % code,
            "detail": out.strip() or "pip produced no output."}


def _run(cmd: List[str], timeout: float) -> Tuple[int, str, str]:
    import subprocess
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def run_update(channel: Any = DEFAULT_CHANNEL, *, python: Optional[str] = None,
               runner: Optional[Callable] = None,
               target_dir: Optional[str] = None) -> Dict[str, Any]:
    """Install the newest yt-dlp on ``channel``. When the Python environment
    isn't writable (e.g. Docker /opt/venv owned by root), falls back cleanly to
    SoulSync's persisted writable ``overlay_dir()`` via ``pip --target``."""
    with _installing:
        res = _install(channel, python or sys.executable, runner or _run, target_dir)
    if res.get("ok") and target_dir is None:
        # what waited for the next start would go in over this one
        shutil.rmtree(staging_dir(), ignore_errors=True)
    return res


def _install(channel: Any, py: str, runner: Callable, target_dir: Optional[str]) -> Dict[str, Any]:
    before = installed_version()
    used_overlay = False
    chosen_target = target_dir
    # an overlay in use wins over the environment: the update goes there
    if chosen_target is None and (str(overlay_dir()) in sys.path or not _env_is_writable()):
        d = overlay_dir()
        try:
            d.mkdir(parents=True, exist_ok=True)
            chosen_target = str(d)
            used_overlay = True
        except OSError:
            chosen_target = None

    def install_cmd(target):
        return pip_command(channel, py, target_dir=target)

    cmd = install_cmd(chosen_target)
    try:
        code, out, err = runner(cmd, _TIMEOUT)
    except Exception as e:   # noqa: BLE001 - a timeout or a missing python must not 500
        return {"ok": False, "restart_required": False,
                "message": "Couldn't run pip: %s" % e, "detail": "", "channel":
                normalize_channel(channel)}

    # an environment uv built has no pip: the same install through uv, and
    # every retry below goes through uv too
    if code != 0 and _no_pip(out, err):
        uv = shutil.which("uv")
        if uv:
            def install_cmd(target):
                return uv_command(channel, py, target_dir=target, uv=uv)
            try:
                code, out, err = runner(install_cmd(chosen_target), _TIMEOUT)
            except Exception as exc:  # noqa: BLE001
                code, out, err = 1, "", "uv failed: %s" % exc

    # If the environment looked writable (or was mocked) but pip still hit a
    # permission / read-only / externally-managed error, retry into overlay_dir().
    combined_low = f"{out or ''}\n{err or ''}".lower()
    perm_failed = code != 0 and any(
        tok in combined_low
        for tok in ("permission denied", "errno 13", "externally-managed", "read-only file system")
    )
    if perm_failed and chosen_target is None:
        d = overlay_dir()
        try:
            d.mkdir(parents=True, exist_ok=True)
            chosen_target = str(d)
            used_overlay = True
            code, out, err = runner(install_cmd(chosen_target), _TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            err = f"{err}\noverlay fallback failed: {exc}".strip()

    if code == 0 and chosen_target and chosen_target != target_dir:
        activate_overlay_dir(Path(chosen_target))

    res = interpret_result(code, out, err, installed_before=before)
    if res.get("ok") and used_overlay and res.get("changed"):
        res["overlay_dir"] = chosen_target
    res["channel"] = normalize_channel(channel)
    res["previous_version"] = before
    return res


# ── keeping itself current ──────────────────────────────────────────────────

_IMPORT_CHECK = ("import os, sys; at = os.path.realpath(sys.argv[1]); sys.path.insert(0, at); import yt_dlp; "
                 "assert os.path.realpath(yt_dlp.__file__).startswith(at); yt_dlp.YoutubeDL({'quiet': True})")


def _imports(folder: Path, python: str, runner: Callable) -> bool:
    """Does the yt-dlp in ``folder`` start? Asked in a process of its own: a
    half imported package can't be taken back out of this one."""
    try:
        code, _out, err = runner([python, "-c", _IMPORT_CHECK, str(folder)], _IMPORT_TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - a timeout: not good enough either
        code, err = 1, exc
    if code != 0:
        logger.warning("the yt-dlp in %s doesn't start: %s", folder, str(err)[-400:])
    return code == 0


def _pypi() -> str:
    import requests   # noqa: PLC0415
    return requests.get(PYPI_URL, timeout=20).text


def stage_update(channel: Any = DEFAULT_CHANNEL, *, python: Optional[str] = None,
                 runner: Optional[Callable] = None, fetch: Optional[Callable] = None) -> Dict[str, Any]:
    """Get a newer build ready for the next start, when there is one. What is
    running and what the overlay holds stay as they are."""
    try:
        latest = parse_pypi((fetch or _pypi)(), channel)
    except Exception as exc:  # noqa: BLE001 - offline: tomorrow again
        return {"ok": False, "changed": False, "message": "Couldn't reach PyPI: %s" % exc}
    if not latest:
        return {"ok": False, "changed": False, "message": "PyPI named no version"}
    have = [v for v in (installed_version(), version_on_disk(), staged_version()) if v]
    if any(not _newer(latest, v) for v in have):
        return {"ok": True, "changed": False, "message": "Already on the newest build"}

    python, runner = python or sys.executable, runner or _run
    # built under another name: a folder called .next is always a whole one
    part = _beside_overlay(".part")
    with _installing:
        shutil.rmtree(part, ignore_errors=True)
        try:
            part.mkdir(parents=True)
            res = _install(channel, python, runner, str(part))
            if not res.get("ok"):
                return {**res, "changed": False}
            if not _imports(part, python, runner):
                return {"ok": False, "changed": False, "message": "yt-dlp %s doesn't start here" % latest}
            shutil.rmtree(staging_dir(), ignore_errors=True)
            part.rename(staging_dir())
        except OSError as exc:
            return {"ok": False, "changed": False, "message": "Couldn't keep yt-dlp %s: %s" % (latest, exc)}
        finally:
            shutil.rmtree(part, ignore_errors=True)
    return {"ok": True, "changed": True, "version": latest,
            "message": "yt-dlp %s is ready, it's used after the next restart" % latest}


def swap_in_staged(*, python: Optional[str] = None, runner: Optional[Callable] = None) -> Optional[str]:
    """At the start, before anything imports yt-dlp: the build that waited takes
    the overlay's place. The one before it is kept until the new one has started
    once, and comes back if it doesn't. Returns the version that went in."""
    overlay, ready, old = overlay_dir(), staging_dir(), _beside_overlay(".old")
    try:
        if old.is_dir() and not overlay.is_dir():
            old.rename(overlay)     # the last start ended between the two renames
        if old.is_dir():
            version = _version_in(overlay)      # ...or before it knew the new one starts
        else:
            version = staged_version()
            if not version:
                return None
            if overlay.is_dir():
                overlay.rename(old)
            ready.rename(overlay)
        if _imports(overlay, python or sys.executable, runner or _run):
            shutil.rmtree(old, ignore_errors=True)
            logger.info("yt-dlp %s is in use from this start on", version)
            return version
        shutil.rmtree(overlay, ignore_errors=True)
    except OSError as exc:
        logger.warning("the newer yt-dlp couldn't be put in place: %s", exc)
    try:
        if old.is_dir() and not overlay.is_dir():
            old.rename(overlay)
    except OSError as exc:      # the start goes on with the environment's own
        logger.warning("the yt-dlp from before couldn't be put back: %s", exc)
    return None


def daily_check(config_get: Callable, last: float, *, now: float, stage: Callable = stage_update) -> float:
    """One look at the clock: gets a newer build ready when the switch is on
    and the last check is a day old. Returns when it last checked."""
    if not config_get("youtube.ytdlp_auto_update", False) or now - last < _DAY:
        return last
    res = stage(config_get("youtube.ytdlp_channel", DEFAULT_CHANNEL))
    logger.info("daily yt-dlp check: %s", res.get("message"))
    return now


def start_daily_check(config_get: Callable) -> threading.Thread:
    def loop():
        last = 0.0
        while True:
            # looks every quarter of an hour, so the switch works without a restart
            time.sleep(900)
            try:
                last = daily_check(config_get, last, now=time.time())
            except Exception as exc:  # noqa: BLE001 - never ends the thread
                logger.warning("the daily yt-dlp check failed: %s", exc)
    thread = threading.Thread(target=loop, name="ytdlp-daily", daemon=True)
    thread.start()
    return thread


__all__ = ["STABLE", "NIGHTLY", "DEFAULT_CHANNEL", "PYPI_URL", "normalize_channel",
           "overlay_dir", "activate_overlay_dir", "staging_dir", "staged_version",
           "stage_update", "swap_in_staged", "daily_check", "start_daily_check",
           "pip_command", "uv_command", "parse_pypi", "installed_version", "is_behind",
           "interpret_result", "run_update"]
