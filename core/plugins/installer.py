"""2-step GitHub URL / zipball plugin installer with strict archive hygiene,
capability diffing, and atomic folder swap."""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.plugins import store
from core.plugins.manifest import ManifestError, PluginManifest, validate_manifest

MAX_ARCHIVE_FILES = 500
MAX_UNCOMPRESSED_BYTES = 20 * 1024 * 1024  # 20 MB


class InstallError(ValueError):
    """Raised when a plugin archive fails safety or manifest checks."""


def _normalize_zip_members(zf: zipfile.ZipFile) -> Tuple[List[Tuple[zipfile.ZipInfo, str]], int]:
    """Validate every member of a zip archive for count, uncompressed size,
    symlinks, and path traversal, stripping an optional single GitHub top-level
    wrapper directory."""
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) == 0:
        raise InstallError("Plugin archive is empty")
    if len(infos) > MAX_ARCHIVE_FILES:
        raise InstallError(f"Plugin archive exceeds {MAX_ARCHIVE_FILES} files ({len(infos)})")

    total_bytes = 0
    raw_names: List[Tuple[zipfile.ZipInfo, List[str]]] = []
    for info in infos:
        # Reject symlinks (UNIX mode 0120000)
        mode = info.external_attr >> 16
        if (mode & 0o170000) == 0o120000:
            raise InstallError(f"Archive contains forbidden symlink: {info.filename}")
        norm = info.filename.replace("\\", "/")
        if norm.startswith("/") or ":" in norm.split("/")[0]:
            raise InstallError(f"Archive contains absolute path: {info.filename}")
        parts = [p for p in norm.split("/") if p]
        if not parts or any(p in (".", "..") for p in parts):
            raise InstallError(f"Archive contains path traversal: {info.filename}")
        total_bytes += int(info.file_size)
        if total_bytes > MAX_UNCOMPRESSED_BYTES:
            raise InstallError(f"Plugin archive exceeds 20 MB uncompressed limit ({total_bytes} bytes)")
        raw_names.append((info, parts))

    # Strip common GitHub zipball top-level folder if plugin.json is nested one level down
    first_segments = {parts[0] for _, parts in raw_names}
    has_root_manifest = any(parts == ["plugin.json"] for _, parts in raw_names)
    strip_prefix = len(first_segments) == 1 and not has_root_manifest and all(len(p) >= 2 for _, p in raw_names)

    members: List[Tuple[zipfile.ZipInfo, str]] = []
    for info, parts in raw_names:
        rel_parts = parts[1:] if strip_prefix else parts
        rel = "/".join(rel_parts)
        members.append((info, rel))
    return members, total_bytes


