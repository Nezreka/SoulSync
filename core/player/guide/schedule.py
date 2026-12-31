"""The guide's schedules, computed on the server: a line-by-line port of
webui/src/routes/player/-lib/schedule.ts (which the Android and Roku apps
port too). A channel is a pool of real items; each day the pool is drawn in a
seeded order from the channel id and the date and laid end to end from
midnight on the guide's clock, so the same channel airs the same thing at
the same minute on every screen.

Parity with the TypeScript is the contract: tests/player/guide run both on
the same inputs and compare every program. The JavaScript details that
matter are kept exactly: 32-bit integer math (Math.imul, >>> 0), UTF-16 code
units in the hash (charCodeAt), Math.round rounding halves up, and the lazy
forward Fisher-Yates draw.

Items are dicts shaped like the TypeScript GuideItem: key, title, subtitle,
seconds, href, art, kind. Programs add start and end (epoch ms) and, for a
premiere, premiere=True.
"""

from __future__ import annotations

import datetime as _dt
import math
import threading
import re
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

MIN_SECONDS = 60
MAX_SECONDS = 6 * 60 * 60
_M32 = 0xFFFFFFFF
DAY_MS = 86_400_000


# ── JavaScript arithmetic ──────────────────────────────────────────────────

def _imul(a: int, b: int) -> int:
    """Math.imul, as an unsigned 32-bit value (the bits are what count)"""
    return ((a & _M32) * (b & _M32)) & _M32


def js_round(x: float) -> int:
    """Math.round: halves go up (Python's round goes to even)"""
    return math.floor(x + 0.5)


def _utf16_units(text: str) -> Iterator[int]:
    """charCodeAt over a string: UTF-16 code units, so an emoji is two"""
    data = text.encode("utf-16-le", "surrogatepass")
    for i in range(0, len(data), 2):
        yield data[i] | (data[i + 1] << 8)


def hash_seed(text: str) -> int:
    """hashSeed: FNV-1a 32 bit"""
    h = 0x811C9DC5
    for unit in _utf16_units(text):
        h ^= unit
        h = _imul(h, 0x01000193)
    return h & _M32


def seeded_random(seed: int) -> Callable[[], float]:
    """seededRandom: mulberry32"""
    state = [seed & _M32]

    def rand() -> float:
        state[0] = (state[0] + 0x6D2B79F5) & _M32
        t = state[0]
        t = _imul(t ^ (t >> 15), t | 1)
        t = (t ^ ((t + _imul(t ^ (t >> 7), t | 61)) & _M32)) & _M32
        return ((t ^ (t >> 14)) & _M32) / 4294967296

    return rand


def seeded_shuffle(items: Sequence[Any], seed: int) -> List[Any]:
    """seededShuffle: fisher-yates; never mutates the input"""
    out = list(items)
    rand = seeded_random(seed)
    for i in range(len(out) - 1, 0, -1):
        j = math.floor(rand() * (i + 1))
        out[i], out[j] = out[j], out[i]
    return out


def seeded_order(items: Sequence[Any], seed: int) -> Iterator[Any]:
    """seededOrder: a lazily drawn forward fisher-yates"""
    n = len(items)
    rand = seeded_random(seed)
    swapped: Dict[int, int] = {}
    for i in range(n):
        j = i + math.floor(rand() * (n - i))
        at_j = swapped.get(j, j)
        swapped[j] = swapped.get(i, i)
        yield items[at_j]


# ── the guide's clock ──────────────────────────────────────────────────────

