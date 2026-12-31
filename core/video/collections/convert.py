"""Give a collection that's on the server a rule or a list to follow, in place
(#2966).

Adopting (server_cleanup.py) takes a collection over as it stands: a fixed list
of what it held that day. Kometa's collections, and most others, were made by a
rule. This puts the rule back: the same collection on the server, with its
poster, title, sort title, place, text and order, and what it holds follows a
Collection Studio definition from then on.

  plan_one()    what one would follow, and what that would change. Reads only.
  convert_one() writes down what the collection was, changes the definition,
                syncs it once. If the sync fails everything is put back.
  undo_one()    the definition, the members and their order as they were before.

What it follows comes from the caller (a reviewed Kometa configuration, or a
person), or is told from what's in it (suggest): a collection whose movies are
all of one TMDB franchise is that franchise.

What it leaves alone: a smart collection (Plex fills those itself, and nothing
can be put in one), an empty one (nearly always a heading between the others),
one of seasons or episodes, and one that follows something already. It never
makes a collection, and never turns on wishlisting, a home row or a channel.
"""

from __future__ import annotations

import re
import threading
from typing import Any, Dict, List, Optional

from core.video.collections.job_channel import JobChannel
from core.video.collections.resolver import resolve_collection
from core.video.collections.smart_filter import SmartFilterError, compile_rules
from utils.logging_config import get_logger

logger = get_logger("video.collections.convert")

_channel = JobChannel("collections:convert",
                      {"what": None, "label": None, "done": 0, "total": 0, "checked": 0,
                       "converted": 0, "undone": 0, "skipped": 0, "failed": 0,
                       "name": None, "error": None})
# how each of the last run's collections went. not part of the progress that's
# pushed about once a second: status() hands them out from where a page is
_results: List[dict] = []
_RUNS = {"plan": ("checked", "Checking what collections would follow"),
         "convert": ("converted", "Giving collections a rule to follow"),
         "undo": ("undone", "Putting collections back as they were")}

# what each list source needs, and of what kind. nothing else is taken over
_INT, _TEXT, _INTS, _TEXTS = "int", "text", "ints", "texts"
_SOURCES: Dict[str, Dict[str, str]] = {
    "tmdb_collection": {"collection_id": _INT},
    "tmdb_union": {"collections": _INTS, "keywords": _TEXTS, "limit": _INT},
    "tmdb_list": {"list_id": _INT},
    "tmdb_chart": {"chart": _TEXT, "limit": _INT},
    "tmdb_keyword": {"query": _TEXT, "limit": _INT},
    "imdb_chart": {"chart": _TEXT},
    "imdb_list": {"url": _TEXT},
    "trakt_list": {"url": _TEXT},
    "mdblist_list": {"url": _TEXT},
    "static": {"tmdb_ids": _INTS, "tvdb_ids": _INTS, "imdb_ids": _TEXTS},
}
# at least one of these has to be there
_NEEDS = {"tmdb_collection": ("collection_id",), "tmdb_union": ("collections", "keywords"),
          "tmdb_list": ("list_id",), "tmdb_chart": ("chart",), "tmdb_keyword": ("query",),
          "imdb_chart": ("chart",), "imdb_list": ("url",), "trakt_list": ("url",),
          "mdblist_list": ("url",), "static": ("tmdb_ids", "tvdb_ids", "imdb_ids")}
# the lists that need a key of the person's own
_KEYS = {"trakt_list": ("trakt_api_key", "Trakt Client ID")}
_SHOWN = 30            # titles named in a plan, of each kind
_ALREADY = "SoulSync keeps it up to date already"
_RESTORED = ("kind", "definition", "sync_mode", "wishlist_missing", "enabled",
             "show_on_home", "show_in_guide")


class Unfit(ValueError):
    """Why a collection is left alone. Always a sentence for a person."""


class Refused(Unfit):
    """The list is there, but its own site won't hand it out."""


def set_convert_progress_emitter(fn) -> None:
    _channel.set_emitter(fn)


def status(since: int = 0) -> dict:
    """Where the running (or last) run is, with its results from ``since`` on."""
    results = _results              # a new run starts a new list
    return {**_channel.status(), "results": results[max(0, since):], "next": len(results)}


# ── what it would follow ────────────────────────────────────────────────────
def _taken(kind: str, value: Any) -> Any:
    if kind == _INT:
        return int(value)
    if kind == _TEXT:
        return str(value).strip()
    many = value if isinstance(value, (list, tuple)) else [value]
    return [int(v) for v in many] if kind == _INTS else [str(v).strip() for v in many if str(v).strip()]


