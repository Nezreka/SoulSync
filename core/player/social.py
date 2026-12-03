"""the social layer, in player.db: what people on one server share with each other.

  * reactions: a curated set of animated emoji (Noto Animated Emoji, CC BY
    4.0, bundled in the apps). a moment reaction is a mark with an emoji
    (core/player/notes.py); a reaction on a comment is a row here
  * moments: every reaction on a title a viewer may see, with a heat line
    for the seek bar and the few moments people reacted to most
  * shares: "send to": one person sends another a title, or a moment in it,
    with a note. it arrives as a notification and on Home until it's
    watched; the sender hears back when it is (if they want to), and the
    recipient can answer with a reaction
  * prefs: whose reactions show while watching (everyone's, only mine,
    none), and whether a sender hears that what they sent was watched

who may see a title is the caller's call (api/player_social.py), the same
rules as watching it. the guest takes no part; a profile with a rating cap
(a kid's) sends no free text, only the title, the moment and a reaction.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.player import notes

# id, noto codepoint (the asset name), the emoji, what it means
REACTIONS: Tuple[Tuple[str, str, str, str], ...] = (
    ("joy", "1f602", "\U0001F602", "Funny"),
    ("heart", "2764_fe0f", "❤️", "Love it"),
    ("fire", "1f525", "\U0001F525", "Fire"),
    ("scream", "1f631", "\U0001F631", "Scary"),
    ("sob", "1f62d", "\U0001F62D", "Sad"),
    ("mindblown", "1f92f", "\U0001F92F", "Mind blown"),
    ("clap", "1f44f", "\U0001F44F", "Applause"),
    ("hearteyes", "1f60d", "\U0001F60D", "Gorgeous"),
    ("skull", "1f480", "\U0001F480", "Dead"),
    ("wow", "1f62e", "\U0001F62E", "Whoa"),
    ("hundred", "1f4af", "\U0001F4AF", "Perfect"),
    ("popcorn", "1f37f", "\U0001F37F", "Popcorn"),
    ("thinking", "1f914", "\U0001F914", "Hmm"),
    ("starstruck", "1f929", "\U0001F929", "Amazing"),
    ("party", "1f973", "\U0001F973", "Celebrate"),
    ("yawn", "1f971", "\U0001F971", "Boring"),
    ("heartbreak", "1f494", "\U0001F494", "Heartbreak"),
    ("sparkles", "2728", "✨", "Magic"),
)
REACTION_IDS = tuple(r[0] for r in REACTIONS)
QUICK = REACTION_IDS[:6]           # the row under the thumb; the rest are one tap more
ATTRIBUTION = "Animated emoji: Noto Animated Emoji by Google, CC BY 4.0"

PREFS = "player_social_prefs"
NOTE_REACTIONS = "player_note_reactions"
SHARES = "player_shares"

SEE_CHOICES = ("everyone", "mine", "off")
MAX_MESSAGE = 280
SENDS_PER_DAY = 40
CAPPED_SENDS_PER_DAY = 8
MAX_RECIPIENTS = 12
SAME_MOMENT_SECONDS = 2.0          # the same reaction this close is one reaction
HEAT_BUCKETS = (20, 400)
PEAKS = 3
INBOX_KEEP_DAYS = 120

_ready: set = set()


class SocialError(ValueError):
    pass


def ensure_schema(db: Any) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _ready:
        return
    notes.ensure_schema(db)
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {PREFS} (
                profile_id INTEGER PRIMARY KEY,
                see TEXT NOT NULL DEFAULT 'everyone',
                tell_sender INTEGER NOT NULL DEFAULT 1,
                updated_at REAL
            )""")
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({PREFS})").fetchall()}
        # "rate it?" after finishing something (core/player/ratings.py)
        if "rate_prompt" not in cols:
            conn.execute(f"ALTER TABLE {PREFS} ADD COLUMN rate_prompt INTEGER NOT NULL DEFAULT 1")
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {NOTE_REACTIONS} (
                note_id INTEGER NOT NULL,
                profile_id INTEGER NOT NULL,
                emoji TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY (note_id, profile_id, emoji)
            )""")
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {SHARES} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                from_profile INTEGER NOT NULL,
                to_profile INTEGER NOT NULL,
                item_type TEXT NOT NULL,
                item_id TEXT NOT NULL,
                parent_id TEXT,
                title TEXT NOT NULL DEFAULT '',
                subtitle TEXT,
                artwork TEXT,
                at_seconds REAL,
                message TEXT NOT NULL DEFAULT '',
                emoji TEXT,
                created_at REAL NOT NULL,
                seen_at REAL,
                opened_at REAL,
                finished_at REAL,
                reply_emoji TEXT,
                reply_at REAL,
                hidden INTEGER NOT NULL DEFAULT 0
            )""")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {SHARES}_to ON {SHARES} (to_profile, created_at)")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {SHARES}_from ON {SHARES} (from_profile, created_at)")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {SHARES}_item ON {SHARES} (to_profile, item_type, item_id)")
        conn.commit()
    _ready.add(key)


