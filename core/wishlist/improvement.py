"""is a wish for a better copy than the one owned? (#2519)

an enhance, a quality-upgrade job, a library upgrade check: owning a copy
of the song is not what these asked for, so nothing that only proves
ownership (the import keeping the library's own copy, a quarantined
candidate being deleted) may clear them. a forced re-download is the same,
but that lives on the batch, so callers add it themselves."""

from __future__ import annotations

import json
from typing import Any


def is_improvement_source(source_info: Any) -> bool:
    """True for a wish whose source_info asks for a better copy. unreadable
    reads as one: keep the wish rather than guess it away."""
    try:
        if isinstance(source_info, str):
            source_info = json.loads(source_info) if source_info.strip() else {}
        if source_info is None:
            return False
        if not isinstance(source_info, dict):
            return True
        from core.library2.upgrade_attempts import is_upgrade_wish
        return bool(source_info.get("enhance")
                    or source_info.get("job") == "quality_upgrade"
                    or is_upgrade_wish(source_info))
    except Exception:  # noqa: BLE001
        return True


__all__ = ["is_improvement_source"]
