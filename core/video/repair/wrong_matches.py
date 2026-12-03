"""Wrong Matches job: library titles TMDB enrichment matched to another film.

the old matcher took TMDB's most popular hit for the server's title, so a
year-less "The Super" (2018, the year in its file name, an imdb id on the
row) became The Super Mario Galaxy Movie: its art, dates, collection and
rating. the matcher is fixed (core/video/enrichment/match_guard.py); this job
finds the titles it already got wrong and puts them right.

the first sweep on a server only lists what it finds (Boulder approves those
himself); once it has finished, later sweeps fix the sure ones on their own.

Scan: every matched title with a sign of a name-only match (no year, a year
its files or TMDB's dates disagree with, a TMDB id another row with a
different imdb id holds) is checked against TMDB by its stored id. wrong =
the years are more than one apart, or the imdb ids and the names disagree.
the right title comes from the row's imdb id (TMDB /find), else the
year-gated name search. found, unlocked and not padlocked: fixed on the spot
through the same Fix match path the Manage panel uses. anything else is a
finding for a person.

Fix (approve): re-point to the title the scan found, or with none found,
clear the match so the title reads unmatched instead of wrong. a title whose
identity the user locked is never touched.
"""

from __future__ import annotations

import collections
from typing import Optional

from core.video.enrichment.match_guard import (judge_match, path_year, resolve_year,
                                               split_title_year, years_agree)
from core.video.repair import register_job
from core.video.repair.base import JobContext, JobResult, VideoRepairJob
from utils.logging_config import get_logger

logger = get_logger("video.repair.wrong_matches")

FINDING_TYPE = "wrong_match"
# set once a first sweep finished. the first sweep on a server only lists, so
# the titles it finds are approved by a person; later sweeps fix the sure ones.
# lives in video_settings: one per server, not per profile
FIRST_PASS_KEY = "video_repair.wrong_matches.first_pass_done"
# the user's word on who a title is: never second-guessed
_IDENTITY_LOCKS = {"tmdb_id", "imdb_id", "tvdb_id"}


# ── the TMDB seams (tests swap these) ────────────────────────────────────────

def _tmdb_client():
    from core.video.enrichment.engine import get_video_enrichment_engine
    w = get_video_enrichment_engine().workers.get("tmdb")
    if not w or not getattr(w, "enabled", False):
        return None
    return w.client


def _identity(kind: str, tmdb_id) -> dict:
    """TMDB's name/year/aliases/imdb for a title (cached a day by the engine)"""
    from core.video.enrichment.engine import get_video_enrichment_engine
    return get_video_enrichment_engine().title_identity(kind, tmdb_id) or {}


def _find_by_ids(kind: str, imdb_id, tvdb_id) -> Optional[int]:
    client = _tmdb_client()
    return client.find_by_ids(kind, imdb_id, tvdb_id) if client else None


def _search_pick(kind: str, title, year) -> Optional[int]:
    client = _tmdb_client()
    return client.search_pick(kind, title, year)[0] if client else None


def _identify(db, kind: str, item_id: int, tmdb_id: int) -> dict:
    from core.video.identity import identify
    return identify(db, kind, item_id, tmdb_id)


# ── the decision ─────────────────────────────────────────────────────────────

def suspect_reasons(row: dict, shared: dict) -> list:
    """why a matched row might be a name-only guess, [] when nothing hints it.
    ``shared`` maps (kind, tmdb_id) -> the set of imdb ids rows holding it have."""
    reasons = []
    kind = row["kind"]
    title, title_year = split_title_year(row.get("title"))
    if row.get("year") is None and title_year is None:
        reasons.append("no year")
    py = path_year(row.get("title"), [row.get("path") or ""], include_file=(kind == "movie"))
    tmdb_year = row.get("tmdb_year")
    for label, y in (("year", row.get("year") or title_year), ("file year", py)):
        if y and tmdb_year and not years_agree(y, tmdb_year):
            reasons.append("%s %s vs TMDB %s" % (label, y, tmdb_year))
    if len(shared.get((kind, row.get("tmdb_id")), ())) > 1:
        reasons.append("TMDB id shared with another title")
    return reasons


