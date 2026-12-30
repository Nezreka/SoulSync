"""The words Settings > System prints about the database, its backups,
maintenance, repair, companions, quarantine and the Settings/API-key routes:
read in the language of the current request.

Same shape as ``core/tasks_i18n.py``: ids, keys, file names, SQL, status
codes and every value the page branches on stay as they are and only the
words a person reads go through the catalog.

* No request context (a worker, a script, a test): the English fallback.
* A key the catalog does not carry: the fallback unchanged.
* English sentences raised in core modules (db_integrity, db_repair,
  backup_companions, backup_jobs) are relabelled here at the API boundary,
  so the English output stays byte for byte as it was.
"""

from __future__ import annotations

import re
from typing import Any, Dict

from core.i18n import request_language
from core.settings_i18n import text

DATABASE_PREFIX = 'settings.server.database.'
CACHE_PREFIX = 'settings.server.cache.'
SETTINGS_PREFIX = 'settings.server.settings.'


def db_text(key: str, fallback: str, **params: Any) -> str:
    """``database`` words: Maintenance, Backups, companions, repair, quarantine."""
    return text(DATABASE_PREFIX + key, fallback, **params)


def cache_text(key: str, fallback: str, **params: Any) -> str:
    """``cache`` words (the image cache routes)."""
    return text(CACHE_PREFIX + key, fallback, **params)


def settings_text(key: str, fallback: str, **params: Any) -> str:
    """``settings`` words: settings saves, API keys, log level."""
    return text(SETTINGS_PREFIX + key, fallback, **params)


def plural_form(count: int) -> str:
    """The catalog form for a count in the current request language.

    Russian follows CLDR (one/few/many); anything else gets one/other.
    """
    lang = request_language()
    if str(lang).split('-')[0].lower() in ('ru', 'uk', 'be'):
        mod10, mod100 = count % 10, count % 100
        if mod10 == 1 and mod100 != 11:
            return 'one'
        if 2 <= mod10 <= 4 and not 12 <= mod100 <= 14:
            return 'few'
        return 'many'
    return 'one' if count == 1 else 'other'


# ── companions: labels and about lines ────────────────────────────────────

_COMPANION_KEYS = {
    'player': 'player',
    'audiobooks': 'audiobooks',
    'games': 'games',
}


def companion_label(name: str, fallback: str) -> str:
    leaf = _COMPANION_KEYS.get(name)
    if not leaf:
        return fallback
    return db_text(f'companions.{leaf}.label', fallback)


def companion_about(name: str, fallback: str) -> str:
    leaf = _COMPANION_KEYS.get(name)
    if not leaf:
        return fallback
    return db_text(f'companions.{leaf}.about', fallback)


# ── backups: messages raised in core.db_integrity / core.backup_jobs ──────

_BACKUP_FIXED: Dict[str, str] = {
    "Give the folder's full path.": 'errors.folderFullPath',
    "That folder doesn't exist (in Docker, mount it into the container first).": 'errors.folderMissing',
    "SoulSync can't write to that folder.": 'errors.folderNotWritable',
    'A backup or restore is running.': 'errors.backupBusyShort',
    'Backup failed. See the server log.': 'errors.backupFailed',
}

_BACKUP_NO_SPACE = re.compile(
    r'^Not enough free space: this needs about (?P<need>[\d.]+) GB '
    r'and the drive has (?P<free>[\d.]+) GB free\.$'
)
_BACKUP_FOLDER_UNUSABLE = re.compile(
    r"^The backup folder (?P<folder>.+) can't be used: (?P<problem>.+)$"
)


def localize_backup_error(message: Any) -> Any:
    """The translated backup error for a known English sentence; anything else
    as it came."""
    if not isinstance(message, str) or not message:
        return message
    leaf = _BACKUP_FIXED.get(message)
    if leaf:
        return db_text(leaf, message)
    m = _BACKUP_NO_SPACE.match(message)
    if m:
        return db_text('errors.notEnoughSpace', message,
                       need=m.group('need'), free=m.group('free'))
    m = _BACKUP_FOLDER_UNUSABLE.match(message)
    if m:
        problem = localize_backup_error(m.group('problem'))
        return db_text('errors.backupFolderUnusable', message,
                       folder=m.group('folder'), problem=problem)
    return message


def localize_backup_job(job: Any) -> Any:
    """A backup job (or start response) with its human error translated."""
    if not isinstance(job, dict):
        return job
    out = dict(job)
    if isinstance(out.get('error'), str):
        out['error'] = localize_backup_error(out['error'])
    result = out.get('result')
    if isinstance(result, dict) and isinstance(result.get('error'), str):
        out['result'] = {**result, 'error': localize_backup_error(result['error'])}
    return out


# ── repair: sentences raised in core.db_repair ────────────────────────────

_REPAIR_FIXED: Dict[str, str] = {
    'Copied every row into a new database and rebuilt its indexes.': 'repair.methods.copy',
    'Read every row that could still be read into a new database.': 'repair.methods.recover',
}

