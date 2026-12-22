"""qBittorrent WebUI v2 adapter.

Auth model: POST ``/api/v2/auth/login`` with form-encoded
``username`` + ``password`` returns a ``SID`` cookie that's required
on every subsequent call. The cookie lives on a ``requests.Session``
maintained by this adapter; we lazily re-login on 403 in case the
server expired the session.

Reference: https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-(qBittorrent-4.1)
"""

from __future__ import annotations

import re
import threading
import time
from typing import List, Optional, Tuple

import requests as http_requests

from core.settings import config_manager
from core.async_utils import run_control
from core.download_plugins.release_identity import normalize_infohash
from core.torrent_clients.base import AdoptedRef, TorrentStatus, normalize_client_url, tracker_host
from core.torrent_clients.status_board import (
    SharedClient, board_of, chunks, drop_session, ensure_login, forget_torrent,
    shared_client)
from utils.logging_config import get_logger

logger = get_logger("torrent.qbittorrent")

# a v1 info-hash is 40 hex chars, or the same one written as 32 base32 ones
_BTIH = re.compile(r"\bxt=urn:btih:([0-9a-z]+)", re.IGNORECASE)


def _magnet_hash(url_or_magnet) -> Optional[str]:
    """The v1 info-hash a magnet names, in the lowercase hex every client
    reports — or None for a .torrent URL. Used to recognise "you already have
    this" so a duplicate add resolves to the torrent already in the client
    instead of reading as a refusal."""
    m = _BTIH.search(str(url_or_magnet or ""))
    return normalize_infohash(m.group(1)) if m else None


#: a ref for an add qBittorrent took but hasn't made a torrent for yet
#: (``pending_count``, or no answer): the add's tag, resolved to the hash by
#: every call that takes a ref (#2838)
PENDING_PREFIX = "tag:"
ADD_PENDING_WAIT = 45      # seconds an add that's pending is waited for
ADD_UNANSWERED_WAIT = 15   # seconds an add that got no answer is looked for
ADD_POLL_SECONDS = 1.0
_PENDING_HASHES: dict = {}
_PENDING_LOCK = threading.Lock()


class PendingRef(str):
    """an accepted add whose torrent qBittorrent is still making. a plain
    str to every caller; its hash comes from the tag once it exists"""


def add_tag() -> str:
    import uuid
    return "soulsync-" + uuid.uuid4().hex[:12]


def _count(payload: dict, key: str) -> int:
    try:
        return int(payload.get(key) or 0)
    except (TypeError, ValueError):
        return 0


# qBittorrent's native state strings. Mapped onto the adapter-uniform
# set in ``_map_state``. See https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-(qBittorrent-4.1)#torrent-list
_QBIT_STATE_MAP = {
    "allocating":      "queued",
    "checkingDL":      "queued",
    "checkingUP":      "seeding",
    "checkingResumeData": "queued",
    "downloading":     "downloading",
    "error":           "error",
    "forcedDL":        "downloading",
    "forcedUP":        "seeding",
    "metaDL":          "downloading",
    "missingFiles":    "error",
    "moving":          "queued",
    "pausedDL":        "paused",
    "pausedUP":        "completed",
    # qBittorrent 5.0 renamed paused* to stopped*. Without these a COMPLETED
    # torrent on 5.x fell through to the "error" default below, so every
    # finished grab was recorded as failed. Both spellings stay: 5.x can be
    # configured to keep the old names, and 4.x is still widely run.
    "stoppedDL":       "paused",
    "stoppedUP":       "completed",
    "forcedMetaDL":    "downloading",
    "queuedDL":        "queued",
    # finished downloading, waiting for a seed slot (qBittorrent's "max
    # active uploads/torrents" limits). the files are all there: as
    # "queued" the music side waited out its poll and failed it as
    # stalled, which with 20-30 grabs at once was most of them (#2513)
    "queuedUP":        "seeding",
    "stalledDL":       "stalled",
    "stalledUP":       "seeding",
    "uploading":       "seeding",
    "unknown":         "error",
}


