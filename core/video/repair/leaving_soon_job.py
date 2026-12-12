"""Leaving Soon job (#2503): one pass of the Leaving Soon loop on the repair
worker's schedule (core/video/leaving_soon.py): titles that were watched,
requested, locked or kept come off the list, rules put new titles on it with
their date, and the titles whose date has come are acted on.

The job itself is on so the schedule exists; it does nothing until Leaving
Soon is switched on (Tools > Leaving Soon), and every rule starts switched
off. It never creates findings: the list, its dates and its history are the
Leaving Soon card's.
"""

from __future__ import annotations

from core.video.repair import register_job
from core.video.repair.base import JobContext, JobResult, VideoRepairJob


@register_job
class LeavingSoonJob(VideoRepairJob):
    job_id = "leaving_soon"
    display_name = "Leaving Soon"
    description = "Rules put titles on a dated Leaving Soon list; at the date they leave."
    help_text = ("Runs the Leaving Soon rules: anything watched, requested, locked or kept comes off "
                 "the list, new titles go on with their date, and titles whose date has come are "
                 "recycled, unfollowed or taken off the wishlist, as their rule says. Nothing happens "
                 "until Leaving Soon is switched on in its card.")
    icon = "⏳"
    default_enabled = True
    default_interval_hours = 6

    def scan(self, context: JobContext) -> JobResult:
        from core.video import leaving_soon
        out = leaving_soon.run(context.db)
        return JobResult(scanned=out["added"], auto_fixed=out["done"], errors=out["failed"],
                         skipped=out["rescued"])
