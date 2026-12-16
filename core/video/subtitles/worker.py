"""Phase 2 wanted-loop worker: periodically retries ``subtitle_wanted`` rows.

New imports still fetch immediately (the import hook); this loop is for retries —
rows that missed at import, rows created while keyless, rows whose backoff has
expired. It never hammers: per-row exponential backoff, a per-cycle batch cap, a
configurable interval, and a per-provider daily download quota.

Isolated: stdlib + the provider package + video_database; no music imports.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

_started = False
_lock = threading.Lock()
_thread: Optional[threading.Thread] = None
_stop_event = threading.Event()

#: A cycle never attempts more than this many rows (before backoff filtering).
DEFAULT_BATCH = 10
#: Minutes between cycles.
DEFAULT_INTERVAL_MIN = 30
#: OpenSubtitles free-tier downloads/day. Tunable via ``subtitle_daily_quota``.
DEFAULT_DAILY_QUOTA = 20


def backoff_hours(attempts: int) -> int:
    """1h, 2h, 4h … capped at 7 days. Pure — keep in sync with
    ``VideoDatabase._subtitle_backoff_hours``."""
    try:
        a = max(0, int(attempts))
    except (TypeError, ValueError):
        a = 0
    return min(2 ** a, 168)


def _parse_ts(raw) -> datetime | None:
    try:
        s = str(raw or "").strip()
        if not s:
            return None
        # SQLite datetime('now') → 'YYYY-MM-DD HH:MM:SS' (UTC, naive).
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def row_eligible(row: dict, now: datetime | None = None) -> bool:
    """True when the worker may attempt this row now. 'wanted' rows that were
    never attempted are always eligible; 'failed' rows wait out their backoff.
    Pure."""
    now = now or datetime.now(timezone.utc)
    try:
        attempts = int(row.get("attempts") or 0)
    except (TypeError, ValueError):
        attempts = 0
    if str(row.get("status") or "") == "wanted" and attempts == 0:
        return True
    last = _parse_ts(row.get("last_attempt_at"))
    if last is None:
        return True
    wait_hours = backoff_hours(attempts)
    return (now - last).total_seconds() >= wait_hours * 3600


def _resolve_file(db, row: dict):
    """(absolute_path | None, identity dict) for a wanted row.

    - ``download`` rows: the download's dest_path (absolute).
    - ``movie``/``episode`` rows: media_files stored path resolved against the
      library roots (``core.video.path_resolver``).
    Never raises."""
    try:
        info = db.subtitle_video_info(row.get("video_kind"), row.get("video_id"))
    except Exception:  # noqa: BLE001
        return None, {}
    identity: dict = {}
    for key in ("tmdb_id", "imdb_id", "season", "episode"):
        if info.get(key) is not None:
            identity[key] = info[key]
    dest = info.get("dest_path")
    if dest:
        # Download rows carry an absolute dest_path. If it's gone, do NOT
        # re-root tail segments against library roots — that can resolve to a
        # wrong same-named file and misattribute the subtitle. Unresolvable.
        if os.path.exists(str(dest)):
            return str(dest), identity
        return None, identity
    path = info.get("relative_path")
    if not path:
        return None, identity
    # media_files paths are the media server's view, usually absolute
    # (/mnt/plex/...), so they always go through the re-rooting resolver.
    try:
        from core.video.path_resolver import resolve_video_file_path, video_base_dirs
        resolved = resolve_video_file_path(str(path), video_base_dirs(db))
        return resolved, identity
    except Exception:  # noqa: BLE001
        return None, identity


def _maybe_rekey(db, row: dict, file_path: str | None) -> dict:
    """Lazy download→library re-key: if a download-keyed row's file now has a
    library row (media_files), move the wanted row onto it. Best-effort;
    returns the (possibly updated) row. Never raises."""
    try:
        if str(row.get("video_kind") or "") != "download" or not file_path:
            return row
        from core.video.path_resolver import video_base_dirs
        roots = video_base_dirs(db)
        rel = None
        for root in roots:
            root = str(root or "").rstrip("/\\")
            if not root:
                continue
            try:
                if os.path.commonpath([os.path.abspath(file_path),
                                       os.path.abspath(root)]) == os.path.abspath(root):
                    rel = os.path.relpath(file_path, root)
                    break
            except ValueError:
                continue
        if not rel:
            return row
        conn = db._get_connection()
        try:
            mf = conn.execute(
                "SELECT movie_id, episode_id FROM media_files WHERE relative_path=? "
                "ORDER BY id LIMIT 1", (rel,)).fetchone()
        finally:
            conn.close()
        if not mf:
            return row
        if mf["movie_id"]:
            new_kind, new_id = "movie", int(mf["movie_id"])
        elif mf["episode_id"]:
            new_kind, new_id = "episode", int(mf["episode_id"])
        else:
            return row
        moved = db.subtitle_rekey(row.get("video_id"), new_kind, new_id)
        if moved:
            row = dict(row)
            row["video_kind"], row["video_id"] = new_kind, new_id
    except Exception:  # noqa: BLE001 - re-key is hygiene, never fatal
        logger.exception("subtitle re-key failed for row %s", row.get("id"))
    return row


def _rekey_download_from_history(db, row: dict) -> dict | None:
    """Re-key a download-keyed row via the permanent download history.

    The download row itself may be gone (finished-download cleanup) while the
    file was ingested before the lazy re-key ran — but
    ``video_download_history`` still records the final placed path for the
    transient download id. When that path resolves under a library root to a
    ``media_files`` row, move the wanted rows onto the library row (the same
    ``_maybe_rekey`` the retry pass uses).

    Returns the updated row when it moved, else None. Never raises.
    """
    try:
        if str(row.get("video_kind") or "") != "download":
            return None
        conn = db._get_connection()
        try:
            h = conn.execute(
                "SELECT dest_path FROM video_download_history "
                "WHERE download_id=? AND outcome='completed' "
                "ORDER BY id DESC LIMIT 1",
                (int(row.get("video_id")),)).fetchone()
        finally:
            conn.close()
        dest = (h["dest_path"] if h else None) or None
        if not dest:
            return None
        new_row = _maybe_rekey(db, row, str(dest))
        if (str(new_row.get("video_kind") or ""),
                new_row.get("video_id")) != ("download", row.get("video_id")):
            return new_row
        return None
    except Exception:  # noqa: BLE001 - re-key is hygiene, never fatal
        return None


def quota_ok(db, provider_order, get_setting, quota_limit: int) -> bool:
    """True when at least one configured provider has daily quota left.

    Quota-exempt providers (Whisper — local, no network quota) always read as
    OK: a configured Whisper means the cycle is never blocked by an exhausted
    network quota. Never raises."""
    from .providers import iter_configured_providers, provider_is_quota_exempt
    try:
        configured = iter_configured_providers(provider_order, get_setting)
    except Exception:  # noqa: BLE001
        return True  # quota unreadable → don't block on it
    for pid, _provider in configured:
        if provider_is_quota_exempt(pid):
            return True
        try:
            if int(db.subtitle_quota_used(pid)) < quota_limit:
                return True
        except Exception:  # noqa: BLE001
            return True  # quota unreadable → don't block on it
    return False


def _hi_forced_pref(get_setting) -> str:
    """The ``subtitle_hi_forced`` setting, validated. Callers thread it onto
    ``SubtitleQuery.hi_forced_pref`` so scoring can prefer matching
    candidates. Never raises."""
    try:
        from .scoring import HI_FORCED_PREFS
        pref = str(get_setting("subtitle_hi_forced", "off") or "off").strip().lower()
        return pref if pref in HI_FORCED_PREFS else "off"
    except Exception:  # noqa: BLE001
        return "off"


def _maybe_autosync(text, file_path, provider_id, get_setting):
    """ffsubsync ``text`` against ``file_path``'s audio when the opt-in
    ``subtitle_autosync`` setting is on. Returns the synced text, or None to
    keep the original — a sync failure must never fail the download.
    Local providers (whisper/embedded — ``burns_network_quota = False``) are
    already perfectly timed, so they're skipped. Never raises."""
    try:
        if not bool(get_setting("subtitle_autosync", False)):
            return None
        from . import autosync as autosync_mod
        from .providers import provider_is_quota_exempt
        try:
            if provider_is_quota_exempt(provider_id):
                return None
        except Exception:  # noqa: BLE001
            pass
        synced = autosync_mod.sync_subtitle_text(text, file_path)
        return synced if synced and synced.strip() else None
    except Exception:  # noqa: BLE001 - sync never breaks a fetch
        return None


