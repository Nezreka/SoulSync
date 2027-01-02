"""Usenet client adapter contract.

``UsenetClientAdapter`` mirrors ``TorrentClientAdapter`` in shape so
the download plugin layer can reuse the same dispatch pattern.
Differences from the torrent side:

- No magnet URI equivalent — usenet jobs are always ``.nzb`` files
  or URLs that resolve to one.
- No seed/peer counts — usenet is a download-only protocol.
- Status values reflect usenet semantics: ``downloading`` /
  ``extracting`` / ``verifying`` / ``repairing`` / ``completed`` /
  ``failed`` / ``paused``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Protocol, runtime_checkable


@dataclass
class UsenetStatus:
    """Adapter-uniform view of one usenet job.

    Field semantics:
    - ``state`` is one of: ``queued`` | ``downloading`` | ``extracting``
      | ``verifying`` | ``repairing`` | ``completed`` | ``failed`` |
      ``paused``. Each adapter maps its native names to this set.
    - ``progress`` is 0.0–1.0 across the entire job (download + par2 +
      unpack), so a job stalled at the verify step still shows < 1.0.
    """

    id: str                          # SAB nzo_id / NZBGet NZBID
    name: str
    state: str
    progress: float
    size: int                        # total size in bytes
    downloaded: int                  # bytes downloaded so far
    download_speed: int              # bytes/sec
    eta: Optional[int] = None        # seconds, None if unknown
    save_path: Optional[str] = None
    # In-progress / pre-move directory (SAB ``incomplete_path``). Kept
    # SEPARATE from ``save_path`` on purpose: it points at the staging
    # dir SAB uses BEFORE its post-process move, so it must never be
    # treated as the final path on a normal completion. The poll loops
    # only fall back to it as a LAST RESORT — after waiting the full
    # completed-but-no-save_path window — to recover the (#721) case
    # where SAB finished, the files are physically on disk, but the
    # final ``storage`` field never lands. See ``poll_album_download``.
    incomplete_path: Optional[str] = None
    category: Optional[str] = None
    files: Optional[List[str]] = None
    error: Optional[str] = None
    # True only when the job is waiting its turn behind other jobs: SAB
    # ``Queued``/``Idle``, or nothing downloaded yet with an unpaused job ahead
    # of it in SAB's queue (a live SAB reported every waiting slot as
    # ``Downloading``). ``state`` can't carry it: the adapters fold waiting in
    # with grabbing/propagating, which can hang and must stay stall-timed.
    # Adapters that can't tell leave it False.
    waiting_in_queue: bool = False
    # True while the client isn't working on this job by its own choice, though
    # nothing else says so: the whole client is paused (by hand, on a schedule,
    # out of quota or disk, while it unpacks another job) and still lists the
    # job as ``Downloading``, or the post is given time to spread
    # (``Propagating``). never a stall, however long it takes
    held_back: bool = False
    # True while the client is still fetching the NZB for a job it has just
    # been handed (SAB's ``Grabbing`` placeholder). The job's files are not in
    # yet, and SAB lists the job in neither its queue nor its history while it
    # adds them, so a gap right after this is expected. Adapters that can't
    # tell leave it False.
    fetching_nzb: bool = False
    # False when the client doesn't report this job's own speed (SABnzbd's
    # queue has none per slot): a speed floor (#2502) is never applied to it
    speed_known: bool = True
    # True when a person removed the job in the client (SAB's ``Deleted``):
    # it ends the grab, but says nothing bad about the release itself
    removed_by_user: bool = False


@runtime_checkable
class UsenetClientAdapter(Protocol):
    """Structural contract every usenet-client adapter implements."""

    def is_configured(self) -> bool: ...

    async def check_connection(self) -> bool: ...

    async def add_nzb(
        self,
        url_or_bytes,
        category: Optional[str] = None,
        save_path: Optional[str] = None,
    ) -> Optional[str]:
        """Hand the usenet client either a ``.nzb`` HTTP URL (``str``)
        or the raw payload (``bytes``). Returns the client-side job id
        on success, ``None`` on failure."""
        ...

    async def get_status(self, job_id: str) -> Optional[UsenetStatus]: ...

    async def get_all(self) -> List[UsenetStatus]: ...

    async def remove(self, job_id: str, delete_files: bool = False) -> bool: ...

    async def pause(self, job_id: str) -> bool: ...

    async def resume(self, job_id: str) -> bool: ...
