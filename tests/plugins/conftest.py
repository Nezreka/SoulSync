"""a server with plugins: a real library database, a plugins folder of its own,
and real plugin processes"""

from __future__ import annotations

import io
import json
import textwrap
import zipfile

import pytest

from core.plugins import background, host, installer, places, store


@pytest.fixture
def db(tmp_path, monkeypatch):
    from core.library_scope import invalidate_library_scope_cache
    from database.music_database import MusicDatabase
    d = MusicDatabase(str(tmp_path / "library.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: d)
    monkeypatch.setattr(store, "root", lambda: tmp_path / "plugins")
    monkeypatch.setattr(store, "_cipher", (lambda s: "x" + s[::-1], lambda s: s[1:][::-1]))
    monkeypatch.delenv("SOULSYNC_SAFE_MODE", raising=False)
    monkeypatch.setattr(host, "safe_mode", lambda: False)
    invalidate_library_scope_cache()
    places._reset_for_tests()
    installer._SEEN.clear()
    host._LOGS.clear()
    background._wanted = None
    yield d
    host.stop_all()
    invalidate_library_scope_cache()


def manifest(ident="demo", **more):
    return {"id": ident, "name": ident.title(), "version": "1.0.0", "can": ["page"], **more}


def zipped(files, folder="demo-1.0.0/"):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in files.items():
            z.writestr(folder + name, text)
    return out.getvalue()


@pytest.fixture
def plugin(db):
    """plugin(code, can=[...], ...) puts one in, everything it wants allowed"""
    def make(code, ident="demo", allow=None, on=True, **more):
        m = manifest(ident, **more)
        raw = zipped({"plugin.json": json.dumps(m), "main.py": textwrap.dedent(code)})
        seen = installer.look(db, raw=raw)
        out = installer.install(db, seen["look"], [w["what"] for w in seen["wants"]] if allow is None else allow)
        if not on:
            store.switch(db, ident, False)
            out = store.get(db, ident)
        return out
    return make


@pytest.fixture
def library(db):
    """two artists with an album each. one song is explicit"""
    from tests.subsonic.conftest import Seed
    s = Seed(db)
    a, b = s.artist("Halden Vale"), s.artist("June Reed")
    one, two = s.album(a, "Paper Weather"), s.album(b, "Night Bus")
    ids = {"halden": a, "june": b, "paper": one, "bus": two,
           "river": s.track(one, "River Lights"), "loud": s.track(one, "Loud Words", n=2, explicit=1),
           "shift": s.track(two, "Night Shift")}
    return ids


@pytest.fixture
def kid(db):
    """a profile that hides explicit music"""
    pid = db.create_profile("Kid")
    with db._get_connection() as conn:
        conn.execute("UPDATE profiles SET hide_explicit = 1 WHERE id = ?", (pid,))
        conn.commit()
    return pid
