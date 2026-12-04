"""Interface translation endpoints.

Two consumers: the React app asks for the merged catalog of the profile's language,
and the settings card downloads/uploads a language pack. Resolution order and the
pack tiers live in core/i18n.py (docs/adr/0007); the shell is translated server-side
(docs/adr/0008), so it never calls these routes for its own strings.
"""

from __future__ import annotations

import json
from pathlib import Path

from flask import Blueprint, Response, jsonify, request

from core import i18n
from core.permissions import public, self_only
from core.profile_context import admin_only, get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.i18n")

bp = Blueprint("i18n", __name__)

config_manager = None
get_database = None


def configure(*, config_manager, get_database):
    globals()["config_manager"] = config_manager
    globals()["get_database"] = get_database


def _config_dir() -> Path:
    path = getattr(config_manager, "config_path", None)
    return Path(path).parent if path else None


def _profile_language(profile_id):
    """The language stored on the profile, or None when it has not chosen yet."""
    if not profile_id:
        return None
    try:
        db = get_database()
        row = db.get_profile(profile_id)
    except Exception as exc:                      # a broken profile must not break the page
        logger.debug("i18n: cannot read profile %s language: %s", profile_id, exc)
        return None
    if isinstance(row, dict):
        return row.get("language")
    return getattr(row, "language", None)


@bp.route("/api/i18n/catalog", methods=["GET"])
@public
def i18n_catalog():
    """Merged resources for one language; defaults to the caller's profile language."""
    profile_id = get_current_profile_id()
    requested = request.args.get("lang") or _profile_language(profile_id)
    lang = i18n.resolve_language(requested, _config_dir())
    payload = i18n.for_client(lang, profile_id, _config_dir())
    payload["profile_language"] = _profile_language(profile_id)
    return jsonify(payload)


@bp.route("/api/i18n/languages", methods=["GET"])
@public
def i18n_languages():
    """The codes (for compatibility) and what each one is: built in, a dropped
    pack, removable, and how much of the source it covers."""
    packs = i18n.pack_languages(_config_dir())
    return jsonify({"languages": sorted(packs), "packs": list(packs.values())})


@bp.route("/api/i18n/<lang>/download", methods=["GET"])
@public
def i18n_download(lang):
    """One file holding every namespace, so a translator edits one artifact."""
    profile_id = get_current_profile_id()
    resolved = i18n.resolve_language(lang, _config_dir())
    bundle = i18n.merged_for_export(resolved, profile_id, _config_dir())
    body = json.dumps(bundle, ensure_ascii=False, indent=2) + "\n"
    # Streamed, not written to disk: the old version left a .export-<lang>.json
    # behind on every GET, in a directory that is a mounted volume.
    return Response(
        body,
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="{resolved}.json"'},
    )


@bp.route("/api/i18n/upload", methods=["POST"])
@admin_only
def i18n_upload():
    """Store a language pack. Admin uploads are instance-wide.

    The body is either what the download route produces
    (``{"language": "de", "namespaces": {...}}``) or the flat map a translator
    writes by hand (``{"settings": {...}, "common": {...}}``); the language then
    comes from the ``language`` field or from the file name the browser sends.
    Any tag is accepted: a language the app has never seen is added by being
    uploaded, that is the point.
    """
    body = request.get_json(silent=True) or {}

    # The file name is what the person chose: renaming ru.json to de.json is how
    # a translation is retargeted, and the language field inside still says ru.
    name = (body.get("_filename") or "").strip()
    from_name = i18n.normalise_tag(name.rsplit("/", 1)[-1].rsplit(".", 1)[0].split("_")[0]) if name else None
    from_body = i18n.normalise_tag(body.get("language") or request.args.get("language"))
    lang = from_name or from_body
    if not lang:
        return jsonify({"success": False,
                        "error": "language tag is missing: name the file de.json or send a language field"}), 400

    known = set(i18n.namespaces())
    # the download shape names the domains; a hand-written file is the domains
    namespaces = body.get("namespaces")
    if not isinstance(namespaces, dict):
        namespaces = {k: v for k, v in body.items()
                      if isinstance(v, dict) and not k.startswith("_")}
    if not namespaces:
        return jsonify({"success": False, "error": "no translations in the file"}), 400

    unknown = sorted(set(namespaces) - known)
    if unknown:
        return jsonify({"success": False,
                        "error": f"unknown section: {', '.join(unknown)}. Expected: {', '.join(sorted(known))}"}), 400
    for ns, tree in namespaces.items():
        if not isinstance(tree, dict):
            return jsonify({"success": False, "error": f"section {ns} must be an object"}), 400

    # a second upload replaces the pack: a section the new file does not carry
    # must not linger from the old one
    replaced = i18n.clear_pack(lang, _config_dir())
    written = [str(i18n.write_namespace(lang, ns, tree, config_dir=_config_dir()))
               for ns, tree in namespaces.items()]

    i18n.invalidate()
    logger.info("i18n: stored pack %s (%d sections, replaced %d files)", lang, len(written), len(replaced))
    packs = i18n.pack_languages(_config_dir())
    return jsonify({"success": True, "language": lang, "namespaces": sorted(namespaces),
                    "files": written, "replaced": replaced,
                    "coverage": packs.get(lang, {}).get("coverage", 0)})