# ── reactions ────────────────────────────────────────────────────────────

def reaction_id(v: Any) -> str:
    """a reaction from the set, by id or by the emoji itself"""
    s = str(v or "").strip()
    if s in REACTION_IDS:
        return s
    for rid, _cp, char, _label in REACTIONS:
        if s and (s == char or s.replace("️", "") == char.replace("️", "")):
            return rid
    raise SocialError("that isn't one of the reactions")


def catalogue() -> Dict[str, Any]:
    return {"reactions": [{"id": r, "codepoint": cp, "emoji": ch, "label": label}
                          for r, cp, ch, label in REACTIONS],
            "quick": list(QUICK), "attribution": ATTRIBUTION}


# ── prefs ────────────────────────────────────────────────────────────────

def get_prefs(db: Any, profile_id: int) -> Dict[str, Any]:
    ensure_schema(db)
    with db._get_connection() as conn:
        r = conn.execute(f"SELECT see, tell_sender, rate_prompt FROM {PREFS} WHERE profile_id = ?",
                         (int(profile_id),)).fetchone()
    if not r:
        return {"see": "everyone", "tell_sender": True, "rate_prompt": True}
    return {"see": r[0] if r[0] in SEE_CHOICES else "everyone", "tell_sender": bool(r[1]),
            "rate_prompt": bool(r[2])}


def put_prefs(db: Any, profile_id: int, changes: Any, *, now: Optional[float] = None) -> Dict[str, Any]:
    if not isinstance(changes, dict):
        raise SocialError("send the settings as an object")
    cur = get_prefs(db, profile_id)
    if "see" in changes:
        if changes["see"] not in SEE_CHOICES:
            raise SocialError("see is everyone, mine or off")
        cur["see"] = changes["see"]
    if "tell_sender" in changes:
        if not isinstance(changes["tell_sender"], bool):
            raise SocialError("tell_sender is true or false")
        cur["tell_sender"] = changes["tell_sender"]
    if "rate_prompt" in changes:
        if not isinstance(changes["rate_prompt"], bool):
            raise SocialError("rate_prompt is true or false")
        cur["rate_prompt"] = changes["rate_prompt"]
    with db._get_connection() as conn:
        conn.execute(
            f"INSERT INTO {PREFS} (profile_id, see, tell_sender, rate_prompt, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(profile_id) DO UPDATE SET see = excluded.see, "
            "tell_sender = excluded.tell_sender, rate_prompt = excluded.rate_prompt, "
            "updated_at = excluded.updated_at",
            (int(profile_id), cur["see"], int(cur["tell_sender"]), int(cur["rate_prompt"]),
             time.time() if now is None else now))
        conn.commit()
    return cur


# ── moment reactions (marks with an emoji) ───────────────────────────────

