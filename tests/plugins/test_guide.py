"""the first plugin in Support/PLUGINS.md, run as it stands there."""

import json
import re
from pathlib import Path

import pytest

from core.plugins import asks, installer, places, players
from core.plugins import manifest as M

GUIDE = Path(__file__).resolve().parents[2] / "Support" / "PLUGINS.md"


def _first(kind):
    return re.search(rf"```{kind}\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.S).group(1)


def test_the_guides_first_plugin_works(db, plugin, library, monkeypatch):
    monkeypatch.setattr(db, "get_top_tracks", lambda since, limit, profile_id=None: [
        {"name": "Night Shift", "artist": "June Reed", "play_count": 9}, {"name": "Far Off", "artist": "Nobody Here"}])
    told = json.loads(_first("json"))
    plugin(_first("python"), told.pop("id"), **told)
    (row,) = places.rows(db, 1, "home")["sections"]
    assert (row["title"], row["plugin_name"]) == ("On repeat", "Night Owl")
    assert [x["id"] for x in row["items"]] == [library["shift"], None]


@pytest.mark.parametrize("what", [
    *asks.ALL, *M.PLACES, *M.ABOUT, *M.EVENTS, *M.FIELDS, *M.EVERY, *asks.ALBUM_SORTS, *players.DO, *players.HOW])
def test_the_guide_knows_everything_there_is(what):
    assert f"`{what}`" in GUIDE.read_text(encoding="utf-8")


def test_the_guide_names_the_ones_that_come_with_it():
    told = re.findall(r"^\| \*\*(.+?)\*\* \|", GUIDE.read_text(encoding="utf-8"), re.M)
    assert sorted(told) == sorted(m["name"] for m in installer.ready())
