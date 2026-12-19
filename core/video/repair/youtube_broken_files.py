"""YouTube Broken Files job — downloaded videos whose file isn't whole.

Dec 17: two downloads of the same video wrote one file, and the result was
filed into the library broken (an mp4 whose mdat size was garbage). The Shield
refused to play it. New downloads are now checked before they are filed
(core.video.media_integrity); this job finds the ones that landed before that.

Scan: every remembered YouTube download (the ledger) whose file is on disk gets
the same structure walk the download check uses: the top-level mp4 atoms / mkv
elements must add up to the file size. Reads a few bytes per atom, never the
video, so a whole library scans quickly over SMB. No ffprobe here.

Fix (approve, bulk works): download it again. The broken file is NOT deleted
first. The new download is verified before it is filed, lands on the same path
and replaces the broken one; if the name changed, the old file is removed only
after the new one is in place, and only if it is still broken.
"""

from __future__ import annotations

import os

from core.video.media_integrity import check_structure
from core.video.repair import register_job
from core.video.repair.base import JobContext, JobResult, VideoRepairJob
from utils.logging_config import get_logger

logger = get_logger("video.repair.youtube_broken_files")


@register_job
class YoutubeBrokenFilesJob(VideoRepairJob):
    job_id = "youtube_broken_files"
    display_name = "YouTube Broken Files"
    description = "Finds downloaded YouTube videos whose file is damaged and won't play."
    help_text = ("Checks the structure of every downloaded YouTube video: the parts "
                 "of an mp4 or mkv file have to add up to the file's size. A file that "
                 "doesn't is damaged (players refuse it or stop part way). Approving "
                 "downloads the video again. The damaged file stays until the new one "
                 "has downloaded and checked out, then the new one replaces it.")
    icon = "🧨"
    default_enabled = False
    default_interval_hours = 168
    default_settings = {}
    setting_options = {}
    auto_fix = False
    finding_types = ("youtube_broken_file",)

    def estimate_scope(self, context: JobContext) -> int:
        return len(context.db.youtube_ledger_rows() or [])

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        root = str(context.db.get_setting("youtube_path") or "").strip()
        if root and not os.path.isdir(root):
            raise RuntimeError(f"YouTube folder unreachable ({root}) — aborted, nothing flagged")
        rows = context.db.youtube_ledger_rows() or []
        context.report(total=len(rows), phase="checking files")
        valid, seen = [], set()
        for i, r in enumerate(rows, 1):
            context.check_stop()
            context.report(processed=i, current_item=r.get("title"))
            path = r.get("dest_path")
            key = os.path.normcase(str(path or ""))
            if not path or key in seen or not os.path.isfile(path):
                continue                     # a missing file is the ghosts job's
            seen.add(key)
            result.scanned += 1
            problem = check_structure(path)
            if not problem:
                continue
            entity = f"ytb:{r['media_id']}"
            valid.append(entity)
            context.create_finding(
                finding_type="youtube_broken_file", severity="warning",
                entity_type="youtube_video", entity_id=entity,
                title=f"{r.get('title') or r['media_id']} — damaged file",
                description=problem, file_path=path,
                details={"history_id": r["id"], "media_id": r["media_id"],
                         "title": r.get("title"), "channel_id": r.get("channel_id"),
                         "dest_path": path, "published_at": r.get("published_at"),
                         "problem": problem,
                         "thumb_url": f"https://i.ytimg.com/vi/{r['media_id']}/hqdefault.jpg"})
        if result.errors == 0:
            context.db.repair_dismiss_absent(self.job_id, "youtube_broken_file", valid)
        return result

    def fix(self, context: JobContext, finding: dict, fix_action=None) -> dict:
        d = finding.get("details") or {}
        path, vid = d.get("dest_path"), d.get("media_id")
        if not vid:
            return {"success": False, "error": "finding has no video id"}
        if path and os.path.isfile(path) and not check_structure(path):
            return {"success": False, "error": "the file reads fine now — re-run the scan"}
        root = str(context.db.get_setting("youtube_path") or "").strip()
        if not root:
            return {"success": False, "error": "set the YouTube library folder first"}
        meta = (context.db.get_channel_meta(d.get("channel_id")) or {}) if d.get("channel_id") else {}
        from core.automation.handlers.video_process_youtube_wishlist import _default_enqueue
        row_id = _default_enqueue({
            "video_id": vid, "video_title": d.get("title"),
            "channel_id": d.get("channel_id"), "channel_title": meta.get("title"),
            "published_at": d.get("published_at"),
            "thumbnail_url": d.get("thumb_url"),
        }, root, extra_ctx={"replace_path": path} if path else None)
        if row_id is None:
            return {"success": False, "error": "not queued: the disk-space guard held it back"}
        try:
            from api.video import get_video_db
            from core.video.youtube_download import start_next_queued
            start_next_queued(get_video_db)
        except Exception:   # noqa: BLE001 - the pump picks it up on its next tick anyway
            logger.debug("youtube broken file: pump kick failed", exc_info=True)
        return {"success": True, "action": "queued",
                "message": f"Downloading {d.get('title') or vid} again — the damaged file "
                           "is replaced once the new one checks out"}
