"""Provider ID Check (#2786).

SoulSync finds an artist by provider id before name, which is right for
"P!nk" and "Pink". But one wrong id on an artist renames every later
download credited to it: Deezer's 2912 is Alan Menken, and stored on "Ship's
Chorus" it filed and tagged a whole soundtrack under them (#2784).

This job compares each artist's stored provider ids with the provider's own
name for them: the names the library stored with the id, and for a Deezer id
with none, Deezer's answer (a few a run, kept in the metadata cache). A name
the artist could be (spelling aside, an alias, a collab or longer billing) is
theirs. Anything else is a finding to look at. Approving it takes the id off
the artist, the same as Unmatch, and gives it to the library artist of that
name when there is one without an id from that provider. Dismiss it when the
id is right: a renamed artist, or a spelling the library keeps on purpose.
Nothing changes until a finding is approved.
"""

from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob
from utils.logging_config import get_logger

logger = get_logger("repair_job.provider_id_check")

_LABELS = {"deezer": "Deezer", "spotify": "Spotify", "tidal": "Tidal", "discogs": "Discogs",
           "jiosaavn": "JioSaavn", "itunes": "iTunes", "qobuz": "Qobuz", "amazon": "Amazon"}


@register_job
class ProviderIdCheckJob(RepairJob):
    job_id = 'provider_id_check'
    display_name = 'Provider ID Check'
    description = "Finds artists holding a provider id the provider gives another artist's name"
    help_text = (
        "Every artist's provider ids (Deezer, Spotify, Tidal, ...) are compared with the "
        "provider's own name for that id. SoulSync finds artists by id first, so one wrong id "
        "renames every later download credited to it.\n\n"
        "- A finding names the id, what the provider calls it and the artist holding it.\n"
        "- Approve to take the id off that artist (the same as Unmatch). When the library has "
        "an artist of the provider's name with no id from that provider, it gets the id.\n"
        "- Dismiss when the id is right: a renamed artist, or a spelling you keep.\n\n"
        "Names come from what the library already stored. A Deezer id with no stored name is "
        "looked up, a few each run. Nothing on disk is touched."
    )
    icon = 'repair-icon-consistency'
    default_enabled = True
    default_interval_hours = 168
    auto_fix = False
    # Deezer asks a run
    fetch_limit = 50

    def estimate_scope(self, context: JobContext) -> int:
        try:
            from contextlib import closing
            with closing(context.db._get_connection()) as conn:
                return int(conn.execute("SELECT COUNT(*) FROM lib2_artists").fetchone()[0])
        except Exception:  # noqa: BLE001
            return 0

    def scan(self, context: JobContext) -> JobResult:
        from contextlib import closing

        from core.library2.artist_id_names import deezer_artist_name, provider_id_findings
        result = JobResult()
        try:
            with closing(context.db._get_connection()) as conn:
                found = provider_id_findings(conn, fetch_name=deezer_artist_name,
                                             fetch_limit=self.fetch_limit,
                                             should_stop=context.check_stop)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Provider ID Check could not read the artists: %s", exc, exc_info=True)
            result.errors += 1
            return result
        for item in found:
            result.scanned += 1
            if not context.create_finding:
                continue
            label = _LABELS.get(item['provider'], item['provider'].title())
            other = item.get('other_artist_name')
            moves = f" It goes to the library's \"{other}\"." if other else ""
            if context.create_finding(
                    job_id=self.job_id, finding_type='provider_id_mismatch',
                    severity='warning' if item.get('proof') else 'info',
                    entity_type='artist', entity_id=f"lib2:{item['artist_id']}", file_path=None,
                    title=(f"{label} id {item['provider_id']} is \"{item['provider_name']}\", "
                           f"stored on \"{item['artist_name']}\""),
                    description=(
                        f"{label} calls {item['provider_id']} \"{item['provider_name']}\". "
                        f"\"{item['artist_name']}\" holds it, so downloads credited to "
                        f"\"{item['provider_name']}\" are filed and named after them. Approve to "
                        f"take the id off \"{item['artist_name']}\".{moves} Dismiss if it is "
                        f"theirs (a renamed artist, or a spelling you keep)."),
                    details={**item, 'library_v2_native': True,
                             'library_v2': {'artist_id': item['artist_id']}}):
                result.findings_created += 1
            else:
                result.findings_skipped_dedup += 1
        return result