def run_cycle(db, settings, fs=None) -> dict:
    """One worker cycle: retry wanted/failed rows, then run the Phase 3 upgrade
    pass over 'have' rows. Returns stats. Never raises.

    ``settings`` is the normalized settings dict (needs ``download_subtitles``,
    ``subtitle_langs`` not needed here — rows carry their language).
    ``fs`` injects ``list_dir``/``write_text`` (defaults to the real filesystem).
    """
    stats = {"attempted": 0, "downloaded": 0, "missed": 0, "skipped": 0}
    try:
        settings = settings or {}
        if not settings.get("download_subtitles"):
            stats["skipped"] = "disabled"
            return stats
        try:
            batch = max(1, int(settings.get("subtitle_worker_batch", DEFAULT_BATCH)))
        except (TypeError, ValueError):
            batch = DEFAULT_BATCH
        try:
            quota_limit = max(1, int(settings.get("subtitle_daily_quota",
                                                  DEFAULT_DAILY_QUOTA)))
        except (TypeError, ValueError):
            quota_limit = DEFAULT_DAILY_QUOTA

        from . import (parse_provider_order, srt_name,
                       effective_subtitle_languages, SubtitleLookupError,
                       valid_lang_code, is_wanted_variant)
        from . import existing as existing_subs
        from .providers import fetch_subtitle_detailed
        from .providers.base import SubtitleQuery
        from .scoring import opensubtitles_hash

        provider_order = parse_provider_order(settings.get("subtitle_provider_order"))
        # Blob-first, top-level fallback (same as the import hook): Phase 2
        # tuning knobs (subtitle_min_score, …) live in the organization blob;
        # provider secrets (opensubtitles_api_key, …) live top-level.
        _top_get = getattr(db, "get_setting", None)
        if not callable(_top_get):
            _top_get = lambda k, d=None: d  # noqa: E731
        _blob = settings or {}
        def get_setting(k, d=None):  # noqa: E306
            if k in _blob:
                return _blob[k]
            return _top_get(k, d)

        now = datetime.now(timezone.utc)
        rows = db.subtitle_get_retryable(batch * 3)
        if fs is None:
            import os as _os

            class _RealFS:
                @staticmethod
                def list_dir(folder):
                    return _os.listdir(folder)

                @staticmethod
                def write_text(path, content):
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(content)

            fs = _RealFS()

        for row in rows:
            if stats["attempted"] >= batch:
                break
            if not row_eligible(row, now):
                continue
            if not quota_ok(db, provider_order, get_setting, quota_limit):
                logger.info("subtitle worker: daily quota exhausted, ending cycle")
                break
            video_kind = str(row.get("video_kind") or "")
            video_id = row.get("video_id")
            lang = str(row.get("language") or "en")
            hi = bool(row.get("hi"))
            forced = bool(row.get("forced"))

            # Orphan cleanup: if the source row (download/library) is provably
            # gone — not on transient DB errors (None) — drop the wanted rows
            # instead of retrying them forever.
            try:
                _exists = db.subtitle_source_exists(video_kind, video_id)
            except Exception:  # noqa: BLE001
                _exists = None
            if _exists is False:
                try:
                    db.subtitle_delete_for_video(video_kind, video_id)
                    db.subtitle_log_fetch(video_kind, video_id, lang, "error",
                                          provider="", hi=hi, forced=forced,
                                          candidate_title="orphaned row cleaned up")
                except Exception:  # noqa: BLE001
                    pass
                stats["missed"] += 1
                continue

            # Per-item language override: the import hook creates wanted rows
            # for the effective languages, but a later override (or global
            # subtitle_langs) change leaves residue rows for languages no
            # longer wanted — delete those instead of burning quota retrying
            # them (skipping would accumulate dead rows forever). The rows
            # are system-created (user_set=0); explicit user picks
            # (user_set=1) are never deleted.
            #
            # A transient override-lookup failure (SubtitleLookupError) means
            # the effective set is UNKNOWN — never delete on a degraded
            # lookup (mirrors the orphan check's None-means-unknown handling).
            if not row.get("user_set"):
                try:
                    _eff = effective_subtitle_languages(db, video_kind, video_id,
                                                        settings)
                except SubtitleLookupError:
                    _eff = None
                # a forced row is residue too once "also grab forced" is off
                if (_eff is not None and
                        lang.lower() not in {str(x).lower() for x in _eff}) \
                        or not is_wanted_variant(row, settings):
                    try:
                        db.subtitle_delete_row(video_kind, video_id, lang,
                                               hi=hi, forced=forced)
                    except Exception:  # noqa: BLE001 - cleanup is hygiene
                        pass
                    stats["skipped"] += 1
                    continue

            file_path, identity = _resolve_file(db, row)
            if not file_path or not os.path.exists(file_path):
                db.subtitle_mark(video_kind, video_id, lang, "failed",
                                 hi=hi, forced=forced)
                db.subtitle_log_fetch(video_kind, video_id, lang, "error",
                                      provider="", hi=hi, forced=forced,
                                      candidate_title="unresolvable file")
                stats["missed"] += 1
                continue

            # Lazy re-key: download rows whose file now has a library row move
            # onto it (Phase 1 residual).
            row = _maybe_rekey(db, row, file_path)
            video_kind = str(row.get("video_kind") or video_kind)
            video_id = row.get("video_id", video_id)

            # Filesystem boundary: a language code flows into the sidecar
            # filename. Codes are filtered at parse time, but a corrupt row
            # (legacy junk, or an explicit user pick with a bad code) must
            # never reach srt_name — skip it. user_set=0 junk is deleted by
            # the residue check above; explicit user picks are kept but never
            # fetched under a corrupt code.
            if not valid_lang_code(lang):
                stats["skipped"] += 1
                continue

            filename = os.path.basename(file_path)
            # "have it" check BEFORE any network fetch (bazarr rules): a
            # sidecar that landed between cycles, a differently-named one
            # (.eng.srt, .en.sdh.srt, an unlabeled movie.srt) or an embedded
            # track all count — mark 'have' without burning provider quota.
            name = srt_name(file_path, lang, hi=hi, forced=forced)
            folder = os.path.dirname(file_path)
            try:
                listing = [str(n) for n in (fs.list_dir(folder) or [])]
            except Exception:  # noqa: BLE001 - a failed listing just means "not there"
                listing = []
            if existing_subs.covered(
                    existing_subs.existing_tracks(file_path, get_setting, names=listing),
                    lang, hi=hi, forced=forced):
                db.subtitle_mark(video_kind, video_id, lang, "have",
                                 hi=hi, forced=forced, count_attempt=False)
                continue
            moviehash = opensubtitles_hash(file_path)
            query = SubtitleQuery(identity=dict(identity), language=lang,
                                  hi=hi, forced=forced,
                                  filename=filename, moviehash=moviehash,
                                  file_path=file_path,
                                  hi_forced_pref=_hi_forced_pref(get_setting))
            stats["attempted"] += 1
            def _quota_left(_pid):
                # Per-provider quota for the chain fetch: an exhausted
                # provider downloads nothing, even when a later provider
                # still has room. Unreadable → don't block.
                try:
                    return int(db.subtitle_quota_used(_pid)) < quota_limit
                except Exception:  # noqa: BLE001
                    return True
            def _bump(_pid):
                # Every successful provider.download() burns real quota — count
                # each one, not just the fetch, since several candidates can
                # burn quota before one succeeds. Quota-exempt providers
                # (Whisper — local transcription) never bump: they consume no
                # network quota.
                from .providers import provider_is_quota_exempt
                if provider_is_quota_exempt(_pid):
                    return
                try:
                    db.subtitle_quota_bump(str(_pid))
                except Exception:  # noqa: BLE001 - quota is accounting, never fatal
                    pass
            try:
                # whisper never runs in this chain: ai subtitles have their
                # own queue (see queue_after_miss below)
                text, pid, candidate, score = fetch_subtitle_detailed(
                    query, provider_order, get_setting, on_download=_bump,
                    quota_check=_quota_left, skip_background=True)
            except Exception:  # noqa: BLE001 - fetch is best-effort by contract
                text, pid, candidate, score = None, None, None, 0.0

            if text:
                # Opt-in auto-sync: shift the timings to the video's audio
                # before writing. A sync failure keeps the original text —
                # the download itself already succeeded.
                _synced = _maybe_autosync(text, file_path, pid, get_setting)
                if _synced:
                    text = _synced
                try:
                    fs.write_text(os.path.join(folder, name), text)
                except Exception:  # noqa: BLE001
                    logger.exception("subtitle worker: sidecar write failed for %s", name)
                    db.subtitle_mark(video_kind, video_id, lang, "failed",
                                     hi=hi, forced=forced)
                    db.subtitle_log_fetch(video_kind, video_id, lang, "error",
                                          provider=str(pid or ""), hi=hi, forced=forced)
                    stats["missed"] += 1
                    continue
                db.subtitle_mark(video_kind, video_id, lang, "have",
                                 hi=hi, forced=forced)
                db.subtitle_log_fetch(video_kind, video_id, lang, "downloaded",
                                      provider=str(pid or ""),
                                      candidate_title=getattr(candidate, "title", None),
                                      score=score, hi=hi, forced=forced)
                _retire_ai(db, file_path, lang, pid, forced)
                # Just evaluated: the fetch picked the best available candidate
                # seconds ago, so an upgrade re-search right now is pure
                # waste — start the upgrade re-check cooldown immediately.
                try:
                    db.subtitle_stamp_upgrade_check(video_kind, video_id, lang,
                                                    hi=hi, forced=forced)
                except Exception:  # noqa: BLE001 - the stamp is hygiene, never fatal
                    pass
                stats["downloaded"] += 1
            else:
                db.subtitle_mark(video_kind, video_id, lang, "failed",
                                 hi=hi, forced=forced)
                outcome = "below_threshold" if (score or 0) > 0 else "miss"
                db.subtitle_log_fetch(video_kind, video_id, lang, outcome,
                                      provider="", hi=hi, forced=forced,
                                      candidate_title=getattr(candidate, "title", None),
                                      score=score)
                stats["missed"] += 1
                # nothing human turned up in time: whisper makes one, on its
                # own queue (never inside this cycle)
                try:
                    from .ai.queue import queue_after_miss
                    if queue_after_miss(db, settings, dict(row, video_kind=video_kind,
                                                           video_id=video_id)):
                        stats["ai_queued"] = stats.get("ai_queued", 0) + 1
                except Exception:  # noqa: BLE001 - the ai queue is optional
                    logger.debug("ai subtitle queueing failed", exc_info=True)
        # Phase 3 upgrade pass: same cycle, one settings load, one quota view,
        # one daemon thread, one stats report. The retry pass runs first
        # because a MISSING subtitle outranks a BETTER one.
        try:
            _up = run_upgrade_cycle(db, settings, fs=fs)
        except Exception:  # noqa: BLE001 - run_upgrade_cycle never raises; belt and braces
            _up = {}
        stats["upgraded"] = int((_up or {}).get("upgraded") or 0)
        stats["upgrade_checked"] = int((_up or {}).get("checked") or 0)
        stats["upgrade_skipped"] = int((_up or {}).get("skipped") or 0)
        stats["requeued"] = int((_up or {}).get("requeued") or 0)
    except Exception:  # noqa: BLE001 - the worker never takes down the process
        logger.exception("subtitle worker cycle failed")
    return stats