def clean_definition(kind: str, body: Any, media_type: str) -> dict:
    """A definition someone sent, down to the parts that are one. Raises Unfit."""
    body = body if isinstance(body, dict) else {}
    try:
        if kind == "smart":
            out = {"match": "any" if body.get("match") == "any" else "all",
                   "rules": [{k: r.get(k) for k in ("field", "op", "value")}
                             for r in body.get("rules") or [] if isinstance(r, dict)]}
            compile_rules(out, media_type)
        elif kind == "list" and body.get("source") in _SOURCES:
            source = body["source"]
            out = {"source": source}
            for key, what in _SOURCES[source].items():
                if body.get(key) not in (None, "", []):
                    out[key] = _taken(what, body[key])
            if not any(out.get(k) for k in _NEEDS[source]):
                raise Unfit("it doesn't say what to follow")
        else:
            raise Unfit("that isn't something a collection can follow")
        for key in ("include", "exclude"):
            if body.get(key):
                out[key] = _taken(_INTS, body[key])
    except SmartFilterError as e:
        raise Unfit(str(e)) from None
    except (TypeError, ValueError) as e:
        raise e if isinstance(e, Unfit) else Unfit("part of it can't be read") from None
    return out


# the universes kometa takes from imdb, from tmdb's franchises instead
_UNIVERSES = {
    "marvel cinematic universe": ("Marvel Cinematic Universe on TMDB",
                                  {"keywords": ["marvel cinematic universe"]}),
    "star wars universe": ("Star Wars films on TMDB", {"collections": [10, 1797552]}),
    "star trek": ("Star Trek films on TMDB", {"collections": [151, 115570, 115575]}),
    "x-men universe": ("X-Men films on TMDB", {"collections": [748, 453993, 448150], "include": [340102]}),
    "alien / predator": ("Alien and Predator films on TMDB", {"collections": [8091, 135416, 1434946, 399, 115762]}),
    "fast & furious": ("Fast & Furious films on TMDB", {"collections": [9485]}),
}


def _universe(media_type: str, name: str) -> Optional[dict]:
    found = _UNIVERSES.get(" ".join(str(name or "").split()).casefold()) if media_type == "movie" else None
    return found and {"kind": "list", "label": found[0],
                      "definition": {"source": "tmdb_union", "limit": 200, **found[1]}}


def _plain(name: str) -> str:
    """A title without what's put around a subject: "Best of 80s Movies"."""
    s = " ".join(str(name or "").split())
    s = re.sub(r"(?i)^(?:the )?(?:best of|complete)(?: the)? ", "", s)
    return re.sub(r"(?i)[ :-]*(?:collection|movies|films|tv shows|shows|series)$", "", s).strip()


def _same(a: str, b: str) -> bool:
    """Two titles that name the same subject: "The Alien Collection", "Alien"."""
    a, b = (re.sub(r"(?i)^the ", "", _plain(s)).casefold() for s in (a, b))
    return bool(a) and a == b


def suggest(db, media_type: str, rows: List[dict], name: str) -> Optional[dict]:
    """What a collection could follow, told from what it holds and what it's
    called: {kind, definition, label}, or None. Only a suggestion: the plan
    shows what following it would change."""
    ids = [r["id"] for r in rows if r["kind"] == media_type]
    called = _plain(name)
    if media_type == "movie" and len(ids) > 1:
        for f in db.franchises_of(ids)[:1]:
            if f["count"] == len(ids) or (_same(f["name"] or "", name) and f["count"] * 2 >= len(ids)):
                return {"kind": "list", "label": f["name"] or f"Franchise {f['collection_id']}",
                        "definition": {"source": "tmdb_collection",
                                       "collection_id": int(f["collection_id"])}}
    if not called or not ids:
        return None
    decade = re.fullmatch(r"(?:the )?((?:19|20)\d0)'?s", called, re.I)
    found = [("decade", "in", [int(decade.group(1))], called)] if decade else []
    for field in ("genre", "studio", "director") if media_type == "movie" else ("genre", "network"):
        value = db.named_facet(media_type, field, called)
        if value:
            found.append((field, "is" if field == "director" else "in",
                          value if field == "director" else [value], value))
    for field, op, value, label in found:
        body = {"match": "all", "rules": [{"field": field, "op": op, "value": value}]}
        have = {m["id"] for m in db.resolve_smart_members(media_type, body)}
        # named after it and mostly made of it, or it's a coincidence
        if len(have.intersection(ids)) * 2 >= len(ids):
            return {"kind": "smart", "definition": body, "label": f"{field.capitalize()}: {label}"}
    return None