class GuideClock:
    """the zone every day is counted on (the server's own: guide_day.clock)"""

    def __init__(self, tz: Optional[str] = None, offset_minutes: Optional[float] = None):
        self.zone = None
        self.offset = None
        if tz:
            try:
                from zoneinfo import ZoneInfo
                self.zone = ZoneInfo(str(tz))
            except Exception:  # noqa: BLE001 - an unknown name: the offset below
                self.zone = None
        if self.zone is None and isinstance(offset_minutes, (int, float)) and math.isfinite(offset_minutes):
            self.offset = float(offset_minutes)
        if self.zone is None and self.offset is None:
            self.zone = _dt.datetime.now().astimezone().tzinfo

    def wall(self, ms: float):
        """(y, m, d, h, mi, s) on the guide's clock at an instant"""
        secs = math.floor(ms / 1000)
        if self.offset is not None:
            t = _dt.datetime(1970, 1, 1) + _dt.timedelta(seconds=secs + self.offset * 60)
        else:
            t = _dt.datetime.fromtimestamp(secs, self.zone)
        return t.year, t.month, t.day, t.hour, t.minute, t.second

    def offset_at(self, ms: float) -> int:
        y, m, d, h, mi, s = self.wall(ms)
        return _utc_ms(y, m, d, h, mi, s) - math.floor(ms / 1000) * 1000

    def day_key(self, ms: float) -> str:
        y, m, d, *_ = self.wall(ms)
        return f"{y}-{m:02d}-{d:02d}"

    def start_of_day(self, ms: float) -> int:
        y, m, d, *_ = self.wall(ms)
        midnight = _utc_ms(y, m, d, 0, 0, 0)
        guess = midnight - self.offset_at(ms)
        return midnight - self.offset_at(guess)

    def film_hour(self, at: float) -> bool:
        h = self.wall(at)[3]
        return h >= 18 or h < 2


def _utc_ms(y, m, d, h, mi, s) -> int:
    return int((_dt.datetime(y, m, d, h, mi, s) - _dt.datetime(1970, 1, 1)).total_seconds()) * 1000


# ── a channel's day ────────────────────────────────────────────────────────