#: Hours between upgrade re-checks of the same wanted row. A row that can't
#: beat the delta today is unlikely to beat it 30 minutes from now — without a
#: cooldown the upgrade pass would burn a provider search per row per cycle.
UPGRADE_COOLDOWN_HOURS = 24
#: Fallback when the subtitle_upgrade_min_delta setting is missing/garbage.
DEFAULT_UPGRADE_MIN_DELTA = 15.0


def _default_fs():
    import os as _os

    class _RealFS:
        @staticmethod
        def list_dir(folder):
            return _os.listdir(folder)

        @staticmethod
        def write_text(path, content):
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

    return _RealFS()


def _retire_ai(db, file_path, lang, provider_id, forced=False) -> int:
    """a human subtitle for ``lang`` was just written: the ai one beside it
    goes to the recycle bin. never raises."""
    try:
        from .ai.naming import default_discarder, is_ai_provider, retire_ai_sidecars
        if forced or is_ai_provider(provider_id):
            return 0
        return retire_ai_sidecars(file_path, lang, default_discarder(db))
    except Exception:  # noqa: BLE001 - tidying, never fatal
        return 0


def _upgrade_baseline(db, row, file_path, listing) -> float | None:
    """the score a new candidate has to beat. an ai subtitle (history from
    whisper, or only an ai sidecar on disk) counts as 0: any human subtitle
    that clears the min-score gate replaces it. None = unknown, skip."""
    from .ai.naming import ai_sidecars_for, is_ai_provider
    kind, vid = row.get("video_kind"), row.get("video_id")
    lang = str(row.get("language") or "en")
    hi, forced = bool(row.get("hi")), bool(row.get("forced"))
    latest = None
    try:
        latest = db.subtitle_latest_download(kind, vid, lang, hi=hi, forced=forced)
    except Exception:  # noqa: BLE001
        latest = None
    if latest is None:
        try:
            score = db.subtitle_latest_download_score(kind, vid, lang, hi=hi, forced=forced)
        except Exception:  # noqa: BLE001
            score = None
        latest = None if score is None else {"score": score, "provider": ""}
    if latest is not None and is_ai_provider(latest.get("provider")):
        return 0.0
    if not forced and file_path:
        try:
            ai_files = ai_sidecars_for(file_path, lang, names=listing)
        except Exception:  # noqa: BLE001
            ai_files = []
        if ai_files:
            from . import existing as existing_subs
            humans = [t for t in existing_subs.external_tracks(file_path, names=listing) if not t.ai]
            if not existing_subs.covered(humans, lang, hi=hi):
                return 0.0
    if latest is None or latest.get("score") is None:
        return None
    return float(latest["score"])


