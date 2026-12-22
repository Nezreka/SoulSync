"""Transmission RPC adapter.

Auth model: Transmission uses HTTP Basic auth + an
``X-Transmission-Session-Id`` header. The session ID rotates and is
returned on every 409 response — the adapter caches the latest value
and replays the original request transparently.

Reference: https://github.com/transmission/transmission/blob/main/docs/rpc-spec.md
"""

from __future__ import annotations

import base64
import threading
from typing import List, Optional, Tuple

import requests as http_requests

from core.settings import config_manager
from core.async_utils import run_control
from core.torrent_clients.base import AdoptedRef, TorrentStatus, normalize_client_url, tracker_host
from core.torrent_clients.status_board import (
    SharedClient, board_of, chunks, forget_torrent, shared_client)
from utils.logging_config import get_logger

logger = get_logger("torrent.transmission")


# Transmission RPC status codes. Defined as numeric constants in the
# RPC spec — converted to the adapter-uniform string set here.
_TRANSMISSION_STATUS = {
    0: "paused",
    1: "queued",        # queued to check files
    2: "queued",        # checking files
    3: "queued",        # queued to download
    4: "downloading",
    5: "seeding",       # queued to seed: downloaded, waiting for a seed slot (#2513)
    6: "seeding",
}


def _first_label(labels) -> Optional[str]:
    """transmission has labels, not one category. the first one is the
    category soulsync itself sets when it adds a torrent."""
    if isinstance(labels, list):
        for label in labels:
            if str(label or '').strip():
                return str(label).strip()
    return None


def _map_state(status_code: int, percent_done: float) -> str:
    base = _TRANSMISSION_STATUS.get(status_code, "error")
    # Transmission reports 'paused' (0) for both never-started and
    # fully-downloaded-but-not-seeding. Differentiate by progress.
    if status_code == 0 and percent_done >= 1.0:
        return "completed"
    return base


def normalize_transmission_url(raw: str) -> str:
    """Normalize a user-entered Transmission URL to its RPC endpoint.

    Transmission's RPC endpoint is always ``<base>/rpc`` (standard default:
    ``http://host:9091/transmission/rpc``). Users frequently enter:
      - Bare host/port: ``http://transmission:9091`` or ``transmission:9091``
      - Web UI URL copied from browser: ``http://transmission:9091/transmission/web/``
      - Base path: ``http://transmission:9091/transmission`` or ``.../transmission/``
      - Trailing slash on RPC: ``http://transmission:9091/transmission/rpc/``
    All of these normalize to the RPC endpoint ``.../transmission/rpc``.
    """
    url = normalize_client_url(raw)
    if not url:
        return ''
    url = url.rstrip('/')

    if url.endswith('/transmission/rpc') or url.endswith('/rpc'):
        return url

    # Web UI URL copied from browser (/transmission/web or /web)
    if url.endswith('/transmission/web'):
        return url[:-4] + '/rpc'
    if url.endswith('/web'):
        return url[:-4] + '/rpc'

    # Base path ending with /transmission
    if url.endswith('/transmission'):
        return f"{url}/rpc"

    # Bare host with no /transmission in path
    if '/transmission' not in url:
        return f"{url}/transmission/rpc"

    return f"{url}/rpc"