def _map_state(qbit_state: str) -> str:
    """Map qBittorrent's own state name onto the adapter's vocabulary.

    An UNKNOWN state is not an error. qBittorrent adds and renames states
    between releases — 5.0's stopped* rename is exactly that — and defaulting
    to "error" meant the next rename would again cancel healthy downloads and
    corrupt the history. Unknown now reads as "stalled": the monitor keeps
    watching, which is recoverable, instead of destroying the transfer.

    The states that genuinely ARE errors ("error", "missingFiles") are mapped
    explicitly, so nothing real is being softened here.
    """
    return _QBIT_STATE_MAP.get(str(qbit_state or ""), "stalled")


class QBittorrentAdapter:
    """qBittorrent WebUI v2 adapter."""

    DEFAULT_TIMEOUT = 15

    def __init__(self) -> None:
        self._session: Optional[http_requests.Session] = None
        self._session_lock = threading.Lock()
        self._load_config()

    def _load_config(self) -> None:
        self._url = normalize_client_url(config_manager.get('torrent_client.url', ''))
        self._username = config_manager.get('torrent_client.username', '') or ''
        self._password = config_manager.get('torrent_client.password', '') or ''
        self._category = str(
            config_manager.get('torrent_client.category', 'soulsync') or 'soulsync'
        ).strip() or 'soulsync'
        self._save_path = config_manager.get('torrent_client.save_path', '') or ''
        # Start what SoulSync adds even when qBittorrent's "add torrents stopped"
        # preference is on (other clients sharing qBittorrent keep that default).
        self._start_torrents = bool(config_manager.get('torrent_client.start_torrents', False))
        # every adapter for this client shares one login and one batched
        # torrents/info read (#2527): the factories build a new adapter per
        # call. changed credentials are another client, with its own login
        self._shared = shared_client('qbittorrent', self._url, self._username, self._password)
        with self._session_lock:
            self._session = None

    def _auth(self):
        """where the logged-in session lives: the client's shared one, or this
        adapter's own when it was built without __init__ (tests)"""
        shared = getattr(self, '_shared', None)
        return shared if isinstance(shared, SharedClient) else self

    def reload_settings(self) -> None:
        self._load_config()

    def _apply_start_flags(self, data: dict) -> None:
        """With torrent_client.start_torrents on, ask qBittorrent to start the
        torrent: ``stopped`` is the 5.x add parameter, ``paused`` the 4.x one.
        ``stopCondition=None`` overrides a global "stop when metadata received"
        condition, which would otherwise stop a magnet right after it starts."""
        if getattr(self, '_start_torrents', False):
            data['stopped'] = 'false'
            data['paused'] = 'false'
            data['stopCondition'] = 'None'

    def is_configured(self) -> bool:
        # qBittorrent allows no-auth setups (LAN), so credentials are
        # optional — URL is the only hard requirement.
        return bool(self._url)

    async def check_connection(self) -> bool:
        if not self.is_configured():
            return False
        return await run_control(self._check_connection_sync)

    def _check_connection_sync(self) -> bool:
        try:
            # the user asked: try now, even if a login just failed
            sess = self._ensure_session_sync(retry_failed=True)
            if sess is None:
                return False
            resp = sess.get(f"{self._url}/api/v2/app/version", timeout=self.DEFAULT_TIMEOUT)
            return resp.ok
        except Exception as e:
            logger.error("qBittorrent connection probe failed: %s", e)
            return False

    def _ensure_session_sync(self, *, retry_failed: bool = False) -> Optional[http_requests.Session]:
        # one login at a time for the client, outside its lock: with the
        # session shared process wide (#2527), a login held under the lock
        # made every poller queue behind it, N x 15s against a qBittorrent
        # that's down. a failed login is remembered for a few seconds
        return ensure_login(self._auth(), self._login_sync,
                            wait=self.DEFAULT_TIMEOUT + 5, retry_failed=retry_failed)

    def _login_sync(self) -> Optional[http_requests.Session]:
        sess = http_requests.Session()
        # No-auth setup — skip login.
        if not self._username and not self._password:
            return sess
        try:
            resp = sess.post(
                f"{self._url}/api/v2/auth/login",
                data={'username': self._username, 'password': self._password},
                # qBittorrent rejects login attempts that arrive without a
                # Referer matching its configured host (CSRF guard). Sending
                # the WebUI's own URL satisfies the check.
                headers={'Referer': self._url},
                timeout=self.DEFAULT_TIMEOUT,
            )
            body = resp.text.strip()
            has_sid = bool(sess.cookies.get('SID'))
            # qBittorrent reports BAD credentials as HTTP 200 + body "Fails."
            # (it does NOT use a 4xx). SUCCESS is the SID auth cookie and/or a
            # success body: "Ok." on <= 5.1, or an empty HTTP 204 on 5.2.0+,
            # which changed /api/v2/auth/login to return 204 No Content.
            # The old check required body == "Ok." and so rejected 5.2.0+.
            login_ok = (
                resp.ok
                and body.lower() != 'fails.'
                and (has_sid or resp.status_code == 204 or body in ('', 'Ok.'))
            )
            if not login_ok:
                logger.error("qBittorrent login failed: HTTP %s body=%r", resp.status_code, resp.text[:200])
                return None
            return sess
        except Exception as e:
            logger.error("qBittorrent login error: %s", e)
            return None

    def _call(self, method: str, path: str, **kwargs) -> Optional[http_requests.Response]:
        sess = self._ensure_session_sync()
        if sess is None:
            return None
        try:
            kwargs.setdefault('timeout', self.DEFAULT_TIMEOUT)
            kwargs.setdefault('headers', {}).setdefault('Referer', self._url)
            resp = sess.request(method, f"{self._url}{path}", **kwargs)
            # Session expired — try one re-login and retry. only the caller
            # whose own session expired clears it: with many downloads polling
            # at once, every 403 used to drop the shared session and log in
            # again, so each fresh login was thrown away by the next caller's
            # stale 403 and qBittorrent saw a burst of logins (#2527)
            if resp.status_code == 403:
                drop_session(self._auth(), sess)
                sess = self._ensure_session_sync()
                if sess is None:
                    return None
                resp = sess.request(method, f"{self._url}{path}", **kwargs)
            return resp
        except Exception as e:
            logger.error("qBittorrent %s %s failed: %s", method, path, e)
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
        cat = category or self._category
        # Snapshot the current set of torrent hashes BEFORE adding —
        # qBittorrent's /add endpoint returns 200 "Ok." regardless of
        # whether the URL was actually accepted or registered, and
        # category-filtered lookups race the add (qBit hasn't
        # categorised the new torrent yet on the first poll). Diffing
        # before / after recovers the hash; the add's own tag (below)
        # tells this add apart from one another thread made meanwhile.
        before = self._all_hashes()
        if before is None:
            return None
        # every add carries its own tag, so the torrent it makes is found
        # by the tag even when qBittorrent fetches the URL later (#2838).
        # the tag comes off again once the hash is known
        # (a magnet names its hash already: no tag needed)
        expected = _magnet_hash(url_or_magnet)
        if expected and expected in {h.lower() for h in before}:
            expected = AdoptedRef(expected)   # it was there before this add
        tag = None if expected else add_tag()
        data = {'urls': url_or_magnet, 'category': cat}
        if tag:
            data['tags'] = tag
        if save_path or self._save_path:
            data['savepath'] = save_path or self._save_path
        self._apply_start_flags(data)
        resp = self._call('POST', '/api/v2/torrents/add', data=data)
        if resp is None:
            # no answer at all (a timeout, a dropped connection), right after
            # qBittorrent answered the hash read above. the add may well have
            # gone in: before, this read as a refusal and the next release was
            # added next to it (#2838). look for it, and if it isn't there yet
            # it is still pending, never refused
            found = self._resolve_added(before, expected, tag, ADD_UNANSWERED_WAIT)
            if found:
                logger.info("qBittorrent didn't answer the add, but the torrent is there: %s",
                            found[:12])
                return found
            if expected:
                logger.warning("qBittorrent didn't answer the add; tracking it by its hash")
                return expected
            logger.warning("qBittorrent didn't answer the add; tracking it by its tag until it shows up")
            return PendingRef(PENDING_PREFIX + tag)
        if not resp.ok:
            logger.warning("qBittorrent /torrents/add returned HTTP %s body=%r",
                           resp.status_code, (resp.text or '')[:200])
            return None

        body = (resp.text or '').strip()

        # qBittorrent 5.0+ returns a JSON object on /api/v2/torrents/add, e.g.:
        # {"added_torrent_ids": ["..."], "failure_count": 0, "pending_count": 0, "success_count": 1}
        # In 4.x it returned plaintext 'Ok.' or 'Fails.'.
        if body.startswith('{') and body.endswith('}'):
            try:
                payload = resp.json()
                if isinstance(payload, dict):
                    added_ids = payload.get('added_torrent_ids') or []
                    if added_ids:
                        added_hash = str(added_ids[0]).lower()
                        logger.info("qBittorrent registered torrent hash: %s", added_hash)
                        self._drop_tag(added_hash, tag)
                        return added_hash

                    # Success reported without an explicit ID list:
                    if _count(payload, 'success_count') > 0:
                        if expected:
                            return expected
                        found = self._resolve_added(before, expected, tag, 5)
                        if found:
                            return found

                    # pending: qBittorrent took the request and is still
                    # fetching the .torrent from the URL (what it answers when
                    # SoulSync hands it the indexer's link). that's accepted,
                    # not refused: wait for it, then track it by its tag (#2838)
                    if _count(payload, 'pending_count') > 0:
                        if expected:
                            return expected
                        found = self._resolve_added(before, expected, tag, ADD_PENDING_WAIT)
                        if found:
                            logger.info("qBittorrent registered torrent hash: %s (after fetching it)",
                                        found)
                            return found
                        logger.info("qBittorrent is still fetching the torrent; tracking it by its tag")
                        return PendingRef(PENDING_PREFIX + tag)

                    # Duplicate / existing check:
                    if expected and expected in {h.lower() for h in before}:
                        logger.info("qBittorrent already holds %s — adopting the existing "
                                    "torrent instead of reporting a failed add", expected[:12])
                        return expected

                    if _count(payload, 'failure_count') > 0:
                        logger.warning("qBittorrent /torrents/add rejected torrent: %r", payload)
                        return None
            except Exception as json_err:
                logger.debug("Failed parsing qBittorrent /torrents/add JSON: %s", json_err)

        if body and body != 'Ok.':
            # "Fails." is also what qBittorrent answers when it ALREADY HOLDS the
            # torrent. Reporting that as a refusal made the video wishlist drain
            # re-pick the same release every hour forever (one live row reached 133
            # fruitless "searches" against a torrent sitting in the client the whole
            # time). If the magnet names a hash we already have, the caller's intent
            # — "this release is in the client, track it" — is already satisfied, so
            # hand back the existing hash instead of a failure.
            if expected and expected in {h.lower() for h in before}:
                logger.info("qBittorrent already holds %s — adopting the existing "
                            "torrent instead of reporting a failed add", expected[:12])
                return expected
            logger.warning("qBittorrent /torrents/add unexpected body: %r", resp.text[:200])
            return None
        if expected:
            return expected
        new_hash = self._hash_by_tag(tag) or self._poll_for_new_hash(before)
        if new_hash:
            self._drop_tag(new_hash, tag)
        else:
            # Same adoption rule on the silent-duplicate path: some builds answer
            # 'Ok.' to a duplicate and simply never add a row.
            logger.error("qBittorrent accepted the request but no new torrent appeared — "
                         "URL may have been rejected (bad magnet, unreachable HTTPS, "
                         "duplicate hash, etc.)")
        return new_hash

    def _hash_by_tag(self, tag: Optional[str]) -> Optional[str]:
        """the hash of the one torrent carrying this add's tag, or None.
        a qBittorrent too old to filter by tag answers with every torrent,
        so only a torrent that really carries the tag counts"""
        if not tag:
            return None
        resp = self._call('GET', '/api/v2/torrents/info', params={'tag': tag})
        if not resp or not resp.ok:
            return None
        try:
            items = resp.json() or []
        except Exception:  # noqa: BLE001 - unreadable: not found yet
            return None
        hits = [str(i.get('hash')).lower() for i in items
                if isinstance(i, dict) and i.get('hash')
                and tag in [t.strip() for t in str(i.get('tags') or '').split(',')]]
        return hits[0] if len(hits) == 1 else None

    def _resolve_added(self, before: set, expected: Optional[str], tag: Optional[str],
                       wait: float) -> Optional[str]:
        """the torrent one add made: by the magnet's hash, by the add's tag,
        or (a qBittorrent without tags) the one new hash. polls up to
        ``wait`` seconds. the tag comes off once it's found"""
        known = {h.lower() for h in (before or set())}
        deadline = time.monotonic() + max(0.0, float(wait))
        while True:
            current = self._all_hashes()
            if current is not None:
                current = {h.lower() for h in current}
                if expected and expected in current:
                    self._drop_tag(expected, tag)
                    return expected
                by_tag = self._hash_by_tag(tag)
                if by_tag:
                    self._drop_tag(by_tag, tag)
                    return by_tag
                new = current - known
                if len(new) == 1 and not expected:
                    found = next(iter(new))
                    self._drop_tag(found, tag)
                    return found
            if time.monotonic() >= deadline:
                return None
            time.sleep(ADD_POLL_SECONDS)

    def _drop_tag(self, torrent_hash: str, tag: Optional[str]) -> None:
        """take an add's tag off its torrent and out of qBittorrent's tag
        list. best effort: a leftover tag is only a label"""
        if not tag:
            return
        try:
            self._call('POST', '/api/v2/torrents/removeTags', data={'hashes': torrent_hash, 'tags': tag})
            self._call('POST', '/api/v2/torrents/deleteTags', data={'tags': tag})
        except Exception:  # noqa: BLE001
            logger.debug("qBittorrent tag %s not removed", tag, exc_info=True)

    def _hash_for(self, torrent_id) -> str:
        """a pending add's ref (``tag:...``) as the hash of the torrent it
        made, once qBittorrent has it; any other ref as it is"""
        ref = str(torrent_id or "")
        if not ref.startswith(PENDING_PREFIX):
            return ref
        tag = ref[len(PENDING_PREFIX):]
        with _PENDING_LOCK:
            known = _PENDING_HASHES.get(tag)
        if known:
            return known
        found = self._hash_by_tag(tag)
        if found:
            with _PENDING_LOCK:
                _PENDING_HASHES[tag] = found
            return found
        return ref

    def _all_hashes(self) -> Optional[set]:
        """Return the set of every torrent hash qBit currently tracks,
        or None on lookup failure."""
        resp = self._call('GET', '/api/v2/torrents/info')
        if not resp or not resp.ok:
            return None
        try:
            return {item.get('hash') for item in resp.json() if item.get('hash')}
        except Exception as e:
            logger.error("qBittorrent /torrents/info parse failed: %s", e)
            return None

    def _poll_for_new_hash(self, before: set) -> Optional[str]:
        """Poll up to ~5s for a new torrent to appear (qBit takes a
        moment to fetch the .torrent file from the URL and register
        it). Returns the new hash, or None if nothing showed up."""
        import time as _time
        for _ in range(10):
            _time.sleep(0.5)
            current = self._all_hashes()
            if current is None:
                continue
            new = current - before
            if new:
                return next(iter(new))
        return None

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
        cat = category or self._category
        before = self._all_hashes()
        if before is None:
            return None
        # qbittorrent refuses a .torrent it already holds, and the hash poll
        # below then finds nothing new, so a re-grab of a finished download
        # read as "the client didn't accept the release". the magnet path
        # adopts the existing torrent; a .torrent file (what mam and most
        # private trackers hand out) has to be hashed to do the same.
        from core.quality.torrent_contents import torrent_info_hash
        existing = torrent_info_hash(file_bytes)
        if existing and existing in {h.lower() for h in before}:
            logger.info("qBittorrent already holds %s — adopting the existing "
                        "torrent instead of adding it again", existing[:12])
            return AdoptedRef(existing)
        data = {'category': cat}
        if save_path or self._save_path:
            data['savepath'] = save_path or self._save_path
        self._apply_start_flags(data)
        files = {'torrents': ('soulsync.torrent', file_bytes, 'application/x-bittorrent')}
        resp = self._call('POST', '/api/v2/torrents/add', data=data, files=files)
        if not resp or not resp.ok:
            return None
        body = (resp.text or '').strip()
        if body.startswith('{') and body.endswith('}'):
            try:
                payload = resp.json()
                if isinstance(payload, dict):
                    added_ids = payload.get('added_torrent_ids') or []
                    if added_ids:
                        return str(added_ids[0]).lower()
            except Exception as e:
                # a body that looked like json but wasn't; the hash poll
                # below still finds the torrent, so this is just a note
                logger.debug("qBittorrent add: could not read json body (%s), polling for the hash", e)
        return self._poll_for_new_hash(before)

    async def get_status(self, torrent_id: str) -> Optional[TorrentStatus]:
        return await run_control(self._get_status_sync, torrent_id)

    def _get_status_sync(self, torrent_id: str) -> Optional[TorrentStatus]:
        ref = self._hash_for(torrent_id)
        if ref.startswith(PENDING_PREFIX):
            return None
        return board_of(self).get(ref)

    async def get_status_checked(self, torrent_id: str) -> Tuple[Optional[TorrentStatus], bool]:
        return await run_control(self._get_status_checked_sync, torrent_id)

    def _get_status_checked_sync(self, torrent_id: str) -> Tuple[Optional[TorrentStatus], bool]:
        ref = self._hash_for(torrent_id)
        if ref.startswith(PENDING_PREFIX):
            # read fine, the torrent just isn't made yet
            return None, True
        return board_of(self).query(ref)

    def _fetch_many_sync(self, ids: List[str]) -> Optional[List[TorrentStatus]]:
        """One torrents/info read for every watched hash (the board's fetch).
        None when qBittorrent couldn't be read, so a slow or refused read is
        never taken for "these torrents are gone"."""
        out: List[TorrentStatus] = []
        for part in chunks(ids, 100):
            if not part:
                continue
            resp = self._call('GET', '/api/v2/torrents/info', params={'hashes': '|'.join(part)})
            if not resp or not resp.ok:
                return None
            try:
                items = resp.json()
            except Exception as e:
                logger.error("qBittorrent get_status parse failed: %s", e)
                return None
            out.extend(self._parse_status(item) for item in items or [])
        return out

    async def get_all(self) -> List[TorrentStatus]:
        return await run_control(self._get_all_sync)

    def inventory(self):
        """every folder qbittorrent uses and every torrent's top-level names,
        or None when any of it can't be read (#2502)"""
        import os

        from core.torrent_clients.base import inventory_entry, top_name
        got = {}
        for key, path in (("torrents", "/api/v2/torrents/info"), ("prefs", "/api/v2/app/preferences"),
                          ("cats", "/api/v2/torrents/categories")):
            resp = self._call('GET', path)
            if not resp or not resp.ok:
                return None
            try:
                got[key] = resp.json()
            except ValueError:
                return None
        prefs = got["prefs"] if isinstance(got["prefs"], dict) else {}
        default = prefs.get("save_path") or ""
        paths = [default]
        if prefs.get("temp_path"):
            paths.append(prefs["temp_path"])
        for cat in (got["cats"] or {}).values() if isinstance(got["cats"], dict) else []:
            sp = (cat or {}).get("savePath") or ""
            if sp:
                # a relative category path sits under the default save path
                paths.append(sp if os.path.isabs(sp) or ":" in sp[:3] else os.path.join(default, sp))
        if not isinstance(got["torrents"], list) or not isinstance(got["prefs"], dict):
            return None
        torrents = []
        for t in got["torrents"]:
            if not isinstance(t, dict):
                return None
            save, content = t.get("save_path") or "", t.get("content_path") or ""
            names = {t.get("name") or ""}
            norm = content.replace("\\", "/").rstrip("/")
            base = save.replace("\\", "/").rstrip("/")
            if norm and norm.casefold() != base.casefold():
                rel = norm[len(base):] if base and norm.startswith(base + "/") else norm.rsplit("/", 1)[-1]
                names.add(top_name(rel))
            else:
                # no subfolder: its files sit loose in the save folder, so the
                # content path is the folder itself. claim each file's own name
                resp = self._call('GET', '/api/v2/torrents/files', params={'hash': t.get('hash') or ''})
                if not resp or not resp.ok:
                    return None
                try:
                    files = resp.json()
                except ValueError:
                    return None
                if not isinstance(files, list):
                    return None
                names.update(top_name(f.get("name")) for f in files if isinstance(f, dict))
            torrents.append(inventory_entry(save, names, [t.get("download_path") or ""],
                                            complete=float(t.get("progress") or 0) >= 1.0, name=t.get("name") or "",
                                            missing=t.get("state") in ("error", "missingFiles")))
        return {"paths": [p for p in paths if p], "torrents": torrents}

    def _get_all_sync(self) -> List[TorrentStatus]:
        resp = self._call('GET', '/api/v2/torrents/info')
        if not resp or not resp.ok:
            return []
        try:
            return [self._parse_status(item) for item in resp.json()]
        except Exception as e:
            logger.error("qBittorrent get_all parse failed: %s", e)
            return []

    def _parse_status(self, item: dict) -> TorrentStatus:
        return TorrentStatus(
            id=str(item.get('hash') or ''),
            name=item.get('name') or '',
            state=_map_state(item.get('state') or 'unknown'),
            progress=float(item.get('progress') or 0.0),
            size=int(item.get('size') or 0),
            downloaded=int(item.get('downloaded') or 0),
            download_speed=int(item.get('dlspeed') or 0),
            upload_speed=int(item.get('upspeed') or 0),
            seeders=int(item.get('num_seeds') or 0),
            peers=int(item.get('num_leechs') or 0),
            eta=item.get('eta') if isinstance(item.get('eta'), int) and item.get('eta', 0) > 0 else None,
            save_path=item.get('save_path'),
            content_path=item.get('content_path'),   # exact path to this torrent's file/folder
            ratio=float(item['ratio']) if item.get('ratio') is not None else None,
            seeding_time=int(item['seeding_time']) if isinstance(item.get('seeding_time'), (int, float)) else None,
            category=str(item.get('category') or '') or None,
            # the tracker qbittorrent is talking to, empty while none answers
            tracker=tracker_host(item.get('tracker')),
            # pausedUP / stoppedUP map to completed, still stopped all the same
            paused=str(item.get('state') or '').startswith(('paused', 'stopped')),
            moving=str(item.get('state') or '') == 'moving',
            added_on=float(item['added_on']) if isinstance(item.get('added_on'), (int, float))
            and item['added_on'] > 0 else None,
            private=item['private'] if isinstance(item.get('private'), bool) else None,
        )

    async def remove(self, torrent_id: str, delete_files: bool = False) -> bool:
        return await run_control(self._remove_sync, torrent_id, delete_files)

    def _remove_sync(self, torrent_id: str, delete_files: bool) -> bool:
        torrent_id = self._hash_for(torrent_id)
        resp = self._call('POST', '/api/v2/torrents/delete', data={
            'hashes': torrent_id,
            'deleteFiles': 'true' if delete_files else 'false',
        })
        forget_torrent(self, torrent_id)   # out of the batched read (#2527)
        return bool(resp and resp.ok)

    async def pause(self, torrent_id: str) -> bool:
        return await run_control(self._pause_sync, torrent_id)

    def _pause_sync(self, torrent_id: str) -> bool:
        torrent_id = self._hash_for(torrent_id)
        ok = self._stop_start('/api/v2/torrents/stop', '/api/v2/torrents/pause', torrent_id)
        forget_torrent(self, torrent_id)   # the next poll reads it paused, not the old snapshot
        return ok

    async def resume(self, torrent_id: str) -> bool:
        return await run_control(self._resume_sync, torrent_id)

    def _resume_sync(self, torrent_id: str) -> bool:
        torrent_id = self._hash_for(torrent_id)
        return self._stop_start('/api/v2/torrents/start', '/api/v2/torrents/resume', torrent_id)

    def _stop_start(self, v5_path: str, v4_path: str, torrent_id: str) -> bool:
        """qBittorrent 5.0 renamed pause→stop / resume→start and REMOVED the old
        paths (they 404). Try the 5.x endpoint first, fall back to the 4.x one so
        SoulSync pauses/resumes correctly on both — this is why a stalled torrent
        wasn't getting paused on qBit 5.x (the old /pause silently 404'd)."""
        resp = self._call('POST', v5_path, data={'hashes': torrent_id})
        if resp is not None and resp.status_code == 404:
            resp = self._call('POST', v4_path, data={'hashes': torrent_id})
        return bool(resp and resp.ok)

    async def list_files(self, torrent_id: str) -> Optional[List[str]]:
        """every file of this torrent, as paths under its save folder
        (its own top folder first, the way it sits on disk), or None when
        the client can't say. how a finished torrent whose folder isn't
        named like the torrent is still found (#2824)"""
        return await run_control(self._list_files_sync, torrent_id)

    def _list_files_sync(self, torrent_id: str) -> Optional[List[str]]:
        torrent_id = self._hash_for(torrent_id)
        resp = self._call('GET', '/api/v2/torrents/files', params={'hash': torrent_id})
        if resp is None or not resp.ok:
            return None
        try:
            files = resp.json()
        except ValueError:
            return None
        if not isinstance(files, list):
            return None
        return [str(f.get('name')) for f in files if isinstance(f, dict) and f.get('name')]

    async def set_wanted_files(self, torrent_id: str, keep: List[str], *,
                               only: bool = True) -> bool:
        """``only``: download just ``keep`` (the rest is skipped). Otherwise
        only switch ``keep`` back on, leaving every other file as it was."""
        return await run_control(self._set_wanted_files_sync, torrent_id, keep, only)

    def _set_wanted_files_sync(self, torrent_id: str, keep: List[str], only: bool) -> bool:
        from core.downloads.torrent_file_pick import same_file
        torrent_id = self._hash_for(torrent_id)
        files = None
        # a just-added torrent can list no files for a moment
        for _ in range(10):
            resp = self._call('GET', '/api/v2/torrents/files', params={'hash': torrent_id})
            if resp is not None and resp.ok:
                try:
                    files = resp.json()
                except ValueError:
                    files = None
            if files:
                break
            time.sleep(0.5)
        if not files:
            return False
        on, off = [], []
        for pos, f in enumerate(files):
            index = f.get('index', pos)
            wanted = any(same_file(f.get('name') or '', k) for k in keep)
            if wanted and (only or f.get('priority') == 0):
                on.append(index)
            elif only and not wanted:
                off.append(index)
        if not any(same_file(f.get('name') or '', k) for f in files for k in keep):
            return False
        ok = True
        for ids, prio in ((off, 0), (on, 1)):
            if ids:
                resp = self._call('POST', '/api/v2/torrents/filePrio', data={
                    'hash': torrent_id, 'id': '|'.join(str(i) for i in ids), 'priority': prio})
                ok = ok and bool(resp is not None and resp.ok)
        return ok

    async def set_share_limits(self, torrent_id: str, ratio_limit: float,
                               seeding_time_limit: int) -> bool:
        """Write per-torrent seed criteria into qBittorrent so the CLIENT
        enforces them (arr-style). ``ratio_limit`` / ``seeding_time_limit`` use
        qBit's sentinels: -1 = no limit, -2 = use global. ``seeding_time_limit``
        is in MINUTES (qBit's unit). Returns True on a 2xx."""
        return await run_control(
            self._set_share_limits_sync, torrent_id, ratio_limit, seeding_time_limit)

    def _set_share_limits_sync(self, torrent_id: str, ratio_limit: float,
                               seeding_time_limit: int) -> bool:
        torrent_id = self._hash_for(torrent_id)
        resp = self._call('POST', '/api/v2/torrents/setShareLimits', data={
            'hashes': torrent_id,
            'ratioLimit': ratio_limit,
            'seedingTimeLimit': seeding_time_limit,
            # newer qBit (4.6+) reads this; older builds ignore the extra field
            'inactiveSeedingTimeLimit': -1,
        })
        return bool(resp and resp.ok)
