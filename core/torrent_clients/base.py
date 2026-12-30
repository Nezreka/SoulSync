"""Torrent client adapter contract.

``TorrentClientAdapter`` is a structural Protocol — any class with
these method signatures is treated as a valid adapter. The download
plugin layer (built in a later commit) dispatches generically against
this surface so it doesn't have to know whether the user picked
qBittorrent, Transmission, or Deluge.

The contract intentionally hides protocol-specific details:
- qBittorrent uses cookie auth + multipart form uploads.
- Transmission uses an X-Transmission-Session-Id header + JSON RPC.
- Deluge 2.x uses /json with a session cookie.

All three converge on the same eight verbs below.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import List, Optional, Protocol, runtime_checkable

from core.async_utils import run_blocking


def normalize_client_url(raw: str) -> str:
    """Clean a user-entered WebUI URL into something ``requests`` accepts.

    Users routinely type a bare host like ``192.168.1.5:8080`` or
    ``qbittorrent.lan:8080`` with no scheme. ``requests`` then raises
    "No connection adapters were found for '...'" because it can't pick an
    http/https adapter (a bare ``host:port`` even gets misparsed as
    ``scheme=host``). Default a missing scheme to ``http://`` and trim a
    trailing slash. Empty input passes through unchanged.
    """
    url = (raw or '').strip()
    if not url:
        return ''
    if '://' not in url:
        url = 'http://' + url
    return url.rstrip('/')


def tracker_host(announce) -> Optional[str]:
    """The host of a tracker announce url, for display: 'tracker.example.org'.

    Never the url itself: a private tracker puts the passkey in the path, and
    the clients tab must not show (or log, or send to the browser) it (#2123).
    Accepts a url, a bare host (deluge's tracker_host) or a list of either,
    first usable one wins. None when there is nothing to show."""
    from urllib.parse import urlsplit
    items = announce if isinstance(announce, (list, tuple)) else [announce]
    for raw in items:
        if isinstance(raw, dict):
            raw = raw.get('announce') or raw.get('url')
        text = str(raw or '').strip()
        if not text:
            continue
        try:
            host = urlsplit(text if '://' in text else '//' + text).hostname
        except ValueError:
            continue
        if host:
            return host[4:] if host.startswith('www.') else host
    return None


@dataclass
class TorrentStatus:
    """Adapter-uniform view of one torrent's live state.

    Field semantics:
    - ``state`` is one of: ``queued`` | ``downloading`` | ``seeding`` |
      ``paused`` | ``stalled`` | ``error`` | ``completed``. Each
      adapter maps its native state names to this set.
    - ``progress`` is 0.0–1.0.
    - ``save_path`` is where files land on the torrent client's host.
      For remote clients this is a path on the *remote* machine.
    - ``files`` is the list of relative paths inside the torrent. Empty
      until the client has finished fetching the metadata.
    """

    id: str                          # torrent hash (qBit, Deluge) or numeric id (Transmission)
    name: str
    state: str
    progress: float
    size: int                        # total size in bytes
    downloaded: int                  # bytes downloaded so far
    download_speed: int              # bytes/sec
    upload_speed: int                # bytes/sec
    seeders: int = 0
    peers: int = 0
    eta: Optional[int] = None        # seconds, None if unknown
    save_path: Optional[str] = None
    # Absolute path to THIS torrent's own content (the single file, or the
    # multi-file root folder). Unlike save_path — the shared download DIR — this
    # points straight at the torrent's files, so a consumer never has to guess
    # which file in a shared folder belongs to this torrent. Optional: only
    # clients that expose it (qBittorrent) populate it; others leave it None.
    content_path: Optional[str] = None
    files: Optional[List[str]] = None
    error: Optional[str] = None
    # Seeding lifecycle (video P5): share ratio + seconds spent seeding. Only
    # clients that expose them populate these (qBittorrent); consumers fall
    # back to their own clock when None.
    ratio: Optional[float] = None
    seeding_time: Optional[int] = None
    # the v1 info-hash, for clients whose ``id`` is not the hash (aria2's gid).
    # None means ``id`` already is the hash.
    info_hash: Optional[str] = None
    # the client's own category for the torrent (qbittorrent category,
    # transmission's first label, deluge's label plugin). set on every torrent
    # in the client, soulsync's or not, so the clients tab can filter by it.
    # None when the client has none (aria2) or the torrent has none.
    category: Optional[str] = None
    # the tracker's host (never the announce url, which carries a private
    # tracker's passkey). None when the client doesn't say (aria2) (#2123).
    tracker: Optional[str] = None
    # the client has it stopped. separate from ``state`` because a finished
    # torrent you pause still reads ``completed`` (the monitor imports on it),
    # and without this the clients tab offered Pause again on a torrent that
    # was already paused, so the button did nothing (#2125).
    paused: bool = False
    # the client is moving the finished files (qbittorrent's 'moving': out of
    # its incomplete / temp folder into the final one, or a category's own
    # path). content_path / save_path still name the old place until it is
    # done, so nothing should be read from them yet (#2176).
    moving: bool = False
    # when the client added it, epoch seconds. None when the client doesn't
    # say (aria2). the games stall clock starts from it for a download that
    # was already stuck before the clock was stored
    added_on: Optional[float] = None
    # a private tracker's torrent, as the client says it. None when the client
    # doesn't say (aria2, qbittorrent before 5.0).
    private: Optional[bool] = None


def top_name(path) -> str:
    """the first part of a path inside a torrent ("Show.S01/e01.mkv" ->
    "Show.S01"), for the orphaned downloads cleanup's inventory"""
    parts = [p for p in str(path or "").replace("\\", "/").split("/") if p]
    return parts[0] if parts else ""


def inventory_entry(save_path, names, extra_paths=(), *, complete=False, name="", missing=False) -> dict:
    """one torrent in a client's inventory: where it is, the top-level names
    it owns in that folder, any other folder it uses (incomplete), and whether
    it's finished (its files must then be in its folder)"""
    return {"save_path": save_path or "", "names": sorted({n for n in names if n}),
            "paths": [p for p in extra_paths if p], "complete": bool(complete), "name": name or "",
            # the client itself says it's in error or its files are gone
            "missing": bool(missing)}


# Adapters may also offer ``inventory()`` (sync): {"paths": [every folder the
# client itself uses: default save, temp or incomplete, category folders],
# "torrents": [inventory_entry(...)]}, or None when any part of it can't be
# read. The orphaned downloads cleanup (#2502) judges nothing without it.


class AdoptedRef(str):
    """A torrent ref for a torrent the client ALREADY had.

    Still a plain str to every caller. One that cares (the audiobook grab) can
    tell the user the existing download was picked up rather than added. It can
    be the user's own torrent, so a caller that cleans up after itself must
    leave this one alone.
    """


async def find_existing_torrent(adapter: "TorrentClientAdapter", info_hash: str) -> Optional[str]:
    """The client's own id for the torrent with this info-hash, or None.

    Lists rather than asks by hash, because not every client keys on the hash
    (aria2 tracks a gid). A client that cannot be listed answers None, so the
    caller falls through to a normal add.
    """
    wanted = str(info_hash or '').lower()
    if not wanted:
        return None
    try:
        statuses = await adapter.get_all()
    except Exception:  # noqa: BLE001 - an unlistable client is just "not found"
        return None
    for status in statuses or []:
        if str(status.info_hash or status.id or '').lower() == wanted:
            return status.id
    return None


@runtime_checkable
class TorrentClientAdapter(Protocol):
    """Structural contract every torrent-client adapter implements."""

    def is_configured(self) -> bool:
        """True when the adapter has a URL and any credentials it
        needs. Reads from config_manager — never raises on missing
        config, just returns False so the orchestrator can dim the
        torrent download source in the UI."""
        ...

    async def check_connection(self) -> bool:
        """Probe the client over the network. Logs in if required."""
        ...

    async def add_torrent(
        self,
        url_or_magnet: str,
        category: Optional[str] = None,
        save_path: Optional[str] = None,
    ) -> Optional[str]:
        """Hand the torrent client a HTTP/HTTPS URL pointing to a
        ``.torrent`` file or a ``magnet:`` URI. Returns the torrent's
        client-side identifier (info-hash for qBit / Deluge, numeric
        id for Transmission) or ``None`` on failure."""
        ...

    async def add_torrent_file(
        self,
        file_bytes: bytes,
        category: Optional[str] = None,
        save_path: Optional[str] = None,
    ) -> Optional[str]:
        """Upload a raw ``.torrent`` payload. Same return as
        ``add_torrent``. Used when the indexer doesn't expose a
        direct download URL and SoulSync had to fetch the file
        itself first."""
        ...

    async def get_status(self, torrent_id: str) -> Optional[TorrentStatus]:
        """Return live status for one torrent, or ``None`` if the
        client doesn't know about it."""
        ...

    async def get_all(self) -> List[TorrentStatus]:
        """Return live status for every torrent the client currently
        tracks. Used by the global download list."""
        ...

    async def remove(self, torrent_id: str, delete_files: bool = False) -> bool:
        """Remove the torrent from the client. ``delete_files=True``
        also deletes the downloaded data on disk."""
        ...

    async def pause(self, torrent_id: str) -> bool: ...

    async def resume(self, torrent_id: str) -> bool: ...


# ── server-side .torrent fetch (Sonarr-style handoff) ─────────────────────────

def _strip_query(url: str) -> str:
    """Log-safe form of a download URL — Prowlarr links carry the API key in
    the query string."""
    return url.split('?', 1)[0]


def fetch_torrent_payload(url: str, timeout: int = 30):
    """Fetch a .torrent from Prowlarr/the indexer HERE, so the torrent client
    never needs network reachability to them (split-container setups: the
    client often can't resolve the Prowlarr hostname, and a URL handoff then
    dies silently inside the client). Follows redirects manually because
    Prowlarr /download links redirect to ``magnet:`` for magnet-only indexers.

    Returns ``(file_bytes, None)`` for a .torrent, ``(None, magnet_uri)`` for
    a magnet redirect, ``(None, None)`` when the fetch failed.
    """
    import requests

    current = url
    try:
        for _ in range(5):                      # bounded redirect walk
            resp = requests.get(current, timeout=timeout, allow_redirects=False)
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get('Location') or ''
                if location.lower().startswith('magnet:'):
                    return None, location
                if not location:
                    return None, None
                from urllib.parse import urljoin
                current = urljoin(current, location)
                continue
            if resp.ok and resp.content[:1] == b'd':   # bencoded dict = .torrent
                return resp.content, None
            if resp.status_code == 429:
                # the indexer's download cap: it rests, the others are asked
                from core.prowlarr_throttle import indexer_id_from_url, note_indexer_rate_limited
                note_indexer_rate_limited(indexer_id_from_url(url), resp.headers.get('Retry-After'))
            return None, None
        return None, None
    except Exception:
        return None, None


async def _fetch_torrent_payload_async(url: str):
    """Run the blocking indexer fetch without an event-loop default executor.

    Python 3.14.6 can lose the cross-thread selector wakeup used while
    ``asyncio.run()`` shuts its default executor down in a long-lived process.
    Polling a bounded shared worker Future from the owner loop needs no foreign
    thread to wake that loop and avoids creating an executor Runner.close()
    must later join.
    """
    return await run_blocking(fetch_torrent_payload, url)


class ReleaseRejected(Exception):
    """The fetched .torrent describes something the caller will not accept.

    Raised instead of returning None so the caller can tell "the client
    refused it" apart from "we refused it, and here is why" — the second
    needs to reach the user and let the hybrid chain try the next source.
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class WrongContents(ReleaseRejected):
    """The torrent's file list says it can't hold what was asked for. The
    reason is a whole sentence, it has nothing to do with the profile."""


# a client counts a torrent as finished for a moment after it got another file
_LOOKS = 10
_LOOK_EVERY = 0.5


def _is_finished(status) -> bool:
    return status is not None and (status.state in ('seeding', 'completed') or status.progress >= 1)


async def _get_the_new_file(adapter, torrent_id: str, before) -> None:
    """a finished torrent was given another file to download. wait until the
    client sees it has something to do again: read earlier, the song would be
    imported before it's there, and started earlier, qbittorrent's share limit
    stops it once more. then start it if it stands still. one that wasn't
    finished is left alone, somebody may have paused it on purpose."""
    if not _is_finished(before):
        return
    for _ in range(_LOOKS):
        await asyncio.sleep(_LOOK_EVERY)
        now = await adapter.get_status(torrent_id)
        if now is None or _is_finished(now):
            continue
        if now.state == 'paused':
            await adapter.resume(torrent_id)
        return
    # still finished: the file was there all along


async def add_torrent_smart(
    adapter: "TorrentClientAdapter",
    url_or_magnet: str,
    category: Optional[str] = None,
    save_path: Optional[str] = None,
    fallback_magnet: Optional[str] = None,
    verify_files=None,
    adopt_existing: bool = False,
    pick_files=None,
    selection: Optional[dict] = None,
) -> Optional[str]:
    """Add a release the way Sonarr/Radarr do: magnets go straight to the
    client; HTTP download links are fetched server-side and handed over as
    file bytes via ``add_torrent_file``. Falls back to the legacy URL handoff
    only when the server-side fetch fails, so setups where the client CAN
    reach the indexer keep working.

    ``fallback_magnet`` is the magnet for the SAME release, when the indexer
    offered both. Callers now prefer the .torrent URL (#1139: a magnet gives
    the client nothing but an info-hash, so a swarm it can't reach leaves it
    parked on "downloading metadata" forever), and this is what keeps that
    preference from being a downgrade — if the server-side fetch fails we use
    the magnet we already had instead of handing over a URL this process just
    proved it cannot reach.

    ``verify_files`` (#1149) is called with the .torrent's file-name list
    before the release is handed over, and raises ``ReleaseRejected`` when it
    says no. It runs HERE because this is where the payload already exists —
    checking in the caller would mean fetching the same .torrent twice. It is
    skipped when the payload never materialises (a magnet, or a fetch that
    failed): no file list is no evidence, and the caller's title-level check
    has already had its say.

    ``pick_files`` gets the .torrent's ``(name, size)`` list and returns the
    names to download, or None for all of them. A torrent this call adds is
    narrowed to those files; one the client already held is never narrowed
    (it may be the user's), the picked files are only switched back on.
    ``selection`` (a dict) is filled with ``keep``, ``sizes`` and ``applied``
    so the caller can import only what it asked for, and with ``private`` when
    the .torrent is a private tracker's.
    """
    from utils.logging_config import get_logger
    logger = get_logger('torrent.add')

    async def _adopt(info_hash):
        """``adopt_existing``: a torrent the client already holds is tracked,
        not re-added. clients refuse the duplicate, which read as a failed grab
        while the finished files sat in the client."""
        if not adopt_existing or not info_hash:
            return None
        found = await find_existing_torrent(adapter, info_hash)
        if found:
            logger.info("Torrent client already holds %s — adopting it", str(info_hash)[:12])
            return AdoptedRef(found)
        return None

    from core.torrent_clients.qbittorrent import _magnet_hash

    if not str(url_or_magnet or '').lower().startswith(('http://', 'https://')):
        adopted = await _adopt(_magnet_hash(url_or_magnet))
        if adopted:
            return adopted
        return await adapter.add_torrent(url_or_magnet, category=category, save_path=save_path)

    file_bytes, magnet = await _fetch_torrent_payload_async(url_or_magnet)
    if magnet:
        adopted = await _adopt(_magnet_hash(magnet))
        if adopted:
            return adopted
        return await adapter.add_torrent(magnet, category=category, save_path=save_path)
    async def _narrow(torrent_id, keep, *, only):
        if not torrent_id or not keep or not hasattr(adapter, 'set_wanted_files'):
            return False
        try:
            before = None if only or not hasattr(adapter, 'get_status') else await adapter.get_status(str(torrent_id))
            done = bool(await adapter.set_wanted_files(str(torrent_id), keep, only=only))
            if done and before is not None:
                await _get_the_new_file(adapter, str(torrent_id), before)
        except Exception as e:  # the grab still stands, just whole
            logger.warning("Could not pick files in torrent %s: %s", str(torrent_id)[:12], e)
            return False
        if not done:
            logger.info("Torrent %s: the client didn't take the file pick, downloading it whole",
                        str(torrent_id)[:12])
        return done

    if file_bytes is not None:
        from core.quality.torrent_contents import torrent_is_private
        private = torrent_is_private(file_bytes)
        if private and selection is not None:
            selection['private'] = True
        keep = None
        if pick_files is not None:
            from core.quality.torrent_contents import torrent_files
            listed = torrent_files(file_bytes)
            if listed:
                try:
                    keep = pick_files(listed)
                except ReleaseRejected:   # the song isn't in it
                    raise
                except Exception as e:
                    logger.warning("Torrent file pick failed, downloading it whole: %s", e)
                    keep = None
            if keep and selection is not None:
                selection['keep'] = list(keep)
                selection['sizes'] = {name: size for name, size in listed if name in keep}
            if keep and private:
                # a private tracker counts a partial download as a hit and run:
                # the whole torrent downloads, and the import still takes only
                # the picked files (the plugin reads selection['private'])
                logger.info("Torrent is private: downloading all of it, importing only %s", keep[0])
                keep = None
        if verify_files is not None:
            from core.quality.torrent_contents import torrent_file_names
            names = torrent_file_names(file_bytes)
            # None means the payload could not be parsed, which is not
            # evidence of anything — do not turn a decoder failure into a
            # blocked download.
            if names is not None:
                ok, reason = verify_files(names)
                if not ok:
                    raise ReleaseRejected(reason)
        from core.quality.torrent_contents import torrent_info_hash
        adopted = await _adopt(torrent_info_hash(file_bytes))
        if adopted:
            if keep:
                applied = await _narrow(adopted, keep, only=False)
                if selection is not None:
                    selection['applied'] = applied
            return adopted
        # narrowing is only for a torrent this call adds. clients answer a
        # duplicate add with the existing torrent's hash, so ask first.
        held_before = bool(keep) and bool(
            await find_existing_torrent(adapter, torrent_info_hash(file_bytes) or ''))
        added = await adapter.add_torrent_file(file_bytes, category=category, save_path=save_path)
        if keep and added:
            if held_before or isinstance(added, AdoptedRef):
                applied = await _narrow(added, keep, only=False)
            else:
                applied = await _narrow(added, keep, only=True)
                if applied:
                    logger.info("Torrent %s: downloading %d of its files: %s",
                                str(added)[:12], len(keep), keep[0])
            if selection is not None:
                selection['applied'] = applied
        return added

    if fallback_magnet:
        logger.warning(
            "Could not fetch the .torrent server-side from %s — falling back to the "
            "release's magnet link",
            _strip_query(url_or_magnet),
        )
        adopted = await _adopt(_magnet_hash(fallback_magnet))
        if adopted:
            return adopted
        return await adapter.add_torrent(fallback_magnet, category=category, save_path=save_path)

    from core.prowlarr_throttle import indexer_id_from_url, is_indexer_resting
    if is_indexer_resting(indexer_id_from_url(url_or_magnet)):
        # it just turned down the download (429): the client would be turned
        # down the same way, silently. not added; the next indexer is asked
        logger.warning("Not handing %s to the torrent client: its indexer is resting "
                       "after turning the download down (HTTP 429)", _strip_query(url_or_magnet))
        return None
    logger.warning(
        "Could not fetch the .torrent server-side from %s — handing the URL to the "
        "torrent client instead (the client must be able to reach that host itself)",
        _strip_query(url_or_magnet),
    )
    return await adapter.add_torrent(url_or_magnet, category=category, save_path=save_path)
