"""when has a game download stopped making progress: a clock on the row, in
wall-clock time, the way core/video/stall.py keeps it.

the old games clock lived in memory on time.monotonic: every restart started it
again, and any 0.1% move reset it, so a nearly dead torrent that trickled a few
bytes an hour, or a magnet that never got its metadata, sat "downloading"
forever (Boulder: "many torrent downloads are stuck but it seems to wait
forever and not try another option").

a torrent is judged on what the client says about it:

- no metadata (size still 0) for ``no_metadata_min``: a dead magnet
- no seeds and no peers (the client's own "stalled" state counts only then)
  for ``dead_min``
- too slow for ``dead_min``: bytes arriving under ``min_kbps`` on average
  since the last good stretch, so a trickle can't reset the clock. a torrent
  with peers whose bytes keep coming above that floor is never too slow,
  however big it is. ``max_eta_days`` (off by default) adds "would take too
  long", never for a set pack

a torrent the client holds back (its own queue, a recheck, paused by hand)
holds the clock: nothing is wrong with the release.

soulseek and usenet keep their rules (a peer's queue 30 min, started then
nothing 15 min, usenet 120 min of no progress) on the same stored clock.

downtime is never stuck time. the clock only counts time SoulSync watched:
``last_checked_at`` is stored each look, and a gap longer than a few minutes
(a restart, a reboot, a power cut) moves the clock on by the gap. a row with
no clock yet (one from before this was stored, or one switching between the
torrent and the percent rules) starts it from this look, never from its age,
so an upgrade can't give up on a healthy download. the one exception: a
magnet that has had no metadata and not a byte since the client added it is
judged from then.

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

# a gap between two looks longer than this is downtime, not stuck time (the
# monitor looks every 3 seconds while anything is active)
GAP_SECONDS = 300

# after the process starts, nothing is given up on for this long: the client
# may still be finding its peers again
STARTUP_GRACE_SECONDS = 600

# the first start with the stall clock: an hour before anything is given up
UPGRADE_GRACE_SECONDS = 3600

# at most this many downloads are given up on in any one minute (the poll
# runs every few seconds: a per-poll cap let the end of a grace clear the
# whole list within seconds)
MAX_GIVE_UPS_PER_MINUTE = 3

SOULSEEK_QUEUED_MIN = 30   # waiting in a Soulseek peer's upload queue
SOULSEEK_MIN = 15          # started, then nothing arrives
USENET_MIN = 120           # usenet: no progress at all
GONE_MIN = 120             # the client no longer has it (it may be restarting)

DEFAULT_SNOOZE_HOURS = 6

# kinds that mean the client is holding it back: the clock holds still
HELD_KINDS = frozenset({"queued", "paused"})
# kinds that say nothing about the release's data: a slow but real download
# keeps its files when it's given up on. any other kind keeps them too once a
# byte has arrived (a rare release at 90% whose seeder is offline isn't dead):
# only a release that never sent a byte loses its data
KEEP_FILES_KINDS = frozenset({"slow", "too_long"})

UNIT_BYTES = "bytes"   # the torrent rules measure bytes
UNIT_PCT = "pct"       # the progress rules measure percent


@dataclass(frozen=True)
class StallRules:
    no_metadata_min: int = 20
    dead_min: int = 45
    min_kbps: float = 1.0
    max_eta_days: float = 0.0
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
    keep_files: bool = False         # given up on, but its data is kept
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


def _prelude(row: dict, now: float, unit: str) -> tuple[dict, dict, bool]:
    """(the row as the rules should see it, the patch so far, a fresh clock).

    a fresh clock: no clock yet, or the other rules' clock (percent vs bytes,
    whose marks don't compare). downtime: a gap since the last look moves
    every stored time on by the gap"""
    view = dict(row)
    patch: dict[str, Any] = {"last_checked_at": now}
    if ts(row.get("progress_at")) is None or (row.get("clock_unit") or None) != unit:
        return view, patch, True
    last = ts(row.get("last_checked_at"))
    if last is not None and now - last > GAP_SECONDS:
        gap = now - last
        for col in ("progress_at", "stuck_since", "stall_snoozed_until"):
            t = ts(row.get(col))
            if t is not None and (col != "stall_snoozed_until" or t > last):
                view[col] = t + gap
                patch[col] = t + gap
    return view, patch, False


def judge_torrent(row: dict, reading: Reading, rules: StallRules, now: float) -> Verdict:
    """the verdict on one torrent this tick, and what to store on its row"""
    done = max(0, int(reading.bytes_done or 0))
    size = max(0, int(reading.size or 0))
    has_meta = size > 0
    row, patch, fresh = _prelude(row, now, UNIT_BYTES)
    if fresh:
        # this look is the baseline: never the row's age, which on an upgrade
        # gave up on healthy downloads averaged over their whole life
        patch.update(progress_at=now, progress_mark=done, stuck_since=None, stuck_kind=None,
                     clock_unit=UNIT_BYTES)
        added = reading.added_on
        if not has_meta and done == 0 and added and added < now:
            # a magnet with no metadata and not a byte since it was added has
            # been dead since then, whatever SoulSync knew
            patch.update(progress_at=added, stuck_since=added, stuck_kind="no_metadata")
        row = {**row, **patch}

    if reading.paused or reading.state == "queued":
        kind = "paused" if reading.paused else "queued"
        patch.update(progress_at=now, progress_mark=done, stuck_since=None, stuck_kind=kind)
        return Verdict(kind=kind, patch=patch)

    mark_at = ts(row.get("progress_at")) or now
    mark = _num(row.get("progress_mark"))
    elapsed = max(0.0, now - mark_at)
    gained = max(0.0, done - mark)
    avg = gained / elapsed if elapsed > 0 else 0.0
    floor = max(0.0, _num(rules.min_kbps)) * 1024
    arriving = gained > 0 and avg >= floor
    has_peers = int(reading.seeders or 0) > 0 or int(reading.peers or 0) > 0
    eta_cap = max(0.0, _num(rules.max_eta_days)) * 86400
    remaining = max(0, size - done)
    too_long = (eta_cap > 0 and not row.get("is_set_pack") and remaining > 0
                and (avg <= 0 or remaining / avg > eta_cap))
    if has_peers and arriving:
        # peers and bytes coming in above the floor: working, however big
        too_long = False

    if has_meta and elapsed >= SAMPLE_SECONDS and arriving and not too_long:
        # a good stretch: the clock starts again from here
        patch.update(progress_at=now, progress_mark=done, stuck_since=None, stuck_kind=None)
        return Verdict(patch=patch)

    if not has_meta:
        kind = "no_metadata"
    elif not has_peers and not arriving:
        # the client's "stalled" (also any state qbittorrent adds that the
        # adapter doesn't know) counts only with nobody to download from
        kind = "client_stalled" if reading.state == "stalled" else "no_peers"
    elif elapsed >= SAMPLE_SECONDS and not arriving:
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
    # reset by a kind changing (no peers, then too slow)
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
                   reason=reason, keep_files=kind in KEEP_FILES_KINDS or done > 0, patch=patch)


def torrent_reason(kind: str, seconds: float, rules: StallRules, avg_bps: float = 0.0) -> str:
    m = _mins(seconds)
    if kind == "no_metadata":
        return f"No metadata after {m} min (a dead magnet)"
    if kind == "no_peers":
        return f"No seeds or peers for {m} min"
    if kind == "client_stalled":
        return f"Stalled in the download client with no seeds or peers for {m} min"
    if kind == "slow":
        return f"Under {_fmt(rules.min_kbps)} KB/s on average for {m} min"
    if kind == "too_long":
        return (f"Would take over {_fmt(rules.max_eta_days)} days at "
                f"{avg_bps / 1024:.1f} KB/s, for {m} min")
    return f"No progress for {m} min"


def judge_progress(row: dict, pct: float, state: str, limit_min: float, now: float,
                   *, held: str | None = None) -> Verdict:
    """the old rule for Soulseek, usenet and a download the client lost: no
    0.1% move (or no change of state) for ``limit_min``. the clock is the
    row's, so a restart no longer starts it again; a row with no clock yet
    starts it now (counted as a move). ``held`` ('queued' or 'paused'): the
    client is holding it back (a long SAB queue), so the clock holds still"""
    row, patch, fresh = _prelude(row, now, UNIT_PCT)
    if held:
        patch.update(progress_at=now, progress_mark=pct, stuck_kind=held, stuck_since=None,
                     clock_unit=UNIT_PCT)
        return Verdict(kind=held, patch=patch)
    mark = row.get("progress_mark")
    if fresh or mark is None or abs(_num(mark) - pct) >= 0.1 or row.get("stuck_kind") != state:
        patch.update(progress_at=now, progress_mark=pct, stuck_kind=state, stuck_since=None,
                     clock_unit=UNIT_PCT)
        return Verdict(patch=patch)
    mark_at = ts(row.get("progress_at")) or now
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
    "client_stalled": "Stalled with no peers",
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


def describe(row: dict, rules: StallRules, now: float, *, attempts: int | None = None,
             ) -> dict[str, Any] | None:
    """the plain words for a download's stall state, for the Downloads page:
    "No peers for 32 min, trying another release in 13 min". None when there
    is nothing to say. ``attempts``: releases tried for the wish so far"""
    status = str(row.get("status") or "")
    attempt = max(1, int(attempts if attempts is not None else _num(row.get("attempt"), 1)))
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
           "torrent_reason", "snoozed", "ts", "SAMPLE_SECONDS", "GAP_SECONDS",
           "STARTUP_GRACE_SECONDS", "UPGRADE_GRACE_SECONDS", "MAX_GIVE_UPS_PER_MINUTE",
           "SOULSEEK_QUEUED_MIN", "SOULSEEK_MIN", "USENET_MIN", "GONE_MIN",
           "DEFAULT_SNOOZE_HOURS", "HELD_KINDS", "KEEP_FILES_KINDS", "UNIT_BYTES", "UNIT_PCT"]
