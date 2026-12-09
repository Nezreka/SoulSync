"""Orphaned Downloads job (#2502): on a schedule, what the Download cleanup
card does by hand. Files and folders in your torrent clients' download
folders that no torrent claims any more, unchanged for ``older_than_days``,
go to that folder's recycle folder (core/video/orphan_downloads.py). Never a
delete, never something on the ignore list or still downloading.

Off until switched on: by hand, Tools > Download cleanup shows the list
first and recycles what you pick.
"""

from __future__ import annotations

from core.video.repair import register_job
from core.video.repair.base import JobContext, JobResult, VideoRepairJob


def _int(settings, key, default) -> int:
    try:
        return max(1, int(settings.get(key, default)))
    except (TypeError, ValueError):
        return default


@register_job
class OrphanedDownloadsJob(VideoRepairJob):
    job_id = "orphaned_downloads"
    display_name = "Orphaned Downloads"
    description = "Recycles what's left in your torrent clients' download folders that no torrent claims."
    help_text = ("Looks in every download folder your torrent clients report and recycles the files and "
                 "folders no torrent in that client claims any more, once they've sat unchanged for the "
                 "days you pick. They go to a .soulsync_recycle folder inside that download folder, never "
                 "deleted, and Tools > Download cleanup can put one back. A client that can't be asked is "
                 "skipped, and anything on the download ignore list is left alone.")
    icon = "🧹"
    default_enabled = False
    default_interval_hours = 24
    default_settings = {"older_than_days": 14}
    setting_options = {"older_than_days": [3, 7, 14, 30, 60, 90]}

    def scan(self, context: JobContext) -> JobResult:
        from core.video import orphan_downloads
        days = _int(context.settings, "older_than_days", 14)
        found = orphan_downloads.find(context.db, older_than_days=days)
        res = orphan_downloads.recycle(context.db, [i["path"] for i in found["items"]], older_than_days=days)
        return JobResult(scanned=len(found["items"]), auto_fixed=res["moved"], errors=len(res["errors"]))