def inspect_archive(
    zip_bytes: bytes,
    *,
    db: Any = None,
    host_features: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Step 1 of 2-step install: inspect archive safety, validate manifest,
    and compute capability diff against any currently installed version."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise InstallError("Invalid ZIP archive") from exc

    with zf:
        members, total_bytes = _normalize_zip_members(zf)
        by_rel = {rel: info for info, rel in members}
        if "plugin.json" not in by_rel:
            raise InstallError("Archive missing plugin.json")
        try:
            manifest_raw = json.loads(zf.read(by_rel["plugin.json"]).decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise InstallError(f"Unreadable plugin.json: {exc}") from exc
        try:
            manifest = validate_manifest(manifest_raw, host_features=host_features)
        except ManifestError as exc:
            raise InstallError(str(exc)) from exc
        if manifest.entry not in by_rel:
            raise InstallError(f"Manifest entry {manifest.entry!r} not found in archive")

    existing = store.get_plugin(db, manifest.id) if db is not None else None
    old_caps = set((existing or {}).get("manifest", {}).get("capabilities") or ())
    new_caps = set(manifest.capabilities)
    return {
        "manifest": manifest.to_dict(),
        "file_count": len(members),
        "uncompressed_bytes": total_bytes,
        "already_installed": existing is not None,
        "installed_version": existing["version"] if existing else None,
        "capability_diff": {
            "added": sorted(new_caps - old_caps),
            "removed": sorted(old_caps - new_caps),
            "unchanged": sorted(new_caps & old_caps),
        },
    }


def install_from_archive(
    db: Any,
    plugins_root: Path | str,
    zip_bytes: bytes,
    *,
    source_url: Optional[str] = None,
    host_features: Optional[Iterable[str]] = None,
    enable: bool = False,
) -> Dict[str, Any]:
    """Step 2 of 2-step install: extract into staging directory and perform an
    atomic folder swap into ``<plugins_root>/<plugin_id>``."""
    info_summary = inspect_archive(zip_bytes, db=db, host_features=host_features)
    manifest = validate_manifest(info_summary["manifest"], host_features=host_features)

    root = Path(plugins_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    target_dir = (root / manifest.id).resolve()
    if target_dir.parent != root:
        raise InstallError("Invalid plugin install target")

    staging_dir = Path(tempfile.mkdtemp(prefix=f".staging_{manifest.id}_", dir=str(root)))
    backup_dir: Optional[Path] = None
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            members, _ = _normalize_zip_members(zf)
            for zinfo, rel in members:
                dest = (staging_dir / rel).resolve()
                if staging_dir not in dest.parents:
                    raise InstallError(f"Unsafe extraction path: {rel}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(zinfo, "r") as src_fh, dest.open("wb") as out_fh:
                    shutil.copyfileobj(src_fh, out_fh)

        if target_dir.exists():
            backup_dir = root / f".backup_{manifest.id}_{os.getpid()}"
            if backup_dir.exists():
                shutil.rmtree(backup_dir)
            os.replace(str(target_dir), str(backup_dir))
        os.replace(str(staging_dir), str(target_dir))
        if backup_dir and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        if backup_dir and backup_dir.exists() and not target_dir.exists():
            os.replace(str(backup_dir), str(target_dir))
        raise

    record = store.register_plugin(
        db,
        manifest,
        str(target_dir),
        source_url=source_url,
        enabled=enable,
    )
    return {
        "plugin": record,
        "capability_diff": info_summary["capability_diff"],
    }


def github_zipball_url(repo_url: str, ref: str = "HEAD") -> str:
    """Convert a GitHub repository URL into its API zipball URL."""
    cleaned = repo_url.strip().rstrip("/")
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    prefix = "https://github.com/"
    if not cleaned.startswith(prefix):
        raise InstallError("Only https://github.com/<owner>/<repo> URLs are supported")
    parts = [p for p in cleaned[len(prefix):].split("/") if p]
    if len(parts) < 2:
        raise InstallError("GitHub URL must include owner and repository name")
    owner, repo = parts[0], parts[1]
    return f"https://api.github.com/repos/{owner}/{repo}/zipball/{ref}"


def fetch_github_zipball(repo_url: str, *, ref: str = "HEAD", http_get: Any = None, timeout: float = 20.0) -> bytes:
    """Download a GitHub repository zipball with a strict 20 MB cap."""
    import requests

    url = github_zipball_url(repo_url, ref=ref)
    getter = http_get or requests.get
    resp = getter(url, stream=True, timeout=timeout, headers={"Accept": "application/vnd.github+json"})
    if getattr(resp, "status_code", 0) != 200:
        raise InstallError(f"GitHub zipball fetch failed with HTTP {getattr(resp, 'status_code', 'unknown')}")
    chunks: List[bytes] = []
    total = 0
    if hasattr(resp, "iter_content"):
        for chunk in resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_UNCOMPRESSED_BYTES:
                raise InstallError("Downloaded plugin zipball exceeds 20 MB limit")
            chunks.append(chunk)
        return b"".join(chunks)
    raw = bytes(resp.content)
    if len(raw) > MAX_UNCOMPRESSED_BYTES:
        raise InstallError("Downloaded plugin zipball exceeds 20 MB limit")
    return raw


def check_for_update(
    db: Any,
    plugin_id: str,
    *,
    http_get: Any = None,
    host_features: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Check a plugin's GitHub ``source_url`` for a newer version & capability diff."""
    rec = store.get_plugin(db, plugin_id)
    if not rec:
        raise InstallError(f"Plugin {plugin_id!r} not found")
    source_url = rec.get("source_url")
    if not source_url:
        return {"plugin_id": plugin_id, "update_available": False, "reason": "no_source_url"}
    zip_bytes = fetch_github_zipball(source_url, http_get=http_get)
    report = inspect_archive(zip_bytes, db=db, host_features=host_features)
    remote_version = report["manifest"]["version"]
    return {
        "plugin_id": plugin_id,
        "installed_version": rec["version"],
        "remote_version": remote_version,
        "update_available": remote_version != rec["version"],
        "capability_diff": report["capability_diff"],
    }
