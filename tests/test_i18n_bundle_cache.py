"""The page bundle is built once per look at the pack folders, not per page.

Every page load used to list the languages, work out each pack's coverage, copy
the merged tree and serialise it: about a quarter second on a slow mount. A load
inside the rescan window now reads nothing from disk, and a pack edited by hand
still shows once the window has passed.
"""

from __future__ import annotations

import builtins
import json
import os
from pathlib import Path

import pytest

from core import i18n


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(i18n, "_clock", lambda: now[0])
    i18n.invalidate()
    yield now
    i18n.invalidate()


def _pack(config: Path, title: str) -> Path:
    folder = config / "i18n" / "ru"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "nav.json"
    path.write_text(json.dumps({"nav": {"library": {"title": title}}}, ensure_ascii=False),
                    encoding="utf-8")
    return path


def _title(bundle: str) -> str:
    return json.loads(bundle)["resources"]["nav"]["library"]["title"]


def test_a_second_page_load_does_not_touch_the_filesystem(tmp_path, clock, monkeypatch):
    _pack(tmp_path, "Моя библиотека")
    first = i18n.page_bundle_json("ru", config_dir=tmp_path)
    assert _title(first) == "Моя библиотека"

    touched = []

    def watch(module, name):
        real = getattr(module, name)

        def spy(*args, **kwargs):
            touched.append((name, args[:1]))
            return real(*args, **kwargs)
        monkeypatch.setattr(module, name, spy)

    for name in ("stat", "scandir", "walk", "listdir"):
        watch(os, name)
    watch(builtins, "open")
    watch(Path, "iterdir")

    clock[0] += 1
    again = i18n.page_bundle_json("ru", config_dir=tmp_path)
    # the shell resolves the language and walks the tree on every page too
    language = i18n.resolve_language("ru", tmp_path)
    title = i18n.merged("ru", None, tmp_path)["nav"]["library"]["title"]
    monkeypatch.undo()

    assert touched == []
    assert again == first
    assert (language, title) == ("ru", "Моя библиотека")


def test_an_edited_pack_is_picked_up_after_the_rescan_window(tmp_path, clock):
    path = _pack(tmp_path, "Моя библиотека")
    assert _title(i18n.page_bundle_json("ru", config_dir=tmp_path)) == "Моя библиотека"

    # edited by hand: no upload route, so nothing calls invalidate()
    _pack(tmp_path, "Фонотека")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))

    clock[0] += i18n.RESCAN_SECONDS + 1
    assert _title(i18n.page_bundle_json("ru", config_dir=tmp_path)) == "Фонотека"


def test_a_new_pack_folder_shows_after_the_window(tmp_path, clock):
    assert "xx" not in json.loads(i18n.page_bundle_json("en", config_dir=tmp_path))["languages"]
    folder = tmp_path / "i18n" / "xx"
    folder.mkdir(parents=True)
    (folder / "nav.json").write_text(json.dumps({"nav": {}}), encoding="utf-8")
    clock[0] += i18n.RESCAN_SECONDS + 1
    assert "xx" in json.loads(i18n.page_bundle_json("en", config_dir=tmp_path))["languages"]


def test_the_cached_bundle_still_cannot_close_its_script_tag(tmp_path, clock):
    _pack(tmp_path, "</script><b>x</b>& ")
    bundle = i18n.page_bundle_json("ru", config_dir=tmp_path)
    assert "</script>" not in bundle and "<b>" not in bundle and " " not in bundle
    assert _title(bundle) == "</script><b>x</b>& "
