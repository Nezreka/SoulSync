"""the usenet post-import cleanup (take an imported job out of the client,
and its files if asked), for the sides that must not import core.downloads:
audiobooks stay out of music's download state. the helper itself holds no
state; it lives in core/downloads/remove_completed.py and this is its door."""

from core.downloads.remove_completed import (  # noqa: F401 - re-exported
    FILES,
    HISTORY,
    MODES,
    OFF,
    normalize,
    remove_imported_job,
)