def react_at(db: Any, profile_id: int, item_type: Any, item_id: Any, at: Any, emoji: Any,
             *, now: Optional[float] = None) -> Dict[str, Any]:
    """a reaction at a moment. the same reaction from the same person within
    a couple of seconds of it is the same reaction (a double tap, a burst)"""
    rid = reaction_id(emoji)
    kind, ident = notes._kind(item_type, item_id)
    when = notes._at(at)
    if when is None:
        raise SocialError("a reaction needs a moment")
    ensure_schema(db)
    with db._get_connection() as conn:
        r = conn.execute(
            f"SELECT {notes.COLS} FROM {notes.TABLE} WHERE profile_id = ? AND item_type = ? AND item_id = ? "
            "AND emoji = ? AND at_seconds BETWEEN ? AND ? LIMIT 1",
            (int(profile_id), kind, ident, rid, when - SAME_MOMENT_SECONDS, when + SAME_MOMENT_SECONDS)).fetchone()
    if r:
        out = notes._row(r, profile_id)
        out["merged"] = True
        return out
    return notes.add(db, profile_id, kind, ident, None, when, True, emoji=rid, now=now)


def _see(db: Any, viewer_id: int) -> str:
    return get_prefs(db, viewer_id)["see"]


def moments(db: Any, viewer_id: int, item_type: Any, item_id: Any, *,
            duration: Any = None, buckets: Any = None, see: Optional[str] = None) -> Dict[str, Any]:
    """the reactions on a title this viewer sees (by their choice: everyone's,
    only theirs, none), a heat line over ``duration`` in ``buckets`` slices,
    and the moments people reacted to most"""
    kind, ident = notes._kind(item_type, item_id)
    ensure_schema(db)
    choice = see if see in SEE_CHOICES else _see(db, viewer_id)
    rows: List[Any] = []
    if choice != "off":
        sql = (f"SELECT id, profile_id, at_seconds, emoji FROM {notes.TABLE} WHERE item_type = ? AND item_id = ? "
               "AND emoji IS NOT NULL AND at_seconds IS NOT NULL ")
        args: list = [kind, ident]
        if choice == "mine":
            sql += "AND profile_id = ? "
            args.append(int(viewer_id))
        else:
            sql += "AND (profile_id = ? OR shared = 1) "
            args.append(int(viewer_id))
        sql += "ORDER BY at_seconds LIMIT 5000"
        with db._get_connection() as conn:
            rows = conn.execute(sql, args).fetchall()
    reactions = [{"id": r[0], "profile_id": r[1], "at": r[2], "emoji": r[3],
                  "mine": int(r[1]) == int(viewer_id)} for r in rows]
    out: Dict[str, Any] = {"see": choice, "reactions": reactions,
                           "activity": _activity(reactions, viewer_id)}
    total = _duration(duration, reactions)
    if total:
        out.update(_heat(reactions, total, buckets))
    return out


def _duration(duration: Any, reactions: List[Dict[str, Any]]) -> Optional[float]:
    try:
        d = float(duration)
        if d > 0:
            return d
    except (TypeError, ValueError):
        pass
    return None