def _upgrade_min_delta(get_setting) -> float:
    try:
        return max(0.0, float(get_setting("subtitle_upgrade_min_delta",
                                          DEFAULT_UPGRADE_MIN_DELTA)))
    except (TypeError, ValueError):
        return DEFAULT_UPGRADE_MIN_DELTA


def run_upgrade_cycle(db, settings, fs=None) -> dict:
    """One upgrade pass over 'have' wanted rows. Returns stats. Never raises.

    For each ``subtitle_wanted`` row with status='have' AND user_set=0, the
    current subtitle's score is read from ``subtitle_fetch_history`` (the
    newest outcome='downloaded' row for that video×language×flags). When no
    history score exists the row is SKIPPED — never upgrade blind, we can't
    prove the new candidate is better than what the user has.

    Otherwise the scored search re-runs; when the best candidate scores at
    least ``current + subtitle_upgrade_min_delta`` (and clears the min-score
    gate) it is downloaded, the sidecar is replaced, the fetch is logged to
    history, and the row stays 'have'. user_set=1 rows (explicit user picks)
    are never touched. Upgrades go through the same per-provider daily quota
    gate and bump as normal fetches.

    ``settings`` is the normalized settings dict; ``fs`` injects
    ``list_dir``/``write_text`` (defaults to the real filesystem).
    """
    stats = {"checked": 0, "upgraded": 0, "skipped": 0, "requeued": 0}
    try:
        settings = settings or {}
        if not settings.get("download_subtitles"):
            return stats
        try:
            batch = max(1, int(settings.get("subtitle_worker_batch", DEFAULT_BATCH)))
        except (TypeError, ValueError):
            batch = DEFAULT_BATCH
        try:
            quota_limit = max(1, int(settings.get("subtitle_daily_quota",
                                                  DEFAULT_DAILY_QUOTA)))
        except (TypeError, ValueError):
            quota_limit = DEFAULT_DAILY_QUOTA

        from . import (parse_provider_order, srt_name,
                       effective_subtitle_languages, SubtitleLookupError,
                       valid_lang_code, is_wanted_variant)
        from . import existing as existing_subs
        from .providers import rank_candidates
        from .providers.base import SubtitleQuery
        from .scoring import opensubtitles_hash
        from .providers import provider_is_quota_exempt

        provider_order = parse_provider_order(settings.get("subtitle_provider_order"))
        # Blob-first, top-level fallback — same as run_cycle: Phase 2/3 tuning
        # knobs live in the organization blob, provider secrets top-level.
        _top_get = getattr(db, "get_setting", None)
        if not callable(_top_get):
            _top_get = lambda k, d=None: d  # noqa: E731
        _blob = settings or {}
        def get_setting(k, d=None):  # noqa: E306
            if k in _blob:
                return _blob[k]
            return _top_get(k, d)

        delta = _upgrade_min_delta(get_setting)
        if fs is None:
            fs = _default_fs()
        rows = db.subtitle_get_upgradable(batch, UPGRADE_COOLDOWN_HOURS,
                                          include_user_set=True)

        def _stamp(r):
            try:
                db.subtitle_stamp_upgrade_check(
                    r.get("video_kind"), r.get("video_id"), r.get("language"),
                    hi=bool(r.get("hi")), forced=bool(r.get("forced")))
            except Exception:  # noqa: BLE001 - the stamp is hygiene, never fatal
                pass

        for row in rows:
            video_kind = str(row.get("video_kind") or "")
            video_id = row.get("video_id")
            lang = str(row.get("language") or "en")
            hi = bool(row.get("hi"))
            forced = bool(row.get("forced"))

            # Orphan cleanup (parity with the retry pass): if the source row
            # (download/library) is provably gone — not on transient DB
            # errors (None) — drop the wanted rows instead of re-searching
            # them every 24h.
            try:
                _exists = db.subtitle_source_exists(video_kind, video_id)
            except Exception:  # noqa: BLE001
                _exists = None
            if _exists is False:
                # "Download row gone" ≠ "video gone": finished-download cleanup
                # can clear the row after ingest but before the lazy re-key
                # ran. The permanent download history still records the final
                # placed path — re-key onto the library row when it resolves,
                # instead of deleting 'have' state (subtitle_delete_for_video
                # deletes user_set rows too) as orphaned.
                _rekeyed = _rekey_download_from_history(db, row)
                if _rekeyed is not None:
                    row = _rekeyed
                    video_kind = str(row.get("video_kind") or video_kind)
                    video_id = row.get("video_id", video_id)
                else:
                    try:
                        db.subtitle_delete_for_video(video_kind, video_id)
                        db.subtitle_log_fetch(video_kind, video_id, lang, "error",
                                              provider="", hi=hi, forced=forced,
                                              candidate_title="orphaned row cleaned up")
                    except Exception:  # noqa: BLE001
                        pass
                    stats["skipped"] += 1
                    continue

            # Residue cleanup (parity with the retry pass): the language is
            # no longer in the effective set — the override (or the global
            # subtitle_langs) changed after this row was created. Delete the
            # system-created row instead of burning a provider search on it
            # every 24h. subtitle_get_upgradable only returns user_set=0
            # rows, so explicit user picks never reach this check.
            #
            # A transient override-lookup failure (SubtitleLookupError) means
            # the effective set is UNKNOWN — never delete on a degraded
            # lookup (mirrors the orphan check's None-means-unknown handling).
            if not row.get("user_set"):
                try:
                    _eff = effective_subtitle_languages(db, video_kind, video_id,
                                                        settings)
                except SubtitleLookupError:
                    _eff = None
                # a forced row is residue too once "also grab forced" is off
                if (_eff is not None and
                        lang.lower() not in {str(x).lower() for x in _eff}) \
                        or not is_wanted_variant(row, settings):
                    try:
                        db.subtitle_delete_row(video_kind, video_id, lang,
                                               hi=hi, forced=forced)
                    except Exception:  # noqa: BLE001 - cleanup is hygiene
                        pass
                    stats["skipped"] += 1
                    continue

            file_path, identity = _resolve_file(db, row)
            if not file_path or not os.path.exists(file_path):
                _stamp(row)
                stats["skipped"] += 1
                continue

            # Still there? (bazarr re-indexes on every scan.) A deleted
            # sidecar, a re-encoded file that lost its embedded track, or
            # embedded subs switched off — 'have' is a claim, re-check it.
            # Manual picks too: a gone pick is gone. Re-queued as 'wanted'
            # without an attempt, so the retry pass fetches it next cycle.
            try:
                _listing = [str(n) for n in (fs.list_dir(os.path.dirname(file_path)) or [])]
            except Exception:  # noqa: BLE001
                _listing = None
            if _listing is not None and not existing_subs.covered(
                    existing_subs.existing_tracks(file_path, get_setting, names=_listing),
                    lang, hi=hi, forced=forced):
                db.subtitle_mark(video_kind, video_id, lang, "wanted",
                                 hi=hi, forced=forced)
                db.subtitle_log_fetch(video_kind, video_id, lang, "miss",
                                      provider="", hi=hi, forced=forced,
                                      candidate_title="no longer on disk, re-queued")
                _stamp(row)
                stats["requeued"] += 1
                continue
            if row.get("user_set"):
                _stamp(row)  # explicit picks are verified, never upgraded
                continue

            # The baseline: the current subtitle's score from fetch history.
            current = _upgrade_baseline(db, row, file_path, _listing)
            if current is None:
                _stamp(row)
                stats["skipped"] += 1
                continue

            if not quota_ok(db, provider_order, get_setting, quota_limit):
                logger.info("subtitle upgrade: daily quota exhausted, ending pass")
                break

            filename = os.path.basename(file_path)
            moviehash = opensubtitles_hash(file_path)
            query = SubtitleQuery(identity=dict(identity), language=lang,
                                  hi=hi, forced=forced,
                                  filename=filename, moviehash=moviehash,
                                  file_path=file_path,
                                  hi_forced_pref=_hi_forced_pref(get_setting))
            stats["checked"] += 1
            try:
                ranked = rank_candidates(query, provider_order, get_setting)
            except Exception:  # noqa: BLE001 - ranking is best-effort
                ranked = []
            best_score = max((s for s, _p, _pr, _c in ranked), default=0.0)
            if not ranked or best_score < current + delta:
                # Nothing above the min-score gate, or not enough better —
                # keep what we have. The cooldown stamp stops us re-searching
                # this row every cycle.
                _stamp(row)
                stats["skipped"] += 1
                continue

            # Worth upgrading: download in rank order (provider priority, then
            # score), but only candidates that clear current + delta. Every
            # successful download burns quota exactly like a normal fetch.
            # Filesystem boundary (see run_cycle): a corrupt language code
            # must never reach the sidecar filename.
            if not valid_lang_code(lang):
                _stamp(row)
                stats["skipped"] += 1
                continue
            name = srt_name(file_path, lang, hi=hi, forced=forced)
            folder = os.path.dirname(file_path)
            upgraded = False
            for score, pid, provider, candidate in ranked:
                if score < current + delta:
                    continue
                # Per-provider quota (same as the fetch chain): an exhausted
                # provider is skipped, even mid-upgrade. Exempt (local)
                # providers never gate. Accounting never blocks a fetch.
                if not provider_is_quota_exempt(pid):
                    try:
                        if int(db.subtitle_quota_used(pid)) >= quota_limit:
                            continue
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    text = provider.download(candidate)
                except Exception:  # noqa: BLE001
                    continue
                if not text:
                    continue
                # Quota-exempt providers (Whisper — local transcription) never
                # burn network quota, even on the upgrade path.
                if not provider_is_quota_exempt(pid):
                    try:
                        db.subtitle_quota_bump(str(pid))
                    except Exception:  # noqa: BLE001 - quota is accounting, never fatal
                        pass
                # Opt-in auto-sync (same as the retry pass): a sync failure
                # keeps the original text.
                _synced = _maybe_autosync(text, file_path, pid, get_setting)
                if _synced:
                    text = _synced
                try:
                    fs.write_text(os.path.join(folder, name), text)
                except Exception:  # noqa: BLE001
                    logger.exception("subtitle upgrade: sidecar write failed for %s",
                                     name)
                    db.subtitle_log_fetch(video_kind, video_id, lang, "error",
                                          provider=str(pid or ""), hi=hi, forced=forced)
                    break
                db.subtitle_mark(video_kind, video_id, lang, "have",
                                 hi=hi, forced=forced)
                db.subtitle_log_fetch(video_kind, video_id, lang, "downloaded",
                                      provider=str(pid or ""),
                                      candidate_title=getattr(candidate, "title", None),
                                      score=score, hi=hi, forced=forced)
                _retire_ai(db, file_path, lang, pid, forced)
                upgraded = True
                break
            _stamp(row)
            if upgraded:
                stats["upgraded"] += 1
            else:
                db.subtitle_log_fetch(video_kind, video_id, lang, "miss",
                                      provider="", hi=hi, forced=forced,
                                      candidate_title="upgrade candidates failed to download",
                                      score=best_score)
                stats["skipped"] += 1
    except Exception:  # noqa: BLE001 - the worker never takes down the process
        logger.exception("subtitle upgrade cycle failed")
    return stats