# ── one collection, looked at ───────────────────────────────────────────────
def _look(db, source, server_id: str) -> dict:
    """The collection as it is now, with what manages it. Raises Unfit for one
    this doesn't touch."""
    if not hasattr(source, "collection_info"):
        raise Unfit("only Plex collections can be given a rule")
    info = source.collection_info(server_id)
    if info is None:
        raise Unfit("it isn't on the server any more")
    if info.get("smart"):
        raise Unfit("it's a smart collection: Plex keeps it up to date by itself")
    if info.get("holds") not in ("movie", "show"):
        raise Unfit("it holds seasons or episodes, which SoulSync's collections can't")
    members = source.collection_member_ids(server_id)
    if members is None:
        raise Unfit("what it holds couldn't be read")
    if not members:
        raise Unfit("it's empty: a heading, or nothing in it yet")
    linked = next((s["definition_id"] for s in db.list_collection_syncs()
                   if s.get("server_source") == source.server_name
                   and str(s.get("server_id")) == server_id and s.get("definition_id") is not None), None)
    now = db.get_collection_definition(linked) if linked is not None else None
    return {**info, "media_type": info["holds"], "members": [str(m) for m in members], "now": now}


def _has_rule(row: dict) -> bool:
    return row.get("kind") != "list" or (row.get("definition") or {}).get("source") != "static"


def _follows(db, row: Optional[dict]) -> bool:
    """It has a rule or a list already. What was adopted holds the fixed list
    of that day; one that was given a fixed list here is done too."""
    return bool(row) and (_has_rule(row) or db.has_collection_conversion(row["id"]))


def followed(db) -> set:
    """The same for all of them at once: the ids of the ones that do."""
    given = {r["definition_id"] for r in db.list_collection_conversions()}
    return {d["id"] for d in db.list_collection_definitions(with_definition=True)
            if d["id"] in given or _has_rule(d)}


def _library(db, source, look: dict, known: dict) -> Optional[str]:
    """The library a definition has to keep to: its own, when the server has
    several of that kind. ``known`` is a run's memory of them. Raises Unfit for
    a library soulsync doesn't read: its titles would come from another one."""
    media_type, section = look["media_type"], look.get("section")
    if not section or not hasattr(source, "library_item_ids"):
        return None
    if media_type not in known:
        # titles scanned before their library was kept (v96) get it now
        if db.library_names_missing(media_type, source.server_name):
            db.set_library_names(media_type, source.server_name, source.library_item_ids(media_type))
        known[media_type] = db.server_library_names(media_type)
    if section not in known[media_type]:
        raise Unfit(f"SoulSync doesn't scan the library it's in ({section})")
    return section if len(known[media_type]) > 1 else None


def _resolved(db, source, look: dict, kind: str, body: dict, fetcher, known: dict):
    """(the body as it would be stored, the titles it has on this server, what
    it resolves to). Raises Unfit."""
    from core.video.owned_ids import is_owned
    # the mark an adopted one carries: its poster, order and text are the
    # server's, and stay so
    body = {**body, "keep_server_art": True}
    library = _library(db, source, look, known)
    if library:
        body["server_library"] = library
    setting, key = _KEYS.get(body.get("source"), (None, None))
    if setting and not db.get_setting(setting):
        raise Unfit(f"it follows a list that needs your {key}. Add it in Settings first")
    res = resolve_collection(db, {"media_type": look["media_type"], "kind": kind, "definition": body},
                             list_fetcher=fetcher)
    if res.refused:
        raise Refused(res.error)
    if not res.ok:
        raise Unfit("its list is empty, or can't be read right now"
                    if res.error.endswith("returned no titles") else res.error)
    here = {str(m["server_id"]): m for m in res.owned if not is_owned(m["server_id"])}
    if not here:
        raise Unfit("nothing in your library matches it")
    return body, here, res


