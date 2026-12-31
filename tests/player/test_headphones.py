"""an equalizer curve by the headphones' name, from autoeq's list (#3059)"""

import os
import time

import pytest
from flask import Flask

from core.player import headphones as H

INDEX = """# Index
This is a list of all equalization profiles.

- [Sennheiser HD 650 (balanced)](./Headphone.com%20Legacy/over-ear/Sennheiser%20HD%20650%20(balanced)) by Headphone.com Legacy
- [Sennheiser HD 650](./crinacle/GRAS%2043AG-7%20over-ear/Sennheiser%20HD%20650) by crinacle on GRAS 43AG-7
- [Sennheiser HD 650](./oratory1990/over-ear/Sennheiser%20HD%20650) by oratory1990
- [Sennheiser HD 6XX](./oratory1990/over-ear/Sennheiser%20HD%206XX) by oratory1990
- [Sony WH-1000XM5](./oratory1990/over-ear/Sony%20WH-1000XM5) by oratory1990
- [Bang & Olufsen Beoplay H95 (ANC On)](./Rtings/over-ear/Beoplay%20H95%20(ANC%20On)) by Rtings
"""
FILE = "Preamp: -6.1 dB\nFilter 1: ON LSC Fc 105 Hz Gain 6.4 dB Q 0.70\n"


@pytest.fixture
def net(tmp_path, monkeypatch):
    asked = []
    answers = {"INDEX.md": INDEX}

    def get(url, most):
        asked.append(url)
        for end, text in answers.items():
            if url.endswith(end):
                if isinstance(text, Exception):
                    raise text
                return text
        return FILE

    monkeypatch.setattr(H, "_get", get)
    monkeypatch.setattr(H, "_file", lambda: str(tmp_path / "autoeq_index.md"))
    monkeypatch.setattr(H, "_tried", 0.0)
    return asked, answers


def names(q):
    return [(h["name"], h["by"]) for h in H.search(q)]


def test_a_model_is_found_however_its_written_the_closest_first(net):
    assert names("hd 650")[0] == ("Sennheiser HD 650", "oratory1990")
    assert [n for n, _ in names("HD650 sennheiser")] == ["Sennheiser HD 650"] * 2 + ["Sennheiser HD 650 (balanced)"]
    for q in ("wh1000xm5", "WH-1000XM5", "sony wh 1000", "wh 1000 xm5"):
        assert names(q) == [("Sony WH-1000XM5", "oratory1990")], q
    assert names("beoplay h95") == [("Bang & Olufsen Beoplay H95 (ANC On)", "Rtings")]
    assert names("x") == names("") == names(None) == names("nothing like it") == []


def test_the_list_is_fetched_once_and_an_old_one_still_works(net, tmp_path, monkeypatch):
    asked, answers = net
    H.search("sony")
    H.search("sennheiser")
    assert len(asked) == 1
    old = time.time() - H.KEEP_S - 60
    os.utime(tmp_path / "autoeq_index.md", (old, old))
    monkeypatch.setattr(H, "_tried", 0.0)
    answers["INDEX.md"] = OSError("no network")
    assert names("sony") and names("sony")
    assert len(asked) == 2  # asked again, and not on every search
    monkeypatch.setattr(H, "_tried", 0.0)
    answers["INDEX.md"] = "<html>sign in to the hotel wifi</html>"
    assert names("sony")


def test_no_list_at_all_says_so(net):
    net[1]["INDEX.md"] = OSError("no network")
    with pytest.raises(H.HeadphonesError):
        H.search("sony")


def test_a_curve_comes_from_the_list_only(net):
    asked, answers = net
    got = H.curve("Rtings/over-ear/Beoplay H95 (ANC On)")
    assert got == {"id": "Rtings/over-ear/Beoplay H95 (ANC On)", "name": "Bang & Olufsen Beoplay H95 (ANC On)",
                   "by": "Rtings", "text": FILE}
    assert asked[-1] == f"{H.BASE}/Rtings/over-ear/Beoplay%20H95%20(ANC%20On)/Beoplay%20H95%20(ANC%20On)%20ParametricEQ.txt"
    n = len(asked)
    for bad in ("../../../other/repo", "", None, "Rtings/over-ear/Beoplay%20H95%20(ANC%20On)"):
        assert H.curve(bad) is None
    assert len(asked) == n
    answers["ParametricEQ.txt"] = OSError("no network")
    with pytest.raises(H.HeadphonesError):
        H.curve("oratory1990/over-ear/Sennheiser HD 6XX")


def test_the_route(net, monkeypatch):
    import api.player as api

    who = {"pid": 1}
    monkeypatch.setattr(api, "_profile", lambda: who["pid"])
    app = Flask(__name__)
    app.register_blueprint(api.create_blueprint())
    c = app.test_client()
    found = c.get("/api/player/headphones?q=6xx").get_json()["headphones"]
    assert found == [{"id": "oratory1990/over-ear/Sennheiser HD 6XX", "name": "Sennheiser HD 6XX", "by": "oratory1990"}]
    assert c.get("/api/player/headphones", query_string={"id": found[0]["id"]}).get_json()["text"] == FILE
    assert c.get("/api/player/headphones?id=nope").status_code == 404
    net[1]["ParametricEQ.txt"] = OSError("no network")
    assert c.get("/api/player/headphones", query_string={"id": found[0]["id"]}).status_code == 502
    who["pid"] = None
    assert c.get("/api/player/headphones?q=6xx").status_code == 401