def airable(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for item in items:
        secs = item.get("seconds")
        if not isinstance(secs, (int, float)) or isinstance(secs, bool) or not math.isfinite(secs):
            continue
        if secs < MIN_SECONDS:
            continue
        out.append({**item, "seconds": MAX_SECONDS} if secs > MAX_SECONDS else item)
    return out


_YEAR = re.compile(r"\b(19[5-9]\d|20[0-2]\d)\b")


def _channel_era(cid: str) -> str:
    low = cid.lower()
    if "1970" in low or "70s" in low:
        return "70s"
    if "1980" in low or "80s" in low:
        return "80s"
    if "1990" in low or "90s" in low:
        return "90s"
    if "2000" in low or "00s" in low:
        return "2000s"
    if "kid" in low or "animat" in low or "family" in low:
        return "kids"
    if "horror" in low or "late" in low or "thriller" in low:
        return "horror"
    return "mix"


def _era_for_year(y: Optional[int]) -> Optional[str]:
    if y is None:
        return None
    if 1970 <= y <= 1979:
        return "70s"
    if 1980 <= y <= 1989:
        return "80s"
    if 1990 <= y <= 1999:
        return "90s"
    if 2000 <= y <= 2011:
        return "2000s"
    return None


def _clip_seconds(c: Dict[str, Any]) -> float:
    return max(10, min(95, c.get("duration_seconds") or 30))


# what airs, kept small: (item, start, end, how). a day is remembered for every
# channel of every profile's guide, so it points at the pool's own item; as a
# full copy each, 943 channels took a quarter of a million dicts (#2936)
Slot = Tuple[Dict[str, Any], float, float, int]
_AS_IS, _PREMIERE, _AD = 0, 1, 2


def program(slot: Slot) -> Dict[str, Any]:
    """the program a slot stands for, as the web page has it"""
    item, start, end, how = slot
    if how == _AD:
        return {"key": f"commercial:{item['id']}", "kind": "commercial", "title": item.get("title"),
                "subtitle": "Commercial Break", "seconds": _clip_seconds(item), "start": start, "end": end}
    if how == _PREMIERE:
        return {**item, "seconds": min(item["seconds"], MAX_SECONDS), "start": start, "end": end,
                "premiere": True}
    return {**item, "start": start, "end": end}


def schedule_day(channel_id: str, pool: Sequence[Dict[str, Any]], day_ms: float,
                 options: Optional[Dict[str, Any]], clock: GuideClock) -> List[Dict[str, Any]]:
    """scheduleDayUncached: one day of a channel from midnight until the pool
    runs past the end of the day"""
    return [program(s) for s in day_slots(channel_id, pool, day_ms, options, clock)]


def day_slots(channel_id: str, pool: Sequence[Dict[str, Any]], day_ms: float,
              options: Optional[Dict[str, Any]], clock: GuideClock) -> List[Slot]:
    """the same day as slots"""
    options = options or {}
    items = airable(pool)
    if not items:
        return []
    day_start = clock.start_of_day(day_ms)
    day_end = clock.start_of_day(day_start + 36 * 3_600_000)
    day_stamp = clock.day_key(day_start)
    seed = hash_seed(f"{channel_id}|{day_stamp}")

    comm = options.get("commercials")
    comm_clips = comm["clips"] if comm and comm.get("enabled") and comm.get("clips") else None
    out: List[Slot] = []
    state = {"cursor": day_start, "since_break": 0, "last_break": set()}

    def place_break(after: Dict[str, Any]) -> None:
        if not comm_clips or state["cursor"] >= day_end:
            return
        found = _YEAR.search(f"{after.get('subtitle') or ''} {after.get('title')}")
        item_year = int(found.group(1)) if found else None
        year_era = _era_for_year(item_year) if comm["era"] == "auto" else None
        target = year_era if year_era is not None else (
            _channel_era(channel_id) if comm["era"] == "auto" else comm["era"])
        brk_seed = hash_seed(f"{channel_id}|{day_stamp}|brk|{_js_num(state['cursor'])}")
        close_year = ([c for c in comm_clips if c.get("year") is not None and abs(c["year"] - item_year) <= 4]
                      if comm["era"] == "auto" and item_year is not None and year_era is not None else [])
        exact_era = [c for c in comm_clips if c.get("era") == target]
        ordered: List[Dict[str, Any]] = []
        seen_ids = set()
        for ti, tier in enumerate((close_year, exact_era, comm_clips)):
            for c in seeded_shuffle(tier, (brk_seed + ti * 7919) & _M32):
                if c["id"] not in seen_ids:
                    seen_ids.add(c["id"])
                    ordered.append(c)
        fresh_first = ([c for c in ordered if c["id"] not in state["last_break"]]
                       + [c for c in ordered if c["id"] in state["last_break"]])
        target_count = 2 if comm.get("mode") == "short" else 3
        budget = 65 if comm.get("mode") == "short" else 120
        chosen: List[Dict[str, Any]] = []
        used = 0.0
        for c in fresh_first:
            if len(chosen) >= target_count:
                break
            dur = _clip_seconds(c)
            if chosen and used + dur > budget:
                continue
            chosen.append(c)
            used += dur
        if not chosen:
            return
        state["last_break"] = {c["id"] for c in chosen}
        for c in chosen:
            if state["cursor"] >= day_end:
                break
            c_end = state["cursor"] + _clip_seconds(c) * 1000
            out.append((c, state["cursor"], c_end, _AD))
            state["cursor"] = c_end

    premieres = sorted(
        (p for p in (options.get("premieres") or [])
         if day_start <= p["at"] < day_end and p["item"]["seconds"] >= MIN_SECONDS),
        key=lambda p: p["at"])
    nxt = {"i": 0}

    def premiere_now() -> None:
        while nxt["i"] < len(premieres) and premieres[nxt["i"]]["at"] <= state["cursor"]:
            p = premieres[nxt["i"]]
            nxt["i"] += 1
            seconds = min(p["item"]["seconds"], MAX_SECONDS)
            out.append((p["item"], state["cursor"], state["cursor"] + seconds * 1000, _PREMIERE))
            state["cursor"] += seconds * 1000

    def place(item: Dict[str, Any]) -> None:
        premiere_now()
        cursor = state["cursor"]
        if cursor >= day_end:
            return
        end = cursor + item["seconds"] * 1000
        if nxt["i"] < len(premieres) and premieres[nxt["i"]]["at"] < end:
            end = premieres[nxt["i"]]["at"]
        if end - cursor >= MIN_SECONDS * 1000:
            out.append((item, cursor, end, _AS_IS))
        aired = max(0, js_round((end - cursor) / 1000))
        state["cursor"] = max(cursor, end)
        if comm_clips and aired > 0:
            state["since_break"] += aired
            if state["since_break"] >= 300:
                place_break(item)
                state["since_break"] = 0
        premiere_now()

    seen = options.get("seen")
    block = max(1, math.floor(options.get("blocks") or 1))
    aired_keys: set = set()
    distinct = len({x["key"] for x in items})
    episodes_of: Dict[str, List[Dict[str, Any]]] = {}
    if block > 1 and not options.get("ordered"):
        for item in items:
            if item.get("kind") == "episode" and item.get("href"):
                episodes_of.setdefault(item["href"], []).append(item)

    def next_of(href: str):
        open_ = [x for x in episodes_of.get(href, []) if x["key"] not in aired_keys]
        for x in open_:
            if not (seen and x["key"] in seen):
                return x
        return open_[0] if open_ else None

    def push(item: Dict[str, Any]) -> None:
        if block <= 1:
            place(item)
            return
        if len(aired_keys) >= distinct:
            aired_keys.clear()
        show = item["href"] if item.get("kind") == "episode" and item.get("href") else None
        first = (next_of(show) if show else (None if item["key"] in aired_keys else item))
        if first is None:
            first = next((x for x in items if x["key"] not in aired_keys), None) or item
        place(first)
        aired_keys.add(first["key"])
        i = 1
        while i < block and show and state["cursor"] < day_end:
            lst = episodes_of[show]
            idx = _index_of(lst, first)
            after = lst[idx + 1] if 0 <= idx + 1 < len(lst) else None
            if after is None or after["key"] in aired_keys:
                break
            place(after)
            aired_keys.add(after["key"])
            first = after
            i += 1

    if options.get("ordered"):
        day_index = js_round(day_start / DAY_MS)
        index = (hash_seed(channel_id) + day_index * 7) % len(items)
        first_unseen = -1
        if seen is not None and options.get("today") is not None:
            first_unseen = next((i for i, x in enumerate(items) if x["key"] not in seen), -1)
        if first_unseen >= 0:
            avg = sum(x["seconds"] for x in items) / len(items)
            per_day = max(1, js_round(86400 / avg))
            today_index = js_round(options["today"] / DAY_MS)
            index = (((first_unseen + (day_index - today_index) * per_day) % len(items))
                     + len(items)) % len(items)
        while state["cursor"] < day_end:
            push(items[index])
            index = (index + 1) % len(items)
        return out

    def lap_order(pool_: Sequence[Dict[str, Any]], lap_seed: int):
        if not seen:
            return seeded_order(pool_, lap_seed)
        fresh = [x for x in pool_ if x["key"] not in seen]
        old = [x for x in pool_ if x["key"] in seen]

        def both():
            yield from seeded_order(fresh, lap_seed)
            yield from seeded_order(old, lap_seed + 7919)
        return both()

    def draw(pool_: Sequence[Dict[str, Any]], salt: int):
        st = {"lap": 0, "order": lap_order(pool_, seed + salt)}

        def nxt_item():
            for _ in range(2):
                value = next(st["order"], _DONE)
                if value is not _DONE:
                    return value
                st["lap"] += 1
                st["order"] = lap_order(pool_, seed + salt + st["lap"])
            return None
        return nxt_item

    def draw_rotated(pool_: Sequence[Dict[str, Any]], salt: int):
        by_show: Dict[str, List[Dict[str, Any]]] = {}
        non_eps: List[Dict[str, Any]] = []
        for item in pool_:
            sk = (item.get("href") or item.get("title")) if item.get("kind") == "episode" else None
            if sk:
                by_show.setdefault(sk, []).append(item)
            else:
                non_eps.append(item)
        show_keys = list(by_show)
        if len(show_keys) < 2:
            return draw(pool_, salt)
        queues: Dict[str, Dict[str, Any]] = {}
        for sk in show_keys:
            eps = by_show[sk]
            ordered = ([x for x in eps if x["key"] not in seen] + [x for x in eps if x["key"] in seen]
                       if seen else eps)
            start = 0 if seen else hash_seed(f"{channel_id}|{sk}|{clock.day_key(day_start)}") % len(ordered)
            queues[sk] = {"list": ordered, "idx": start}
        if non_eps:
            queues["__other__"] = {"list": seeded_shuffle(non_eps, seed + salt + 31337), "idx": 0}
            show_keys.append("__other__")
        st = {"round": 0, "order": seeded_shuffle(show_keys, seed + salt), "pos": 0, "last": None}

        def nxt_item():
            if st["pos"] >= len(st["order"]):
                st["round"] += 1
                order = seeded_shuffle(show_keys, seed + salt + st["round"] * 997)
                if len(order) > 1 and order[0] == st["last"]:
                    order[0], order[1] = order[1], order[0]
                st["order"], st["pos"] = order, 0
            sk = st["order"][st["pos"]]
            st["pos"] += 1
            st["last"] = sk
            q = queues[sk]
            item = q["list"][q["idx"] % len(q["list"])]
            q["idx"] = (q["idx"] + 1) % len(q["list"])
            return item
        return nxt_item

    def draw_weighted(pool_: Sequence[Dict[str, Any]], salt: int, weights: Dict[str, int]):
        """a made channel with picks: every show, the films together and each
        YouTube channel is a group taking turns. how often (weights: 3 more,
        2 normal, 1 less) is turns a round: more four, normal two, less one.
        never the same group twice running where the round allows it"""
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for item in pool_:
            groups.setdefault(rotation_group(item), []).append(item)
        keys = list(groups)
        if len(keys) < 2:
            return draw(pool_, salt)
        queues: Dict[str, Dict[str, Any]] = {}
        for gk in keys:
            members = groups[gk]
            if members[0].get("kind") == "episode":
                ordered = ([x for x in members if x["key"] not in seen]
                           + [x for x in members if x["key"] in seen]) if seen else members
                start = 0 if seen else hash_seed(f"{channel_id}|{gk}|{clock.day_key(day_start)}") % len(ordered)
            else:
                mixed = seeded_shuffle(members, seed + salt + 31337 + hash_seed(gk) % 1000)
                ordered = ([x for x in mixed if x["key"] not in seen]
                           + [x for x in mixed if x["key"] in seen]) if seen else mixed
                start = 0
            queues[gk] = {"list": ordered, "idx": start}

        def turns(gk: str) -> int:
            w = weights.get(gk, 2)
            return 4 if w >= 3 else (2 if w == 2 else 1)

        slots = [gk for gk in keys for _ in range(turns(gk))]

        def round_order(rnd: int, last):
            return spread_turns(seeded_shuffle(slots, seed + salt + rnd * 997), last)

        st = {"round": 0, "order": round_order(0, None), "pos": 0, "last": None}

        def nxt_item():
            if st["pos"] >= len(st["order"]):
                st["round"] += 1
                st["order"], st["pos"] = round_order(st["round"], st["last"]), 0
            gk = st["order"][st["pos"]]
            st["pos"] += 1
            st["last"] = gk
            q = queues[gk]
            item = q["list"][q["idx"] % len(q["list"])]
            q["idx"] = (q["idx"] + 1) % len(q["list"])
            return item
        return nxt_item

    weights = options.get("weights")

    def rotate(pool_: Sequence[Dict[str, Any]], salt: int):
        if weights is not None:
            return draw_weighted(pool_, salt, weights)
        return draw_rotated(pool_, salt) if options.get("rotateShows") else draw(pool_, salt)

    films = [x for x in items if x.get("kind") == "movie"] if options.get("daypart") else []
    shows = [x for x in items if x.get("kind") != "movie"] if options.get("daypart") else []
    if films and shows:
        film = draw(films, 1)
        show_draw = rotate(shows, 2)
        while state["cursor"] < day_end:
            item = film() if clock.film_hour(state["cursor"]) else show_draw()
            if item is None:
                break
            push(item)
        return out

    nxt_draw = rotate(items, 0)
    while state["cursor"] < day_end:
        item = nxt_draw()
        if item is None:
            break
        push(item)
    return out


_DONE = object()


def spread_turns(order: List[str], last: Optional[str]) -> List[str]:
    """the round's turns with no group twice running (and not the round's
    first after the last one's): a clash is moved to the first place whose
    neighbours are both something else. kept as it is when there is none"""
    out = list(order)
    i = 0
    guard = len(out) * len(out) + 1
    while i < len(out) and guard > 0:
        guard -= 1
        prev = out[i - 1] if i > 0 else last
        if out[i] != prev:
            i += 1
            continue
        x = out.pop(i)
        spot = -1
        for k in range(len(out) + 1):
            before = out[k - 1] if k > 0 else last
            after = out[k] if k < len(out) else None
            if before != x and after != x:
                spot = k
                break
        if spot < 0:
            out.insert(i, x)
            i += 1
        else:
            out.insert(spot, x)
            i = 0
    return out


def rotation_group(item: Dict[str, Any]) -> str:
    """the group an item takes turns as on a channel with picks: its show,
    the films together, its YouTube channel"""
    kind = item.get("kind")
    if kind == "episode":
        return item.get("href") or item.get("title") or ""
    if kind == "movie":
        return "__movies__"
    if kind == "youtube":
        return "yt:" + (item.get("href") or "").split("?")[0]
    return "__other__"


def _index_of(lst: List[Dict[str, Any]], item: Dict[str, Any]) -> int:
    """Array.indexOf: by identity"""
    for i, x in enumerate(lst):
        if x is item:
            return i
    return -1


def _js_num(value: float) -> str:
    """a number as JavaScript prints it in a template string"""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


# Days are shared across refreshes when a channel is unchanged. Keep a
# week and the preceding overnight schedule even after months of browsing.
_MAX_DAYS = 8
_day_lock = threading.Lock()


def programs_in_window(channel_id: str, pool: Sequence[Dict[str, Any]], frm: float, to: float,
                       options: Optional[Dict[str, Any]], clock: GuideClock,
                       day_cache: Optional[Dict[Any, List[Slot]]] = None) -> List[Dict[str, Any]]:
    """programsInWindow: the programs overlapping [frm, to). yesterday's run
    can still be airing after midnight, so the window looks at the day before"""
    if to <= frm:
        return []
    out: List[Dict[str, Any]] = []
    day_start = clock.start_of_day(frm) - DAY_MS
    while day_start < to:
        key = (channel_id, day_start)
        slots = day_cache.get(key) if day_cache is not None else None
        if slots is None:
            slots = day_slots(channel_id, pool, day_start, options, clock)
            if day_cache is not None:
                with _day_lock:
                    day_cache[key] = slots
                    while len(day_cache) > _MAX_DAYS:
                        del day_cache[next(iter(day_cache))]
        next_day = clock.start_of_day(day_start + 36 * 3_600_000)
        for slot in slots:
            end = min(slot[2], next_day)
            if slot[1] >= next_day:
                break
            if end > frm and slot[1] < to:
                out.append({**program(slot), "end": end})
        day_start = next_day
    return out
