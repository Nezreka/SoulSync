"""getting a plugin in and out (core/plugins/installer.py, manifest.py)"""

from __future__ import annotations

import io
import json
import zipfile

import pytest

from core.plugins import host, installer, store
from core.plugins import manifest as M
from tests.plugins.conftest import manifest, zipped

CODE = "def page(ctx, path):\n    return 1\n"


def _files(code=CODE, **more):
    return {"plugin.json": json.dumps(manifest(**more)), "main.py": code}


def test_look_installs_nothing_and_install_takes_what_was_seen(db):
    seen = installer.look(db, raw=zipped(_files(asks=["library"])))
    assert store.every(db) == [] and not (store.root() / "demo").exists()
    assert [w["what"] for w in seen["wants"]] == ["can:page", "asks:library"] and all(w["text"] for w in seen["wants"])
    out = installer.install(db, seen["look"], ["can:page"])
    assert out["is_on"] and out["allowed"] == ["can:page"]
    assert (store.root() / "demo" / "main.py").read_text() == CODE
    with pytest.raises(installer.InstallError, match="Look at it again"):
        installer.install(db, seen["look"], [])


def test_an_update_keeps_the_settings_and_says_what_is_new(db, plugin):
    p = plugin(CODE, settings=[{"key": "size", "type": "number"}])
    store.put(db, p, {"size": 9})
    data = store.data_folder("demo")
    data.mkdir(parents=True, exist_ok=True)
    (data / "kept.txt").write_text("x")
    (store.root() / "demo" / "old.py").write_text("gone after the update")
    seen = installer.look(db, raw=zipped(_files(version="1.2.0", asks=["plays"],
                                                settings=[{"key": "size", "type": "number"}])))
    assert (seen["installed"], seen["older"], seen["allowed"], seen["had"]) == ("1.0.0", False, ["can:page"], ["can:page"])
    out = installer.install(db, seen["look"], seen["allowed"])
    assert out["allowed"] == ["can:page"], "what it asks for since stays off until somebody says yes"
    assert store.settings(db, out) == {"size": 9} and (data / "kept.txt").exists()
    assert not (store.root() / "demo" / "old.py").exists()
    assert installer.look(db, raw=zipped(_files(version="0.9.0")))["older"] is True


def test_one_that_is_off_stays_off_after_an_update(db, plugin):
    plugin(CODE, on=False)
    seen = installer.look(db, raw=zipped(_files(version="1.1.0")))
    assert installer.install(db, seen["look"], seen["allowed"])["is_on"] is False


def test_a_failed_write_leaves_the_old_one(db, plugin, monkeypatch):
    plugin(CODE)
    seen = installer.look(db, raw=zipped(_files(CODE.replace("1", "2"), version="2.0.0")))

    def broke(*a, **k):
        raise RuntimeError("the database is gone")
    monkeypatch.setattr(store, "keep", broke)
    with pytest.raises(RuntimeError):
        installer.install(db, seen["look"], [])
    assert (store.root() / "demo" / "main.py").read_text() == CODE
    assert store.get(db, "demo")["manifest"]["version"] == "1.0.0"


def test_an_install_cut_off_is_put_back(db, plugin):
    plugin(CODE)
    (store.root() / ".old").mkdir(exist_ok=True)
    (store.root() / "demo").rename(store.root() / ".old" / "demo")
    (store.root() / ".new" / "demo").mkdir(parents=True)
    installer.mend()
    assert (store.root() / "demo" / "main.py").is_file() and not (store.root() / ".new").exists()


def test_delete_takes_everything(db, plugin):
    p = plugin("def page(ctx, path):\n    open('mine.txt', 'w').write('x')\n    return 1\n",
               settings=[{"key": "token", "type": "secret"}])
    store.put(db, p, {"token": "abc"})
    host.call(db, p, "page", [""], profile=1, seconds=15)
    assert (store.data_folder("demo") / "mine.txt").exists()
    installer.delete(db, "demo")
    assert store.get(db, "demo") is None and not (store.root() / "demo").exists()
    assert not store.data_folder("demo").exists() and host.log("demo") == []
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM plugin_settings").fetchone()[0] == 0


@pytest.mark.parametrize("name", ["../evil.py", "a/../../evil.py", "/etc/evil", "C:/evil.py", "a\\..\\..\\evil.py",
                                  "con.py", "x/nul", "name.", "a\x00b.py", "a:b.py"])
def test_no_name_leads_out_of_its_folder(name):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        for file, text in _files().items():
            z.writestr(file, text)
        info = zipfile.ZipInfo("x")
        info.filename = name
        z.writestr(info, "x")
    try:
        files = installer.unpack(raw.getvalue())
    except installer.InstallError:
        return
    # what zipfile itself cut off (a null byte) is a plain name then
    assert all(".." not in f and not f.startswith("/") and ":" not in f for f in files)


def test_a_zip_that_lies_or_is_too_much(monkeypatch):
    link = zipfile.ZipInfo("link")
    link.external_attr = 0o120777 << 16
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr(link, "/etc/passwd")
    with pytest.raises(installer.InstallError, match="a link"):
        installer.unpack(raw.getvalue())
    monkeypatch.setattr(installer, "MOST_BYTES", 1000)
    big = io.BytesIO()
    with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("big", b"0" * 100_000)
    with pytest.raises(installer.InstallError, match="more than"):
        installer.unpack(big.getvalue())
    with pytest.raises(installer.InstallError, match="isn't a zip"):
        installer.unpack(b"hello")
    twice = io.BytesIO()
    with zipfile.ZipFile(twice, "w") as z:
        z.writestr("a.py", "1")
        z.writestr("A.py", "2")
    with pytest.raises(installer.InstallError, match="twice"):
        installer.unpack(twice.getvalue())