class TransmissionAdapter:
    """Transmission RPC adapter (transmission-rpc protocol v17+)."""

    DEFAULT_TIMEOUT = 15

    def __init__(self) -> None:
        self._session_id: Optional[str] = None
        self._session_id_lock = threading.Lock()
        self._load_config()

    def _load_config(self) -> None:
        self._url = normalize_transmission_url(config_manager.get('torrent_client.url', ''))
        self._username = config_manager.get('torrent_client.username', '') or ''
        self._password = config_manager.get('torrent_client.password', '') or ''
        self._category = str(
            config_manager.get('torrent_client.category', 'soulsync') or 'soulsync'
        ).strip() or 'soulsync'
        self._save_path = config_manager.get('torrent_client.save_path', '') or ''
        # every adapter for this client shares one batched status read (#2527)
        self._shared = shared_client('transmission', self._url, self._username, self._password)
        with self._session_id_lock:
            self._session_id = None

    def _auth(self):
        """where the session lives: the client's shared one (#2527), or this
        adapter's own when it was built without __init__ (tests)"""
        shared = getattr(self, '_shared', None)
        return shared if isinstance(shared, SharedClient) else self

    def reload_settings(self) -> None:
        self._load_config()

    def is_configured(self) -> bool:
        return bool(self._url)

    async def check_connection(self) -> bool:
        if not self.is_configured():
            return False
        return await run_control(self._check_connection_sync)

    def _check_connection_sync(self) -> bool:
        resp = self._rpc('session-get', {})
        return resp is not None

    def _rpc(self, method: str, arguments: dict) -> Optional[dict]:
        """One Transmission RPC round-trip. Handles the 409
        session-id renegotiation transparently — Transmission rejects
        the first call with HTTP 409 and a fresh
        ``X-Transmission-Session-Id`` header, which subsequent calls
        must echo back."""
        if not self._url:
            return None
        auth = (self._username, self._password) if self._username else None
        payload = {'method': method, 'arguments': arguments}
        for _attempt in range(2):
            try:
                with self._auth()._session_id_lock:
                    sid = self._auth()._session_id
                headers = {'Content-Type': 'application/json'}
                if sid:
                    headers['X-Transmission-Session-Id'] = sid
                resp = http_requests.post(
                    self._url, json=payload, headers=headers, auth=auth,
                    timeout=self.DEFAULT_TIMEOUT,
                )
                if resp.status_code == 409:
                    # Pick up the new session id and retry.
                    new_sid = resp.headers.get('X-Transmission-Session-Id')
                    if not new_sid:
                        logger.error("Transmission 409 with no X-Transmission-Session-Id header")
                        return None
                    with self._auth()._session_id_lock:
                        self._auth()._session_id = new_sid
                    continue
                if not resp.ok:
                    logger.warning("Transmission RPC %s returned HTTP %s", method, resp.status_code)
                    return None
                try:
                    data = resp.json()
                except Exception:
                    body_excerpt = resp.text[:200] if resp.text else '(empty)'
                    logger.error(
                        "Transmission RPC %s returned non-JSON response from %s (HTTP %s, Content-Type: %s): %r. "
                        "Check that the Transmission URL points to the RPC endpoint (/transmission/rpc)",
                        method, self._url, resp.status_code,
                        resp.headers.get('Content-Type', 'unknown'),
                        body_excerpt,
                    )
                    return None
                if data.get('result') != 'success':
                    logger.warning("Transmission RPC %s result=%s", method, data.get('result'))
                    return None
                return data.get('arguments', {})
            except Exception as e:
                logger.error("Transmission RPC %s failed: %s", method, e)
                return None
        return None

    async def add_torrent(
        self,
        url_or_magnet: str,
        category: Optional[str] = None,
        save_path: Optional[str] = None,
    ) -> Optional[str]:
        return await run_control(
            self._add_torrent_sync, url_or_magnet, category, save_path)

    def _add_torrent_sync(
        self,
        url_or_magnet: str,
        category: str,
        save_path: Optional[str],
    ) -> Optional[str]:
        args: dict = {'filename': url_or_magnet, 'labels': [category or self._category]}
        if save_path or self._save_path:
            args['download-dir'] = save_path or self._save_path
        return self._add_torrent_finish(args)

    async def add_torrent_file(
        self,
        file_bytes: bytes,
        category: Optional[str] = None,
        save_path: Optional[str] = None,
    ) -> Optional[str]:
        return await run_control(
            self._add_torrent_file_sync, file_bytes, category, save_path)

    def _add_torrent_file_sync(
        self,
        file_bytes: bytes,
        category: str,
        save_path: Optional[str],
    ) -> Optional[str]:
        args: dict = {
            'metainfo': base64.b64encode(file_bytes).decode('ascii'),
            'labels': [category or self._category],
        }
        if save_path or self._save_path:
            args['download-dir'] = save_path or self._save_path
        return self._add_torrent_finish(args)

    def _add_torrent_finish(self, args: dict) -> Optional[str]:
        data = self._rpc('torrent-add', args)
        if not data:
            return None
        # torrent-add returns either ``torrent-added`` (new torrent) or
        # ``torrent-duplicate`` (already exists). Both carry the hash.
        torrent = data.get('torrent-added') or data.get('torrent-duplicate')
        if not torrent:
            return None
        found = str(torrent.get('hashString') or '')
        if found and not data.get('torrent-added'):
            return AdoptedRef(found)   # it was there before this add
        return found or None

    async def list_files(self, torrent_id: str) -> Optional[List[str]]:
        """every file of this torrent, as paths under its save folder
        (its own top folder first, the way it sits on disk), or None when
        the client can't say. how a finished torrent whose folder isn't
        named like the torrent is still found (#2824)"""
        return await run_control(self._list_files_sync, torrent_id)

    def _list_files_sync(self, torrent_id: str) -> Optional[List[str]]:
        data = self._rpc('torrent-get', {'ids': [torrent_id], 'fields': ['files']})
        torrents = (data or {}).get('torrents') if isinstance(data, dict) else None
        if not isinstance(torrents, list) or not torrents:
            return None
        return [str(f.get('name')) for f in (torrents[0].get('files') or [])
                if isinstance(f, dict) and f.get('name')]

    async def set_wanted_files(self, torrent_id: str, keep: List[str], *,
                               only: bool = True) -> bool:
        """``only``: download just ``keep`` (the rest is skipped). Otherwise
        only switch ``keep`` back on, leaving every other file as it was."""
        return await run_control(self._set_wanted_files_sync, torrent_id, keep, only)

    def _set_wanted_files_sync(self, torrent_id: str, keep: List[str], only: bool) -> bool:
        from core.downloads.torrent_file_pick import same_file
        data = self._rpc('torrent-get', {'ids': [torrent_id], 'fields': ['files', 'wanted']})
        torrents = (data or {}).get('torrents') or []
        files = (torrents[0].get('files') or []) if torrents else []
        if not files:
            return False
        flags = list(torrents[0].get('wanted') or [])
        on, off = [], []
        for index, f in enumerate(files):
            wanted = any(same_file(f.get('name') or '', k) for k in keep)
            was_on = bool(flags[index]) if index < len(flags) else True
            if wanted and (only or not was_on):
                on.append(index)
            elif only and not wanted:
                off.append(index)
        if not any(same_file(f.get('name') or '', k) for f in files for k in keep):
            return False
        args: dict = {'ids': [torrent_id]}
        if on:
            args['files-wanted'] = on
        if off:
            args['files-unwanted'] = off
        if len(args) == 1:
            return True
        # a successful torrent-set answers with empty arguments
        return self._rpc('torrent-set', args) is not None

    async def get_status(self, torrent_id: str) -> Optional[TorrentStatus]:
        return await run_control(self._get_status_sync, torrent_id)

    def _get_status_sync(self, torrent_id: str) -> Optional[TorrentStatus]:
        return board_of(self).get(torrent_id)

    async def get_status_checked(self, torrent_id: str) -> Tuple[Optional[TorrentStatus], bool]:
        return await run_control(self._get_status_checked_sync, torrent_id)

    def _get_status_checked_sync(self, torrent_id: str) -> Tuple[Optional[TorrentStatus], bool]:
        return board_of(self).query(torrent_id)

    def _fetch_many_sync(self, ids: List[str]) -> Optional[List[TorrentStatus]]:
        """One torrent-get for every watched hash (the board's fetch); None
        when the daemon couldn't be read."""
        out: List[TorrentStatus] = []
        for part in chunks(ids, 200):
            if not part:
                continue
            data = self._rpc('torrent-get', {'ids': part, 'fields': self._STATUS_FIELDS})
            if not data:
                return None
            out.extend(self._parse_status(t) for t in data.get('torrents', []))
        return out

    async def get_all(self) -> List[TorrentStatus]:
        return await run_control(self._get_all_sync)

    def inventory(self):
        """every folder transmission uses and every torrent's top-level
        names from its file list, or None when any of it can't be read (#2502)"""
        from core.torrent_clients.base import inventory_entry, top_name
        data = self._rpc('torrent-get', {'fields': ['hashString', 'name', 'downloadDir', 'files', 'percentDone',
                                                    'error']})
        session = self._rpc('session-get', {})
        if not isinstance(data, dict) or not isinstance(session, dict) or not isinstance(data.get('torrents'), list):
            return None
        paths = [session.get('download-dir') or '']
        if session.get('incomplete-dir'):
            paths.append(session['incomplete-dir'])
        torrents = [inventory_entry(t.get('downloadDir'),
                                    {t.get('name') or ''} | {top_name(f.get('name')) for f in t.get('files') or []},
                                    complete=float(t.get('percentDone') or 0) >= 1.0, name=t.get('name') or '',
                                    # 3 is a local error (files gone, disk); 1 and 2 are only tracker trouble
                                    missing=t.get('error') == 3)
                    for t in data['torrents']]
        return {"paths": [p for p in paths if p], "torrents": torrents}

    def _get_all_sync(self) -> List[TorrentStatus]:
        data = self._rpc('torrent-get', {'fields': self._STATUS_FIELDS})
        if not data:
            return []
        return [self._parse_status(t) for t in data.get('torrents', [])]

    _STATUS_FIELDS = [
        'hashString', 'name', 'status', 'percentDone', 'totalSize',
        'downloadedEver', 'rateDownload', 'rateUpload', 'peersSendingToUs',
        'peersGettingFromUs', 'eta', 'downloadDir', 'errorString', 'labels',
        'trackers', 'addedDate', 'isPrivate',
    ]

    def _parse_status(self, item: dict) -> TorrentStatus:
        progress = float(item.get('percentDone') or 0.0)
        status_code = int(item.get('status') or 0)
        eta_raw = item.get('eta')
        # Transmission returns -1 / -2 for "unknown" — surface as None.
        eta = eta_raw if isinstance(eta_raw, int) and eta_raw > 0 else None
        return TorrentStatus(
            id=str(item.get('hashString') or ''),
            name=item.get('name') or '',
            state=_map_state(status_code, progress),
            progress=progress,
            size=int(item.get('totalSize') or 0),
            downloaded=int(item.get('downloadedEver') or 0),
            download_speed=int(item.get('rateDownload') or 0),
            upload_speed=int(item.get('rateUpload') or 0),
            seeders=int(item.get('peersSendingToUs') or 0),
            peers=int(item.get('peersGettingFromUs') or 0),
            eta=eta,
            save_path=item.get('downloadDir'),
            error=item.get('errorString') or None,
            category=_first_label(item.get('labels')),
            tracker=tracker_host(item.get('trackers')),
            paused=status_code == 0,
            added_on=float(item['addedDate']) if isinstance(item.get('addedDate'), (int, float))
            and item['addedDate'] > 0 else None,
            private=item['isPrivate'] if isinstance(item.get('isPrivate'), bool) else None,
        )

    async def remove(self, torrent_id: str, delete_files: bool = False) -> bool:
        return await run_control(self._remove_sync, torrent_id, delete_files)

    def _remove_sync(self, torrent_id: str, delete_files: bool) -> bool:
        data = self._rpc('torrent-remove', {
            'ids': [torrent_id],
            'delete-local-data': bool(delete_files),
        })
        forget_torrent(self, torrent_id)   # out of the batched read (#2527)
        return data is not None

    async def pause(self, torrent_id: str) -> bool:
        return await run_control(self._pause_sync, torrent_id)

    def _pause_sync(self, torrent_id: str) -> bool:
        ok = self._rpc('torrent-stop', {'ids': [torrent_id]}) is not None
        forget_torrent(self, torrent_id)   # the next poll reads it paused, not the old snapshot
        return ok

    async def resume(self, torrent_id: str) -> bool:
        return await run_control(self._resume_sync, torrent_id)

    def _resume_sync(self, torrent_id: str) -> bool:
        return self._rpc('torrent-start', {'ids': [torrent_id]}) is not None
