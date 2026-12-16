"""when has a game download stopped making progress: a clock on the row, in
wall-clock time, the way core/video/stall.py keeps it.

the old games clock lived in memory on time.monotonic: every restart started it
again, and any 0.1% move reset it, so a nearly dead torrent that trickled a few
bytes an hour, or a magnet that never got its metadata, sat "downloading"
forever (Boulder: "many torrent downloads are stuck but it seems to wait
forever and not try another option").

a torrent is judged on what the client says about it:

- no metadata (size still 0) for ``no_metadata_min``: a dead magnet
- no seeds and no peers for ``dead_min``
- the client's own "stalled" state for ``dead_min``
- too slow for ``dead_min``: the AVERAGE speed since the last good stretch is
  under ``min_kbps``, or at that speed it would take more than
  ``max_eta_days``. it's an average over the whole stretch, so a trickle can't
  reset the clock the way one moved byte did before

a torrent the client holds back (its own queue, a recheck, paused by hand)
holds the clock: nothing is wrong with the release.

soulseek and usenet keep their rules (a peer's queue 30 min, started then
nothing 15 min, usenet 120 min of no progress) on the same stored clock.

pure: no db, no clock of its own. the caller passes ``now`` (epoch seconds)
and writes the returned patch to the row.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# a stretch must last this long before its average speed counts as healthy:
# shorter, and one burst reads as a working torrent
SAMPLE_SECONDS = 600

SOULSEEK_QUEUED_MIN = 30   # waiting in a Soulseek peer's upload queue
SOULSEEK_MIN = 15          # started, then nothing arrives
USENET_MIN = 120           # usenet: no progress at all
GONE_MIN = 120             # the client no longer has it (it may be restarting)

DEFAULT_SNOOZE_HOURS = 6

# kinds that mean the client is holding it back: the clock holds still
HELD_KINDS = frozenset({"queued", "paused"})

STATUS_COLUMNS = ("progress_at", "progress_mark", "stuck_since", "stuck_kind")


@dataclass(frozen=True)
class StallRules:
    no_metadata_min: int = 20
    dead_min: int = 45
    min_kbps: float = 1.0
    max_eta_days: float = 3.0
    max_attempts: int = 5


@dataclass(frozen=True)
class Reading:
    """one look at a torrent in its client"""
    bytes_done: int = 0
    size: int = 0
    seeders: int = 0
    peers: int = 0
    state: str = "downloading"
    paused: bool = False
    added_on: float | None = None


@dataclass
class Verdict:
    kind: str | None = None          # None: moving fine (or too early to say)
    stuck_for: float = 0.0           # seconds on the clock that counts
    limit: float | None = None       # seconds before it's given up
    give_up: bool = False
    reason: str | None = None
    patch: dict[str, Any] = field(default_factory=dict)


def ts(value: Any) -> float | None:
    """epoch seconds from a stored number or an sqlite / iso stamp (UTC).
    unreadable is None: no clock, never 'stuck forever'"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("Z", "+00:00").replace(" ", "T", 1)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _mins(seconds: float) -> int:
    return int(max(0.0, seconds) // 60)


def _clock_start(row: dict, since: float) -> float:
    snooze = ts(row.get("stall_snoozed_until"))
    return max(since, snooze) if snooze else since


def snoozed(row: dict, now: float) -> bool:
    until = ts(row.get("stall_snoozed_until"))
    return bool(until and until > now)


def judge_torrent(row: dict, reading: Reading, rules: StallRules, now: float) -> Verdict:
    """the verdict on one torrent this tick, and what to store on its row"""
    patch: dict[str, Any] = {}
    done = max(0, int(reading.bytes_done or 0))
    mark_at = ts(row.get("progress_at"))
    mark = row.get("progress_mark")
    if mark_at is None:
        # a new row, or one from before the clock was stored (backfill): its
        # stretch began when the client added it, or when it was grabbed,
        # with nothing downloaded then. a torrent stuck for days is judged on
        # this tick, not after another full wait
        mark_at = reading.added_on or ts(row.get("created_at")) or now
        mark_at = min(mark_at, now)
        mark = 0
        patch.update(progress_at=mark_at, progress_mark=0)
    elif mark is None:
        # "keep waiting" cleared the baseline: this reading is the new one
        mark = done
        patch["progress_mark"] = done

    if reading.paused or reading.state == "queued":
        kind = "paused" if reading.paused else "queued"
        patch.update(progress_at=now, progress_mark=done, stuck_since=None, stuck_kind=kind)
        return Verdict(kind=kind, patch=patch)

    mark = _num(mark)
    elapsed = max(0.0, now - mark_at)
    gained = max(0.0, done - mark)
    avg = gained / elapsed if elapsed > 0 else 0.0
    size = max(0, int(reading.size or 0))
    has_meta = size > 0
    floor = max(0.0, _num(rules.min_kbps)) * 1024
    eta_cap = max(0.0, _num(rules.max_eta_days)) * 86400
    too_slow = avg < floor
    remaining = max(0, size - done)
    too_long = eta_cap > 0 and remaining > 0 and (avg <= 0 or remaining / avg > eta_cap)

    if has_meta and elapsed >= SAMPLE_SECONDS and gained > 0 and not too_slow and not too_long:
        # a good stretch: the clock starts again from here
        patch.update(progress_at=now, progress_mark=done, stuck_since=None, stuck_kind=None)
        return Verdict(patch=patch)

    if not has_meta:
        kind = "no_metadata"
    elif reading.state == "stalled":
        kind = "client_stalled"
    elif int(reading.seeders or 0) <= 0 and int(reading.peers or 0) <= 0:
        kind = "no_peers"
    elif elapsed >= SAMPLE_SECONDS and too_slow:
        kind = "slow"
    elif elapsed >= SAMPLE_SECONDS and too_long:
        kind = "too_long"
    else:
        kind = None

    if kind is None:
        if row.get("stuck_since") is not None or row.get("stuck_kind") is not None:
            patch.update(stuck_since=None, stuck_kind=None)
        return Verdict(patch=patch)

    # stuck since the last good stretch, kept across restarts. it is not
    # reset by a kind changing (no peers, then the client calls it stalled)
    since = ts(row.get("stuck_since"))
    if since is None:
        since = mark_at
        patch["stuck_since"] = since
    if row.get("stuck_kind") != kind:
        patch["stuck_kind"] = kind
    limit_min = rules.no_metadata_min if kind == "no_metadata" else rules.dead_min
    start = _clock_start(row, since)
    stuck_for = max(0.0, now - start)
    if not limit_min or int(limit_min) <= 0:
        return Verdict(kind=kind, stuck_for=stuck_for, patch=patch)
    limit = float(limit_min) * 60
    give_up = stuck_for >= limit and not snoozed(row, now)
    reason = torrent_reason(kind, stuck_for, rules, avg) if give_up else None
    return Verdict(kind=kind, stuck_for=stuck_for, limit=limit, give_up=give_up,
                   reason=reason, patch=patch)


def torrent_reason(kind: str, seconds: float, rules: StallRules, avg_bps: float = 0.0) -> str:
    m = _mins(seconds)
    if kind == "no_metadata":
        return f"No metadata after {m} min (a dead magnet)"
    if kind == "no_peers":
        return f"No seeds or peers for {m} min"
    if kind == "client_stalled":
        return f"Stalled in the download client for {m} min"
    if kind == "slow":
        return f"Under {_fmt(rules.min_kbps)} KB/s on average for {m} min"
    if kind == "too_long":
        return (f"Would take over {_fmt(rules.max_eta_days)} days at "
                f"{avg_bps / 1024:.1f} KB/s, for {m} min")
    return f"No progress for {m} min"


def judge_progress(row: dict, pct: float, state: str, limit_min: float, now: float) -> Verdict:
    """the old rule for Soulseek, usenet and a download the client lost: no
    0.1% move (or no change of state) for ``limit_min``. the clock is the
    row's, so a restart no longer starts it again"""
    patch: dict[str, Any] = {}
    mark_at = ts(row.get("progress_at"))
    mark = row.get("progress_mark")
    moved = mark is None or abs(_num(mark) - pct) >= 0.1 or row.get("stuck_kind") != state
    if mark_at is None:
        # backfill: from when it was grabbed
        mark_at = min(ts(row.get("created_at")) or now, now)
        patch.update(progress_at=mark_at, progress_mark=pct, stuck_kind=state)
    elif moved:
        patch.update(progress_at=now, progress_mark=pct, stuck_kind=state, stuck_since=None)
        return Verdict(patch=patch)
    start = _clock_start(row, mark_at)
    stuck_for = max(0.0, now - start)
    limit = float(limit_min) * 60
    give_up = stuck_for >= limit and not snoozed(row, now)
    kind = "peer_queue" if state == "queued" else "no_progress"
    if stuck_for >= SAMPLE_SECONDS and row.get("stuck_since") is None:
        patch["stuck_since"] = mark_at
    reason = None
    if give_up:
        m = _mins(stuck_for)
        reason = (f"Stuck in the peer's queue for {m} minutes" if state == "queued"
                  else f"No progress for {m} minutes")
    return Verdict(kind=kind if stuck_for >= SAMPLE_SECONDS else None, stuck_for=stuck_for,
                   limit=limit, give_up=give_up, reason=reason, patch=patch)


def _fmt(v: Any) -> str:
    f = _num(v)
    return str(int(f)) if f.is_integer() else f"{f:.1f}"


def _span(seconds: float) -> str:
    m = _mins(seconds)
    if m < 60:
        return f"{m} min"
    h, rest = divmod(m, 60)
    return f"{h} h {rest} min" if rest else f"{h} h"


_KIND_LABEL = {
    "no_metadata": "No metadata",
    "no_peers": "No peers",
    "client_stalled": "Stalled in the client",
    "slow": "Barely moving",
    "too_long": "Far too slow",
    "peer_queue": "Queued by the peer",
    "no_progress": "No progress",
}


def _limit_min(kind: str, source: str, rules: StallRules) -> float:
    if source == "torrent":
        return float(rules.no_metadata_min if kind == "no_metadata" else rules.dead_min)
    if source == "soulseek":
        return float(SOULSEEK_QUEUED_MIN if kind == "peer_queue" else SOULSEEK_MIN)
    return float(USENET_MIN)


def describe(row: dict, rules: StallRules, now: float) -> dict[str, Any] | None:
    """the plain words for a download's stall state, for the Downloads page:
    "No peers for 32 min, trying another release in 13 min". None when there
    is nothing to say"""
    status = str(row.get("status") or "")
    attempt = max(1, int(_num(row.get("attempt"), 1)))
    if status in ("failed", "cancelled") and int(_num(row.get("blocklisted"))):
        return {"kind": "gave_up", "text": f"Stalled, tried {attempt} release{'s' if attempt != 1 else ''}",
                "attempt": attempt, "snoozed": False, "can_snooze": False}
    if status not in ("queued", "downloading"):
        return None
    kind = row.get("stuck_kind")
    if row.get("source") != "torrent" and kind:
        # soulseek / usenet keep the transfer's state there, not a kind
        kind = "peer_queue" if kind == "queued" else "no_progress"
    if kind == "queued":
        return {"kind": kind, "text": "Waiting in the download client's queue",
                "attempt": attempt, "snoozed": False, "can_snooze": False}
    if kind == "paused":
        return {"kind": kind, "text": "Paused in the download client",
                "attempt": attempt, "snoozed": False, "can_snooze": False}
    since = ts(row.get("stuck_since"))
    if not kind or kind not in _KIND_LABEL or since is None:
        return None
    label = _KIND_LABEL[kind]
    stuck_for = max(0.0, now - since)
    text = f"{label} for {_span(stuck_for)}"
    until = ts(row.get("stall_snoozed_until"))
    if until and until > now:
        text += f", keeping it another {_span(until - now)}"
        return {"kind": kind, "text": text, "attempt": attempt, "snoozed": True, "can_snooze": True}
    limit_min = _limit_min(str(kind), str(row.get("source") or ""), rules)
    if limit_min > 0:
        left = _clock_start(row, since) + limit_min * 60 - now
        last = bool(rules.max_attempts) and attempt >= int(rules.max_attempts)
        what = "giving up for now" if last else "trying another release"
        text += f", {what} in {_span(left)}" if left >= 60 else f", {what} now"
    return {"kind": kind, "text": text, "attempt": attempt, "snoozed": False, "can_snooze": True}


__all__ = ["StallRules", "Reading", "Verdict", "judge_torrent", "judge_progress", "describe",
           "torrent_reason", "snoozed", "ts", "SAMPLE_SECONDS", "SOULSEEK_QUEUED_MIN",
           "SOULSEEK_MIN", "USENET_MIN", "GONE_MIN", "DEFAULT_SNOOZE_HOURS", "HELD_KINDS"]