@pytest.mark.parametrize("files, words", [
    ({"main.py": CODE}, "no plugin.json"),
    ({"plugin.json": json.dumps(manifest())}, "no main.py"),
    ({"plugin.json": "{", "main.py": CODE}, "can't be read"),
    ({"plugin.json": json.dumps(manifest()), "main.py": "def nope("}, "doesn't work with the Python"),
    ({"plugin.json": json.dumps(manifest(can=["page", "search"])), "main.py": CODE}, r"no search\(\)"),
    ({"plugin.json": json.dumps(manifest(can=["downloads"])), "main.py": "def find(c, s): pass"}, r"no download\(\)"),
])
def test_what_is_wrong_is_said_at_the_install(files, words):
    with pytest.raises(installer.InstallError, match=words):
        installer.checked(installer.unpack(zipped(files)))


@pytest.mark.parametrize("more, words", [
    ({"id": "../x"}, "'id'"), ({"id": "UP"}, "'id'"), ({"version": "1"}, "1.0.0"), ({"name": ""}, "'name'"),
    ({"can": []}, "'can' is empty"), ({"can": ["everything"]}, "Possible"), ({"asks": ["files"]}, "Possible"),
    ({"api": 99}, "newer SoulSync"), ({"can": ["sections"]}, "'places'"), ({"can": ["events"]}, "'events'"),
    ({"can": ["schedule"], "every": "1s"}, "'every'"), ({"can": ["playlists"], "links": ["http://a.b"]}, "web address"),
    ({"can": ["actions"], "actions": [{"name": "x", "label": "X"}]}, "'on'"),
    ({"settings": [{"key": "a b"}]}, "key"), ({"settings": [{"key": "a"}, {"key": "a"}]}, "twice"),
    ({"settings": [{"key": "a", "type": "file"}]}, "Possible"), ({"settings": [{"key": "a", "type": "choice"}]}, "choices"),
])
def test_a_manifest_that_is_not_right(more, words):
    with pytest.raises(M.ManifestError, match=words):
        M.read({**manifest(), **more})


def test_texts_are_one_line_and_have_an_end():
    m = M.read(manifest(description="a\nb\x00" + "c" * 1000, homepage="javascript:alert(1)", author="x" * 200))
    assert m["description"].startswith("a b") and len(m["description"]) == 300
    assert m["homepage"] == "" and len(m["author"]) == 60


# ── github ───────────────────────────────────────────────────────────────

class _Github:
    def __init__(self, monkeypatch, *, release="v1.0.0", files=None):
        self.release, self.files, self.asked = release, files or _files(), []
        monkeypatch.setattr(installer, "_github", self.get)
        monkeypatch.setattr(installer, "_download", self.download)

    def get(self, path):
        self.asked.append(path)
        if path.endswith("/releases/latest"):
            return {"tag_name": self.release} if self.release else None
        return [{"sha": "abc123"}]

    def download(self, repo, ref):
        self.asked.append((repo, ref))
        return zipped(self.files, folder=f"demo-{ref}/")


def test_from_github_the_release_and_later_the_newer_one(db, monkeypatch):
    hub = _Github(monkeypatch)
    seen = installer.look(db, source="https://github.com/some-one/demo.git")
    assert (seen["source"], seen["ref"]) == ("some-one/demo", "v1.0.0")
    installer.install(db, seen["look"], ["can:page"])
    assert installer.find_newer(db) == 0 and hub.asked[-1] == "some-one/demo/releases/latest"
    hub.release = "v2.0.0"
    hub.asked.clear()
    assert installer.find_newer(db) == 0 and hub.asked == [], "once a day"
    assert installer.find_newer(db, force=True) == 1
    assert store.get(db, "demo")["newer"] == "v2.0.0"
    hub.files = _files(version="2.0.0")
    seen = installer.look(db, source="some-one/demo")
    installer.install(db, seen["look"], seen["allowed"])
    now = store.get(db, "demo")
    assert (now["ref"], now["newer"], now["manifest"]["version"]) == ("v2.0.0", None, "2.0.0")


def test_a_repo_without_releases_is_its_newest_commit(db, monkeypatch):
    _Github(monkeypatch, release=None)
    assert installer.look(db, source="some-one/demo")["ref"] == "abc123"


def test_the_same_id_from_somebody_else_is_said(db, monkeypatch):
    _Github(monkeypatch)
    installer.install(db, installer.look(db, source="some-one/demo")["look"], [])
    assert installer.look(db, source="other/demo")["other_source"] is True
    assert installer.look(db, source="some-one/demo")["other_source"] is False


@pytest.mark.parametrize("text", ["", "demo", "https://gitlab.com/a/b", "https://github.com/a", "github.com/a/..",
                                  "https://github.com/a/b/../../c", "https://evil.com/github.com/a/b"])
def test_what_is_no_address_on_github(text):
    with pytest.raises(installer.InstallError, match="isn't a GitHub address"):
        installer.repo_of(text)