def _heat(reactions: List[Dict[str, Any]], total: float, buckets: Any) -> Dict[str, Any]:
    try:
        n = int(buckets)
    except (TypeError, ValueError):
        n = 120
    n = max(HEAT_BUCKETS[0], min(HEAT_BUCKETS[1], n))
    counts = [0] * n
    emoji_by: List[Dict[str, int]] = [dict() for _ in range(n)]
    for r in reactions:
        i = min(n - 1, max(0, int(float(r["at"]) / total * n)))
        counts[i] += 1
        emoji_by[i][r["emoji"]] = emoji_by[i].get(r["emoji"], 0) + 1
    peak = max(counts) if counts else 0
    heat = [round(c / peak, 3) if peak else 0.0 for c in counts]
    # a peak is a slice with more than its neighbours, the most first; one
    # reaction alone isn't a moment people share
    order = sorted(range(n), key=lambda i: counts[i], reverse=True)
    peaks: List[Dict[str, Any]] = []
    for i in order:
        if counts[i] < 2 or len(peaks) >= PEAKS:
            break
        if any(abs(i - p["bucket"]) <= max(1, n // 40) for p in peaks):
            continue
        at = [float(r["at"]) for r in reactions if min(n - 1, int(float(r["at"]) / total * n)) == i]
        top = max(emoji_by[i], key=emoji_by[i].get)
        peaks.append({"bucket": i, "at": round(sum(at) / len(at), 1), "count": counts[i], "emoji": top})
    return {"heat": heat, "peaks": [{k: v for k, v in p.items() if k != "bucket"} for p in peaks]}


def _activity(reactions: List[Dict[str, Any]], viewer_id: int) -> Dict[str, Any]:
    people = {r["profile_id"] for r in reactions if not r["mine"]}
    tally: Dict[str, int] = {}
    for r in reactions:
        tally[r["emoji"]] = tally.get(r["emoji"], 0) + 1
    top = sorted(tally, key=tally.get, reverse=True)[:3]
    return {"people": len(people), "reactions": len(reactions), "top": top}


def activity_line(act: Dict[str, Any], comments: int = 0) -> str:
    """'3 people reacted · 2 comments' for a title page, '' when quiet"""
    parts = []
    if act.get("people"):
        n = act["people"]
        parts.append("1 person reacted" if n == 1 else f"{n} people reacted")
    if comments:
        parts.append("1 comment" if comments == 1 else f"{comments} comments")
    return " · ".join(parts)


# ── reactions on comments ────────────────────────────────────────────────

def toggle_note_reaction(db: Any, profile_id: int, note_id: Any, emoji: Any, *,
                         now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """add or take back one reaction on a comment or a reply; None: no such
    comment this profile can see. a mark (a moment) isn't reacted to"""
    rid = reaction_id(emoji)
    ensure_schema(db)
    with db._get_connection() as conn:
        n = notes._get(conn, note_id)
        if not n or n[4] is not None or (not n[6] and int(n[1]) != int(profile_id)):
            return None
        nid = int(n[0])
        had = conn.execute(f"SELECT 1 FROM {NOTE_REACTIONS} WHERE note_id = ? AND profile_id = ? AND emoji = ?",
                           (nid, int(profile_id), rid)).fetchone()
        if had:
            conn.execute(f"DELETE FROM {NOTE_REACTIONS} WHERE note_id = ? AND profile_id = ? AND emoji = ?",
                         (nid, int(profile_id), rid))
        else:
            conn.execute(f"INSERT INTO {NOTE_REACTIONS} (note_id, profile_id, emoji, created_at) VALUES (?, ?, ?, ?)",
                         (nid, int(profile_id), rid, time.time() if now is None else now))
        conn.commit()
    got = note_reactions(db, profile_id, [nid]).get(nid, {"counts": {}, "mine": []})
    got.update({"note_id": nid, "added": not had, "emoji": rid, "author": int(n[1])})
    return got


def note_reactions(db: Any, viewer_id: int, note_ids: Iterable[Any]) -> Dict[int, Dict[str, Any]]:
    ids = sorted({int(i) for i in note_ids if str(i).lstrip("-").isdigit()})
    if not ids:
        return {}
    ensure_schema(db)
    out: Dict[int, Dict[str, Any]] = {}
    with db._get_connection() as conn:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            rows = conn.execute(
                f"SELECT note_id, profile_id, emoji FROM {NOTE_REACTIONS} WHERE note_id IN (%s) "
                "ORDER BY created_at" % ",".join("?" for _ in chunk), chunk).fetchall()
            for nid, pid, emo in rows:
                d = out.setdefault(int(nid), {"counts": {}, "mine": []})
                d["counts"][emo] = d["counts"].get(emo, 0) + 1
                if int(pid) == int(viewer_id):
                    d["mine"].append(emo)
    return out


def with_reactions(db: Any, viewer_id: int, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """comments and replies get their reaction counts and the viewer's own"""
    got = note_reactions(db, viewer_id, [n["id"] for n in rows if n.get("at") is None])
    for n in rows:
        if n.get("at") is None:
            r = got.get(int(n["id"]), {"counts": {}, "mine": []})
            n["reactions"], n["my_reactions"] = r["counts"], r["mine"]
    return rows


def forget_note(db: Any, note_ids: Iterable[Any]) -> None:
    ids = [int(i) for i in note_ids]
    if not ids:
        return
    ensure_schema(db)
    with db._get_connection() as conn:
        conn.execute(f"DELETE FROM {NOTE_REACTIONS} WHERE note_id IN (%s)" % ",".join("?" for _ in ids), ids)
        conn.commit()


# ── shares: send to ──────────────────────────────────────────────────────

SHARE_COLS = ("id, from_profile, to_profile, item_type, item_id, parent_id, title, subtitle, artwork, "
              "at_seconds, message, emoji, created_at, seen_at, opened_at, finished_at, reply_emoji, reply_at")


def _share_row(r) -> Dict[str, Any]:
    return {"id": r[0], "from_profile": r[1], "to_profile": r[2], "item_type": r[3], "item_id": r[4],
            "parent_id": r[5], "title": r[6], "subtitle": r[7], "artwork": r[8], "at": r[9],
            "message": r[10], "emoji": r[11], "created_at": r[12], "seen": r[13] is not None,
            "opened": r[14] is not None, "finished": r[15] is not None, "finished_at": r[15],
            "reply_emoji": r[16], "reply_at": r[17]}


def _clip(v: Any, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def _artwork(v: Any) -> Optional[str]:
    s = str(v or "").strip()
    if not s or len(s) > 600:
        return None
    # the apps load it with the device's own token: only this server's paths
    # or a plain https picture, never a script or a local file
    if s.startswith("/") and not s.startswith("//"):
        return s
    if s.startswith("https://"):
        return s
    return None


def sends_today(db: Any, profile_id: int, *, now: Optional[float] = None) -> int:
    t = time.time() if now is None else now
    ensure_schema(db)
    with db._get_connection() as conn:
        return int(conn.execute(
            f"SELECT COUNT(DISTINCT created_at) FROM {SHARES} WHERE from_profile = ? AND created_at > ?",
            (int(profile_id), t - 86400)).fetchone()[0])


def send(db: Any, from_profile: int, to_profiles: Iterable[Any], item: Dict[str, Any], *,
         at: Any = None, message: Any = None, emoji: Any = None, capped: bool = False,
         now: Optional[float] = None) -> List[Dict[str, Any]]:
    """send a title (or a moment in it) to people. one send is one row per
    recipient. ``capped``: a profile with a rating cap sends no free text.
    the same title sent to the same person again replaces the unopened one"""
    if not isinstance(item, dict):
        raise SocialError("send what?")
    kind, ident = notes._kind(item.get("item_type"), item.get("item_id"))
    when = notes._at(at) if at is not None else None
    text = _clip(message, MAX_MESSAGE) if not capped else ""
    if message and len(" ".join(str(message).split())) > MAX_MESSAGE:
        raise SocialError(f"keep the note under {MAX_MESSAGE} characters")
    rid = reaction_id(emoji) if emoji not in (None, "") else None
    title = _clip(item.get("title"), 200)
    if not title:
        raise SocialError("send needs the title's name")
    to: List[int] = []
    for p in to_profiles or []:
        try:
            pid = int(p)
        except (TypeError, ValueError):
            raise SocialError("recipients are profile ids") from None
        if pid != int(from_profile) and pid not in to:
            to.append(pid)
    if not to:
        raise SocialError("pick who to send it to")
    if len(to) > MAX_RECIPIENTS:
        raise SocialError(f"at most {MAX_RECIPIENTS} people at once")
    limit = CAPPED_SENDS_PER_DAY if capped else SENDS_PER_DAY
    t = time.time() if now is None else now
    if sends_today(db, from_profile, now=t) >= limit:
        raise SocialError("that's a lot of sending for one day. try again tomorrow")
    parent = _clip(item.get("parent_id"), 200) or None
    sub = _clip(item.get("subtitle"), 200) or None
    art = _artwork(item.get("artwork"))
    out: List[Dict[str, Any]] = []
    ensure_schema(db)
    with db._get_connection() as conn:
        for pid in to:
            conn.execute(
                f"DELETE FROM {SHARES} WHERE from_profile = ? AND to_profile = ? AND item_type = ? "
                "AND item_id = ? AND opened_at IS NULL",
                (int(from_profile), pid, kind, ident))
            cur = conn.execute(
                f"INSERT INTO {SHARES} (from_profile, to_profile, item_type, item_id, parent_id, title, "
                "subtitle, artwork, at_seconds, message, emoji, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(from_profile), pid, kind, ident, parent, title, sub, art, when, text, rid, t))
            row = conn.execute(f"SELECT {SHARE_COLS} FROM {SHARES} WHERE id = ?", (cur.lastrowid,)).fetchone()
            out.append(_share_row(row))
        conn.commit()
    return out


def get_share(db: Any, share_id: Any) -> Optional[Dict[str, Any]]:
    try:
        sid = int(share_id)
    except (TypeError, ValueError):
        return None
    ensure_schema(db)
    with db._get_connection() as conn:
        r = conn.execute(f"SELECT {SHARE_COLS} FROM {SHARES} WHERE id = ?", (sid,)).fetchone()
    return _share_row(r) if r else None


def inbox(db: Any, profile_id: int, *, include_finished: bool = False, limit: int = 40,
          now: Optional[float] = None) -> List[Dict[str, Any]]:
    """what people sent this profile, newest first: not hidden, and (unless
    asked) not yet watched. older than a few months drops off"""
    t = time.time() if now is None else now
    ensure_schema(db)
    sql = (f"SELECT {SHARE_COLS} FROM {SHARES} WHERE to_profile = ? AND hidden = 0 AND created_at > ? ")
    if not include_finished:
        sql += "AND finished_at IS NULL "
    sql += "ORDER BY created_at DESC LIMIT ?"
    with db._get_connection() as conn:
        rows = conn.execute(sql, (int(profile_id), t - INBOX_KEEP_DAYS * 86400,
                                  max(1, min(int(limit), 200)))).fetchall()
    return [_share_row(r) for r in rows]


def sent(db: Any, profile_id: int, *, limit: int = 60) -> List[Dict[str, Any]]:
    ensure_schema(db)
    with db._get_connection() as conn:
        rows = conn.execute(f"SELECT {SHARE_COLS} FROM {SHARES} WHERE from_profile = ? "
                            "ORDER BY created_at DESC LIMIT ?",
                            (int(profile_id), max(1, min(int(limit), 200)))).fetchall()
    return [_share_row(r) for r in rows]


def mark_seen(db: Any, profile_id: int, share_ids: Optional[Iterable[Any]] = None, *,
              now: Optional[float] = None) -> int:
    t = time.time() if now is None else now
    ensure_schema(db)
    with db._get_connection() as conn:
        if share_ids is None:
            cur = conn.execute(f"UPDATE {SHARES} SET seen_at = ? WHERE to_profile = ? AND seen_at IS NULL",
                               (t, int(profile_id)))
        else:
            ids = [int(i) for i in share_ids if str(i).isdigit()][:200]
            if not ids:
                return 0
            cur = conn.execute(
                f"UPDATE {SHARES} SET seen_at = ? WHERE to_profile = ? AND seen_at IS NULL AND id IN (%s)"
                % ",".join("?" for _ in ids), [t, int(profile_id), *ids])
        conn.commit()
        return cur.rowcount


def hide(db: Any, profile_id: int, share_id: Any) -> bool:
    ensure_schema(db)
    with db._get_connection() as conn:
        cur = conn.execute(f"UPDATE {SHARES} SET hidden = 1 WHERE id = ? AND to_profile = ?",
                           (int(share_id), int(profile_id)))
        conn.commit()
        return cur.rowcount > 0


def reply(db: Any, profile_id: int, share_id: Any, emoji: Any, *,
          now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """the recipient answers with a reaction (a second one replaces the
    first, the same one again takes it back). None: not theirs"""
    rid = reaction_id(emoji)
    t = time.time() if now is None else now
    ensure_schema(db)
    with db._get_connection() as conn:
        r = conn.execute(f"SELECT {SHARE_COLS} FROM {SHARES} WHERE id = ? AND to_profile = ?",
                         (int(share_id), int(profile_id))).fetchone()
        if not r:
            return None
        cleared = r[16] == rid
        conn.execute(f"UPDATE {SHARES} SET reply_emoji = ?, reply_at = ?, seen_at = COALESCE(seen_at, ?) "
                     "WHERE id = ?", (None if cleared else rid, None if cleared else t, t, r[0]))
        conn.commit()
        row = conn.execute(f"SELECT {SHARE_COLS} FROM {SHARES} WHERE id = ?", (r[0],)).fetchone()
    out = _share_row(row)
    out["cleared"] = cleared
    return out


def on_progress(db: Any, profile_id: int, item_type: Any, item_id: Any, finished: bool, *,
                parent_id: Any = None, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """the recipient played something: what was sent to them for it is
    opened, and finished when they played it through. an episode counts for
    a show that was sent. returns the shares that were just finished, for
    telling their senders"""
    kind = str(item_type or "")
    ident = str(item_id or "").strip()
    if not kind or not ident:
        return []
    keys = [(kind, ident)]
    if kind == "episode" and parent_id not in (None, ""):
        keys.append(("show", str(parent_id)))
    t = time.time() if now is None else now
    ensure_schema(db)
    done: List[Dict[str, Any]] = []
    with db._get_connection() as conn:
        for k, i in keys:
            conn.execute(f"UPDATE {SHARES} SET opened_at = ?, seen_at = COALESCE(seen_at, ?) "
                         "WHERE to_profile = ? AND item_type = ? AND item_id = ? AND opened_at IS NULL",
                         (t, t, int(profile_id), k, i))
        if finished:
            # a show is finished by watching its episodes, not by one of them
            rows = conn.execute(
                f"SELECT {SHARE_COLS} FROM {SHARES} WHERE to_profile = ? AND item_type = ? AND item_id = ? "
                "AND finished_at IS NULL", (int(profile_id), kind, ident)).fetchall()
            if rows:
                conn.execute(f"UPDATE {SHARES} SET finished_at = ? WHERE id IN (%s)"
                             % ",".join("?" for _ in rows), [t, *[r[0] for r in rows]])
                done = [_share_row(r) for r in rows]
                for d in done:
                    d["finished"], d["finished_at"] = True, t
        conn.commit()
    return done


def forget_profile(db: Any, profile_id: int) -> None:
    """a profile that's deleted takes its shares, prefs and reactions along"""
    ensure_schema(db)
    pid = int(profile_id)
    with db._get_connection() as conn:
        conn.execute(f"DELETE FROM {SHARES} WHERE from_profile = ? OR to_profile = ?", (pid, pid))
        conn.execute(f"DELETE FROM {PREFS} WHERE profile_id = ?", (pid,))
        conn.execute(f"DELETE FROM {NOTE_REACTIONS} WHERE profile_id = ?", (pid,))
        conn.commit()


def fmt_time(seconds: Any) -> str:
    try:
        s = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    h, rem = divmod(max(0, s), 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


__all__ = ["ATTRIBUTION", "QUICK", "REACTIONS", "REACTION_IDS", "SEE_CHOICES", "SocialError",
           "activity_line", "catalogue", "ensure_schema", "fmt_time", "forget_note", "forget_profile",
           "get_prefs", "get_share", "hide", "inbox", "mark_seen", "moments", "note_reactions",
           "on_progress", "put_prefs", "react_at", "reaction_id", "reply", "send", "sends_today", "sent",
           "toggle_note_reaction", "with_reactions"]