# ── library gaps (the Missing Subtitles maintenance job) ────────────────────
# New imports get their wanted rows from the import hook; videos already in
# the library (or added straight to plex/jellyfin) get them from the Tools
# page's Missing Subtitles job, which runs these two on its schedule.


def subtitle_gaps(db, settings, kind: str, vid: int) -> dict | None:
    """What one library video is missing, read-only.

    ``{"missing": [(lang, hi, forced)], "covered": [(lang, hi, forced)]}`` —
    ``missing`` are wanted shapes (per-title overrides + the forced toggle)
    with no row yet and nothing on disk or embedded; ``covered`` are ones
    already there (any sidecar naming, or embedded) that aren't recorded as
    'have' yet. Shapes the worker already owns (a wanted/failed row) are in
    neither. None when the video file can't be resolved. Never raises."""
    try:
        from . import (effective_subtitle_languages, parse_langs,
                       valid_lang_code, SubtitleLookupError, wanted_variants)
        from . import existing as existing_subs
        file_path, _identity = _resolve_file(
            db, {"video_kind": kind, "video_id": vid})
        if not file_path or not os.path.exists(file_path):
            return None
        # Per-title language overrides win; an UNKNOWN set (transient lookup
        # failure) falls back to the global list — exactly what the import
        # hook does (the worker's residue check reconciles once lookups work).
        try:
            langs = effective_subtitle_languages(db, kind, vid, settings)
        except SubtitleLookupError:
            langs = parse_langs((settings or {}).get("subtitle_langs"))
        rows = db.subtitle_get_for_video(kind, vid)
        status = {(str(r.get("language") or "").lower(), bool(r.get("hi")),
                   bool(r.get("forced"))): str(r.get("status") or "") for r in rows}

        def _get(k, d=None):
            return (settings or {}).get(k, d)
        tracks = None  # probed lazily: nothing to check means no ffprobe
        out = {"missing": [], "covered": []}
        for lang, hi, forced in wanted_variants(langs, settings):
            if not valid_lang_code(lang):
                continue
            key = (str(lang).lower(), hi, forced)
            if status.get(key) in ("have", "wanted", "failed"):
                continue  # recorded, or the worker already owns it
            if tracks is None:
                tracks = existing_subs.existing_tracks(file_path, _get)
            if existing_subs.covered(tracks, lang, hi=hi, forced=forced):
                out["covered"].append(key)
            else:
                out["missing"].append(key)
        return out
    except Exception:  # noqa: BLE001
        logger.exception("subtitle gap check failed for %s %s", kind, vid)
        return None