def plan_one(db, source, item: dict, *, fetcher=None, known: Optional[dict] = None) -> dict:
    """What a collection would follow and what would come of it, without
    changing anything. ``item``: {server_id, kind?, definition?}; with no
    definition it's worked out from what the collection holds (suggest).

    ``extra``: what it holds that the rule doesn't have, and a full sync would
    take out. ``unknown``: titles the library can't tell apart, which stay."""
    server_id = str(item.get("server_id") or "").strip()
    name = str(item.get("name") or "").strip() or server_id
    try:
        look = _look(db, source, server_id)
        name = look["name"] or name
        if _follows(db, look["now"]):
            raise Unfit(_ALREADY)
        rows = db.items_by_server_ids(look["members"], server_source=source.server_name)
        kind, body, label, instead = item.get("kind"), item.get("definition"), None, None
        if not body:
            found = suggest(db, look["media_type"], rows, look["name"])
            if not found:
                raise Unfit("nothing to follow was found for it")
            kind, body, label = found["kind"], found["definition"], found["label"]
        body = clean_definition(kind, body, look["media_type"])
        known = {} if known is None else known
        try:
            _stored, here, res = _resolved(db, source, look, kind, body, fetcher, known)
        except Refused as e:
            # its own list can't be had: something else that makes the same
            # collection, for somebody to look at
            found = (_universe(look["media_type"], look["name"])
                     or suggest(db, look["media_type"], rows, look["name"]))
            if not found:
                raise
            kind, label, instead = found["kind"], found["label"], str(e)
            body = clean_definition(kind, found["definition"], look["media_type"])
            _stored, here, res = _resolved(db, source, look, kind, body, fetcher, known)
    except Unfit as e:
        return {"ok": False, "skipped": True, "server_id": server_id, "name": name, "error": str(e)}
    held = set(look["members"])
    add = [m for sid, m in here.items() if sid not in held]
    told = {r["server_id"]: r["title"] for r in rows if r.get("tmdb_id") is not None}
    extra = [sid for sid in look["members"] if sid in told and sid not in here]
    return {"ok": True, "server_id": server_id, "name": name, "section": look.get("section"),
            "media_type": look["media_type"], "definition_id": (look["now"] or {}).get("id"),
            "kind": kind, "definition": body, "label": label, "instead": instead,
            "held": len(held), "add": len(add), "extra": len(extra), "missing": len(res.missing),
            "unknown": sum(1 for sid in held if sid not in told and sid not in here),
            "add_titles": [m.get("title") for m in add[:_SHOWN]],
            "extra_titles": [told[sid] for sid in extra[:_SHOWN]]}


# ── one collection, changed ─────────────────────────────────────────────────
def _keep_placement(before: dict, after: dict) -> dict:
    """The home row and guide channel stay as they were. Their default follows
    what a collection is made of, so hundreds of franchises would each have
    become a channel."""
    from core.player.collections import placement
    was, would = placement(before), placement(after)
    return {f"show_{where}": was[key] for key, where in (("home", "on_home"), ("guide", "in_guide"))
            if not was[f"{key}_explicit"] and was[key] != would[key]}


def _put_back(db, did: int, before: dict) -> None:
    fields = {k: before.get(k) for k in _RESTORED}
    for key in ("show_on_home", "show_in_guide"):       # NULL: the default
        fields[key] = "default" if fields[key] is None else bool(fields[key])
    db.update_collection_definition(did, **fields)


def _let_go(db, did: int) -> None:
    """Drop a definition made here, the way the page's Delete does."""
    from core.video.collections import server_art
    db.delete_collection_sync(did)
    db.delete_collection_definition(did)
    server_art.forget(did)