@bp.route("/api/i18n/<lang>", methods=["DELETE"])
@admin_only
def i18n_remove(lang):
    """Delete a language pack from config/i18n. Built-ins cannot be removed.

    The tag must name a pack that exists. `resolve_language` falls back to English
    for anything it does not know, and passing its answer on meant a typo in the
    URL (`DELETE /api/i18n/xx`) removed the English pack instead.
    """
    tag = i18n.normalise_tag(lang)
    by_lower = {name.lower(): name for name in i18n.available_languages(_config_dir())}
    resolved = by_lower.get(tag.lower()) if tag else None
    if not resolved:
        return jsonify({"success": False, "error": "no such pack"}), 404
    result = i18n.remove_language(resolved, _config_dir())
    if not result.get("removed"):
        reason = result.get("reason")
        if reason == "builtin":
            return jsonify({"success": False, "error": "builtin language"}), 400
        return jsonify({"success": False, "error": "no such pack"}), 404
    i18n.invalidate()
    moved = 0 if resolved in i18n.available_languages(_config_dir()) else _drop_profiles_on(resolved)
    logger.info("i18n: removed pack %s (%d files, %d profiles moved)", resolved,
                len(result.get("files", [])), moved)
    return jsonify({"success": True, "language": resolved, "files": result.get("files", []),
                    "profilesMoved": moved})


def _drop_profiles_on(lang: str) -> int:
    """A profile left pointing at a language that no longer exists reads English.

    That is not a state anyone chose, so removing a pack moves those profiles to
    the source language instead of leaving them on a tag with no catalog.
    """
    try:
        db = get_database()
        rows = db.get_all_profiles() if hasattr(db, "get_all_profiles") else []
    except Exception as exc:
        logger.debug("i18n: cannot list profiles after removing %s: %s", lang, exc)
        return 0
    moved = 0
    for row in rows or []:
        row_lang = row.get("language") if isinstance(row, dict) else getattr(row, "language", None)
        if row_lang != lang:
            continue
        pid = row.get("id") if isinstance(row, dict) else getattr(row, "id", None)
        try:
            if pid and db.update_profile(pid, language=i18n.SOURCE_LANGUAGE):
                moved += 1
        except Exception as exc:
            logger.debug("i18n: cannot move profile %s off %s: %s", pid, lang, exc)
    return moved


@bp.route("/api/i18n/reset", methods=["POST"])
@admin_only
def i18n_reset():
    """Remove every uploaded pack, so the app speaks what it ships with.

    Built-in translated text is not in config/i18n at all, so this cannot touch
    it: after the call the interface is back to English plus whatever the app
    itself carries.
    """
    body = request.get_json(silent=True) or {}
    only = i18n.normalise_tag(body.get("language")) if body.get("language") else None
    config_dir = _config_dir()
    removed = []
    root = i18n.instance_root(config_dir)
    if root.is_dir():
        for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
            if only and folder.name != only:
                continue
            result = i18n.remove_language(folder.name, config_dir)
            if result.get("removed"):
                removed.append(folder.name)
    i18n.invalidate()
    still = set(i18n.available_languages(config_dir))
    moved = sum(_drop_profiles_on(lang) for lang in removed if lang not in still)
    logger.info("i18n: reset packs (%s, %d profiles moved)", ", ".join(removed) or "none", moved)
    return jsonify({"success": True, "removed": removed,
                    "languages": i18n.available_languages(config_dir)})


@bp.route("/api/i18n/preference", methods=["POST"])
@self_only
def i18n_preference():
    """Persist the profile's language (docs/adr/0006)."""
    profile_id = get_current_profile_id()
    if not profile_id:
        return jsonify({"success": False, "error": "no profile"}), 401
    body = request.get_json(silent=True) or {}
    lang = i18n.resolve_language(body.get("language"), _config_dir())
    db = get_database()
    if not db.update_profile(profile_id, language=lang):
        return jsonify({"success": False, "error": "not stored"}), 500
    return jsonify({"success": True, "language": lang})