def queue_gaps(db, kind: str, vid: int, gaps: dict) -> tuple[int, int]:
    """Apply ``subtitle_gaps``: create wanted rows for what's missing (the
    worker fetches them within quota) and record what's already there as
    'have' without an attempt. Returns (queued, marked_have). Never raises."""
    queued = marked = 0
    for lang, hi, forced in (gaps or {}).get("missing") or []:
        try:
            db.subtitle_want(kind, vid, lang, hi=hi, forced=forced)
            queued += 1
        except Exception:  # noqa: BLE001
            logger.exception("could not queue %s subtitles for %s %s", lang, kind, vid)
    for lang, hi, forced in (gaps or {}).get("covered") or []:
        try:
            db.subtitle_want(kind, vid, lang, hi=hi, forced=forced)
            db.subtitle_mark(kind, vid, lang, "have", hi=hi, forced=forced,
                             count_attempt=False)
            marked += 1
        except Exception:  # noqa: BLE001
            logger.exception("could not record %s subtitles for %s %s", lang, kind, vid)
    return queued, marked

def _load_settings(db) -> dict:
    try:
        from core.video import organization
        return organization.load(db)
    except Exception:  # noqa: BLE001
        try:
            from core.video import organization as _org
            return _org.default_settings()
        except Exception:  # noqa: BLE001
            return {}