_REPAIR_NO_CLI = re.compile(
    r"^(?P<count>\d+) (?:table|tables) couldn't be read, and the sqlite3 tool "
    r"that can read around the damage isn't installed here\.$"
)
_REPAIR_NO_HEALTHY = re.compile(
    r"^(?P<count>\d+) (?:table|tables) couldn't be read, and reading around "
    r"the damage didn't give a healthy file either\.$"
)
_REPAIR_MISSING = re.compile(
    r"^The rebuilt file was missing (?P<count>\d+) tables, so it wasn't used\.$"
)


def localize_repair_detail(detail: Any) -> Any:
    """The translated repair detail for a known English sentence; anything
    else as it came."""
    if not isinstance(detail, str) or not detail:
        return detail
    leaf = _REPAIR_FIXED.get(detail)
    if leaf:
        return db_text(leaf, detail)
    m = _REPAIR_NO_CLI.match(detail)
    if m:
        count = int(m.group('count'))
        return db_text(f'repair.errors.tablesUnreadableNoCli_{plural_form(count)}',
                       detail, count=count)
    m = _REPAIR_NO_HEALTHY.match(detail)
    if m:
        count = int(m.group('count'))
        return db_text(f'repair.errors.tablesUnreadableNoHealthy_{plural_form(count)}',
                       detail, count=count)
    m = _REPAIR_MISSING.match(detail)
    if m:
        count = int(m.group('count'))
        return db_text(f'repair.errors.missingTables_{plural_form(count)}',
                       detail, count=count)
    return detail


# ── companions: restore errors raised in core.backup_companions ───────────

_COMPANION_ERROR_FIXED: Dict[str, str] = {
    'No such database.': 'companions.errors.noSuchDatabase',
    'No such backup.': 'companions.errors.noSuchBackup',
    'That backup failed its integrity check, so it was not restored. Nothing was changed.':
        'companions.errors.corrupt',
    'That backup is from a newer SoulSync. Update SoulSync first, then restore it. '
    'Nothing was changed.': 'companions.errors.newerSchema',
    'Another backup or restore is running. Try again when it finishes.':
        'companions.errors.busy',
}

_COMPANION_NO_SPACE = re.compile(
    r'^(?P<reason>Not enough free space:.*?) Nothing was changed\.$'
)
_COMPANION_SAFETY = re.compile(
    r'^Could not keep a copy of the current database first, so nothing was '
    r'restored\. \((?P<error>.*)\)$'
)


def localize_companion_error(message: Any) -> Any:
    """The translated companion restore error for a known English sentence;
    anything else as it came."""
    if not isinstance(message, str) or not message:
        return message
    m = _COMPANION_NO_SPACE.match(message)
    if m:
        reason = localize_backup_error(m.group('reason'))
        return db_text('companions.errors.noSpace', message, reason=reason)
    m = _COMPANION_SAFETY.match(message)
    if m:
        return db_text('companions.errors.safetyCopyFailed', message,
                       error=m.group('error'))
    leaf = _COMPANION_ERROR_FIXED.get(message)
    if leaf:
        return db_text(leaf, message)
    return message


# ── quarantine: approve errors raised in core.imports.quarantine ──────────

_QUARANTINE_APPROVE_FIXED: Dict[str, str] = {
    'Quarantined file or metadata sidecar not found (it may have already been '
    'processed or deleted).': 'quarantine.errors.sidecarMissing',
    "Cannot one-click approve — entry has thin sidecar (no embedded context). "
    "Use 'Recover to Staging' instead.": 'quarantine.errors.thinSidecar',
}

_QUARANTINE_SIDECAR_READ = re.compile(
    r'^Could not read quarantine metadata sidecar: (?P<error>.*)$'
)
_QUARANTINE_RESTORE_FAILED = re.compile(
    r'^Could not restore quarantined file to (?P<path>.*) \((?P<detail>.*)\)\.$'
)


def localize_approve_error(message: Any) -> Any:
    """The translated approve error for a known English sentence; anything
    else as it came."""
    if not isinstance(message, str) or not message:
        return message
    leaf = _QUARANTINE_APPROVE_FIXED.get(message)
    if leaf:
        return db_text(leaf, message)
    m = _QUARANTINE_SIDECAR_READ.match(message)
    if m:
        return db_text('quarantine.errors.sidecarReadFailed', message,
                       error=m.group('error'))
    m = _QUARANTINE_RESTORE_FAILED.match(message)
    if m:
        return db_text('quarantine.errors.restoreFileFailed', message,
                       path=m.group('path'), detail=m.group('detail'))
    return message


__all__ = [
    'DATABASE_PREFIX', 'CACHE_PREFIX', 'SETTINGS_PREFIX',
    'db_text', 'cache_text', 'settings_text', 'plural_form',
    'companion_label', 'companion_about',
    'localize_backup_error', 'localize_backup_job',
    'localize_repair_detail', 'localize_companion_error',
    'localize_approve_error',
]