def _row_year(row: dict):
    return resolve_year(row.get("year"), row.get("title"), [row.get("path") or ""],
                        include_file=(row["kind"] == "movie"))


def find_right(row: dict, year) -> tuple:
    """(tmdb id, how) for the title the row really is, or (None, None).
    the row's imdb (or a show's tvdb) id first, then the year-gated search.
    an answer that is the stored id, or that judges wrong itself, is none."""
    kind, stored = row["kind"], row.get("tmdb_id")
    tries = (("imdb id", lambda: _find_by_ids(kind, row.get("imdb_id"), row.get("tvdb_id"))),
             ("title and year", lambda: _search_pick(kind, row.get("title"), year)))
    for how, go in tries:
        tid = go()
        if tid is None or tid == stored:
            continue
        if how != "imdb id" and judge_match(row.get("title"), year, row.get("imdb_id"),
                                            _identity(kind, tid)) == "wrong":
            continue
        return tid, how
    return None, None


@register_job
class WrongMatchesJob(VideoRepairJob):
    job_id = "wrong_matches"
    display_name = "Wrong Matches"
    description = "Finds movies and shows matched to the wrong TMDB title and re-points them."
    help_text = ("Checks titles that may have been matched by name alone (no year, a "
                 "year that doesn't fit, a TMDB id another title has) against TMDB. "
                 "A wrong match is re-pointed to the right title from its IMDb id or "
                 "its name and year, the same way Fix match does. Titles you locked or "
                 "padlocked are listed for you instead, and a title whose match you "
                 "set yourself is never touched.")
    icon = "🎯"
    default_enabled = True
    default_interval_hours = 168
    default_settings = {"auto_fix": True, "check_all": False}
    setting_options = {"auto_fix": [True, False], "check_all": [False, True]}
    auto_fix = True
    finding_types = (FINDING_TYPE,)

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        if _tmdb_client() is None:
            # nothing can be checked without TMDB. no dismiss: the findings
            # stay as they were
            logger.info("wrong matches: TMDB isn't set up, skipping")
            result.skipped += 1
            return result
        settings = context.settings or {}
        first_pass = str(context.db.get_setting(FIRST_PASS_KEY) or "") != "1"
        auto = bool(settings.get("auto_fix", True)) and not first_pass
        check_all = bool(settings.get("check_all", False))
        rows = context.db.repair_match_rows()
        shared = collections.defaultdict(set)
        for r in rows:
            if r.get("imdb_id"):
                shared[(r["kind"], r["tmdb_id"])].add(r["imdb_id"])
        todo = []
        for r in rows:
            if _IDENTITY_LOCKS & set(r.get("locked_fields") or ()):
                continue
            reasons = suspect_reasons(r, shared)
            if reasons or check_all:
                todo.append((r, reasons))
        context.report(total=len(todo), phase="checking matches")
        valid = []
        for i, (r, reasons) in enumerate(todo, 1):
            context.check_stop()
            result.scanned += 1
            context.report(processed=i, current_item=r.get("title"))
            try:
                others = shared.get((r["kind"], r["tmdb_id"]), set()) - {r.get("imdb_id")}
                verdict = self._check(context, r, reasons, auto, result, others)
            except Exception:   # noqa: BLE001 - one title's lookup never stops the sweep
                logger.exception("wrong matches: check failed for %s %s", r["kind"], r["id"])
                result.errors += 1
                continue
            if verdict:
                valid.append(verdict)
        if result.errors == 0:
            context.db.repair_dismiss_absent(self.job_id, FINDING_TYPE, valid)
            if first_pass:
                context.db.set_setting(FIRST_PASS_KEY, "1")
        return result

    def _check(self, context: JobContext, r: dict, reasons: list, auto: bool,
               result: JobResult, others: frozenset = frozenset()) -> Optional[str]:
        """judge one row; fix it or file a finding. returns the finding's
        entity id when one stands, else None."""
        kind = r["kind"]
        ident = _identity(kind, r["tmdb_id"])
        if not ident:
            raise RuntimeError("TMDB didn't answer for %s %s" % (kind, r["tmdb_id"]))
        year = _row_year(r)
        verdict = judge_match(r.get("title"), year, r.get("imdb_id"), ident)
        # two films with the same name and year (Roommates, 2026) on one TMDB
        # id: the one whose imdb id TMDB lists is right, the other row isn't
        theirs = ident.get("imdb_id")
        if theirs and r.get("imdb_id") and theirs != r["imdb_id"] and theirs in others:
            verdict = "wrong"
        if verdict != "wrong":
            return None
        right, how = find_right(r, year)
        locked = sorted(set(r.get("locked_fields") or ()))
        hands_off = bool(r.get("hands_off"))
        if right is not None and auto and not locked and not hands_off:
            res = _identify(context.db, kind, r["id"], right)
            if res.get("success"):
                if r.get("imdb_id"):
                    context.db.forget_imdb_tmdb(r["imdb_id"], kind, r["tmdb_id"])
                result.auto_fixed += 1
                logger.info("wrong match fixed: %s %s '%s' %s -> %s (by %s)", kind, r["id"],
                            r.get("title"), r["tmdb_id"], right, how)
                return None
            logger.warning("wrong match: re-point failed for %s %s: %s", kind, r["id"],
                           res.get("error"))
        entity_id = "%s:%s:%s" % (kind, r["id"], r["tmdb_id"])
        wrong = ident.get("name") or "?"
        if ident.get("year"):
            wrong += " (%s)" % ident["year"]
        shown = r.get("title") or "?"
        if year:
            shown += " (%s)" % year
        if right is not None:
            desc = "matched to %s. the right one is TMDB %s (found by %s)" % (wrong, right, how)
        else:
            desc = "matched to %s. no sure match found, approving clears it" % wrong
        if locked or hands_off:
            desc += ". left for you: " + ("padlocked" if hands_off else "locked " + ", ".join(locked))
        context.create_finding(
            finding_type=FINDING_TYPE, severity="warning",
            entity_type=kind, entity_id=entity_id,
            title="%s is matched to %s" % (shown, wrong),
            description=desc,
            details={"kind": kind, "item_id": r["id"],
                     "movie_id": r["id"] if kind == "movie" else None,
                     "show_id": r["id"] if kind == "show" else None,
                     "title": r.get("title"), "year": year, "imdb_id": r.get("imdb_id"),
                     "tmdb_id": r["tmdb_id"], "wrong_title": ident.get("name"),
                     "wrong_year": ident.get("year"), "wrong_imdb_id": ident.get("imdb_id"),
                     "right_tmdb_id": right, "found_by": how, "reasons": reasons})
        return entity_id

    def fix(self, context: JobContext, finding: dict, fix_action=None) -> dict:
        d = finding.get("details") or {}
        kind, item_id = d.get("kind"), d.get("item_id")
        if kind not in ("movie", "show") or item_id is None:
            return {"success": False, "error": "finding has no title"}
        now = context.db.title_identity(kind, item_id)
        if not now:
            return {"success": False, "error": "That title isn't in your library anymore."}
        if _IDENTITY_LOCKS & set(now.get("locked_fields") or ()):
            return {"success": False, "error": "You set this title's match yourself, so it's left alone."}
        if now.get("tmdb_id") != d.get("tmdb_id"):
            # the match moved since the scan (a fix match, a rescan): nothing to undo
            return {"success": True, "action": "already_fixed",
                    "message": "%s already has a different match" % (d.get("title") or "The title")}
        right = d.get("right_tmdb_id")
        if right is not None:
            res = _identify(context.db, kind, item_id, right)
            if not res.get("success"):
                return {"success": False, "error": res.get("error") or "Couldn't re-point the match."}
            if d.get("imdb_id"):
                context.db.forget_imdb_tmdb(d["imdb_id"], kind, d.get("tmdb_id"))
            return {"success": True, "action": "rematched",
                    "message": "%s now points at %s" % (d.get("title") or "The title",
                                                        res.get("title") or "TMDB %s" % right)}
        if not context.db.rematch_item(kind, item_id, "tmdb", None):
            return {"success": False, "error": "Couldn't clear the match."}
        if d.get("imdb_id"):
            context.db.forget_imdb_tmdb(d["imdb_id"], kind, d.get("tmdb_id"))
        return {"success": True, "action": "cleared",
                "message": "%s is unmatched now. Fix match on its page picks the right one"
                           % (d.get("title") or "The title")}