def _run(db_provider, stop_event: Optional[threading.Event] = None) -> None:
    stop_event = stop_event or threading.Event()
    while not stop_event.is_set():
        try:
            from core.video import background_gate
            db = db_provider() if not background_gate.paused() else None
            if db is not None:
                settings = _load_settings(db)
                interval = settings.get("subtitle_worker_interval_min",
                                        DEFAULT_INTERVAL_MIN)
                run_cycle(db, settings)
            else:
                interval = DEFAULT_INTERVAL_MIN
        except Exception:  # noqa: BLE001
            logger.exception("subtitle worker cycle raised")
            interval = DEFAULT_INTERVAL_MIN
        try:
            wait_s = max(1, int(interval)) * 60
        except (TypeError, ValueError):
            wait_s = DEFAULT_INTERVAL_MIN * 60
        stop_event.wait(wait_s)


def ensure_started(db_provider) -> None:
    """Start the worker thread once (idempotent). Call when the video subsystem
    starts (alongside the download monitor). Settings are loaded from the DB
    each cycle, so changes take effect without a restart."""
    global _started, _thread, _stop_event
    from core import sides
    if sides.is_off("video"):   # the video side is off (#2783)
        return
    with _lock:
        if _started:
            return
        if _thread is not None and _thread.is_alive():
            return   # the last loop is still finishing its pass (review L1)
        _started = True
        _stop_event = threading.Event()
        _thread = threading.Thread(target=_run, args=(db_provider, _stop_event),
                                   daemon=True, name="subtitle-wanted-worker")
        _thread.start()


def stop(timeout: float = 5.0) -> bool:
    """stop the loop (#2783). a cycle in flight finishes first; True when gone."""
    global _started, _thread
    with _lock:
        t = _thread
        _stop_event.set()
        _started = False
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(timeout)
    # a loop still finishing its pass stays the running one (review L1): a
    # quick off and on must not start a second loop beside it
    with _lock:
        if _thread is t and (t is None or not t.is_alive()):
            _thread = None
    return t is None or not t.is_alive()


def is_running() -> bool:
    t = _thread
    return bool(t is not None and t.is_alive())


__all__ = ["ensure_started", "stop", "run_cycle", "run_upgrade_cycle", "row_eligible",
           "backoff_hours", "quota_ok", "subtitle_gaps", "queue_gaps"]
