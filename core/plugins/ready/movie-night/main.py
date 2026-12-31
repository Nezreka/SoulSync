"""picks something to watch"""


def section(ctx, place, about):
    return {"title": "Can't decide?", "text": "Say what you feel like, and one is picked for you.", "keep_s": 24 * 3600,
            "buttons": [{"action": "pick", "about": {"kind": "movie" if place == "movies" else "show"}}]}


def action(ctx, name, what, form):
    if name == "play":
        return {"play": {"items": [{"movie": what["movie"]}]}}
    wish = what["wish"] if name == "again" else {"kind": what["kind"], **form}
    # the page of what it is, with what was asked for: "another one" asks the same again
    return {"page": "/".join(str(x) for x in (_pick(ctx, wish, what.get("not")), wish["kind"], wish["genre"],
                                              wish["minutes"] or 0, int(wish["good"])))}


def page(ctx, path):
    parts = path.split("/")
    if len(parts) != 5:
        return {"title": "Movie night", "text": "Say what you feel like, and one is picked for you.", "buttons": [
            {"action": "pick", "about": {"kind": "movie"}, "label": "Pick a movie"},
            {"action": "pick", "about": {"kind": "show"}, "label": "Pick a show"}]}
    ident, kind, genre, minutes, good = parts
    wish = {"kind": kind, "genre": genre, "minutes": int(minutes), "good": good == "1"}
    one = ctx.ask(f"videos.{kind}", id=int(ident))
    facts = [str(one["year"] or ""), f"{one['minutes']} min" if one["minutes"] else "", ", ".join(one["genres"][:3]),
             f"★ {one['rating']:.1f}" if one["rating"] else ""]
    play = [{"action": "play", "about": {"movie": one["id"]}}] if kind == "movie" else []
    return {"title": one["title"], "subtitle": " · ".join(f for f in facts if f), "sections": [
        {"text": one["overview"], "items": [{kind: one["id"]}], "buttons": [
            *play, {"action": "again", "about": {"wish": wish, "not": one["id"]}},
            {"action": "pick", "about": {"kind": kind}, "label": "Something else"}]}]}


def _pick(ctx, wish, but=None):
    more = {"genre": "" if wish["genre"] == "Anything" else wish["genre"], "rating": 6.5 if wish["good"] else None,
            "minutes": wish["minutes"] or None}
    fits = [v["id"] for v in ctx.ask("videos.list", kind=wish["kind"], sort="random", unwatched=True, limit=20, **more)
            if v["here"]]
    if not fits:
        raise ctx.Stop("Nothing in your library fits that. Try something else")
    return next((i for i in fits if i != but), fits[0])
