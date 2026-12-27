"""Metadata Check: metadata that contradicts what is on disk.

A stored provider id can be the artist's own remix, instrumental or live take.
The artist is right, so nothing looked wrong, and the next refresh wrote that
recording's title, length and year over the song's. This job asks what the
writers are asked too (``core.library2.integrity``): is the match the recording
on disk, did a title become another version, did an album's year move later,
did one run rewrite a large part of the library?

It reads the catalogue, the stored file tags and the history. No provider is
asked and no file is opened. Approving a finding heals the catalogue, Re-tag
and Reorganize then look at the files by their own settings.

An artist matched to a namesake is no finding, the library can't tell by itself.
The ones nothing speaks for go back to the source's worker, which looks at the
pages and puts the match right or takes it off (``artist_page_search``). So do
the ones whose page was never read (``artist_page_reads``).

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

from contextlib import closing
from typing import Any, Dict, List

from core.downloads.decisions import format_duration
from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob, artist_scoped_subjects, scope_findings_only
from utils.logging_config import get_logger

logger = get_logger("repair_job.metadata_integrity")

SONG, ALBUM, RUN = "wrong_recording", "changed_release_facts", "mass_metadata_change"

_FIELDS = {"title": "title", "year": "year", "release_date": "release date", "duration": "length",
           "track_number": "track number", "disc_number": "disc number", "album_type": "album type"}


def _song_words(found: Dict[str, Any]) -> str:
    words = []
    for stranger in found["strangers"]:
        its = f"\"{stranger['title']}\"" if stranger["title"] else "a song"
        long = f" ({format_duration(stranger['duration_ms'])})" if stranger["duration_ms"] else ""
        words.append(f"Its {stranger['service']} match is {its}{long}, another recording than the file.")
    if "title" in found:
        words.append(f"Title: \"{found['title']['now']}\" goes back to \"{found['title']['was']}\".")
    if "duration" in found:
        words.append(f"Length: {format_duration(found['duration']['now'])} becomes the file's "
                     f"{format_duration(found['duration']['was'])}.")
    return " ".join(words)


@register_job
class MetadataIntegrityJob(RepairJob):
    job_id = "metadata_integrity"
    display_name = "Metadata Check"
    description = "Finds titles, lengths, dates and matches that belong to another recording or release"
    help_text = (
        "Compares what SoulSync says about a song with the song on disk, and with what it said before.\n\n"
        "- A match that is the artist's remix, instrumental or live version of your song, and the title or "
        "length it brought along. Approve to take the match off and put the title and length back.\n"
        "- An album whose title became another edition's, or whose year moved later. Approve to put back what "
        "the history has.\n"
        "- A run that replaced a great many titles, lengths and dates at once. Approve to take all of those "
        "back, what the run filled in stays.\n\n"
        "An artist whose page at a source may be a namesake's is looked at again by that source's worker. It "
        "compares what is on the page with what you have, and with the other sources. So is one whose page "
        "couldn't be read yet, or that has a picture you would rather have (Preferred artist picture sources). "
        "Up to 100 artists a day at Spotify and 500 at every other source.\n\n"
        "Everything else comes from what the library already knows. No provider is asked and no file is opened. "
        "Library Re-tag and Library Reorganize look at the files afterwards, by their own settings."
    )
    icon = "repair-icon-consistency"
    default_enabled = True
    default_interval_hours = 24
    auto_fix = False
    supports_file_scope = True

    def estimate_scope(self, context: JobContext) -> int:
        from core.library2.integrity import songs
        with closing(context.db._get_connection()) as conn:
            return len(songs(conn))

    def scan(self, context: JobContext) -> JobResult:
        from core.library2 import integrity
        result = JobResult()
        with closing(context.db._get_connection()) as conn:
            subjects = _subjects(context, conn)
            of_albums = {subject["album_id"]: {**subject, "id": subject["album_id"], "title": subject["album"]}
                         for subject in subjects}
            releases = [of_albums[album_id] for album_id in integrity.albums(conn) if album_id in of_albums]
            for subject in subjects:
                if context.check_stop() or context.wait_if_paused():
                    return result
                result.scanned += 1
                if context.update_progress and result.scanned % 100 == 0:
                    context.update_progress(result.scanned, len(subjects))
                found = integrity.look_at_song(conn, subject["id"])
                if found:
                    self._report(context, result, SONG, "track", subject, found,
                                 f"Another recording · {subject['artist_name']} - {(found.get('title') or {}).get('was') or subject['title']}",
                                 _song_words(found), "warning" if "title" in found or "duration" in found else "info")
            for subject in releases:
                if context.check_stop():
                    return result
                found = integrity.look_at_album(conn, subject["id"])
                if found:
                    self._report(context, result, ALBUM, "album", subject, found,
                                 f"Another release's facts · {subject['artist_name']} - {subject['title']}",
                                 " ".join(f"The {_FIELDS[c['field']]} was {c['was']} and became {c['now']}."
                                          for c in found["changes"]), "warning")
            if not scope_findings_only(context):
                asked = integrity.ask_for_artists(conn, sorted({subject["artist_id"] for subject in subjects
                                                                if subject["artist_id"]}),
                                                  lambda: context.check_stop() or context.wait_if_paused())
                conn.commit()
                if asked and context.report_progress:
                    context.report_progress(log_line=f"{asked} artists are looked at again by their sources: "
                                                     "nothing says yet that the pages are theirs, or the pages "
                                                     "weren't read", log_type="info")
                if not context.scope:
                    for run in integrity.mass_changes(conn):
                        self._report_run(context, result, run)
        return result

    def _report(self, context: JobContext, result: JobResult, finding_type: str, kind: str, subject: Dict[str, Any],
                found: Dict[str, Any], title: str, description: str, severity: str) -> None:
        if not context.create_finding:
            return
        ids = {"artist_id": subject["artist_id"], "album_id": subject["album_id"]}
        if kind == "track":
            ids["track_id"] = subject["id"]
        self._count(result, context.create_finding(
            job_id=self.job_id, finding_type=finding_type, severity=severity, entity_type=kind,
            entity_id=f"lib2:{subject['id']}", file_path=None, title=title, description=description,
            details={**found, "artist": subject["artist_name"], "album_title": subject["album"],
                     "library_v2_native": True, "library_v2": ids}))

    def _report_run(self, context: JobContext, result: JobResult, run: Dict[str, Any]) -> None:
        if not context.create_finding:
            return
        what = ", ".join(f"{count} × {name.replace('_', ' ')}" for name, count in
                         sorted(run["replaced"].items(), key=lambda item: -item[1]))
        self._count(result, context.create_finding(
            job_id=self.job_id, finding_type=RUN, severity="warning", entity_type="run",
            entity_id=run["run_id"], file_path=None,
            title=f"One run rewrote {sum(run['replaced'].values())} values · {run['writer']}",
            description=(f"{run['writer']} replaced {what} between {run['started_at']} and {run['ended_at']} (UTC). "
                         "If you didn't mean it to, approve to put all of them back. Dismiss when it was right."),
            details=run))

    @staticmethod
    def _count(result: JobResult, created: Any) -> None:
        if created:
            result.findings_created += 1
        else:
            result.findings_skipped_dedup += 1


def _subjects(context: JobContext, conn: Any) -> List[Dict[str, Any]]:
    """each song on disk that this run is about, with the names a finding shows"""
    rows = conn.execute(
        "SELECT t.id, t.title, al.id AS album_id, al.title AS album, ar.id AS artist_id, ar.name AS artist_name, f.path"
        "  FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id JOIN lib2_albums al ON al.id=t.album_id"
        "  LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
        " WHERE COALESCE(f.file_state,'active')='active' ORDER BY t.id, f.id").fetchall()
    return list({row["id"]: row for row in artist_scoped_subjects(context, [dict(row) for row in rows])}.values())


def apply(db: Any, entity_type: str, entity_id: Any, details: Dict[str, Any]) -> Dict[str, Any]:
    """heal what one finding is about, a track, an album or a run. the
    catalogue only: ``tracks`` are the songs whose files may have to follow"""
    from core.library2 import integrity
    details = details or {}
    gone = {"success": False, "stale": True, "error": "Nothing is left to put right here"}
    with closing(db._get_connection()) as conn:
        try:
            if entity_type == "run":
                done = integrity.take_run_back(conn, str(entity_id))
                conn.commit()
                if not done["reverted"]:
                    return gone
                since = f", {len(done['changed_since'])} have changed since and stay" if done["changed_since"] else ""
                locked = f", {len(done['locked'])} are locked" if done["locked"] else ""
                return {"success": True, "action": "run_taken_back", "tracks": done["tracks"],
                        "message": f"{len(done['reverted'])} values put back{since}{locked}"}
            row_id = int(str(entity_id).removeprefix("lib2:"))
            put_right = integrity.put_song_right if entity_type == "track" else integrity.put_album_right
            found = put_right(conn, row_id, seen=details)
            conn.commit()
        except ValueError as exc:
            conn.rollback()
            return {"success": False, "stale": True, "error": str(exc)}
    if found is None:
        return gone
    if entity_type == "track":
        off = [stranger["service"] for stranger in found["strangers"]]
        words = [f"{' and '.join(off)} match taken off"] if off else []
        words += [f"{_FIELDS[field]} put back" for field in ("title", "duration") if field in found]
        # the matches and the length are in no file's name or tags
        tracks = [row_id] if "title" in found else []
    else:
        words = [f"{_FIELDS[change['field']]} put back" for change in found["changes"]]
        tracks = found["tracks"]
    return {"success": True, "action": "metadata_put_right", "tracks": tracks, "message": ", ".join(words)}


__all__ = ["ALBUM", "RUN", "SONG", "MetadataIntegrityJob", "apply"]
