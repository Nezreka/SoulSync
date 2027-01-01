"""a song of a soundcloud playlist that no catalog knows: a remix, an edit, a
live set. searching for its name finds something else or nothing, but the
playlist named one upload, and that one can be downloaded as it is
(core/wishlist/soundcloud_exact)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("discovery.exact_upload")


def _downloads() -> bool:
    """soundcloud is one of the places this server downloads from"""
    try:
        from core.download_orchestrator import get_download_orchestrator
        from core.wishlist.soundcloud_exact import source_state
        return source_state(get_download_orchestrator())[0]
    except Exception:  # noqa: BLE001 - then it's searched for like any other
        logger.debug("couldn't ask for the download sources", exc_info=True)
        return False


def exact_upload(source: Any, track_id: Any, extra: Any, title: str, artist: str, duration_ms: Any,
                 image_url: Any = None) -> Optional[Dict[str, Any]]:
    """what to keep for a song nothing was found for, or None to guess on"""
    upload = extra.get("upload") if isinstance(extra, dict) else None
    sid = str(track_id or "")
    if source != "soundcloud" or not isinstance(upload, dict) or not sid.isdigit():
        return None
    if not upload.get("url") or not upload.get("whole") or not _downloads():
        return None
    from core.wishlist.soundcloud_exact import EXACT_SOURCE, build_payload
    payload = build_payload(SimpleNamespace(duration=int(duration_ms or 0), _source_metadata={
        "track_id": sid, "permalink_url": upload["url"], "uploader": upload.get("uploader"),
        "upload_title": upload.get("title") or title, "artwork_url": image_url or ""}),
        upload["url"], title=title, artists=[artist], added_via="playlist")
    return {"discovered": True, "exact_upload": True, "wing_it_fallback": False, "provider": EXACT_SOURCE,
            "confidence": 1.0, "matched_data": payload}