def convert_one(db, source, item: dict, *, fetcher=None, known: Optional[dict] = None) -> dict:
    """Do it for one: {ok, server_id, name, definition_id, added, removed, total}
    or {ok: False, error}. Its choices, all off unless they're sent:

    ``full``    also take out what the rule doesn't have, now and from then on
    ``ranked``  keep it in its list's order (only one that has a hand-made
                order on the server)
    ``by_hand`` it's only synced when somebody asks, not every night"""
    from core.video.collections.server_cleanup import _adopt_one
    from core.video.collections.sync import sync_collection
    server_id = str(item.get("server_id") or "").strip()
    name = str(item.get("name") or "").strip() or server_id
    try:
        look = _look(db, source, server_id)
        name = look["name"] or name
        if _follows(db, look["now"]):
            raise Unfit(_ALREADY)
        kind = item.get("kind")
        body, _here, _res = _resolved(db, source, look, kind,
                                      clean_definition(kind, item.get("definition"), look["media_type"]),
                                      fetcher, {} if known is None else known)
    except Unfit as e:
        return {"ok": False, "skipped": True, "server_id": server_id, "name": name, "error": str(e)}
    if item.get("ranked"):
        body["rank_order"] = True

    adopted = look["now"] is None
    if adopted:
        one = _adopt_one(db, source, server_id, name, set())
        if "definition_id" not in one:
            return {"ok": False, "skipped": not one.get("failed"), "server_id": server_id,
                    "name": name, "error": one["reason"]}
        look["now"] = db.get_collection_definition(one["definition_id"])
    before = look["now"]
    did = before["id"]
    change = {"kind": kind, "definition": body, "sync_mode": "sync" if item.get("full") else "append",
              # what the list has and the library doesn't isn't anyone's wish yet
              "wishlist_missing": False}
    if item.get("by_hand"):
        change["enabled"] = False
    change.update(_keep_placement(before, {**before, **change}))
    backup = db.begin_collection_conversion(
        did, server_source=source.server_name, server_id=server_id, name=name, adopted=adopted,
        before={k: before.get(k) for k in _RESTORED}, members=look["members"],
        after={"kind": kind, "definition": body})
    db.update_collection_definition(did, **change)
    try:
        r = sync_collection(db, db.get_collection_definition(did), source=source,
                            list_fetcher=fetcher, force=True)
    except Exception as e:   # noqa: BLE001 - put it back, whatever broke
        logger.exception("converting %s broke", name)
        r = {"ok": False, "error": str(e) or e.__class__.__name__}
    if not r.get("ok"):
        db.end_collection_conversion(backup, keep=False)
        if adopted:
            _let_go(db, did)
        else:
            _put_back(db, did, before)
        return {"ok": False, "server_id": server_id, "name": name,
                "error": f"{r.get('error') or 'the sync failed'}. Its rule wasn't changed"}
    db.end_collection_conversion(backup, keep=True)
    return {"ok": True, "server_id": server_id, "name": name, "definition_id": did,
            "conversion_id": backup, "adopted": adopted, "added": r.get("added", 0),
            "removed": r.get("removed", 0), "total": r.get("total", 0)}


def undo_one(db, source, row: dict) -> dict:
    """Put one back as it was: what it held, in that order, and what it
    followed. A title that has left the server since can't be, and is counted
    (``lost``)."""
    out = {"server_id": row["server_id"], "name": row["name"], "conversion_id": row["id"]}
    if row["server_source"] != source.server_name:
        return {**out, "ok": False, "error": f"it's on {row['server_source']}, which isn't the server in use"}
    now = source.collection_member_ids(row["server_id"])
    lost = 0
    if now is not None:
        held = set(row["members"])
        back = [m for m in row["members"] if m not in set(now)]
        # first what comes back: a collection left empty is gone from plex
        for change, ids in ((source.collection_add, back),
                            (source.collection_remove, [str(m) for m in now if str(m) not in held])):
            r = change(row["server_id"], ids) if ids else {"ok": True}
            if not r.get("ok"):
                return {**out, "ok": False, "error": r.get("error") or "the server refused the change"}
        if back:
            there = set(source.collection_member_ids(row["server_id"]) or [])
            lost = sum(1 for m in back if m not in there)
        # an order only shows, and only can have changed, in a hand-made one
        if (source.collection_meta(row["server_id"]) or {}).get("sort_order") == "custom":
            source.collection_reorder(row["server_id"], row["members"])
    did = row["definition_id"]
    if row["adopted"]:
        _let_go(db, did)                  # its backup goes with it
    else:
        _put_back(db, did, row["before"])
        db.record_collection_sync(did, server_source=row["server_source"], server_id=row["server_id"],
                                  members_sig="adopted", member_count=len(row["members"]))
        db.end_collection_conversion(row["id"], keep=False)
    return {**out, "ok": True, "gone": now is None, "lost": lost}


# ── many, in the background ─────────────────────────────────────────────────
def _start(db, what: str, items: list, one, source) -> dict:
    """Run ``one(source, item, known)`` over the items, one after another."""
    global _results
    from core.video.collections import sync_job
    if source is None:
        from core.video.collections.sync import get_collection_source
        source = get_collection_source()
    if source is None:
        return {"ok": False, "error": "No video server configured (or it can't do collections)"}
    if what != "plan" and sync_job.status().get("running"):
        return {"ok": False, "busy": True, "error": "Collections are being synced. Try again when that's done"}
    if not _channel.acquire(what=what, label=_RUNS[what][1], total=len(items)):
        return {"ok": False, "busy": True, "error": "Another batch is still running"}
    _results = []
    threading.Thread(target=_run, args=(db, what, items, one, source, _results),
                     name=f"collection-{what}", daemon=True).start()
    return {"ok": True, "total": len(items)}


