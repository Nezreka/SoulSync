"""albums that have a round birthday this year"""

import random
from datetime import date

AGES = (10, 20, 25, 30, 40, 50, 60)


def section(ctx, place, about):
    today = date.today()
    known = {a["name"] for a in ctx.ask("plays.top", of="artists", since="12m", limit=100)}
    first, rest = [], []
    for age, albums in _birthdays(ctx, today.year):
        for a in albums:
            (first if a["artist"] in known else rest).append((age, a))
    # the same ones all day
    dice = random.Random(today.toordinal())
    dice.shuffle(first)
    dice.shuffle(rest)
    return {"title": "Birthdays this year", "keep_s": 6 * 3600,
            "items": [_card(age, a) for age, a in [*first[:14], *rest][:20]]}


def page(ctx, path):
    year = date.today().year
    return {"title": "Album birthdays", "subtitle": f"Round ones in {year}", "sections": [
        {"title": f"{age} years", "subtitle": f"From {year - age}", "items": [_card(age, a) for a in albums[:60]]}
        for age, albums in _birthdays(ctx, year)]}


def _birthdays(ctx, year):
    for age in AGES:
        albums = ctx.ask("library.albums", year=year - age, limit=200)
        # a single has no birthday party
        yield age, [a for a in albums if a["type"] != "single"]


def _card(age, a):
    return {"album": a["id"], "subtitle": f"{a['artist']} · {age} years"}