def _run(db, what: str, items: list, one, source, results: list) -> None:
    job, known = _channel.job, {}
    try:
        job["phase"] = "running"
        for done, item in enumerate(items):
            job.update(done=done, name=item.get("name"))
            _channel.emit()
            try:
                r = one(source, item, known)
            except Exception as e:   # noqa: BLE001 - one that breaks never stops the rest
                logger.exception("%s: %s broke", what, item.get("name"))
                r = {"ok": False, "server_id": str(item.get("server_id")), "name": item.get("name"),
                     "error": str(e) or e.__class__.__name__}
            job[_RUNS[what][0] if r.get("ok") else "skipped" if r.get("skipped") else "failed"] += 1
            results.append(r)
            job["done"] = done + 1
            _channel.emit()
        job["phase"] = "done"
    except Exception as e:   # noqa: BLE001 - the thread must never die silently
        logger.exception("collection %s crashed", what)
        job.update(phase="error", error=str(e))
    finally:
        _channel.release()
    if what != "plan" and job["phase"] == "done":
        _after(db, source, [r["definition_id"] for r in results if r.get("adopted")])


def _after(db, source, adopted: list) -> None:
    """As after adopting: the new cards show the server's poster, and the page
    has the server's order."""
    from core.video.collections.server_art import start_refresh
    from core.video.collections.shelves import refresh_order_quietly
    if adopted:
        start_refresh(db, ids=adopted)
    refresh_order_quietly(db, source)


def _wanted(items) -> list:
    """One of each collection that was asked for, the last one said."""
    return list({str(i["server_id"]): i for i in items or []
                 if isinstance(i, dict) and i.get("server_id")}.values())


def _fetcher(db):
    """The lists, each read once: looking at a collection and then syncing it
    asks for the same one twice in a row."""
    from core.video.collections.list_sources import build_list_fetcher
    fetch, last = build_list_fetcher(db), {}

    def once(source, ref):
        key = (source, repr(ref))
        if key not in last:
            last.clear()
            last[key] = fetch(source, ref)
        return last[key]
    return once


def start_plan(db, items, *, source=None, fetcher=None) -> dict:
    """Look at collections and say what each would follow. Changes nothing."""
    wanted = _wanted(items)
    if not wanted:
        return {"ok": False, "error": "items are required"}
    fetch = fetcher or _fetcher(db)
    return _start(db, "plan", wanted,
                  lambda src, item, known: plan_one(db, src, item, fetcher=fetch, known=known), source)


def start_convert(db, items, *, source=None, fetcher=None) -> dict:
    """Give collections something to follow. Asking for one again is safe: what
    follows something already is skipped."""
    wanted = [i for i in _wanted(items) if i.get("definition")]
    if not wanted:
        return {"ok": False, "error": "items are required"}
    fetch = fetcher or _fetcher(db)
    return _start(db, "convert", wanted,
                  lambda src, item, known: convert_one(db, src, item, fetcher=fetch, known=known), source)


def start_undo(db, ids, *, source=None) -> dict:
    rows = db.list_collection_conversions(ids)
    if not rows:
        return {"ok": False, "error": "There is nothing to undo there any more"}
    return _start(db, "undo", rows, lambda src, row, _known: undo_one(db, src, row), source)


def history(db) -> list:
    """What can be undone, newest first. ``edited``: it follows something else
    than what it was given, so somebody changed it since."""
    def rule(kind, body) -> tuple:
        # which library it keeps to follows the server's name for it
        return kind, {k: v for k, v in (body or {}).items() if k != "server_library"}
    return [{"id": r["id"], "definition_id": r["definition_id"], "server_id": r["server_id"],
             "name": r["name"], "at": r["created_at"], "held": len(r["members"]),
             "adopted": bool(r["adopted"]),
             "edited": rule(r["kind_now"], r["definition_now"]) != rule(r["after"]["kind"],
                                                                        r["after"]["definition"])}
            for r in db.list_collection_conversions()]


__all__ = ["plan_one", "convert_one", "undo_one", "suggest", "clean_definition", "history", "followed",
           "start_plan", "start_convert", "start_undo", "status", "set_convert_progress_emitter", "Unfit"]
